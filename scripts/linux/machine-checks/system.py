# --- System -----------------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


TAINT = {0: ("P", "proprietary module", False), 1: ("F", "module force-loaded", False),
         4: ("M", "machine check exception (hardware error)", True), 5: ("B", "bad page referenced", True),
         7: ("D", "kernel died recently (oops or BUG)", True), 9: ("W", "kernel warning", False),
         10: ("C", "staging driver", False), 12: ("O", "out-of-tree module", False),
         13: ("E", "unsigned module", False), 14: ("L", "soft lockup", True), 15: ("K", "live patched", False)}


def check_system(machine):
    section("System")
    release = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', machine.read("etc/os-release") or "", re.M))
    name = release.get("PRETTY_NAME", "unknown OS")
    if release.get("ID") != "ubuntu" or not release.get("VERSION_ID", "").startswith("26.04"):
        say("info", f"{name}; these checks target Ubuntu 26.04")
    else:
        say("ok", name)
    kernel = (machine.read("proc/sys/kernel/osrelease") or "").strip()
    uptime = (machine.read("proc/uptime") or "").split()
    if kernel or uptime:
        say("info", "kernel " + (kernel or "unknown") + (f", up {seconds(float(uptime[0]) * 1e6)}" if uptime else ""))

    result = run(["systemctl", "is-system-running"])
    state = result.stdout.strip() if result else ""
    if result is None:
        say("unchecked", "systemd state: systemctl is not installed")
    elif state == "running":
        say("ok", "systemd reports the system running")
    elif state in ("starting", "initializing"):
        say("info", f"systemd is still {state}; boot has not finished")
        pending_jobs()
    elif state == "degraded":
        say("warning", "systemd reports the system degraded: at least one unit failed (see Services)",
            next_step="systemctl --failed")
    elif not state:
        say("failed", "systemd state: " + failure("systemctl", result))
    else:
        say("warning", f"systemd reports the system {state}", next_step="systemctl list-jobs")

    tainted = (machine.read("proc/sys/kernel/tainted") or "0").strip()
    if tainted.isdigit() and int(tainted):
        flags = [TAINT[bit] for bit in sorted(TAINT) if int(tainted) >> bit & 1]
        serious = [f"{flag} {text}" for flag, text, bad in flags if bad]
        other = [f"{flag} {text}" for flag, text, bad in flags if not bad]
        if serious:
            say("warning", "kernel tainted: " + "; ".join(serious + other), next_step="journalctl -b -k -p warning")
        else:
            say("info", "kernel tainted: " + "; ".join(other or [f"value {tainted}"]))

    if machine.path("run/reboot-required").exists():
        packages = sorted(set((machine.read("run/reboot-required.pkgs") or "").split()))
        say("warning", "reboot required" + (f" by {', '.join(packages[:8])}" if packages else ""),
            next_step="cat /run/reboot-required.pkgs")
    check_previous_shutdown(machine)


CLEAN_SHUTDOWN = re.compile(r"Journal stopped|Reached target .*(shutdown\.target|final\.target|Power-?Off|Reboot|"
                            r"System Shutdown)|Stopping Journal Service|systemd-shutdown|Shutting down\.|"
                            r"journal: Journal stopped", re.I)


def check_previous_shutdown(machine):
    if not machine.sees_system_journal():
        say("unchecked", "how the previous boot ended: " + machine.journal_hint())
        return
    previous = machine.boot - 1
    result = run(["journalctl", "--no-pager", "-q", "-o", "json", "-b", str(previous), "-n", "60"])
    if result is None or result.returncode != 0 or not result.stdout.strip():
        say("info", "no earlier boot in the journal")
        return
    entries = []
    for line in result.stdout.splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    messages = [entry.get("MESSAGE") if isinstance(entry.get("MESSAGE"), str) else "" for entry in entries]
    if any(CLEAN_SHUTDOWN.search(message) for message in messages):
        say("ok", "the boot before this one shut down cleanly")
        return
    last = clean(messages[-1], 120) if messages else "nothing"
    if any(re.search(r"PM: suspend entry|Reached target .*Sleep|Starting .*[Ss]uspend", m) for m in messages[-15:]):
        incident(f"the boot before this one ended while suspending or suspended (last message: {last})",
            next_step="journalctl -b -1 -n 50")
    else:
        incident("the boot before this one ended without a clean shutdown: a crash, freeze, power loss, or "
                       f"forced power-off (last message: {last})", next_step="journalctl -b -1 -n 50")
