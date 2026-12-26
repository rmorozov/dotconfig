# --- Packages and security --------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def check_packages(machine):
    section("Packages and security")
    audit = run(["dpkg", "--audit"])
    if broken("package consistency", "dpkg --audit", audit):
        if audit.stdout.strip():
            names = [line.split()[0] for line in audit.stdout.splitlines() if line[:1].isspace() and line.split()]
            say("warning", "dpkg reports half-installed or unconfigured packages"
                + (f" ({', '.join(names[:8])})" if names else "") + "; run: sudo dpkg --configure -a")
        else:
            say("ok", "no half-installed packages")
    updates = run([str(machine.path("usr/lib/update-notifier/apt-check"))])
    if broken("pending updates", "apt-check", updates):
        matched = re.search(r"(\d+);(\d+)", updates.stderr + updates.stdout)
        if not matched:
            say("failed", "pending updates: apt-check printed no update counts")
        else:
            pending, security = int(matched.group(1)), int(matched.group(2))
            if pending:
                say("info", f"{plural(pending, 'package update')} pending, {security} of them security updates")
            else:
                say("ok", "all packages are up to date")
    held = run(["apt-mark", "showhold"])
    if held is not None and held.stdout.split():
        say("info", "held packages: " + ", ".join(held.stdout.split()[:10]))
    check_snaps()
    secure = run(["mokutil", "--sb-state"])
    if secure is not None and secure.stdout.strip():
        say("info", clean(secure.stdout.strip().splitlines()[0]))
    enabled = (machine.read("sys/module/apparmor/parameters/enabled") or "").strip()
    if enabled == "Y":
        say("ok", "AppArmor is enabled")
    elif enabled:
        say("warning", "AppArmor is disabled; Ubuntu snaps and confined services rely on it",
            next_step="sudo aa-status; cat /proc/cmdline")
    check_readiness(machine)
    check_history(machine)
    if not machine.privileged:
        say("unchecked", "AppArmor profiles, firewall, and unattended-upgrades log need root; run: "
                         "dotconfig machine status --sudo")
        return
    profiles = run(["aa-status"])
    # aa-status exits 1 when AppArmor is off and 2 when no policy is loaded; both are reported above or below.
    if broken("AppArmor profiles", "aa-status", profiles, ok=(0, 1, 2)) and profiles.returncode == 0:
        counts = dict((what, int(number)) for number, what in
                      re.findall(r"^(\d+) (profiles are in complain mode|profiles are in enforce mode|"
                                 r"processes are unconfined but have a profile defined|profiles are loaded)",
                                 profiles.stdout, re.M))
        say("info", f"AppArmor: {counts.get('profiles are loaded', 0)} profiles loaded, "
                    f"{counts.get('profiles are in enforce mode', 0)} enforcing, "
                    f"{counts.get('profiles are in complain mode', 0)} in complain mode")
        unconfined = counts.get("processes are unconfined but have a profile defined", 0)
        if unconfined:
            say("info", f"{unconfined} process{'es' if unconfined != 1 else ''} started before their AppArmor "
                        "profile loaded; restarting them confines them")
    firewall = run(["ufw", "status"])
    if broken("firewall", "ufw status", firewall):
        say("info", "firewall (ufw): " + firewall.stdout.strip().splitlines()[0].partition(":")[2].strip())
    log = machine.read("var/log/unattended-upgrades/unattended-upgrades.log")
    if log is not None:
        problems = [line for line in log.splitlines() if re.search(r"\b(ERROR|WARNING)\b", line)]
        if problems:
            incident(f"unattended-upgrades logged {plural(len(problems), 'error or warning')} since its log "
                           "was rotated; see: /var/log/unattended-upgrades/unattended-upgrades.log")
            print(f"    e.g. {clean(problems[-1], 160)}")
        else:
            say("ok", "unattended-upgrades logged no errors since its log was rotated")


def check_readiness(machine):
    """Whether updates still arrive and the next boot has what it needs; package consistency alone shows neither."""
    now = time.time()
    uptime = (machine.read("proc/uptime") or "").split()
    # The daily jobs run within hours of boot, so a machine just back from days powered off is stale but fine.
    settled = not uptime or float(uptime[0]) >= 86400
    # apt.systemd.daily touches update-stamp when it tries a refresh and update-success-stamp when it succeeds.
    # The lists' own file times are the servers' publication dates, so they say nothing about refreshes.
    attempted, succeeded = (stamp_age(machine, f"var/lib/apt/periodic/{name}", now)
                            for name in ("update-stamp", "update-success-stamp"))
    if succeeded is not None and succeeded >= 7:
        text = f"APT last refreshed its package lists successfully {succeeded:.0f} days ago"
        if attempted is not None and attempted < succeeded - 1:
            say("warning", f"{text} but tried {attempted:.0f} days ago: refreshes are failing "
                           "(see: systemctl status apt-daily.service)")
        elif settled:
            say("warning", f"{text}; refreshes are failing or disabled (see: systemctl status apt-daily.timer)")
        else:
            say("info", f"{text}; the daily refresh runs within hours of boot")
    elif succeeded is None and attempted is not None:
        say("info", "APT has no record of a successful automatic refresh")
    for path in sorted(glob.glob(str(machine.path("var/lib/apt/lists/*InRelease")))):
        repository_dates(path, now)
    refresh = [e for e in machine.journal("_SYSTEMD_UNIT=apt-daily.service", "-p", "0..4") or []
               if re.search(r"Failed to fetch|Some index files failed|Temporary failure resolving|"
                            r"Could not (connect|resolve)|NO_PUBKEY|is not signed", e["MESSAGE"])]
    if refresh:
        incident(f"the daily APT refresh failed to fetch {plural(len(refresh), 'time')} this boot",
            next_step="journalctl -b -u apt-daily.service")
        print(f"    e.g. {clean(refresh[-1]['MESSAGE'], 160)}")
    periodic = machine.read("etc/apt/apt.conf.d/20auto-upgrades") or ""
    stamp = machine.path("var/lib/apt/periodic/unattended-upgrades-stamp")
    if re.search(r'Unattended-Upgrade\s+"0"', periodic):
        say("info", "unattended upgrades are disabled (/etc/apt/apt.conf.d/20auto-upgrades)")
    elif stamp.exists() and (now - stamp.stat().st_mtime) / 86400 >= 3:
        say("warning" if settled else "info",
            f"unattended upgrades last ran {(now - stamp.stat().st_mtime) / 86400:.0f} days ago; "
            + ("security updates are not being applied (see: systemctl status apt-daily-upgrade.timer)" if settled
               else "they run within hours of boot"))
    kernels = sorted(Path(path).name[len("vmlinuz-"):] for path in glob.glob(str(machine.path("boot/vmlinuz-*"))))
    dkms = run(["dkms", "status"])
    if kernels and broken("DKMS modules", "dkms status", dkms):
        built = {}
        for line in dkms.stdout.splitlines():
            matched = re.match(r"^([^,/\s]+)[/,]\s*([^,\s]+)(?:,\s*([^,\s]+))?.*:\s*(\S+)", line.strip())
            if matched:
                name, kernel, state = matched.group(1), matched.group(3), matched.group(4)
                built.setdefault(name, {})
                if kernel:
                    built[name][kernel] = state
        for name, states in sorted(built.items()):
            missing = [kernel for kernel in kernels if states.get(kernel) != "installed"]
            if missing:
                say("warning", f"DKMS module {name} is not installed for kernel {', '.join(missing)}; that kernel "
                               f"boots without it (see: dkms status, sudo dkms autoinstall -k {missing[-1]})")
    if "/boot" in machine.free_kib and kernels:
        need = (largest(machine, "boot/vmlinuz-*") + largest(machine, "boot/initrd.img-*")) // 1024
        if need and machine.free_kib["/boot"] < need * 1.2:
            say("warning", f"/boot has {machine.free_kib['/boot'] // 1024} MiB free but a kernel and its initrd "
                           f"take about {need // 1024} MiB; the next kernel update may fail"
                           "; run: sudo apt autoremove --purge, which removes old kernels",
                               next_step="dpkg -l 'linux-image-*'")


def stamp_age(machine, relative, now):
    path = machine.path(relative)
    return (now - path.stat().st_mtime) / 86400 if path.exists() else None


def repository_dates(path, now):
    """Each repository on its own: an expired Valid-Until makes APT refuse it, and a long-unchanged Date means
    the source or mirror stopped publishing (or the repository is simply frozen)."""
    try:
        header = Path(path).read_text(errors="replace").split("\n\n", 1)[0]
    except OSError:
        return
    name = Path(path).name.replace("_InRelease", "").replace("_", "/")
    fields = dict(re.findall(r"^(Date|Valid-Until): (.+)$", header, re.M))
    dates = {}
    for key, value in fields.items():
        try:
            dates[key] = email.utils.parsedate_to_datetime(value.strip()).timestamp()
        except (TypeError, ValueError):
            continue
    if dates.get("Valid-Until") and dates["Valid-Until"] < now:
        say("warning", f"repository {name}: metadata expired {(now - dates['Valid-Until']) / 86400:.0f} days ago "
                       "(Valid-Until); APT refuses it until a refresh succeeds", next_step="sudo apt update")
    elif dates.get("Date") and (now - dates["Date"]) / 86400 >= 30:
        say("info", f"repository {name}: last published {(now - dates['Date']) / 86400:.0f} days ago (a frozen "
                    "repository, or a source or mirror that stopped updating)")


def largest(machine, pattern):
    sizes = [os.path.getsize(path) for path in glob.glob(str(machine.path(pattern)))]
    return max(sizes) if sizes else 0


def check_history(machine):
    history = machine.read("var/log/apt/history.log") or ""
    starts = re.findall(r"^Start-Date: (.+)$", history, re.M)
    if starts:
        say("info", f"last package change: {starts[-1].strip()}")
    usage = run(["journalctl", "--disk-usage"])
    if usage is not None and usage.returncode == 0 and usage.stdout.strip():
        say("info", clean(usage.stdout.strip().splitlines()[-1].rstrip(".")))


def check_snaps():
    changes = run(["snap", "changes"])
    if changes is None or "no changes found" in changes.stderr + changes.stdout:
        return
    if not broken("snap changes", "snap changes", changes):
        return
    lines = changes.stdout.splitlines()
    summary = lines[0].find("Summary") if lines else -1
    errors = [line[summary:] if summary > 0 else line for line in lines[1:]
              if len(line.split()) > 1 and line.split()[1] in ("Error", "Undone")]
    if errors:
        incident(f"{plural(len(errors), 'snap change')} failed recently; see: snap changes")
        print(f"    e.g. {clean(errors[-1], 160)}")
    warnings = run(["snap", "warnings", "--unicode=never"])
    if warnings is not None and warnings.returncode == 0:
        texts = re.findall(r"^warning:\s*\|?\s*(.+)$", warnings.stdout, re.M)
        for text in texts[:3]:
            say("info", "snap warning: " + clean(text, 160))
