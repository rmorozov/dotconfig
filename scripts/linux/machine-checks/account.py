# --- Account and session ---------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def identity(machine):
    target = machine.target
    return inspector.Identity(target["name"], target["uid"], target["gids"], root=target["uid"] == 0, effective=True)


def home_path(machine):
    """The target's home as a path under the inspected root."""
    return machine.path(machine.target["home"].lstrip("/"))


def check_account(machine):
    section(f"Account and session ({machine.user or 'unknown'})")
    if not machine.target:
        say("warning", f"NSS does not resolve {machine.user or 'the invoking account'}: logins and file ownership for "
                       "it fail; for a domain account check sssd and the domain connection",
            next_step=f"getent passwd {machine.user or '$USER'}; sssctl domain-status")
        return
    target = machine.target
    say("info", f"uid {target['uid']}, home {target['home']}, shell {target['shell']}, "
                f"{plural(len(target['gids']), 'group')}")
    if not machine.reach:
        say("unchecked", f"{target['name']} is another account; its session, files and environment need --sudo")
        return
    home = home_path(machine)
    try:
        st = home.stat()
    except FileNotFoundError:
        say("warning", f"home {target['home']} does not exist; a first login creates it only with pam_mkhomedir",
            next_step="getent passwd " + target["name"])
        st = None
    except OSError as exc:
        say("failed", f"home {target['home']}: {exc.strerror or exc}")
        st = None
    if st is not None:
        if st.st_uid != target["uid"]:
            say("warning", f"home {target['home']} is owned by {owner_label(st.st_uid)}, not {target['name']}",
                next_step=f"ls -ld {target['home']}")
        blocked = inspector.access_check(machine.root, home, st, identity(machine), 3)
        if blocked:
            level, where, doubt = blocked
            where = "/" + str(where.relative_to(machine.root)) if where else target["home"]
            say("unchecked" if level == "unchecked" else "warning",
                f"{target['name']} cannot " + ("reach" if where != target["home"] else "write") + " their home: "
                + (doubt if doubt else f"{where} denies it"), next_step=f"namei -l {target['home']}")
    sessions(machine)
    xdg_overrides(machine, target)


XDG_DEFAULTS = (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"), ("XDG_STATE_HOME", ".local/state"),
                ("XDG_CACHE_HOME", ".cache"))


def xdg_overrides(machine, target):
    """dotconfig installs into the default XDG directories, so an override in the user manager hides its files."""
    flags = machine.user_flags()
    result = run(["systemctl"] + flags + ["show-environment"]) if flags else None
    if result is None or result.returncode != 0:
        return
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    for key, default in XDG_DEFAULTS:
        value = values.get(key)
        if not value or value.rstrip("/") == f"{target['home'].rstrip('/')}/{default}":
            continue
        if not value.startswith("/"):
            say("warning", f"{key}={value} is not absolute; the XDG specification says to ignore it, but some programs "
                           "resolve it against their working directory", next_step="systemctl --user show-environment")
        elif not (machine.root / value.lstrip("/")).is_dir():
            say("warning", f"{key}={value} does not exist; programs that honor it lose the files dotconfig put in "
                           f"~/{default}", next_step="systemctl --user show-environment")
        else:
            say("info", f"{key}={value} overrides ~/{default}; programs that honor it do not read what dotconfig "
                        "installs there")


def sessions(machine):
    uid = machine.uid
    user = run(["loginctl", "show-user", str(uid), "-p", "Sessions", "-p", "State", "-p", "Linger",
                "-p", "RuntimePath"])
    if user is None:
        say("unchecked", "sessions: loginctl is not installed")
        return
    if user.returncode != 0:
        say("info", f"{machine.user} has no session and no running user manager; per-session checks do not apply")
        return
    values = dict(line.split("=", 1) for line in user.stdout.splitlines() if "=" in line)
    ids = values.get("Sessions", "").split()
    for session in ids:
        result = run(["loginctl", "show-session", session, "-p", "Type", "-p", "Class", "-p", "State",
                      "-p", "Active", "-p", "Remote", "-p", "Service", "-p", "Seat"])
        if not broken(f"session {session}", "loginctl show-session", result):
            continue
        info = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        where = f" on {info['Seat']}" if info.get("Seat") else ""
        how = f" through {info['Service']}" if info.get("Service") else ""
        remote = ", remote" if info.get("Remote") == "yes" else ""
        say("info", f"session {session}: {info.get('Type', '?')} {info.get('Class', '?')} session{where}{how}, "
                    f"{info.get('State', '?')}{remote}")
    if not ids:
        say("info", f"{machine.user} has no session; the user manager runs because of "
                    + ("lingering" if values.get("Linger") == "yes" else "a recent logout"))
    runtime = machine.path((values.get("RuntimePath") or f"/run/user/{uid}").lstrip("/"))
    try:
        st = runtime.stat()
    except OSError:
        say("warning", f"runtime directory {runtime} is missing; sockets, the user bus and Wayland cannot start",
            next_step=f"loginctl user-status {machine.user}")
        return
    if st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
        say("warning", f"runtime directory {runtime} has owner uid {st.st_uid} and mode "
                       f"{stat.S_IMODE(st.st_mode):o}; it must be the user's own with mode 700",
            next_step=f"ls -ld {runtime}; loginctl user-status {machine.user}")
    if not (runtime / "bus").exists():
        say("warning", "no user D-Bus socket; desktop apps and systemctl --user cannot reach the user manager",
            next_step=f"systemctl status user@{uid}.service")
    manager = run(["systemctl", "is-active", f"user@{uid}.service"])
    if manager is not None and manager.stdout.strip() not in ("active", "reloading"):
        say("warning", f"user@{uid}.service is {manager.stdout.strip() or 'not running'}; see: "
                       f"systemctl status user@{uid}.service")
    if len(ids) > 1:
        say("info", "one user manager and user bus serve all of these sessions; user-unit findings are per user, "
                    "not per session")
