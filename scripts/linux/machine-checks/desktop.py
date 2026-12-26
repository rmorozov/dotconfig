# --- Desktop session and keyring --------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


GRAPHICAL_PATHS = {"gdm-password": "password", "gdm-smartcard": "smart card", "gdm-fingerprint": "fingerprint",
                   "gdm-autologin": "automatic login"}
SESSION_CLOSED = re.compile(r"pam_unix\(([^:]+):session\): session closed for user ([^\s(]+)")
QUICK_EXIT_SECONDS = 60


def pam_stack(machine, service, depth=0, seen=None):
    """The PAM lines a service runs, with @include, include and substack followed, as (type, control, module,
    file). Order is kept; whether a jump skips a line is not evaluated."""
    seen = set() if seen is None else seen
    if depth > 8 or service in seen:
        return []
    seen.add(service)
    # Linux-PAM reads /etc/pam.d first, then the vendor directory packages may install to instead.
    text = machine.read(f"etc/pam.d/{service}")
    text = text if text is not None else machine.read(f"usr/lib/pam.d/{service}")
    if text is None:
        return []
    lines = []
    for raw in text.splitlines():
        words = raw.split("#", 1)[0].split()
        if not words:
            continue
        if words[0] == "@include" and len(words) > 1:
            lines += pam_stack(machine, words[1], depth + 1, seen)
            continue
        kind = words[0].lstrip("-")
        if len(words) < 3:
            continue
        control = words[1]
        if control.startswith("["):
            # A bracketed control can span words: [success=1 default=ignore]
            end = next((i for i, word in enumerate(words[1:], 1) if word.endswith("]")), 1)
            control, words = " ".join(words[1:end + 1]), [words[0], " ".join(words[1:end + 1])] + words[end + 1:]
        if control in ("include", "substack"):
            lines += [line for line in pam_stack(machine, words[2], depth + 1, seen) if line[0] == kind]
            continue
        lines.append((kind, control, Path(words[2]).name, service))
    return lines


def modules(stack, kind):
    return [module for line_kind, _, module, _ in stack if line_kind == kind]


def greeter_uids(entries):
    return {opened.group(3) for opened in (SESSION_OPENED.search(e["MESSAGE"]) for e in entries)
            if opened and opened.group(1) == "gdm-launch-environment" and opened.group(3)}


def check_desktop(machine):
    """Login screen, the account's graphical logins and its keyring, told apart: the greeter's failures are not
    the user's, and authentication succeeding does not mean a desktop came up."""
    manager = run(["systemctl", "show", "-p", "Id", "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts", "-p",
                   "ActiveEnterTimestampMonotonic", "--no-pager", "display-manager.service"])
    values = dict(line.split("=", 1) for line in (manager.stdout if manager else "").splitlines() if "=" in line)
    if not manager or manager.returncode != 0 or values.get("Id", "display-manager.service") == "display-manager.service":
        return
    section(f"Desktop session ({machine.user})")
    restarts = int(values.get("NRestarts") or 0)
    past, recovered, note = restart_outcome(values, up_since_boot(values, uptime_seconds(machine)))
    say("warning" if restarts else "info", f"display manager: {values['Id']}, {values.get('ActiveState', '?')}"
        + (f", restarted {plural(restarts, 'time')} this boot; the login screen went away each time{note}"
           if restarts else ""), past=past, recovered=recovered, next_step=f"journalctl -b -u {values['Id']}")
    session_definitions(machine)
    if not machine.sees_system_journal():
        say("unchecked", "graphical logins: " + machine.journal_hint())
    else:
        graphical_logins(machine)
    keyring(machine)
    desktop_components(machine)


def session_definitions(machine):
    """Each installed desktop session's program: a missing one returns to the login screen when chosen."""
    chosen = None
    if machine.target and machine.privileged:
        account = machine.read(f"var/lib/AccountsService/users/{machine.target['name']}") or ""
        matched = re.search(r"^(?:Session|XSession)=(\S+)", account, re.M)
        chosen = matched.group(1) if matched else None
    names = []
    for directory in ("usr/share/wayland-sessions", "usr/share/xsessions"):
        for entry in sorted(glob.glob(str(machine.path(directory) / "*.desktop"))):
            text = Path(entry).read_text(errors="replace")
            name = Path(entry).stem
            names.append(name)
            program = re.search(r"^(?:TryExec|Exec)=(\S+)", text, re.M)
            if program and not executable(machine, program.group(1)):
                say("warning", f"session {name}: its program {program.group(1)} is missing; choosing it at the "
                               "login screen returns straight to it",
                                   next_step="ls /usr/share/wayland-sessions /usr/share/xsessions")
    if chosen and chosen not in names:
        say("warning", f"{machine.user} last chose session {chosen}, which is no longer installed; the login screen "
                       "falls back or fails (installed: " + ", ".join(names or ["none"]) + ")",
                           next_step=f"sudo cat /var/lib/AccountsService/users/{machine.user}")
    elif chosen:
        say("info", f"{machine.user} logs in to session {chosen}")


def executable(machine, program):
    if program.startswith("/"):
        return machine.path(program.lstrip("/")).exists()
    return any(machine.path(f"{directory}/{program}".lstrip("/")).exists()
               for directory in ("/usr/bin", "/usr/sbin", "/bin", "/usr/local/bin", "/usr/libexec"))


def graphical_logins(machine):
    """Per graphical login of the account: which path (password, smart card, fingerprint, automatic), whether
    the session lasted, and screen-unlock failures while a session was open."""
    name, uid = machine.user, str(machine.uid)
    auth = machine.journal("SYSLOG_FACILITY=10", "SYSLOG_FACILITY=4") or []
    greeters = greeter_uids(auth)
    ready = [e for e in machine.journal("MESSAGE_ID=" + UNIT_STARTED, "USER_UNIT=graphical-session.target") or []
             if e.get("_UID") == uid]
    opened, quick, unlock_failures = [], [], {}
    for entry in auth:
        message = entry["MESSAGE"]
        started = SESSION_OPENED.search(message)
        if started and started.group(1) in GRAPHICAL_PATHS and started.group(2) == name:
            opened.append([entry, started.group(1), None])
            continue
        closed = SESSION_CLOSED.search(message)
        if closed and closed.group(1) in GRAPHICAL_PATHS and closed.group(2) == name:
            for login in reversed(opened):
                if login[1] == closed.group(1) and login[2] is None:
                    login[2] = entry
                    break
            continue
        failed = AUTH_FAILURE.search(message)
        if failed and failed.group(1) in GRAPHICAL_PATHS and re.search(rf"\buser[= ]{re.escape(name)}\b", message):
            # A failure while one of the account's graphical sessions is open is a screen unlock.
            if any(login[2] is None for login in opened):
                unlock_failures[failed.group(1)] = unlock_failures.get(failed.group(1), 0) + 1
    for entry, service, closed in opened:
        start = monotonic(entry)
        lasted = (monotonic(closed) - start) / 1e6 if closed else None
        desktop = any(start <= monotonic(e) and (closed is None or monotonic(e) <= monotonic(closed)) for e in ready)
        if lasted is not None and lasted < QUICK_EXIT_SECONDS and not desktop:
            quick.append((entry, service, lasted))
    for entry, service, lasted in quick:
        later = any(monotonic(e) > monotonic(entry) for e in ready)
        incident(f"{name} logged in by {GRAPHICAL_PATHS[service]} at {when(entry)}, but the session ended "
                       f"{lasted:.0f} s later before the desktop was ready, back to the login screen; see: "
                       f"journalctl -b _UID={uid} --since around then, and the Shell crashes below"
                 + ("; a later login reached the desktop" if later else ""), recovered=later)
    for service, count in sorted(unlock_failures.items()):
        say("warning" if count > 2 else "info",
            f"{plural(count, 'failed screen unlock')} by {GRAPHICAL_PATHS[service]} while {name} was logged in",
            past=True, next_step=f"journalctl -b SYSLOG_FACILITY=10 --grep {service}")
    if opened and not quick:
        paths = sorted({GRAPHICAL_PATHS[service] for _, service, _ in opened})
        say("ok", f"{plural(len(opened), 'graphical login')} of {name} by {', '.join(paths)} this boot; none ended "
                  "before the desktop was ready")
    elif not opened:
        say("info", f"no graphical login of {name} recorded in this boot")
    shell_crashes(machine, uid, greeters)


def shell_crashes(machine, uid, greeters):
    """Shell crashes split by whose they were: the login screen's (a greeter account) or the user's session."""
    dumps = [e for e in machine.journal("MESSAGE_ID=" + COREDUMP) or []
             if (e.get("COREDUMP_COMM") or "") in ("gnome-shell", "mutter", "Xwayland", "gdm-session-wor")]
    mine = [e for e in dumps if e.get("COREDUMP_UID") == uid]
    login_screen = [e for e in dumps if e.get("COREDUMP_UID") in greeters]
    if mine:
        times = [monotonic(e) for e in mine]
        loop = len(mine) >= 3 and times[-1] - times[-3] < 600e6
        incident(f"{machine.user}'s desktop crashed {plural(len(mine), 'time')} this boot"
            + (", three within ten minutes: a crash loop" if loop else "") + f", last at {when(mine[-1])} "
            f"({mine[-1].get('COREDUMP_COMM')}); see: coredumpctl info {mine[-1].get('COREDUMP_PID', '')}".rstrip())
    if login_screen:
        incident(f"the login screen's Shell crashed {plural(len(login_screen), 'time')} this boot (greeter "
                       "account, not a user session); see: coredumpctl list gnome-shell")


def keyring(machine):
    """The Secret Service in the account's session: who provides it, whether its default collection is unlocked,
    whether the login path unlocks it, and whether its storage is usable. No secret is read and nothing is unlocked
    or started: queries never auto-start a service."""
    flags = machine.user_flags() if machine.reach else None
    if not flags:
        say("unchecked", f"keyring of {machine.user}: their session bus needs --sudo")
        return
    bus = ["busctl"] + flags + ["--no-pager"]
    names = run(bus + ["list", "--no-legend"], timeout=10)
    if names is None:
        say("unchecked", "keyring: busctl is not installed")
        return
    if names.returncode != 0:
        say("info", f"keyring: no session bus for {machine.user} ({failure('busctl', names)}); not applicable while "
                    "they are logged out")
        return
    row = next((line.split() for line in names.stdout.splitlines()
                if line.split() and line.split()[0] == "org.freedesktop.secrets"), None)
    if row is None:
        say("warning", "no Secret Service provider (org.freedesktop.secrets) on the session bus: browsers, VPN "
                       "and mail clients cannot store passwords (gnome-keyring or KeePassXC provide it)",
            next_step="systemctl --user status gnome-keyring-daemon.service")
        return
    if len(row) < 3 or row[1] == "-":
        say("info", "the Secret Service is not running yet; it starts on first use (not started here)")
        return
    provider = row[2]
    locked = run(bus + ["--auto-start=no", "get-property", "org.freedesktop.secrets",
                        "/org/freedesktop/secrets/aliases/default", "org.freedesktop.Secret.Collection", "Locked"],
                 timeout=10)
    if locked is None or locked.returncode != 0:
        say("info", f"the Secret Service ({provider}) has no default collection; the first application that stores a "
                    "secret asks to create one")
        state = None
    else:
        state = locked.stdout.strip().endswith("true")
    login = last_graphical_login(machine)
    stack = pam_stack(machine, login) if login else []
    unlocks = "pam_gnome_keyring.so" in modules(stack, "auth")
    if state is False:
        say("ok", f"the Secret Service ({provider}) is running and its default collection is unlocked")
    elif state:
        if login in ("gdm-smartcard", "gdm-fingerprint", "gdm-autologin"):
            say("info", f"the default keyring is locked, as expected after a {GRAPHICAL_PATHS[login]} login (no "
                        "password was given to unlock it); it unlocks on first use with its own password")
        elif login and not unlocks:
            say("warning", f"the default keyring is locked and the {login} PAM path does not include "
                           "pam_gnome_keyring in auth, so a password login cannot unlock it",
                               next_step=f"grep -r keyring /etc/pam.d/{login}")
        else:
            say("warning", "the default keyring stayed locked after a password login; hypotheses: its password "
                           "differs from the login password (common after a domain password change made "
                           "elsewhere), or the unlock failed (see: journalctl --user -b -u gnome-keyring-daemon)")
    if login and login not in ("gdm-smartcard", "gdm-fingerprint", "gdm-autologin") and not unlocks and state is not True:
        say("info", f"the {login} PAM path has no pam_gnome_keyring auth line; the keyring is unlocked separately "
                    "(control flow inside the stack is not evaluated)")
    keyring_storage(machine)


def last_graphical_login(machine):
    """The PAM service of the account's newest graphical session, from loginctl."""
    user = run(["loginctl", "show-user", str(machine.uid), "-p", "Sessions"])
    services = []
    for session in (user.stdout.partition("=")[2].split() if user and user.returncode == 0 else []):
        result = run(["loginctl", "show-session", session, "-p", "Service", "-p", "Type"])
        info = dict(line.split("=", 1) for line in (result.stdout if result else "").splitlines() if "=" in line)
        if info.get("Service") in GRAPHICAL_PATHS:
            services.append(info["Service"])
    return services[-1] if services else None


def keyring_storage(machine):
    home = machine.target["home"].rstrip("/")
    data = (proxy_values_env(machine).get("XDG_DATA_HOME") or f"{home}/.local/share").rstrip("/")
    path = machine.path(f"{data}/keyrings".lstrip("/"))
    try:
        st = path.stat()
    except OSError:
        say("info", f"no keyring storage yet at {data}/keyrings; it is created with the first keyring")
        return
    if st.st_uid != machine.uid:
        say("warning", f"{data}/keyrings is owned by {owner_label(st.st_uid)}, not {machine.user}: the keyring cannot "
                       f"save or open its files ; run: sudo chown -R {machine.user} {data}/keyrings")
        return
    blocked = inspector.access_check(machine.root, path, st, identity(machine), 7)
    if blocked and blocked[0] == "warning":
        say("warning", f"{machine.user} cannot read and write {data}/keyrings, so keyrings cannot be opened or saved",
            next_step=f"ls -ld {data}/keyrings")
    foreign = [entry.name for entry in path.iterdir() if entry.lstat().st_uid != machine.uid]
    if foreign:
        say("warning", f"{plural(len(foreign), 'keyring file')} in {data}/keyrings belong to another account, e.g. "
                       f"{foreign[0]}; that keyring cannot be opened",
            next_step=f"sudo chown -R {machine.user} {data}/keyrings")


def proxy_values_env(machine):
    """The account's user-manager environment, for the XDG paths its session uses; read once."""
    if machine.manager_environment is None:
        flags = machine.user_flags()
        result = run(["systemctl"] + flags + ["show-environment"]) if flags else None
        machine.manager_environment = {} if result is None or result.returncode != 0 else \
            dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return machine.manager_environment


# The variables that decide which settings store gsettings and dconf read.
SETTINGS_ENVIRONMENT = ("XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", "XDG_DATA_HOME", "XDG_DATA_DIRS", "DCONF_PROFILE",
                        "GSETTINGS_BACKEND", "GSETTINGS_SCHEMA_DIR")


def as_account(machine, command, environment):
    """The command run as the inspected account in an environment built from scratch: its home, runtime directory
    and the settings variables of its user manager, and nothing of the caller's (config home, dconf profile,
    session bus). Under sudo it runs through runuser, without it only for oneself. None when out of reach."""
    if machine.uid is None or not machine.target or not machine.reach:
        return None
    variables = [f"HOME={machine.target['home']}", f"USER={machine.user}", f"LOGNAME={machine.user}",
                 "PATH=" + os.environ.get("PATH", "/usr/bin:/bin"), f"XDG_RUNTIME_DIR=/run/user/{machine.uid}"]
    variables += [f"{name}={environment[name]}" for name in SETTINGS_ENVIRONMENT if environment.get(name)]
    command = ["env", "-i"] + variables + command
    if machine.privileged and machine.root == Path("/") and machine.uid != 0:
        return ["runuser", "-u", machine.user, "--"] + command
    return command


def gvariant(text):
    """A gsettings value as Python: booleans, numbers, strings and lists of them."""
    text = re.sub(r"^(?:@\w+|u?int(?:16|32|64)|byte|double|objectpath) ", "", text.strip())
    if text in ("true", "false"):
        return text == "true"
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def gsettings(machine, schema):
    """The account's values of one settings schema, read from its dconf database (no session bus needed). None
    when gsettings is missing, the schema is not installed, or the account is out of reach."""
    environment = proxy_values_env(machine) if machine.reach else {}
    if not environment and not machine.settings_noted:
        machine.settings_noted = True
        say("info", f"settings of {machine.user} are read from the default locations: their user manager's "
                    "environment (XDG paths, DCONF_PROFILE) is not available")
    command = as_account(machine, ["gsettings", "list-recursively", schema], environment)
    result = run(command, timeout=20) if command else None
    if result is None or result.returncode != 0:
        return None
    values = {}
    for line in result.stdout.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == schema:
            values[parts[1]] = gvariant(parts[2])
    return values


def config_home(machine, environment):
    return (environment.get("XDG_CONFIG_HOME") or f"{machine.target['home'].rstrip('/')}/.config").rstrip("/")
