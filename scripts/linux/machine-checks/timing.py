# --- Boot and login timing --------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def check_timing(machine):
    section("Boot and login timing")
    startup = machine.journal("MESSAGE_ID=" + SYSTEM_STARTUP)
    analyze = run(["systemd-analyze", "time"]) if machine.boot == 0 else None
    if startup:
        say("info", clean(startup[-1]["MESSAGE"].rstrip(".")))
        userspace = int(startup[-1].get("USERSPACE_USEC") or 0)
        if userspace > 60e6:
            incident(f"userspace took {seconds(userspace)} to start"
                + ("; the slowest units are below" if machine.boot == 0 else ""),
                    next_step="systemd-analyze critical-chain")
    elif analyze is not None and analyze.returncode == 0:
        for line in analyze.stdout.strip().splitlines():
            say("info", clean(line.rstrip(".")))
    elif analyze is not None and "not yet finished" in analyze.stdout + analyze.stderr:
        say("info", "boot has not finished yet")
    elif not machine.sees_system_journal():
        say("unchecked", "boot time: " + machine.journal_hint())
    else:
        say("info", "no startup time recorded for this boot")
    if analyze is not None and analyze.returncode == 0:
        for line in analyze.stdout.splitlines():
            if "reached after" in line:
                say("info", clean(line.strip().rstrip(".")))

    if machine.boot == 0:
        slowest = blame(["systemd-analyze", "blame", "--no-pager"], 5)
        if slowest:
            say("info", "slowest units this boot: " + ", ".join(slowest))
    check_logins(machine)


def blame(command, count):
    result = run(command)
    if result is None or result.returncode != 0:
        return []
    slowest = []
    for line in result.stdout.splitlines()[:count]:
        parts = line.split()
        if len(parts) >= 2:
            slowest.append(f"{parts[-1]} ({' '.join(parts[:-1])})")
    return slowest


SESSION_OPENED = re.compile(r"pam_unix\(([^:]+):session\): session opened for user ([^\s(]+)(?:\(uid=(\d+)\))?")
AUTH_FAILURE = re.compile(r"pam_\w+\(([^:]+):auth\): (?:authentication failure|received for user .*: "
                          r"(?!0 )\d+ \()")


def check_logins(machine):
    if not machine.sees_system_journal():
        say("unchecked", "login timeline: " + machine.journal_hint())
        user_startup(machine)
        return
    auth = machine.journal("SYSLOG_FACILITY=10", "SYSLOG_FACILITY=4") or []
    startups = machine.journal("MESSAGE_ID=" + USER_STARTUP) or []
    graphical = machine.journal("MESSAGE_ID=" + UNIT_STARTED, "USER_UNIT=graphical-session.target") or []
    greeter = next((e for e in auth if (SESSION_OPENED.search(e["MESSAGE"]) or [None, ""])[1]
                    == "gdm-launch-environment"), None)
    if greeter:
        say("info", f"login screen appeared {seconds(monotonic(greeter))} after the kernel started")

    logins, failures, domain = [], {}, False
    for entry in auth:
        message = entry["MESSAGE"]
        domain = domain or "pam_sss(" in message
        failed = AUTH_FAILURE.search(message)
        if failed:
            failures[failed.group(1)] = failures.get(failed.group(1), 0) + 1
            continue
        opened = SESSION_OPENED.search(message)
        if opened and GRAPHICAL_PAM.match(opened.group(1)):
            logins.append((entry, opened.group(1), opened.group(2), opened.group(3), failures.pop(opened.group(1), 0)))
    if not logins:
        say("info", "no graphical or console login recorded in this boot")
    used = set()
    for index, (entry, service, user, uid, failed_before) in enumerate(logins):
        start = monotonic(entry)
        unit = f"user@{uid}.service" if uid else None
        # Events after the next login of the same account belong to that login, not to this one.
        end = next((monotonic(later[0]) for later in logins[index + 1:] if later[3] == uid), float("inf"))

        def first(events):
            found = next((e for e in events if e.get("_SYSTEMD_UNIT") == unit and start <= monotonic(e) < end
                          and id(e) not in used), None)
            if found is not None:
                used.add(id(found))
            return found
        ready, manager = first(graphical), first(startups)
        text = f"{user} logged in through {service} {seconds(start)} after the kernel started"
        if manager and manager.get("USERSPACE_USEC"):
            text += f"; user services started in {seconds(int(manager['USERSPACE_USEC']))}"
        if ready:
            took = monotonic(ready) - start
            text += f"; desktop session ready {seconds(took)} after the password was accepted"
            say("warning" if took > SLOW_LOGIN_SECONDS * 1e6 else "info", text, past=True,
                next_step=f"systemd-analyze --user blame, as {user}")
            flags = machine.user_flags()
            if took > SLOW_LOGIN_SECONDS * 1e6 and machine.boot == 0 and user == machine.user and flags:
                slowest = blame(["systemd-analyze"] + flags + ["blame", "--no-pager"], 5)
                if slowest:
                    say("info", "slowest user units: " + ", ".join(slowest))
        else:
            say("info", text + ("; no graphical session start recorded" if service.startswith("gdm") else ""))
        if failed_before:
            incident(f"{plural(failed_before, 'failed password attempt')} through {service} before {user} "
                     "logged in", recovered=True, next_step=f"journalctl -b {machine.boot} SYSLOG_FACILITY=10")
    if domain:
        say("info", "domain logins go through SSSD; for cached passwords and offline-login causes run: "
                    "dotconfig creds status and dotconfig creds check-logs")


def user_startup(machine):
    startups = machine.journal("MESSAGE_ID=" + USER_STARTUP, user=True) or []
    if startups and startups[-1].get("USERSPACE_USEC"):
        say("info", f"your user services started in {seconds(int(startups[-1]['USERSPACE_USEC']))}")


def monotonic(entry):
    return int(entry.get("__MONOTONIC_TIMESTAMP") or 0)
