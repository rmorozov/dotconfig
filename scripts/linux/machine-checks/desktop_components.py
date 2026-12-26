# --- Desktop components -----------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


COMPONENT_UNITS = {
    "xdg-desktop-portal.service": "sandboxed and Flatpak applications get no file chooser, screen sharing or link "
                                  "opening",
    "xdg-desktop-portal-gnome.service": "screenshots, screen sharing and file choosers through the GNOME backend fail",
    "xdg-desktop-portal-gtk.service": "file choosers and settings through the GTK backend fail",
    "pipewire.service": "no sound, camera or screen sharing",
    "pipewire-pulse.service": "applications that use PulseAudio have no sound",
    "wireplumber.service": "no audio or video devices appear: no sound and no camera",
    "pulseaudio.service": "",
}
SOUND_UNITS = ("pipewire.service", "pipewire-pulse.service", "wireplumber.service")
PORTAL_FAILURE = re.compile(r"(?i)no skeleton|failed to (?:create|load|start|register)\b.*(?:implementation|backend|"
                            r"portal)|backend .*(?:failed|not found|timed out)|could not find .*backend|"
                            r"Timeout was reached")
EXTENSION_ERROR = re.compile(r"(?:Extension|Error loading extension|Could not load extension) ([\w.+-]+@[\w.+-]+)")
DCONF_FAILURE = re.compile(r"(?i)dconf.*(?:failed to commit|unable to (?:open|create|write)|permission denied|"
                           r"could not (?:open|write))")
GPU_ERROR = re.compile(r"(?i)\b(i915|xe|amdgpu|radeon|nouveau|nvidia(?:-modeset)?)\b.*(?:\*ERROR\*|GPU hang|hang on|"
                       r"ring \S+ timeout|timed out|failed|reset)")
RESUMED = re.compile(r"PM: (?:suspend|hibernation) exit|System returned from sleep|PM: resume\b")
SLEEP_FAILED = re.compile(r"(?i)Failed to put system to sleep|PM: Some devices failed to (?:suspend|resume)|"
                          r"Freezing (?:of tasks|user space processes) failed|PM: (?:suspend|hibernation) .*failed|"
                          r"error during resume")
SHELL_PROGRAMS = ("gnome-shell", "mutter", "Xwayland")
RESUME_WINDOW = 120e6


def desktop_components(machine):
    """Desktop pieces that fail on their own while login works: portals, sound, Shell extensions, settings storage
    and policy, autostart entries, and what follows a resume from sleep."""
    section(f"Desktop components ({machine.user})")
    environment = proxy_values_env(machine) if machine.reach else {}
    desktops = [part.lower() for part in (environment.get("XDG_CURRENT_DESKTOP") or "").split(":") if part]
    flags = machine.user_flags() if machine.reach else None
    found = None
    if not flags:
        say("unchecked", f"portal and sound services of {machine.user}: their user manager needs --sudo")
    else:
        found = show_units(flags, list(COMPONENT_UNITS), ["Id", "LoadState", "ActiveState", "SubState", "Result"],
                           "portal and sound services")
    log = machine.user_log() if machine.target else []
    if found:
        sound(found, log)
    if machine.target:
        portals(machine, environment, desktops, found or {}, log)
        shell_extensions(machine, environment, log)
        dconf_health(machine, environment, log)
        autostart(machine, environment, desktops)
    if machine.sees_system_journal():
        resumes(machine)
    else:
        say("unchecked", "resume from sleep: " + machine.journal_hint())


def installed_units(found):
    return {name: props for name, props in found.items() if props.get("LoadState") not in (None, "", "not-found")}


def running(props):
    return (props or {}).get("ActiveState") in ("active", "activating", "reloading")


def sound(found, log):
    """PipeWire with its PulseAudio server and session manager. Failed units are counted under Services; here they
    are only explained."""
    units = installed_units(found)
    for name, props in units.items():
        if props.get("ActiveState") == "failed" and COMPONENT_UNITS[name]:
            say("info", f"{name} has failed (see Services): {COMPONENT_UNITS[name]}")
    if running(units.get("pipewire.service")) and "wireplumber.service" in units \
            and not running(units["wireplumber.service"]) and units["wireplumber.service"].get("ActiveState") != "failed":
        say("warning", "PipeWire runs without its session manager WirePlumber, so no audio or video devices appear; "
                       "run: systemctl --user start wireplumber.service",
                           next_step="systemctl --user status wireplumber.service")
    if running(units.get("pulseaudio.service")) and running(units.get("pipewire-pulse.service")):
        say("warning", "PulseAudio and pipewire-pulse are both running and compete for the sound server, so sound "
                       "works in some applications only; Ubuntu uses pipewire-pulse; run: systemctl --user mask "
                       "pulseaudio.service pulseaudio.socket", next_step="pactl info")
    present = [name for name in SOUND_UNITS if name in units]
    errors = [e for e in log if (e.get("_SYSTEMD_USER_UNIT") in present or e.get("SYSLOG_IDENTIFIER") in
                                 ("pipewire", "pipewire-pulse", "wireplumber")) and int(e.get("PRIORITY", "6")) <= 3]
    if errors:
        say("info", f"sound services logged {plural(len(errors), 'error')} this boot, last: "
                    f"{clean(errors[-1]['MESSAGE'], 160)}")
    if present and all(running(units[name]) for name in present):
        say("ok", "sound and screen sharing: " + ", ".join(name.rsplit(".", 1)[0] for name in present) + " running")
    elif present and not any(running(units[name]) or units[name].get("ActiveState") == "failed" for name in present):
        say("info", "PipeWire is not running; it starts with the first application that uses sound")


def portals(machine, environment, desktops, found, log):
    """Which portal backend serves the session: the portals.conf that applies to the desktop, the backends it
    names, and the backend failures xdg-desktop-portal logged."""
    if not executable(machine, "/usr/libexec/xdg-desktop-portal"):
        return
    config_dirs, data_dirs = portal_directories(machine, environment)
    backends = installed_backends(machine, environment, data_dirs)
    if not backends:
        say("warning", "xdg-desktop-portal is installed without any backend, so sandboxed applications get no file "
                       "chooser or screen sharing (Ubuntu's are xdg-desktop-portal-gnome and -gtk)",
            next_step="apt policy xdg-desktop-portal-gnome xdg-desktop-portal-gtk")
        return
    if not desktops:
        say("info", f"portals: no desktop name for {machine.user} (no graphical session), so which backend applies is "
                    "not checked; installed: " + ", ".join(backends))
    else:
        config = None
        for directory in config_dirs:
            for name in [f"{desktop}-portals.conf" for desktop in desktops] + ["portals.conf"]:
                text = machine.read(f"{directory}/{name}".lstrip("/"))
                if text is not None:
                    config = (f"{directory}/{name}", text)
                    break
            if config:
                break
        if config:
            preferred = re.split(r"^\[preferred\]\s*$", config[1], flags=re.M)
            choices = dict(re.findall(r"^([\w.-]+)\s*=\s*(.*)$", preferred[1].split("\n[")[0], re.M)) \
                if len(preferred) > 1 else {}
            unusable, disabled = portal_routes(choices, backends)
            for key, reasons in unusable:
                say("warning", f"portal configuration {config[0]}: {key} has no usable backend ({'; '.join(reasons)}), "
                               "so that portal fails", next_step="journalctl --user -b -u xdg-desktop-portal.service")
            if disabled:
                say("info", f"portals switched off on purpose by {config[0]} (none): {', '.join(disabled)}")
            if not unusable:
                say("ok", f"portals for {':'.join(desktops)}: {config[0]} chooses "
                    + (choices.get("default") or "per interface") + " by default, and each interface it routes "
                    f"explicitly has an installed backend that declares it (installed: {', '.join(backends)})")
        elif any(set(desktops) & used_in(text) for text in backends.values()):
            say("ok", f"portals for {':'.join(desktops)}: chosen by the backends' UseIn (no portals.conf)")
        else:
            say("warning", f"no portal backend is configured for desktop {':'.join(desktops)} (no portals.conf, no "
                           "matching UseIn), so sandboxed applications get no file chooser or screen sharing",
                next_step="ls /usr/share/xdg-desktop-portal/portals")
    failures = [e for e in log if ((e.get("_SYSTEMD_USER_UNIT") or "").startswith("xdg-desktop-portal")
                                   or (e.get("SYSLOG_IDENTIFIER") or "").startswith("xdg-desktop-por"))
                and PORTAL_FAILURE.search(e["MESSAGE"])]
    if failures:
        incident(f"xdg-desktop-portal reported {plural(len(failures), 'backend failure')} this boot, last at "
                       f"{when(failures[-1])}: {clean(failures[-1]['MESSAGE'], 160)}; see: journalctl --user -b "
                       "-u 'xdg-desktop-portal*'")


def portal_directories(machine, environment):
    """Where portals.conf is looked for, highest precedence first, and the data directories, as the portals.conf
    documentation orders them: config home, XDG_CONFIG_DIRS, /etc, data home, XDG_DATA_DIRS, /usr/share."""
    home = machine.target["home"].rstrip("/")
    data_home = (environment.get("XDG_DATA_HOME") or f"{home}/.local/share").rstrip("/")
    config_dirs = [d for d in (environment.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":") if d]
    data_dirs = [d for d in (environment.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if d]
    searched = [config_home(machine, environment)] + config_dirs + ["/etc", data_home] + data_dirs + ["/usr/share"]
    return (list(dict.fromkeys(f"{d.rstrip('/')}/xdg-desktop-portal" for d in searched)),
            list(dict.fromkeys(d.rstrip("/") for d in data_dirs + ["/usr/share"])))


def installed_backends(machine, environment, data_dirs):
    """Backend name to its .portal text: from XDG_DESKTOP_PORTAL_DIR when set, else the data directories (the
    first file of a name wins)."""
    directories = [environment["XDG_DESKTOP_PORTAL_DIR"]] if environment.get("XDG_DESKTOP_PORTAL_DIR") else \
        [f"{d}/xdg-desktop-portal/portals" for d in data_dirs]
    backends = {}
    for directory in directories:
        for entry in sorted(glob.glob(str(machine.path(directory.lstrip("/")) / "*.portal"))):
            backends.setdefault(Path(entry).stem, Path(entry).read_text(errors="replace"))
    return backends


def interfaces(text):
    matched = re.search(r"^Interfaces=(.*)$", text, re.M)
    return {name.strip() for name in matched.group(1).split(";") if name.strip()} if matched else set()


def portal_routes(choices, backends):
    """Evaluate portals.conf [preferred]: each explicitly routed interface takes the first listed backend that is
    installed and declares it ("*" any that does, "none" none on purpose). The default list is only checked for an
    installed backend, since which interfaces it must serve depends on the caller. Returns (unusable, disabled)."""
    unusable, disabled = [], []
    for key, value in choices.items():
        names = [name.strip() for name in value.split(";") if name.strip()]
        if not names:
            continue
        if key == "default":
            if not any(name in ("*", "none") or name in backends for name in names):
                unusable.append((key, [f"{name} is not installed" for name in names]))
            continue
        if not key.startswith("org.freedesktop.impl.portal."):
            continue
        reasons = []
        for name in names:
            if name == "none":
                disabled.append(key)
                break
            if name == "*":
                if any(key in interfaces(text) for text in backends.values()):
                    break
                reasons.append("no installed backend declares it")
            elif name not in backends:
                reasons.append(f"{name} is not installed")
            elif key not in interfaces(backends[name]):
                reasons.append(f"{name} does not implement it")
            else:
                break
        else:
            unusable.append((key, reasons))
    return unusable, disabled


def used_in(text):
    """The desktops a backend's .portal file says it serves (the pre-portals.conf way of choosing)."""
    matched = re.search(r"^UseIn=(.*)$", text, re.M)
    return {name.strip().lower() for name in matched.group(1).split(";") if name.strip()} if matched else set()


def shell_major(machine):
    result = run(["gnome-shell", "--version"], timeout=10)
    matched = re.search(r"(\d+)\.", result.stdout) if result and result.returncode == 0 else None
    return matched.group(1) if matched else None


def shell_extensions(machine, environment, log):
    """Enabled Shell extensions: missing, not declared for the running Shell (the Shell skips them after an
    upgrade), or logging errors this boot."""
    if not executable(machine, "/usr/bin/gnome-shell"):
        return
    settings = gsettings(machine, "org.gnome.shell")
    if settings is None:
        say("unchecked", f"Shell extensions of {machine.user}: their settings cannot be read (gsettings missing, or "
                         "the account is out of reach without --sudo)")
        return
    if settings.get("disable-user-extensions") is True:
        say("info", "user extensions are turned off (org.gnome.shell disable-user-extensions)")
        return
    enabled = [uuid for uuid in settings.get("enabled-extensions") or [] if isinstance(uuid, str)]
    data = (environment.get("XDG_DATA_HOME") or f"{machine.target['home'].rstrip('/')}/.local/share").rstrip("/")
    version = shell_major(machine)
    validate = settings.get("disable-extension-version-validation") is not True
    missing, outdated = [], []
    for uuid in enabled:
        meta = next((machine.read(f"{directory}/gnome-shell/extensions/{uuid}/metadata.json".lstrip("/"))
                     for directory in (data, "/usr/local/share", "/usr/share")
                     if machine.path(f"{directory}/gnome-shell/extensions/{uuid}/metadata.json".lstrip("/")).exists()),
                    None)
        if meta is None:
            missing.append(uuid)
            continue
        try:
            declared = [str(value).split(".")[0] for value in json.loads(meta).get("shell-version", [])]
        except (ValueError, AttributeError):
            declared = []
        if version and validate and version not in declared:
            outdated.append(f"{uuid} (declares {', '.join(declared) or 'none'})")
    if missing:
        say("info", f"{plural(len(missing), 'enabled extension')} not installed: {', '.join(missing)}")
    if outdated:
        say("warning", f"{plural(len(outdated), 'enabled extension')} not declared for GNOME Shell {version}, so the "
                       f"Shell skips {'it' if len(outdated) == 1 else 'them'}: {'; '.join(outdated)}; update them or "
                       "run: gnome-extensions disable UUID", next_step="gnome-extensions list --enabled --details")
    errors = {}
    for entry in log:
        if (entry.get("SYSLOG_IDENTIFIER") or entry.get("_COMM")) != "gnome-shell":
            continue
        matched = EXTENSION_ERROR.search(entry["MESSAGE"])
        if matched:
            errors.setdefault(matched.group(1), []).append(entry)
    for uuid, entries in sorted(errors.items()):
        incident(f"Shell extension {uuid} logged {plural(len(entries), 'error')} this boot, last: "
                       f"{clean(entries[-1]['MESSAGE'], 160)}; to rule it out: gnome-extensions disable {uuid}")
    if enabled and not (missing or outdated or errors):
        say("ok", f"{plural(len(enabled), 'enabled Shell extension')} installed"
            + (f", declared for GNOME Shell {version}" if version and validate else "") + ", no errors this boot")


def dconf_health(machine, environment, log):
    """Whether settings can be saved, and the system policy that locks them or has not been compiled."""
    directory = f"{config_home(machine, environment)}/dconf"
    path = machine.path(directory.lstrip("/"))
    try:
        st = path.stat()
    except OSError:
        st = None
    if st and st.st_uid != machine.uid:
        say("warning", f"{directory} is owned by {owner_label(st.st_uid)}, not {machine.user}: settings changes are "
                       f"lost at logout ; run: sudo chown -R {machine.user} {directory}")
    elif st:
        blocked = inspector.access_check(machine.root, path, st, identity(machine), 7)
        if blocked and blocked[0] == "warning":
            say("warning", f"{machine.user} cannot write {directory}: settings changes are lost at logout",
                next_step=f"ls -ld {directory}")
    failures = [e for e in log if DCONF_FAILURE.search(e["MESSAGE"])]
    if failures:
        incident(f"settings failed to save {plural(len(failures), 'time')} this boot, last at "
                       f"{when(failures[-1])}: {clean(failures[-1]['MESSAGE'], 160)}",
                           next_step="journalctl --user -b --grep dconf")
    chosen = environment.get("DCONF_PROFILE") or "user"
    profile = machine.read(chosen.lstrip("/") if chosen.startswith("/") else f"etc/dconf/profile/{chosen}") or ""
    for name in re.findall(r"^system-db:(\S+)", profile, re.M):
        keyfiles, compiled = machine.path(f"etc/dconf/db/{name}.d"), machine.path(f"etc/dconf/db/{name}")
        sources = [entry for entry in keyfiles.rglob("*") if entry.is_file()] if keyfiles.is_dir() else []
        if sources and (not compiled.exists()
                        or max(entry.stat().st_mtime for entry in sources) > compiled.stat().st_mtime):
            say("warning", f"dconf policy {name}: /etc/dconf/db/{name}.d changed after it was compiled, so its "
                           "defaults and locks are not in effect; run: sudo dconf update")
        locks = [line.strip() for entry in sorted((keyfiles / "locks").glob("*")) if entry.is_file()
                 for line in entry.read_text(errors="replace").splitlines() if line.strip().startswith("/")]
        if locks:
            say("info", f"{plural(len(locks), 'setting')} locked by system policy {name} (e.g. {locks[0]}); users "
                        "cannot change them")


def autostart(machine, environment, desktops):
    """Login autostart entries that apply to this desktop and point to a program that is not installed. An
    entry whose TryExec is missing is skipped by design, so it is not reported."""
    user_directory = f"{config_home(machine, environment)}/autostart"
    entries = {}
    for scope, directory in (("system", "/etc/xdg/autostart"), ("user", user_directory)):
        for entry in sorted(glob.glob(str(machine.path(directory.lstrip("/")) / "*.desktop"))):
            entries[Path(entry).name] = (scope, Path(entry))
    problems = []
    for name, (scope, path) in sorted(entries.items()):
        try:
            text = path.read_text(errors="replace")
        except OSError:
            problems.append((scope, name, f"{machine.user} cannot read it"))
            continue
        main = re.search(r"^\[Desktop Entry\][^\n]*\n(.*?)(?=^\[|\Z)", text, re.M | re.S)
        fields = dict(re.findall(r"^([A-Za-z0-9-]+)=(.*)$", main.group(1) if main else text, re.M))
        if fields.get("Hidden", "").lower() == "true" or fields.get("X-GNOME-Autostart-enabled", "").lower() == "false":
            continue
        only = {d.lower() for d in fields.get("OnlyShowIn", "").split(";") if d}
        hidden_in = {d.lower() for d in fields.get("NotShowIn", "").split(";") if d}
        # Without a desktop name an OnlyShowIn entry may not apply, so it is left out rather than guessed.
        if (only and not only & set(desktops)) or hidden_in & set(desktops):
            continue
        if fields.get("TryExec") and not executable(machine, fields["TryExec"]):
            continue
        try:
            words = shlex.split(fields.get("Exec", ""))
        except ValueError:
            words = fields.get("Exec", "").split()
        while words and (words[0] == "env" or re.match(r"^\w+=", words[0])):
            words.pop(0)
        if not words:
            problems.append((scope, name, "it has no Exec line"))
        elif not executable(machine, words[0]):
            problems.append((scope, name, f"its program {words[0]} is missing"))
    for scope, name, why in problems:
        say("warning", f"autostart entry {name} ({scope}): {why}, so it fails at every login"
            + (f"; if it is no longer wanted, run: rm {user_directory}/{name}" if scope == "user" else ""),
                next_step=f"cat {path}")
    if entries and not problems:
        count = len(entries)
        say("ok", f"{count} autostart entr{'y' if count == 1 else 'ies'} checked: each one that applies points to an installed "
                  "program")


def resumes(machine):
    """Resumes from sleep this boot, and what went wrong right after them: graphics driver errors, Shell crashes
    and failed unlocks within two minutes are correlated, not proven, causes of a broken desktop after resume."""
    entries = machine.journal("_TRANSPORT=kernel", "+", "SYSLOG_IDENTIFIER=systemd-sleep") or []
    failed = [e for e in entries if SLEEP_FAILED.search(e["MESSAGE"])]
    if failed:
        incident(f"suspend or resume failed {plural(len(failed), 'time')} this boot, last at {when(failed[-1])}: "
                       f"{clean(kernel_text(failed[-1]), 160)}", next_step="journalctl -b -t systemd-sleep")
    times = []
    for entry in entries:
        if RESUMED.search(entry["MESSAGE"]) and (not times or monotonic(entry) - times[-1] > 30e6):
            times.append(monotonic(entry))
    if not times:
        if not failed:
            say("info", "the machine did not resume from sleep this boot")
        return
    uid = str(machine.uid)
    gpu = [e for e in entries if e.get("_TRANSPORT") == "kernel" and int(e.get("PRIORITY", "6")) <= 4
           and GPU_ERROR.search(kernel_text(e))]
    crashes = [e for e in machine.journal("MESSAGE_ID=" + COREDUMP) or []
               if e.get("COREDUMP_UID") == uid and (e.get("COREDUMP_COMM") or "") in SHELL_PROGRAMS]
    unlocks = []
    for entry in machine.journal("SYSLOG_FACILITY=10", "SYSLOG_FACILITY=4") or []:
        denied = AUTH_FAILURE.search(entry["MESSAGE"])
        if denied and denied.group(1) in GRAPHICAL_PATHS \
                and re.search(rf"\buser[= ]{re.escape(machine.user)}\b", entry["MESSAGE"]):
            unlocks.append(entry)

    def followed(events):
        return [t for t in times if any(t <= monotonic(e) <= t + RESUME_WINDOW for e in events)]
    after_gpu, after_crash, after_unlock = followed(gpu), followed(crashes), followed(unlocks)
    say("info", f"{plural(len(times), 'resume')} from sleep this boot")
    if after_gpu:
        first = next(e for e in gpu if any(t <= monotonic(e) <= t + RESUME_WINDOW for t in after_gpu))
        incident(f"after {len(after_gpu)} of them the graphics driver reported errors within two minutes, e.g. "
                       f"{clean(kernel_text(first), 160)}; a black, frozen or garbled screen after resume likely "
                       "comes from this (hypothesis); see: journalctl -b -k -p warning")
    if after_crash:
        incident(f"{machine.user}'s Shell crashed within two minutes after {plural(len(after_crash), 'resume')}"
            + (", together with graphics errors: the driver is the likely cause (hypothesis)"
               if set(after_crash) & set(after_gpu) else "") + "; see: coredumpctl list gnome-shell")
    if after_unlock:
        say("info", f"unlocking failed right after {plural(len(after_unlock), 'resume')} (a mistyped password, or an "
                    "unreachable domain before the network came back)")
    if not (after_gpu or after_crash or failed):
        say("ok", "no graphics errors or Shell crashes followed a resume")
