# --- Domain login for the inspected account ------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


PAM_CODES = {"4": "a system error inside SSSD", "6": "the access rules (access_provider, GPO) refuse this account",
             "7": "a wrong password or a rejected credential", "9": "SSSD could not reach the domain and has no "
             "cached password to fall back on", "10": "the domain does not know this account",
             "13": "the account or its password expired", "17": "Kerberos credentials could not be set up"}


def pam_events(machine, name):
    """The account's PAM events this boot, oldest first, as (entry, service, stage, outcome, detail)."""
    quoted = re.escape(name)
    patterns = (
        ("auth", "ok", re.compile(rf"pam_\w+\(([^:]+):auth\): authentication success;.*\buser={quoted}(?:\s|$)")),
        ("auth", "failed", re.compile(rf"pam_\w+\(([^:]+):auth\): authentication failure;.*\buser={quoted}(?:\s|$)")),
        ("auth", "failed", re.compile(rf"pam_sss\(([^:]+):auth\): received for user {quoted}: (?!0 )(\d+) \((.*)\)")),
        ("account", "denied", re.compile(rf"pam_\w+\(([^:]+):account\): (?:Access denied for user {quoted}: "
                                         rf"(\d+) \((.*)\)|.*\b{quoted}\b.*(expired|denied).*)")),
        ("session", "ok", re.compile(rf"pam_unix\(([^:]+):session\): session opened for user {quoted}[(\s]")),
        ("session", "failed", re.compile(r"pam_(?:systemd|mkhomedir)\(([^:]+):session\): (.*(?:[Ff]ail|[Uu]nable).*)")),
    )
    events = []
    for entry in machine.journal("SYSLOG_FACILITY=10", "SYSLOG_FACILITY=4") or []:
        for stage, outcome, pattern in patterns:
            matched = pattern.search(entry["MESSAGE"])
            if matched:
                groups = [group for group in matched.groups()[1:] if group]
                events.append((entry, matched.group(1), stage, outcome, groups))
                break
    return events


def when(entry):
    realtime = entry.get("__REALTIME_TIMESTAMP")
    if realtime and realtime.isdigit():
        return time.strftime("%H:%M:%S", time.localtime(int(realtime) / 1e6))
    return f"{seconds(monotonic(entry))} after the kernel started"


def login_stages(machine, name):
    """The latest login attempt per PAM service, split into authentication, authorization (account) and session
    setup, so a refused account is not mistaken for a wrong password and a failed session for either."""
    if not machine.sees_system_journal():
        say("unchecked", "login stages: " + machine.journal_hint())
        return
    attempts, unattributed = {}, []
    for entry, service, stage, outcome, detail in pam_events(machine, name):
        history = attempts.setdefault(service, [])
        pid = entry.get("_PID")
        # One PAM transaction runs in one process: events of another process belong to another attempt.
        mine = [attempt for attempt in history if attempt["pid"] == pid] if pid else history
        last = mine[-1] if mine else None
        if stage == "session" and outcome == "failed":
            # These lines do not name the account: they count only from the process of its own attempt.
            if pid and last and last.get("auth") != "failed" and last.get("account") != "denied":
                last.update(session="failed", session_detail=detail, closed=True)
            elif not pid and history and monotonic(entry) - monotonic(history[-1]["entry"]) < 30e6:
                unattributed.append((service, entry))
            continue
        # Several modules log one failed password (pam_unix, then pam_sss with its code): one attempt.
        same_failure = (last and stage == "auth" and outcome == "failed" and last.get("auth") == "failed"
                        and monotonic(entry) - monotonic(last["entry"]) < 2e6)
        if not same_failure and (stage == "auth" or last is None or last["closed"]):
            last = {"entry": entry, "closed": False, "pid": pid}
            history.append(last)
        last[stage] = outcome
        last[stage + "_detail"] = last.get(stage + "_detail") or detail
        last["closed"] = stage == "session" or outcome in ("failed", "denied")
    attempts = {service: history for service, history in attempts.items() if history}
    if not attempts:
        say("info", f"no login of {name} recorded in this boot")
        return
    for service, history in attempts.items():
        attempt = history[-1]
        failed = [earlier for earlier in history[:-1] if earlier.get("auth") == "failed"
                  or earlier.get("account") == "denied"]
        attempt["earlier"] = len(failed)
        codes = [(earlier.get("auth_detail") or earlier.get("account_detail") or [""])[0] for earlier in failed]
        attempt["earlier_code"] = codes[-1] if codes else ""
    for service, attempt in sorted(((service, history[-1]) for service, history in attempts.items()),
                                   key=lambda item: monotonic(item[1]["entry"])):
        text = f"last login of {name} through {service} at {when(attempt['entry'])}: "
        auth, account, session = attempt.get("auth"), attempt.get("account"), attempt.get("session")
        code = (attempt.get("auth_detail") or attempt.get("account_detail") or [""])[0]
        if auth == "failed":
            incident(text + "authentication failed" + (f" ({code}: {PAM_CODES[code]})" if code in PAM_CODES
                                                              else ""),
                     next_step=f"journalctl -b SYSLOG_FACILITY=10 --grep {name}")
        elif account == "denied":
            incident(text + "authentication " + ("succeeded" if auth else "not logged")
                + ", then authorization refused it" + (f" ({code}: {PAM_CODES[code]})" if code in PAM_CODES else "")
                + "; see: sudo sssctl user-checks " + name, next_step=f"journalctl -b SYSLOG_FACILITY=10 --grep {name}")
        elif session == "failed":
            incident(text + "authenticated and authorized, but session setup failed: "
                + clean((attempt.get("session_detail") or [""])[0], 120), next_step="journalctl -b -u systemd-logind")
        elif session == "ok":
            say("ok", text + ("authentication, authorization and session setup succeeded" if auth
                              else "session opened (authenticated without a password, e.g. an SSH key)"))
        else:
            say("info", text + "authentication succeeded, no session opened after it (still logging in, cancelled, "
                               "or a screen unlock)")
        doubt = [entry for other, entry in unattributed if other == service
                 and 0 <= monotonic(entry) - monotonic(attempt["entry"]) < 30e6]
        if doubt:
            say("info", f"a session failure through {service} at {when(doubt[-1])} names no account and process, so "
                        f"it may or may not belong to this login: {clean(doubt[-1]['MESSAGE'], 120)}")
        if attempt.get("earlier"):
            code = attempt["earlier_code"]
            say("info", f"{plural(attempt['earlier'], 'failed attempt')} through {service} before that"
                + (f", the last one {code}: {PAM_CODES[code]}" if code in PAM_CODES else ""))


def domain_names(machine):
    if machine.privileged:
        result = run(["sssctl", "domain-list"], timeout=20)
        if result is not None and result.returncode == 0:
            return [line.strip() for line in result.stdout.splitlines() if line.strip()]
    text = machine.read("etc/sssd/sssd.conf") or ""
    return re.findall(r"^\s*\[domain/([^\]]+)\]", text, re.M)


def check_domain_login(machine, probe_domain):
    configured = machine.path("etc/sssd/sssd.conf").exists() or machine.path("etc/sssd").is_dir()
    if not configured or not machine.target:
        return
    name = machine.target["name"]
    section(f"Domain login ({name})")
    source = run(["getent", "-s", "sss", "passwd", name])
    if source is None or source.returncode != 0:
        say("info", f"{name} is not a domain account (SSSD does not serve it); the domain stages below do not apply "
                    "to it" if source is not None else "NSS source: getent is not installed")
        domain_account = False
    else:
        domain_account = True
        say("ok", f"SSSD serves {name}: uid {machine.target['uid']}, home {machine.target['home']}")
        if len(machine.target["gids"]) <= 1:
            say("warning", f"only the primary group of {name} resolves; hypothesis: SSSD is offline without cached "
                           "group memberships, or group lookups fail (see: id " + name + ", sssctl user-show " + name + ")")
    domains = domain_names(machine)
    if not machine.privileged:
        say("unchecked", "SSSD online state and authorization need root; run: dotconfig machine status --sudo")
    for domain in domains if machine.privileged else []:
        status = run(["sssctl", "domain-status", domain, "-o"], timeout=20)
        if not broken(f"SSSD state of {domain}", "sssctl domain-status", status):
            continue
        online = re.search(r"Online status:\s*(\w+)", status.stdout)
        state = online.group(1).lower() if online else "unknown"
        found = discovery(domain) if probe_domain else None
        if state == "online":
            say("ok", f"SSSD is online for {domain}")
        elif state != "offline":
            say("info", f"SSSD reports {domain} as {state}")
        elif domain in machine.expectations()["offline-ok"]:
            say("info", f"SSSD is offline for {domain}, which machine-expect allows (offline-ok): logins use cached "
                        "credentials where cache_credentials is on (see: dotconfig creds status)")
        else:
            offline(machine, domain, found)
    if probe_domain and not domains:
        say("unchecked", "domain discovery: no SSSD domain name is readable (sssd.conf needs root)")
    if domain_account and machine.privileged:
        service = "gdm-password" if machine.path("etc/pam.d/gdm-password").exists() else "login"
        check = run(["sssctl", "user-checks", name, "-a", "acct", "-s", service], timeout=30)
        # sssctl prints the PAM verdict on stderr, and exits 0 after a denial as well.
        verdict = re.search(r"^pam_acct_mgmt:\s*(.+)$", check.stderr + "\n" + check.stdout, re.M) if check else None
        if check is None:
            pass
        elif verdict and verdict.group(1).strip().lower() == "success":
            say("ok", f"{name} is authorized to log in through {service} now (account check, no password)")
        elif verdict:
            say("warning", f"{name} is not authorized to log in through {service} now: "
                           f"{clean(verdict.group(1), 100)}; access_provider or GPO rules refuse it",
                               next_step=f"sudo sssctl user-checks {name} -a acct -s {service}")
        elif check.returncode != 0:
            say("failed", f"authorization of {name}: {failure('sssctl user-checks', check)}")
        else:
            say("failed", f"authorization of {name}: sssctl user-checks printed no pam_acct_mgmt verdict")
    lookup_cost(machine, name, domain_account)
    login_stages(machine, name)


MEMCACHE_FULL = re.compile(r"mmap cache of type (\w+) is full")


def lookup_cost(machine, name, domain_account):
    """Slow identity lookups: every login, sudo and file-access check waits on them, and sssd_be burns CPU
    expanding large nested groups."""
    took = machine.target.get("groups_took", 0)
    if domain_account and took > SLOW_GROUPS:
        say("warning", f"resolving the groups of {name} took {took:.1f} s; sudo and logins wait that long each time "
                       "the cache misses. Hypothesis: large nested domain groups; ignore_group_members = True in the "
                       "[domain/...] section stops SSSD from fetching every member (see: time id -G " + name + ")")
    full = {}
    for entry in machine.journal("SYSLOG_IDENTIFIER=sssd_nss", "+", "_COMM=sssd_nss") or []:
        matched = MEMCACHE_FULL.search(entry["MESSAGE"])
        if matched:
            full[matched.group(1)] = full.get(matched.group(1), 0) + 1
    for kind, count in sorted(full.items()):
        incident(f"SSSD's in-memory {kind} cache filled up {plural(count, 'time')} this boot, so lookups fall "
                       f"back to the slower SSSD socket; raise memcache_size_{kind} in [nss] of sssd.conf"
                       + (" and set ignore_group_members = True for the domain, which keeps group entries small"
                          if kind in ("group", "initgroups") else ""), next_step="journalctl -b -t sssd_nss")
    sudoers = re.search(r"^\s*sudoers:\s*(.+)$", machine.read("etc/nsswitch.conf") or "", re.M)
    if sudoers and "sss" in sudoers.group(1).split():
        say("info", f"sudo also asks SSSD for its rules (nsswitch: sudoers: {sudoers.group(1).strip()}); if the "
                    "domain defines none, sudo_provider = none in the [domain/...] section saves that lookup")


def link_domains():
    """{link: DNS domains} from systemd-resolved: a network that routes a domain's names says it serves it."""
    result = run(["resolvectl", "domain"], timeout=10)
    links = {}
    for line in (result.stdout if result is not None and result.returncode == 0 else "").splitlines():
        matched = re.match(r"^Link \d+ \(([^)]+)\):\s*(.*)$", line)
        if matched:
            links[matched.group(1)] = [entry.lstrip("~").rstrip(".").lower() for entry in matched.group(2).split()
                                       if entry.lstrip("~").rstrip(".")]
    return links


def offline(machine, domain, found):
    """Offline is expected only by policy or away from the domain's network. A network that routes the domain's
    DNS, or controllers that are discoverable, say SSSD should be reaching it; any VPN alone does not."""
    serving = sorted(link for link, names in link_domains().items()
                     if any(domain.lower() == name or domain.lower().endswith("." + name) for name in names))
    retry = ("sudo systemctl kill -s USR2 sssd asks it to go online; see: sssctl domain-status " + domain + " -a")
    if serving or found:
        evidence = (f"{', '.join(serving)} routes its DNS" if serving else "") + (" and " if serving and found else "") \
            + ("its controllers are discoverable" if found else "")
        say("warning", f"SSSD is offline for {domain} although {evidence}; hypotheses: the controllers are not "
                       "reachable from this network (routing, firewall, a VPN that is up but not passing traffic), "
                       f"LDAP or Kerberos ports are blocked, or SSSD has not retried yet ({retry})",
            next_step=f"sssctl domain-status {domain}; sudo sssctl logs-fetch")
        return
    vpns = f"; connected VPN: {', '.join(machine.vpns)}, which does not route it either" if machine.vpns else ""
    say("warning", f"SSSD is offline for {domain} and no connected network routes its DNS{vpns}; logins use cached "
                   "credentials where cache_credentials is on. Expected away from the domain network, a fault on it: "
                   "check with dotconfig machine status --sudo --probe-domain; if offline is normal here, add "
                   f"offline-ok {domain} to /etc/dotconfig/machine-expect", next_step="sssctl domain-status " + domain)


def discovery(domain):
    """The SRV records clients use to find controllers, asked once each and bounded; answering link included,
    which tells whether the VPN's DNS served them. True when any controller is listed."""
    listed = False
    for record in (f"_ldap._tcp.dc._msdcs.{domain}", f"_kerberos._tcp.{domain}"):
        result = run(["resolvectl", "query", "-t", "SRV", "--legend=no", record], timeout=10)
        if result is None:
            say("unchecked", "domain discovery: resolvectl is not installed")
            return None
        if result.returncode != 0:
            say("warning", f"discovery: {record} does not resolve ({failure('resolvectl', result)}); clients "
                           "cannot find the domain controllers through the current DNS",
                               next_step=f"resolvectl query -t SRV {record}")
            continue
        targets = re.findall(r"IN SRV \d+ \d+ \d+ (\S+)", result.stdout) or re.findall(r"\d+ \d+ \d+ (\S+)", result.stdout)
        link = re.search(r"-- link: (\S+)", result.stdout)
        say("ok" if targets else "warning", f"discovery: {record} lists {plural(len(targets), 'server')}"
            + (f" (answered through {link.group(1)})" if link else ""))
        listed = listed or bool(targets)
    return listed
