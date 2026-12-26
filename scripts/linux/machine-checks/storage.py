# --- Storage and memory ----------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


SKIP_FS = ("devtmpfs", "squashfs", "overlay", "efivarfs", "ramfs", "fuse.snapfuse", "nsfs", "fuse.portal")
# A full tmpfs here breaks logins, sockets, shared memory or temporary files even when every disk has room.
TMPFS_WATCHED = re.compile(r"^(/run|/run/user/\d+|/run/lock|/dev/shm|/tmp|/var/tmp)$")


def check_storage(machine):
    section("Storage")
    for inodes in (False, True):
        result = run(["df", "-P", "-T"] + (["-i"] if inodes else []))
        if result is None or result.returncode not in (0, 1):
            say("failed", failure("df", result))
            return
        full, tmpfs = [], set()
        for line in result.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 7 or parts[1] in SKIP_FS or parts[6].startswith("/snap/") or \
                    (parts[1] == "tmpfs" and not TMPFS_WATCHED.match(parts[6])):
                continue
            used = parts[5].rstrip("%")
            if parts[1] == "tmpfs":
                tmpfs.add(parts[6])
            if not inodes and parts[4].isdigit():
                machine.free_kib[parts[6]] = int(parts[4])
            if used.isdigit() and int(used) >= 80:
                full.append((int(used), parts[6], parts[4]))
        for used, mount, free in sorted(full, reverse=True):
            what = "inodes" if inodes else "space"
            if inodes or not free.isdigit():
                free_text = f"{free} inodes left" if inodes else f"{free} free"
            elif int(free) >= 1024 * 1024:
                free_text = f"{int(free) / 1024 / 1024:.1f} GiB free"
            else:
                free_text = f"{int(free) // 1024} MiB free"
            memory = " in memory (tmpfs)" if mount in tmpfs else ""
            say("warning" if used >= 90 else "info", f"{mount}: {used}% of {what}{memory} used ({free_text})",
                next_step=f"du -xh -d 2 {mount} | sort -h | tail")
        if not full and not inodes:
            say("ok", "all filesystems have at least 20% space free")
    mounts = machine.read("proc/self/mounts") or ""
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] in ("/", "/home", "/var", "/boot", "/boot/efi") and \
                "ro" in parts[3].split(","):
            say("warning", f"{parts[1]} is mounted read-only; hypothesis: the kernel remounted it after errors; see: "
                           f"journalctl -b -k --grep {parts[1]}")
    quotas(machine)
    smart(machine)


QUOTA_FIELD = re.compile(r"^\d+\*?$")


def quotas(machine):
    """Disk quotas of the invoking account: a user over quota cannot write even on a filesystem with room."""
    # -p prints grace times as numbers (0 when not in grace), so every row has the same eight numeric fields
    # after the filesystem, which may be a local device or an NFS export such as server:/home.
    command = ["quota", "-w", "-v", "-p"] + (["-u", machine.user] if machine.privileged and machine.user else [])
    result = run(command)
    if result is None:
        return
    # quota exits 1 when a limit is exceeded, which the table below shows.
    if not broken("disk quotas", "quota", result, ok=(0, 1)):
        return
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 9 or not all(QUOTA_FIELD.match(part) for part in parts[1:]):
            continue
        for what, offset in (("space", 1), ("files", 5)):
            used, soft, hard = parts[offset:offset + 3]
            over = used.endswith("*")
            used, limit = int(used.rstrip("*")), int(hard) or int(soft)
            percent = used * 100 // limit if limit else 0
            if over or percent >= 90:
                say("warning", f"quota for {machine.user or 'this account'} on {parts[0]}: {what} "
                    + ("over its soft limit" if over else f"at {percent}% of its limit")
                    + "; writes there will fail at the hard limit", next_step=f"quota -s -u {machine.user}")


def smart(machine):
    if not machine.privileged:
        say("unchecked", "SMART health needs root; run: dotconfig machine status --sudo")
        return
    scan = run(["smartctl", "--scan"])
    if scan is None:
        say("unchecked", "SMART health: smartctl is not installed (sudo apt install smartmontools)")
        return
    if not broken("SMART device scan", "smartctl --scan", scan):
        return
    for line in scan.stdout.splitlines():
        # Keep the scan's device type (-d nvme, -d sat, ...): some devices answer only with it.
        words = line.split("#")[0].split()
        device = words[0] if words else ""
        if not device.startswith("/dev/"):
            continue
        result = run(["smartctl", "-H", "-A", "-j"] + words[1:] + [device])
        try:
            report = json.loads(result.stdout)
            passed = report.get("smart_status", {}).get("passed")
        except (ValueError, AttributeError):
            report, passed = {}, None
        details = smart_details(report)
        for level, text in details:
            say(level, f"{device}: {text}", next_step=f"sudo smartctl -a {device}")
        if passed is True and not any(level == "warning" for level, _ in details):
            say("ok", f"{device}: SMART health passed")
        elif passed is True:
            say("info", f"{device}: overall SMART health still reads passed; the indicators above matter more")
        elif passed is False:
            say("warning", f"{device}: SMART health FAILED; back up now and see: sudo smartctl -a {device}")
        elif result is not None and result.returncode & 3:
            # Bits 0 and 1: the command line was rejected or the device could not be opened.
            say("failed", f"{device}: SMART health: {failure('smartctl', result)}")
        else:
            say("unchecked", f"{device}: does not report SMART health ({failure('smartctl', result)})")


NVME_WARNINGS = {0: "spare capacity below threshold", 1: "temperature out of range",
                 2: "reliability degraded by media or internal errors", 3: "media switched to read-only",
                 4: "volatile memory backup failed", 5: "persistent memory region read-only"}
ATA_ATTRIBUTES = {5: ("warning", "reallocated sectors"), 187: ("warning", "uncorrectable errors reported"),
                  196: ("warning", "reallocation events"), 197: ("warning", "sectors pending reallocation"),
                  198: ("warning", "offline uncorrectable sectors"),
                  199: ("info", "interface CRC errors (often a cable or connector)")}


def smart_details(report):
    """Indicators that fail long before the overall SMART verdict does, as (level, text)."""
    details = []
    nvme = report.get("nvme_smart_health_information_log") or {}
    if nvme:
        critical = int(nvme.get("critical_warning") or 0)
        for bit, text in NVME_WARNINGS.items():
            if critical >> bit & 1:
                details.append(("warning", f"NVMe critical warning: {text}"))
        used = nvme.get("percentage_used")
        if isinstance(used, int) and used >= 80:
            details.append(("warning" if used >= 100 else "info", f"{used}% of its rated endurance used"))
        spare, threshold = nvme.get("available_spare"), nvme.get("available_spare_threshold")
        if isinstance(spare, int) and isinstance(threshold, int) and spare <= threshold + 10:
            details.append(("warning", f"available spare {spare}% (threshold {threshold}%)"))
        if nvme.get("media_errors"):
            details.append(("warning", f"{nvme['media_errors']} media and data integrity errors"))
        if nvme.get("num_err_log_entries"):
            details.append(("info", f"{nvme['num_err_log_entries']} error log entries (often harmless driver probes)"))
    for attribute in (report.get("ata_smart_attributes") or {}).get("table", []):
        known = ATA_ATTRIBUTES.get(attribute.get("id"))
        raw = (attribute.get("raw") or {}).get("value")
        if known and isinstance(raw, int) and raw > 0:
            details.append((known[0], f"{raw} {known[1]}"))
    return details


def check_memory(machine):
    section("Memory")
    info = {}
    for line in (machine.read("proc/meminfo") or "").splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            info[parts[0]] = int(parts[1])
    if info.get("MemTotal"):
        available = info.get("MemAvailable", 0) * 100 // info["MemTotal"]
        text = f"{available}% of {info['MemTotal'] / 1024 / 1024:.1f} GiB memory available"
        say("warning" if available < 10 else "ok", text, next_step="ps -eo pid,rss,comm --sort=-rss | head")
    if info.get("SwapTotal"):
        used = (info["SwapTotal"] - info.get("SwapFree", 0)) * 100 // info["SwapTotal"]
        if used >= 50:
            say("warning" if used >= 90 else "info", f"{used}% of swap used")
    elif "SwapTotal" in info:
        say("info", "no swap configured")
    pressure = machine.read("proc/pressure/memory") or ""
    matched = re.search(r"^full avg10=[\d.]+ avg60=[\d.]+ avg300=([\d.]+)", pressure, re.M)
    if matched and float(matched.group(1)) >= 5:
        say("warning", f"processes stalled on memory {matched.group(1)}% of the last 5 minutes",
            next_step="journalctl -b -u systemd-oomd")
    oomd = [e for e in machine.journal("SYSLOG_IDENTIFIER=systemd-oomd") or []
            if re.search(r"Killed|killed", e["MESSAGE"])]
    if oomd:
        incident(f"systemd-oomd killed {plural(len(oomd), 'unit')} for memory pressure this boot",
                 next_step="journalctl -b -u systemd-oomd")
        print(f"    e.g. {clean(oomd[-1]['MESSAGE'], 160)}")


def check_load(machine):
    """Stalls and exhausted limits that leave memory looking fine: CPU and I/O pressure, cgroup memory and task
    limits, and the kernel file and process tables. Busy alone is not a fault; waiting is."""
    section("Load and limits")
    for resource, line, warn, note in (("cpu", "some", 40, 20), ("io", "full", 10, 5)):
        matched = re.search(rf"^{line} avg10=[\d.]+ avg60=[\d.]+ avg300=([\d.]+)",
                            machine.read(f"proc/pressure/{resource}") or "", re.M)
        if matched and float(matched.group(1)) >= note:
            stalled = "runnable tasks waited for a CPU" if resource == "cpu" else "all non-idle tasks waited for I/O"
            say("warning" if float(matched.group(1)) >= warn else "info",
                f"{stalled} {matched.group(1)}% of the last 5 minutes",
                    next_step="top -o %CPU" if resource == "cpu" else "sudo iotop -o")
    memory = cgroup_events(machine, "memory")
    for unit, counts in memory:
        killed = int(counts.get("oom_kill", "0"))
        # "max" and "oom" count this cgroup's own limit; oom_kill alone also counts victims of the global OOM
        # killer or of an enclosing slice's limit.
        own = int(counts.get("oom", "0")) or int(counts.get("max", "0"))
        if killed and own:
            incident(f"{unit}: the kernel killed {plural(killed, 'process')} at its own memory limit "
                           "(MemoryMax)", next_step="journalctl -b -k --grep oom-kill")
        elif killed:
            incident(f"{unit}: the OOM killer ended {plural(killed, 'process')} here; it did not reach its "
                           "own limit, so system memory or an enclosing slice ran out",
                               next_step="journalctl -b -k --grep oom-kill")
        elif counts.get("max", "0") != "0":
            say("info", f"{unit} reached its memory limit {plural(int(counts['max']), 'time')}")
    for unit, counts in cgroup_events(machine, "pids"):
        if counts.get("max", "0") != "0":
            incident(f"{unit}: {plural(int(counts['max']), 'process start')} refused at its task limit "
                           "(TasksMax) or an enclosing one", next_step=f"systemctl status {Path(unit).name}")
    if not memory and not glob.glob(str(machine.path("sys/fs/cgroup/**/memory.events")), recursive=True) and \
            machine.path("sys/fs/cgroup").is_dir():
        say("info", "no cgroup memory accounting found")
    files = (machine.read("proc/sys/fs/file-nr") or "").split()
    if len(files) == 3 and files[0].isdigit() and files[2].isdigit() and int(files[2]):
        used = int(files[0]) * 100 // int(files[2])
        if used >= 80:
            say("warning", f"{used}% of the kernel file handle table (fs.file-max) in use",
                next_step="cat /proc/sys/fs/file-nr; sudo lsof -n | wc -l")
    tasks = (machine.read("proc/loadavg") or "").split()
    limit = min(int(value) for value in ((machine.read("proc/sys/kernel/pid_max") or "").strip(),
                                         (machine.read("proc/sys/kernel/threads-max") or "").strip(), "4194304")
                if value.isdigit())
    if len(tasks) >= 4 and "/" in tasks[3] and tasks[3].split("/")[1].isdigit():
        used = int(tasks[3].split("/")[1]) * 100 // limit
        if used >= 80:
            say("warning", f"{used}% of the process and thread limit in use",
                next_step="ps -eo nlwp,pid,comm --sort=-nlwp | head")


def cgroup_events(machine, controller):
    """(cgroup name, counters) with events counted once. memory.events and pids.events add up a whole subtree,
    so the per-cgroup .local files are used where the kernel has them; without them, only leaf cgroups count."""
    events = sorted(glob.glob(str(machine.path(f"sys/fs/cgroup/**/{controller}.events")), recursive=True))
    found = []
    for path in events:
        directory = Path(path).parent
        local = directory / f"{controller}.events.local"
        if local.exists():
            counts = cgroup_counts(local)
        elif any(other != path and Path(other).parent.is_relative_to(directory) for other in events):
            continue
        else:
            counts = cgroup_counts(path)
        if any(value != "0" for value in counts.values()):
            found.append((cgroup_name(machine, path), counts))
    return found


def cgroup_counts(path):
    try:
        return dict(line.split() for line in Path(path).read_text().splitlines() if len(line.split()) == 2)
    except OSError:
        return {}


def cgroup_name(machine, path):
    """The unit or slice a cgroup file belongs to, like system.slice/backupd.service."""
    relative = Path(path).parent.relative_to(machine.path("sys/fs/cgroup"))
    return str(relative) or "the root cgroup"
