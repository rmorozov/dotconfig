# --- Authorization (polkit) -------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


POLKIT_AGENT = re.compile(r"(Registered|Unregistered) Authentication Agent for unix-session:(\S+)")
POLKIT_OUTCOME = re.compile(r"Operator of unix-session:(\S+) (successfully authenticated|FAILED to authenticate)"
                            r".* for action ([\w.-]+)")
POLKIT_RULE_ERROR = re.compile(r"(Error (?:compiling|evaluating|loading)[^:]*:?.*|.*\b(?:TypeError|ReferenceError|"
                               r"SyntaxError)\b.*)")
ADMIN_IDENTITY = re.compile(r"unix-(group|user):([A-Za-z0-9._@\\-]+)")


def check_polkit(machine):
    """Administrator prompts: the authority, the session's agent, who may authenticate as administrator, the PAM
    path polkit uses, rule errors, and recent outcomes. Nothing is checked by asking polkit for a decision."""
    unit = run(["systemctl", "show", "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts",
                "-p", "ActiveEnterTimestampMonotonic", "--no-pager", "polkit.service"])
    values = dict(line.split("=", 1) for line in (unit.stdout if unit else "").splitlines() if "=" in line)
    if not unit or values.get("LoadState") in (None, "not-found"):
        return
    section(f"Administrator authorization (polkit, for {machine.user})")
    state, restarts = values.get("ActiveState", "?"), int(values.get("NRestarts") or 0)
    if restarts:
        past, recovered, note = restart_outcome(values, up_since_boot(values, uptime_seconds(machine)))
        say("warning", f"polkit was restarted {plural(restarts, 'time')} this boot{note}", past=past,
            recovered=recovered, next_step="journalctl -b -u polkit.service")
    if state == "active":
        if not restarts:
            say("ok", "polkit is running")
    elif state == "failed":
        say("warning", "polkit has failed: no prompt for administrator actions can appear",
            next_step="systemctl status polkit.service")
    else:
        say("info", f"polkit is {state}; it starts on the first authorization request")
    admins(machine)
    stack = pam_stack(machine, "polkit-1")
    if machine.path("etc/pam.d/polkit-1").exists() or machine.path("usr/lib/pam.d/polkit-1").exists():
        auth = modules(stack, "auth")
        say("info", "polkit authenticates through: " + (", ".join(dict.fromkeys(auth)) or "no auth modules")
            + (" (domain accounts through pam_sss)" if "pam_sss.so" in auth else ""))
        if not auth:
            say("warning", "the polkit-1 PAM service has no auth lines, so no administrator can authenticate",
            next_step="dpkg -S polkit-1 | grep pam.d; dpkg --verify polkitd")
    else:
        say("warning", "no polkit-1 PAM service (/etc/pam.d or /usr/lib/pam.d): polkit falls back to PAM's 'other' "
                       "service, which usually denies", next_step="dpkg --verify polkitd")
    pkla(machine)
    if not machine.sees_system_journal():
        say("unchecked", "polkit agents, rule errors and outcomes: " + machine.journal_hint())
        return
    entries = machine.journal("SYSLOG_IDENTIFIER=polkitd", "+", "_COMM=polkitd") or []
    agents(machine, entries)
    errors = [e for e in entries if POLKIT_RULE_ERROR.search(e["MESSAGE"])]
    if errors:
        incident(f"polkit reported {plural(len(errors), 'rule error')} this boot; a rule that fails to load or "
                       "throws stops applying, and later rules decide instead", next_step="journalctl -b -t polkitd")
        print(f"    e.g. {clean(errors[-1]['MESSAGE'], 160)}")
    outcomes = {}
    for entry in entries:
        matched = POLKIT_OUTCOME.search(entry["MESSAGE"])
        if matched:
            key = ("authorized" if matched.group(2).startswith("success") else "authentication failed", matched.group(3))
            outcomes[key] = outcomes.get(key, 0) + 1
    for (outcome, action), count in sorted(outcomes.items()):
        say("warning" if outcome == "authentication failed" else "info",
            f"{action}: {outcome} {plural(count, 'time')} this boot", past=True,
            next_step="journalctl -b -t polkitd")


def admins(machine):
    """Who polkit asks for when an action needs an administrator, resolved through NSS like polkit does."""
    identities = []
    for directory in ("etc/polkit-1/rules.d", "usr/share/polkit-1/rules.d"):
        for rule in sorted(glob.glob(str(machine.path(directory) / "*.rules"))):
            text = Path(rule).read_text(errors="replace")
            for block in re.findall(r"addAdminRule\s*\(\s*function[^{]*\{(.*?)\}\s*\)", text, re.S):
                identities += [(kind, name, Path(rule).name) for kind, name in ADMIN_IDENTITY.findall(block)]
    if not identities:
        say("info", "no administrator rule found; polkit then asks for root's password")
        return
    gids = set(machine.target["gids"]) if machine.target else set()
    member, offered, unresolved = False, [], []
    for kind, name, rule in dict.fromkeys(identities):
        result = run(["getent", "group" if kind == "group" else "passwd", name])
        if result is None or result.returncode != 0:
            # Ubuntu's default rule names groups that many machines never create; a domain name that does not
            # resolve is the case that loses administrators.
            domain = "@" in name or "\\" in name
            unresolved.append(name)
            say("warning" if domain else "info", f"administrator identity unix-{kind}:{name} (from {rule}) does not "
                "resolve through NSS" + (": nobody can be offered for it; is SSSD offline?" if domain else
                                         "; it offers nobody"), next_step=f"getent {kind} {name}")
            continue
        fields = result.stdout.strip().split(":")
        if kind == "group":
            if len(fields) > 2 and fields[2].isdigit() and int(fields[2]) in gids:
                member = True
            offered += [user for user in (fields[3].split(",") if len(fields) > 3 else []) if user]
        else:
            member = member or name == machine.user
            offered.append(name)
    if len(unresolved) == len(dict.fromkeys(identities)):
        say("warning", "no administrator identity resolves, so administrator prompts cannot be answered",
            next_step="getent group sudo; pkaction --verbose --action-id org.freedesktop.policykit.exec")
    elif member:
        say("ok", f"{machine.user} is an administrator for polkit and authenticates with their own password")
    else:
        say("info", f"{machine.user} is not a polkit administrator; prompts offer "
            + (", ".join(sorted(set(offered))[:5]) if offered else "the members of "
               + ", ".join(f"unix-{kind}:{name}" for kind, name, _ in dict.fromkeys(identities))
               + " (members not listed by NSS, e.g. with ignore_group_members)"))


def pkla(machine):
    files = glob.glob(str(machine.path("etc/polkit-1/localauthority") / "**" / "*.pkla"), recursive=True)
    files += glob.glob(str(machine.path("var/lib/polkit-1/localauthority") / "**" / "*.pkla"), recursive=True)
    if not files:
        return
    if machine.path("var/lib/dpkg/info/polkitd-pkla.list").exists():
        say("info", f"{plural(len(files), 'legacy .pkla file')} applied through polkitd-pkla")
    else:
        say("warning", f"{plural(len(files), 'legacy .pkla file')} (e.g. {Path(files[0]).name}) without polkitd-pkla "
                       "installed: polkit reads only JavaScript rules, so these are ignored",
                           next_step="apt policy polkitd-pkla")


def agents(machine, entries):
    """Per session of the account: the last agent event. A session without one is unknown, not agent-less:
    registrations are not always logged."""
    user = run(["loginctl", "show-user", str(machine.uid), "-p", "Sessions"])
    sessions = user.stdout.partition("=")[2].split() if user and user.returncode == 0 else []
    if not sessions:
        say("info", f"{machine.user} has no session, so no authentication agent applies")
        return
    last = {}
    for entry in entries:
        matched = POLKIT_AGENT.search(entry["MESSAGE"])
        if matched:
            last.setdefault(matched.group(2), []).append((matched.group(1), entry))
    for session in sessions:
        events = last.get(session, [])
        if not events:
            say("info", f"session {session}: no authentication agent event logged; whether prompts can appear "
                        "there is unknown")
        elif events[-1][0] == "Unregistered":
            say("warning", f"session {session}: its authentication agent unregistered at {when(events[-1][1])} and did "
                           "not register again; administrator prompts cannot appear there (the Shell provides the "
                           "agent; logging out and in restores it)", next_step="journalctl -b -t polkitd")
        else:
            recovered = any(kind == "Unregistered" for kind, _ in events)
            say("ok", f"session {session}: an authentication agent is registered"
                + (" (it re-registered after going away)" if recovered else ""))
