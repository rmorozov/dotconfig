# --- Services ---------------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def user_managers(machine):
    """(name, uid, systemctl flags) for each user manager to inspect: under sudo every running one, from
    loginctl (logged-in and lingering accounts); otherwise only the caller's own."""
    if not machine.privileged:
        return [(machine.user, machine.uid, ["--user"])]
    result = run(["loginctl", "list-users", "--no-legend", "--no-pager"])
    managers = []
    if broken("running user managers", "loginctl", result):
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                managers.append((parts[1], int(parts[0]), ["--user", "-M", f"{parts[1]}@"]))
    if not managers and machine.user_flags():
        managers.append((machine.user, machine.uid, machine.user_flags()))
    return managers


def check_services(machine):
    section("Services")
    units_of(machine, "system", [], None)
    managers = user_managers(machine)
    if not managers:
        say("unchecked", "user units: no running user manager found; run through sudo from your own account")
    for name, uid, flags in managers:
        if machine.privileged:
            print(f"  user units of {name} (uid {uid}):")
        units_of(machine, "user", flags, uid)


def units_of(machine, scope, flag, uid):
    result = run(["systemctl"] + flag + ["list-units", "--failed", "--all", "--no-legend", "--plain", "--no-pager"])
    if result is None or result.returncode != 0:
        # Unprivileged, a missing user bus means no user manager to ask, not a broken check.
        expected = scope == "user" and not machine.privileged
        say("unchecked" if expected else "failed", f"failed {scope} units: {failure('systemctl', result)}")
        return
    units = [line.split()[0] for line in result.stdout.splitlines() if line.split()]
    if not units:
        say("ok", f"no failed {scope} units")
    for unit in units:
        explain_failed(machine, unit, flag, uid)
    reported = unit_file_problems(machine) if scope == "system" else set()
    load_problems(scope, flag, reported)
    restarts(machine, scope, flag)


def unit_properties(flag, units, names):
    result = run(["systemctl"] + flag + ["show", "--no-pager"] + ["-p" + name for name in names] + list(units))
    if not broken("unit properties", "systemctl show", result):
        return []
    blocks = []
    for block in result.stdout.strip().split("\n\n"):
        blocks.append(dict(line.split("=", 1) for line in block.splitlines() if "=" in line))
    return blocks


def explain_failed(machine, unit, flag, uid):
    props = (unit_properties(flag, [unit], ["Description", "Result", "ExecMainCode", "ExecMainStatus",
                                            "LoadState", "LoadError", "NRestarts", "InactiveEnterTimestamp"])
             or [{}])[0]
    why = []
    if props.get("LoadState") not in (None, "", "loaded"):
        why.append(f"load state {props['LoadState']}" + (f" ({props['LoadError']})" if props.get("LoadError") else ""))
    result = props.get("Result", "")
    if result and result != "success":
        why.append(RESULTS.get(result, f"result {result}"))
    status = props.get("ExecMainStatus", "0")
    if status not in ("", "0"):
        code = {"1": "exited", "2": "killed by signal", "3": "dumped core"}.get(props.get("ExecMainCode", ""), "status")
        why.append(f"{code} {status}" + (f" ({EXIT_CODES[status]})" if code == "exited" and status in EXIT_CODES
                                          else ""))
    if props.get("NRestarts", "0") not in ("", "0"):
        why.append(f"restarted {props['NRestarts']} times first")
    description = props.get("Description", "")
    say("warning", f"{unit} failed" + (f" ({description})" if description and description != unit else "")
        + (": " + ", ".join(why) if why else ""), next_step=f"systemctl{' --user' if flag else ''} status {unit}")
    for line in unit_log(machine, unit, bool(flag), uid):
        print(f"    log: {line}")


RESULTS = {"exit-code": "its main process exited with an error", "signal": "its main process was killed",
           "core-dump": "its main process crashed and dumped core", "timeout": "it timed out",
           "watchdog": "its watchdog timed out", "start-limit-hit": "it restarted too often and was stopped",
           "resources": "systemd could not set it up (missing file, user, or directory)",
           "oom-kill": "the kernel or systemd-oomd killed it for memory", "protocol": "it broke the service protocol",
           "exec-condition": "its ExecCondition failed", "dependency": "a unit it needs failed"}
EXIT_CODES = {"1": "generic failure", "2": "invalid arguments", "3": "not implemented", "4": "insufficient privilege",
              "5": "not installed", "6": "not configured", "7": "not running", "200": "chdir", "203": "exec failed",
              "217": "user", "226": "namespace", "227": "no new privileges", "243": "credentials"}


def unit_log(machine, unit, user, uid):
    """The unit's last own log lines in this boot, else systemd's lines about it. A user unit is matched for the
    invoking account explicitly: journalctl --user-unit adds the caller's UID, which is 0 under sudo."""
    if not user:
        entries = machine.journal("-u", unit, "-n", "30") or []
    elif uid is None:
        return []
    else:
        uid = str(uid)
        entries = machine.journal("-n", "30", "_SYSTEMD_USER_UNIT=" + unit, "_UID=" + uid, "+",
                                  "USER_UNIT=" + unit, "_UID=" + uid, "+",
                                  "COREDUMP_USER_UNIT=" + unit, "COREDUMP_UID=" + uid,
                                  user=not machine.privileged) or []
    own = [e for e in entries if e.get("_SYSTEMD_UNIT") == unit or e.get("_SYSTEMD_USER_UNIT") == unit]
    chosen = own or [e for e in entries if not re.match(r"(Consumed|Starting|Started|Stopped|Stopping) ", e["MESSAGE"])]
    return [clean(e["MESSAGE"], 160) for e in chosen[-3:]]


def pending_jobs():
    """The start jobs that hold up the end of boot: the running ones are what the waiting ones wait for."""
    result = run(["systemctl", "list-jobs", "--no-legend", "--plain", "--no-pager"])
    if not broken("pending jobs", "systemctl list-jobs", result):
        return
    rows = [line.split() for line in result.stdout.splitlines() if len(line.split()) >= 4]
    running = [row[1] for row in rows if row[3] == "running"]
    if rows:
        say("info", f"{plural(len(rows), 'job')} pending" + (", running: " + ", ".join(running[:6]) if running else ""))


UNIT_FILE_PROBLEM = re.compile(r"^(/\S+?\.(?:service|socket|timer|mount|automount|path|target|slice|swap)):\d+: (.+)$|"
                               r"^([\w@.\\:-]+\.(?:service|socket|timer|mount|automount|path|target|slice|swap)): "
                               r"(.*(?:Refusing|bad unit file setting|fatal error|Unit configuration).*)$")


def unit_file_problems(machine):
    """Unit files systemd refused or only partly understood, from its own log: a unit with a bad setting is
    unloaded again soon after, so list-units alone misses it."""
    entries = [e for e in machine.journal("_PID=1", "-p", "0..4") or []]
    files, refused = {}, {}
    for entry in entries:
        matched = UNIT_FILE_PROBLEM.match(entry["MESSAGE"])
        if not matched:
            continue
        if matched.group(1):
            files.setdefault(matched.group(1), []).append(matched.group(2))
        else:
            refused[matched.group(3)] = matched.group(4)
    for unit, reason in sorted(refused.items()):
        say("warning", f"{unit} was refused: {clean(reason, 160)}", next_step=f"systemctl cat {unit}")
    for path, problems in sorted(files.items()):
        say("info", f"{path}: {plural(len(problems), 'setting')} ignored, e.g. {clean(problems[-1], 120)}")
    return set(refused)


def load_problems(scope, flag, reported=()):
    result = run(["systemctl"] + flag + ["list-units", "--all", "--no-legend", "--plain", "--no-pager",
                                         "--state=bad-setting,error,not-found"])
    if not broken(f"{scope} units that did not load", "systemctl list-units", result):
        return
    rows = [line.split(None, 4) for line in result.stdout.splitlines() if line.split()]
    unloaded = [row[0] for row in rows if len(row) > 1 and row[1] in ("bad-setting", "error")]
    missing = [row[0] for row in rows if len(row) > 3 and row[1] == "not-found" and row[2] != "inactive"]
    absent = [row[0] for row in rows if len(row) > 1 and row[1] == "not-found" and row[0] not in missing]
    for unit in [unit for unit in unloaded if unit not in reported]:
        props = (unit_properties(flag, [unit], ["LoadState", "LoadError"]) or [{}])[0]
        say("warning", f"{unit} did not load: {props.get('LoadState', 'error')}"
            + (f" ({props['LoadError']})" if props.get("LoadError") else "") + f"; run: systemd-analyze verify {unit}")
    for unit in missing:
        say("warning", f"{unit} is active but its unit file is gone", next_step="sudo systemctl daemon-reload")
    if absent:
        say("info", f"{plural(len(absent), f'{scope} unit')} referenced but not installed (usually optional): "
            + ", ".join(absent[:8]) + (" ..." if len(absent) > 8 else ""))


def restarts(machine, scope, flag):
    result = run(["systemctl"] + flag + ["list-units", "--type=service", "--no-legend", "--plain", "--no-pager"])
    if not broken(f"{scope} service restarts", "systemctl list-units", result):
        return
    units = [line.split()[0] for line in result.stdout.splitlines() if line.split()]
    if not units:
        return
    restarted = [p for p in unit_properties(flag, units, ["Id", "NRestarts", "ActiveState", "SubState",
                                                          "ActiveEnterTimestampMonotonic"])
                 if p.get("NRestarts", "0").isdigit() and int(p["NRestarts"]) > 0]
    user = " --user" if "--user" in flag else ""
    uptime = uptime_seconds(machine)
    for props in sorted(restarted, key=lambda p: -int(p["NRestarts"])):
        unit, count = props.get("Id", "?"), int(props["NRestarts"])
        past, recovered, note = restart_outcome(props, up_since_boot(props, uptime))
        say("warning" if count >= 3 or not past else "info", f"{unit} was restarted {plural(count, 'time')} this boot"
            + note, past=past, recovered=recovered, next_step=f"journalctl -b{user} -u {unit}")
