# --- Kernel -----------------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


KERNEL_RULES = (
    ("oom", "warning", "the kernel OOM killer ended processes", r"Out of memory: Killed process|oom-kill:"),
    ("module", "warning", "the kernel refused to load an unsigned or untrusted module; with Secure Boot, DKMS "
                          "modules load only once their signing key is enrolled (sudo mokutil --import)",
     r"Loading of (unsigned module|module with unavailable key) is rejected|Lockdown: .*unsigned module|"
     r"Key was rejected by service"),
    ("module-unsigned", "info", "modules loaded without a valid signature and tainted the kernel (E); allowed "
                                "because signatures are not enforced",
     r"module verification failed: signature and/or required key missing"),
    ("io", "warning", "disk I/O errors; check the drive with sudo smartctl -a",
     r"I/O error, dev \S+|Buffer I/O error|blk_update_request: .*error|critical medium error"),
    ("fs", "warning", "filesystem errors; an fsck may be needed",
     r"EXT4-fs (error|warning)|BTRFS (error|critical|warning)|XFS \(.*\): (Corruption|.*error)|"
     r"Remounting filesystem read-only|FAT-fs .*error"),
    ("nvme", "warning", "NVMe controller timeouts or resets",
     r"nvme\S*: .*(timeout|controller is down|resetting controller|I/O \d+ QID \d+ timeout)"),
    ("ata", "warning", "SATA link errors or resets", r"ata\d+(\.\d+)?: (exception Emask|failed command|"
                                                     r"hard resetting link|SError:)"),
    ("oops", "warning", "kernel bug or warning with a stack trace",
     r"\bBUG: |Oops: |general protection fault|kernel BUG at|WARNING: CPU: \d+ PID|------------\[ cut here"),
    ("hung", "warning", "tasks hung in the kernel", r"blocked for more than \d+ seconds|soft lockup|hard LOCKUP|"
                                                    r"rcu_(sched|preempt) detected stalls"),
    ("gpu", "warning", "graphics driver errors or GPU hangs",
     r"(i915|amdgpu|nouveau|nvidia|xe)\b.*(\*ERROR\*|GPU HANG|GPU hang|ring \S+ timeout|failed to|reset)"),
    ("thermal", "warning", "the CPU overheated or was throttled",
     r"temperature above threshold|cpu clock throttled|critical temperature|thermal.*shutdown"),
    ("mce", "warning", "hardware errors reported by the CPU", r"Machine check|\bMCE\b|Hardware Error"),
    ("firmware-failed", "warning", "a driver could not load its firmware (hypothesis: linux-firmware is outdated)",
     r"(failed to load|could not load|unable to load|no suitable) (the )?firmware|firmware: failed to load"),
    ("firmware", "info", "firmware files not found (drivers often try several versions)",
     r"Direct firmware load for \S+ failed"),
    ("segfault", "info", "programs crashed in user space", r"\S+\[\d+\]: segfault at|traps: \S+\[\d+\] "),
    ("apparmor", "info", "AppArmor denied access", r'apparmor="DENIED"'),
    ("usb", "info", "USB devices failed to enumerate",
     r"usb \S+: (device descriptor read|device not accepting address|unable to enumerate|can't set config)"),
    ("files", "warning", "the kernel ran out of file handles (fs.file-max)", r"VFS: file-max limit \d+ reached"),
    ("acpi", "info", "ACPI firmware errors (usually harmless BIOS bugs)", r"ACPI (BIOS )?(Error|Warning)"),
)
KERNEL_PATTERNS = tuple((key, level, title, re.compile(pattern)) for key, level, title, pattern in KERNEL_RULES)


def kernel_messages(machine):
    """(priority, message) pairs for this boot from the journal, else from dmesg for the current boot."""
    if machine.kernel_entries is not None:
        return machine.kernel_entries
    entries = machine.journal("_TRANSPORT=kernel", "_TRANSPORT=audit") if machine.sees_system_journal() else None
    if entries:
        # journald splits a "name: " prefix of a /dev/kmsg line into SYSLOG_IDENTIFIER; dmesg shows it whole.
        machine.kernel_entries = [(int(e.get("PRIORITY", "6")), kernel_text(e)) for e in entries]
        return machine.kernel_entries
    machine.kernel_entries = []
    if machine.boot != 0:
        return machine.kernel_entries
    result = run(["dmesg", "-r", "--notime"])
    if result is not None and result.returncode == 0:
        for line in result.stdout.splitlines():
            matched = re.match(r"<(\d+)>(.*)", line)
            if matched:
                machine.kernel_entries.append((int(matched.group(1)) & 7, matched.group(2)))
    return machine.kernel_entries


def kernel_text(entry):
    name = entry.get("SYSLOG_IDENTIFIER", "kernel")
    if entry.get("_TRANSPORT") == "kernel" and name not in ("kernel", "") and \
            not entry["MESSAGE"].startswith(name + ":"):
        return f"{name}: {entry['MESSAGE']}"
    return entry["MESSAGE"]


def check_kernel(machine, examples):
    section("Kernel")
    messages = kernel_messages(machine)
    if not messages:
        say("unchecked", "kernel log: " + (machine.journal_hint() if not machine.sees_system_journal() else
                                           "no kernel messages") + "; dmesg is restricted to root on Ubuntu")
        return
    found, other = {}, {}
    for priority, message in messages:
        for key, level, title, pattern in KERNEL_PATTERNS:
            if pattern.search(message):
                found.setdefault(key, []).append(message)
                break
        else:
            if priority <= 3:
                key = normalized(message)
                other[key] = (other.get(key, (0, ""))[0] + 1, message)
    for key, level, title, _pattern in KERNEL_PATTERNS:
        if key in found:
            lines = found[key]
            detail = kernel_detail(key, lines)
            say(level, f"{title} ({plural(len(lines), 'time')} this boot)" + (f": {detail}" if detail else ""),
                past=True, next_step=f"journalctl -b {machine.boot} -k -p warning")
            for message in lines[-examples:]:
                print(f"    e.g. {clean(message, 160)}")
    if other:
        top = sorted(other.values(), key=lambda item: -item[0])
        say("info", f"{plural(sum(count for count, _ in top), 'other kernel error')}")
        for count, message in top[:max(examples, 5)]:
            print(f"    e.g. {clean(message, 160)}" + (f" (x{count})" if count > 1 else ""))
    if not found and not other:
        say("ok", "no kernel errors or known problems this boot")


def kernel_detail(key, lines):
    patterns = {"oom": r"Killed process \d+ \(([^)]+)\)", "module-unsigned": r"^(\S+): module verification", "firmware": r"Direct firmware load for (\S+)",
                "segfault": r"(\S+)\[\d+\]: segfault", "apparmor": r'profile="([^"]+)"',
                "io": r"dev (\w+)", "fs": r"\((\w+)\)"}
    if key not in patterns:
        return ""
    names = []
    for line in lines:
        matched = re.search(patterns[key], line)
        if matched and matched.group(1) not in names:
            names.append(matched.group(1))
    return ", ".join(names[:6]) + (" ..." if len(names) > 6 else "")
