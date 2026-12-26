# --- Expected units and mounts ------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


DAY = 86400
# (alternatives, scope, applies to profile, required, maximum age of a timer's last run in seconds, why). Built-in
# expectations hold only where the unit is installed; required ones also flag a missing unit.
EXPECTED_UNITS = (
    (("systemd-timesyncd.service", "chrony.service"), "system", lambda p: True, False, None,
     "keeps the clock in sync; Kerberos refuses tickets on a skewed clock"),
    (("NetworkManager.service",), "system", lambda p: p["hostType"] in ("laptop", "desktop"), False, None,
     "manages Wi-Fi, wired and VPN connections"),
    (("display-manager.service",), "system", lambda p: p["hostType"] in ("laptop", "desktop"), False, None,
     "shows the login screen"),
    (("ssh.socket", "ssh.service"), "system", lambda p: p["hostType"] == "server", False, None,
     "accepts remote logins"),
    (("sssd.service",), "system", lambda p: p["sssd"], True, None, "serves domain accounts and logins"),
    # The local proxy, where installed: proxydetox (as a user or a system service), Px or cntlm.
    (("proxydetox.service", "px.service"), "user", lambda p: p["proxy"], False, None,
     "the local proxy dotconfig sends traffic through"),
    (("proxydetox.service", "cntlm.service"), "system", lambda p: p["proxy"], False, None,
     "the local proxy dotconfig sends traffic through"),
    # Package freshness itself is judged under Packages, from APT's own stamps.
    (("apt-daily.timer",), "system", lambda p: True, False, None, "refreshes package lists"),
    (("apt-daily-upgrade.timer",), "system", lambda p: True, False, None, "installs security updates"),
    (("fstrim.timer",), "system", lambda p: True, False, 8 * DAY, "trims SSDs weekly"),
    (("logrotate.timer",), "system", lambda p: True, False, 2 * DAY, "keeps logs from filling the disk"),
    (("systemd-tmpfiles-clean.timer",), "system", lambda p: True, False, 2 * DAY, "cleans temporary files"),
    (("e2scrub_all.timer",), "system", lambda p: True, False, 8 * DAY, "checks ext4 metadata on LVM weekly"),
)
DURATION = re.compile(r"^(\d+)([smhdw])$")
UNIT_FIELDS = ["Id", "LoadState", "UnitFileState", "ActiveState", "SubState", "Type", "Result", "ConditionResult",
               "TriggeredBy", "LastTriggerUSec"]


def profile(machine):
    """Machine role and host type from the account's chezmoi data, and the dotconfig features in use."""
    values = {"machineRole": "unknown", "hostType": "unknown", "source": None}
    home = home_path(machine) if machine.target and machine.reach else None
    for config in chezmoi_configs(home) if home else []:
        try:
            text = config.read_text(errors="replace")
        except OSError:
            continue
        for key in ("machineRole", "hostType"):
            matched = re.search(rf"""^\s*"?{key}"?\s*[=:]\s*["']?(\w+)""", text, re.M)
            if matched:
                values[key], values["source"] = matched.group(1), f"~/.config/chezmoi/{config.name}"
    values["sssd"] = machine.path("etc/sssd/sssd.conf").exists()
    try:
        values["proxy"] = bool(home) and (home / ".config/dotconfig/proxy.mode").read_text().strip() == "on"
    except OSError:
        values["proxy"] = False
    return values


def expectation_overrides(machine):
    """require [--user] UNIT [max-age=7d] | ignore UNIT | mount PATH | ignore-mount PATH | offline-ok DOMAIN, one per
    line, from
    /etc/dotconfig/machine-expect and then the account's ~/.config/dotconfig/machine-expect."""
    files = [("/etc/dotconfig/machine-expect", machine.path("etc/dotconfig/machine-expect"))]
    if machine.target and machine.reach:
        files.append(("~/.config/dotconfig/machine-expect", home_path(machine) / ".config/dotconfig/machine-expect"))
    rules = {"require": [], "ignore": set(), "mount": [], "ignore-mount": set(), "offline-ok": set()}
    for label, path in files:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            words = line.split("#", 1)[0].split()
            if not words:
                continue
            verb, rest = words[0], words[1:]
            scope = "user" if "--user" in rest else "system"
            rest = [word for word in rest if word != "--user"]
            age = next((word.split("=", 1)[1] for word in rest if word.startswith("max-age=")), None)
            names = [word for word in rest if not word.startswith("max-age=")]
            matched = DURATION.match(age) if age else None
            if verb not in rules or len(names) != 1 or (age and not matched):
                say("warning", f"{label}:{number}: cannot read '{clean(line, 80)}'; expected require [--user] UNIT "
                               "[max-age=7d], ignore UNIT, mount PATH, ignore-mount PATH or offline-ok DOMAIN",
                                   next_step=f"cat {label}")
                continue
            if verb == "require":
                seconds_ = int(matched.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": DAY, "w": 7 * DAY}[matched.group(2)] \
                    if matched else None
                rules["require"].append(((names[0],), scope, seconds_, label))
            elif verb in ("ignore", "ignore-mount", "offline-ok"):
                rules[verb].add(names[0].rstrip("/") or "/")
            else:
                rules["mount"].append((names[0].rstrip("/") or "/", label))
    return rules


def show_units(flags, names, fields, what):
    """systemctl show blocks matched to names by position: an alias such as display-manager.service reports
    the unit it points to as its Id. None when the query fails."""
    result = run(["systemctl"] + flags + ["show", "--no-pager", "--timestamp=unix"]
                 + ["-p" + name for name in fields] + list(names))
    if not broken(what, "systemctl show", result):
        return None
    blocks = [dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
              for block in result.stdout.strip().split("\n\n")]
    if len(blocks) != len(names):
        say("failed", f"{what}: systemctl show answered {len(blocks)} of {len(names)} units")
        return None
    return dict(zip(names, blocks))


def check_expected(machine):
    section("Expected services, timers and mounts")
    values = profile(machine)
    rules = machine.expectations()
    say("info", f"profile: {values['machineRole']} {values['hostType']}"
        + (f" (from {values['source']})" if values["source"] else " (no chezmoi data found)")
        + "; features: " + (", ".join(name for name, on in (("SSSD", values["sssd"]), ("dotconfig proxy", values["proxy"]))
                                     if on) or "none"))
    wanted = [(names, scope, required, age, why) for names, scope, applies, required, age, why in EXPECTED_UNITS
              if applies(values) and not any(name in rules["ignore"] for name in names)]
    wanted += [(names, scope, True, age, f"required by {label}") for names, scope, age, label in rules["require"]
               if names[0] not in rules["ignore"]]
    now = time.time()
    uptime = float((machine.read("proc/uptime") or "0").split()[0] or 0)
    problems = 0
    for scope in ("system", "user"):
        group = [entry for entry in wanted if entry[1] == scope]
        if not group:
            continue
        flags = [] if scope == "system" else machine.user_flags()
        if flags is None or (scope == "user" and not machine.reach):
            say("unchecked", f"expected user units of {machine.user}: their user manager is out of reach "
                             "(another account needs --sudo)")
            continue
        names = [name for entry in group for name in entry[0]]
        found = show_units(flags, names, UNIT_FIELDS, f"expected {scope} units")
        if found is None:
            continue
        # The sockets, paths and timers that start units on demand, to see whether they are live.
        sources = sorted({source for props in found.values() for source in props.get("TriggeredBy", "").split()})
        triggers = (show_units(flags, sources, ["Id", "LoadState", "UnitFileState", "ActiveState", "SubState"],
                               f"expected {scope} units")
                    if sources else {}) or {}
        for alternatives, _, required, age, why in group:
            installed = [found[name] for name in alternatives
                         if found[name].get("LoadState") not in (None, "", "not-found")]
            if not installed:
                if required:
                    say("warning", f"{' or '.join(alternatives)} is required ({why}) but not installed",
                        next_step=f"apt-file search {alternatives[0]}")
                    problems += 1
                continue
            # Alternatives provide one capability: it is missing only when none of them provides it.
            findings = [unit_expectation(props, why, age, now, uptime, scope, triggers) for props in installed]
            if all(findings):
                for finding in findings:
                    say("warning", finding)
                problems += 1
    problems += expected_mounts(machine, rules)
    if not problems:
        say("ok", "expected services, timers and mounts are in place")


def live_sources(props, triggers):
    """The units that would start this one on demand and are running now: a listening socket, a watching path,
    a waiting timer. (live, dead) lists of names with their state."""
    live, dead = [], []
    for name in props.get("TriggeredBy", "").split():
        source = triggers.get(name, {})
        state = "masked" if "masked" in (source.get("LoadState"), source.get("UnitFileState")) \
            else source.get("ActiveState") or "unknown"
        (live if state == "active" else dead).append(f"{name} ({source.get('SubState') or state})"
                                                     if state == "active" else f"{name} ({state})")
    return live, dead


def unit_expectation(props, why, age, now, uptime, scope, triggers):
    """The finding for one expected unit, or None when it provides what is expected. A oneshot that finished, or a
    unit whose socket, path or timer is live, is not inactive."""
    unit, state, sub = props.get("Id", "?"), props.get("ActiveState", ""), props.get("SubState", "")
    user = " --user" if scope == "user" else ""
    hint = f"systemctl{user} status {unit}"
    live, dead = live_sources(props, triggers)
    if props.get("LoadState") == "masked" or props.get("UnitFileState") == "masked":
        return f"{unit} is masked, so it never starts ({why}); see: {hint}"
    if state == "failed":
        return None  # Reported with its reason under Services.
    if state in ("active", "reloading", "activating") and not unit.endswith(".timer"):
        return None
    if props.get("UnitFileState") == "disabled" and not live:
        return (f"{unit} is disabled, so it does not start at boot" + (f", and what would start it is not running: "
                f"{', '.join(dead)}" if dead else "") + f" ({why}); run: systemctl{user} enable --now {unit}")
    if props.get("ConditionResult") == "no":
        return f"{unit} was skipped: a start condition was not met ({why}); see: {hint}"
    if unit.endswith(".timer"):
        if state != "active":
            return f"{unit} is {state or 'not running'}, so what it schedules never runs ({why}); see: {hint}"
        last = props.get("LastTriggerUSec", "").lstrip("@")
        # A persistent timer catches up soon after boot, so a long power-off is not a missed run.
        if age and uptime > min(age, DAY):
            if not last.isdigit() or int(last) == 0:
                return (f"{unit} has never run although the machine has been up {seconds(uptime * 1e6)} ({why}); "
                        f"see: {hint}")
            since = now - int(last)  # --timestamp=unix: seconds, as @N
            if since > age:
                return (f"{unit} last ran {since / DAY:.0f} days ago, expected at least every {age / DAY:.0f} "
                        f"({why}); see: {hint}")
        return None
    if props.get("Type") == "oneshot" and props.get("Result") == "success":
        return None
    if live:
        return None  # Started on demand by a live socket, path or timer.
    if dead:
        return (f"{unit} is {state or 'not running'} and what would start it on demand is not running: "
                f"{', '.join(dead)} ({why}); see: {hint}")
    return f"{unit} is {state or 'not running'}{f' ({sub})' if sub else ''} although it is expected to run ({why}); see: {hint}"


def fstab_entries(machine):
    entries = []
    for line in (machine.read("etc/fstab") or "").splitlines():
        fields = line.split("#", 1)[0].split()
        if len(fields) < 4 or fields[2] == "swap" or not fields[1].startswith("/"):
            continue
        options = fields[3].split(",")
        if "noauto" in options and "x-systemd.automount" not in options:
            continue
        entries.append((fields[1].replace("\\040", " ").rstrip("/") or "/", fields[0], fields[2], options))
    return entries


def expected_mounts(machine, rules):
    """A mount that is expected but absent hides nothing: its directory stays writable on the parent filesystem,
    so programs fill the wrong disk instead of failing."""
    mounted = {fields[1].replace("\\040", " ") for fields in
               (line.split() for line in (machine.read("proc/self/mounts") or "").splitlines()) if len(fields) > 2}
    wanted = [(point, f"/etc/fstab: {spec}, {kind}" + (", nofail" if "nofail" in options else ""))
              for point, spec, kind, options in fstab_entries(machine)]
    wanted += [(point, label) for point, label in rules["mount"]]
    if machine.target:
        home = machine.target["home"].rstrip("/")
        auto = machine.read("etc/auto.master") or ""
        for line in auto.splitlines():
            fields = line.split("#", 1)[0].split()
            if fields and fields[0].startswith("/") and (home == fields[0] or home.startswith(fields[0].rstrip("/") + "/")):
                wanted.append((fields[0].rstrip("/"), f"/etc/auto.master, holds the home of {machine.user}"))
    problems, seen = 0, set()
    for point, origin in wanted:
        if point in seen or point in rules["ignore-mount"] or point in mounted:
            continue
        seen.add(point)
        directory = machine.path(point.lstrip("/"))
        consequence = "nothing is mounted there"
        if directory.is_dir():
            try:
                writable = directory.stat().st_mode & 0o222
            except OSError:
                writable = 0
            if writable:
                consequence = "its directory is writable, so files written there land on the parent filesystem"
        say("warning", f"{point} is expected to be mounted ({origin}) but is not; {consequence}; "
                       f"see: findmnt {point}, journalctl -u {systemd_escape_path(point)}.mount")
        problems += 1
    return problems


def systemd_escape_path(path):
    if path == "/":
        return "-"
    return "".join(c if c.isalnum() or c in "_." else "-" if c == "/" else f"\\x{ord(c):02x}"
                   for c in path.strip("/"))
