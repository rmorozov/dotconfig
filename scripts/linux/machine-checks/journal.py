# --- Journal ----------------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def normalized(message):
    return re.sub(r"\d+", "#", re.sub(r"\b(0x)?[0-9a-f]{6,}\b", "#", message.lower()))


def check_journal(machine, examples):
    section("Journal errors")
    if not machine.sees_system_journal():
        say("unchecked", "system errors: " + machine.journal_hint() + "; only your own processes are shown")
    entries = machine.journal("-p", "0..3")
    if entries is None:
        say("failed", "journalctl is not installed or failed")
        return
    groups = {}
    for entry in entries:
        if entry.get("_TRANSPORT") in ("kernel", "audit") or entry.get("MESSAGE_ID") == COREDUMP:
            continue
        name = (entry.get("SYSLOG_IDENTIFIER") or entry.get("_COMM") or entry.get("_SYSTEMD_UNIT") or "?").rstrip("]")
        group = groups.setdefault(name, {"count": 0, "critical": 0, "messages": {}})
        group["count"] += 1
        group["critical"] += int(entry.get("PRIORITY", "3")) <= 2
        key = normalized(entry["MESSAGE"])
        group["messages"][key] = (group["messages"].get(key, (0, ""))[0] + 1, entry["MESSAGE"])
    if not groups and machine.sees_system_journal():
        say("ok", "no errors logged this boot")
    ranked = sorted(groups.items(), key=lambda item: (-item[1]["critical"], -item[1]["count"]))
    for name, group in ranked[:12]:
        top = sorted(group["messages"].values(), key=lambda item: -item[0])[:examples]
        say("warning" if group["critical"] else "info",
            f"{name}: {plural(group['count'], 'error')}" + (f" ({group['critical']} critical)" if group["critical"]
                                                             else "") + " this boot", past=True,
            next_step=f"journalctl -b {machine.boot} -p err -t {name}")
        for count, message in top:
            print(f"    e.g. {clean(message, 160)}" + (f" (x{count})" if count > 1 else ""))
    if len(ranked) > 12:
        say("info", f"{len(ranked) - 12} more programs logged errors; see: journalctl -b {machine.boot} -p err")
    check_crashes(machine)


def check_crashes(machine):
    dumps = machine.journal("MESSAGE_ID=" + COREDUMP) or []
    programs = {}
    for entry in dumps:
        name = entry.get("COREDUMP_COMM") or Path(entry.get("COREDUMP_EXE", "?")).name
        programs[name] = programs.get(name, 0) + 1
    for name, count in sorted(programs.items(), key=lambda item: -item[1]):
        incident(f"{name} crashed {plural(count, 'time')} this boot; see: coredumpctl info {name}")
    crashes = sorted(glob.glob(str(machine.path("var/crash/*.crash"))))
    if crashes:
        names = [Path(path).name for path in crashes]
        say("info", f"{plural(len(names), 'crash report')} in /var/crash: " + ", ".join(names[:6])
            + (" ..." if len(names) > 6 else ""))
