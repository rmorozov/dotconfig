# --- File indexing ----------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


# (name, miner program, its user unit, bus name, process name prefixes, command to rebuild the index)
INDEXERS = (("LocalSearch", "/usr/libexec/localsearch-3", "localsearch-3.service", "org.freedesktop.LocalSearch3",
             ("localsearch",), "localsearch reset"),
            ("Tracker 3", "/usr/libexec/tracker-miner-fs-3", "tracker-miner-fs-3.service",
             "org.freedesktop.Tracker3.Miner.Files", ("tracker-miner-f", "tracker-extract", "tracker3"),
             "tracker3 reset --filesystem"))
INDEX_SCHEMA = "org.freedesktop.Tracker3.Miner.Files"
MINER_PATH = "/org/freedesktop/Tracker3/Miner/Files"
MINER_INTERFACE = "org.freedesktop.Tracker3.Miner"
# Message kinds are counted, never quoted: the indexer's messages name the files it was working on.
INDEX_RULES = (
    ("database", "warning", "database errors",
     r"(?i)database disk image is malformed|SQLITE_CORRUPT|\bcorrupt|unable to open database|database is locked|"
     r"could not (?:open|create) (?:the )?database",
     "the index database is damaged or unusable, so search misses files; rebuilding it removes only the index: "
     "{reset}"),
    ("watches", "warning", "out of inotify watches",
     r"(?i)inotify (?:watch )?limit|upper limit on inotify watches|max_user_watches|too many open files|"
     r"could not (?:add|set up) (?:a )?monitor",
     "changes in some folders go unnoticed until the next crawl; raise fs.inotify.max_user_watches (sysctl) or "
     "exclude large folders"),
    ("timeout", "warning", "extraction timeouts",
     r"(?i)(?:extract\w*|metadata)\b.*(?:timed? ?out|timeout)|Timeout was reached",
     "those files are indexed by name only"),
    ("crash", "warning", "extractor crashes",
     r"(?i)extract\w*\b.*(?:crash|died|killed|exited|terminated)|Disallowed syscall",
     "the indexer skips a file that crashed the extractor, so repeated crashes mean many such files or a broken "
     "extractor module; see: journalctl --user -b -u {unit}"),
    ("space", "info", "paused for low disk space",
     r"(?i)low disk space|No space left on device",
     "indexing pauses deliberately when the disk is nearly full"),
)
INDEX_PATTERNS = tuple((key, level, title, re.compile(pattern), advice)
                       for key, level, title, pattern, advice in INDEX_RULES)
BUSY_HOURS = 6
# Location tokens printed as they are; any other value is a folder name and only counted.
INDEX_ALIASES = ("$HOME", "&DESKTOP", "&DOCUMENTS", "&DOWNLOAD", "&MUSIC", "&PICTURES", "&PUBLIC_SHARE",
                 "&TEMPLATES", "&VIDEOS")


def check_indexing(machine):
    """The account's file indexer, discovered from what is installed: its settings, whether it runs, what it is
    doing (asked over D-Bus only when it is already running, never started), what it logged, and whether its
    database and the kernel's watch limit let it work. File names never appear: only counts and folder aliases."""
    found = next((entry for entry in INDEXERS if executable(machine, entry[1])), None)
    if not found or not machine.target:
        return
    name, _, unit, bus_name, programs, reset = found
    section(f"File indexing ({name}, for {machine.user})")
    settings = gsettings(machine, INDEX_SCHEMA)
    if index_settings(settings):
        return
    flags = machine.user_flags() if machine.reach else None
    if not flags:
        say("unchecked", f"indexer of {machine.user}: their user manager needs --sudo")
    else:
        units = show_units(flags, [unit], ["Id", "LoadState", "UnitFileState", "ActiveState", "SubState", "Result",
                                           "NRestarts", "ActiveEnterTimestamp"], "indexer")
        if units and miner_unit(unit, units[unit]):
            started = units[unit].get("ActiveEnterTimestamp", "").lstrip("@")
            miner_status(flags, bus_name, int(started) if started.isdigit() else None)
    index_log(machine, unit, programs, reset)
    index_cache(machine, settings or {})
    watches(machine)


def index_settings(settings):
    """Report what the indexer is set to cover; True when it is set to cover nothing, a deliberate choice."""
    if settings is None:
        say("unchecked", f"indexing settings: gsettings could not read {INDEX_SCHEMA}")
        return False
    recursive = [path for path in settings.get("index-recursive-directories") or [] if isinstance(path, str)]
    single = [path for path in settings.get("index-single-directories") or [] if isinstance(path, str)]
    if not recursive and not single:
        say("info", "no folders are set to be indexed: indexing is turned off deliberately, not a fault")
        return True

    def describe(paths):
        aliases = [path for path in paths if path in INDEX_ALIASES]
        others = len(paths) - len(aliases)
        return ", ".join(aliases + ([plural(others, "other folder")] if others else []))
    say("info", f"indexes {describe(recursive) or 'no folder'} with subfolders"
        + (f", and {describe(single)} without" if single else ""))
    ignored, files = settings.get("ignored-directories") or [], settings.get("ignored-files") or []
    say("info", f"exclusions: {plural(len(ignored), 'folder pattern')}, {plural(len(files), 'file pattern')}")
    if settings.get("enable-monitors") is False:
        say("info", "watching for changes is off (enable-monitors): new files are found only by the next crawl")
    if settings.get("crawling-interval") == -2:
        say("info", "crawling is off (crawling-interval -2): only changes seen while running are indexed")
    return False


def miner_unit(unit, props):
    """The indexer's unit state; True when it is running."""
    state, restarts = props.get("ActiveState", ""), int(props.get("NRestarts") or 0)
    hint = f"see: systemctl --user status {unit}"
    if "masked" in (props.get("LoadState"), props.get("UnitFileState")):
        say("info", f"{unit} is masked: indexing is disabled deliberately; search finds only what was indexed before")
    elif props.get("LoadState") in (None, "", "not-found"):
        say("warning", f"{unit} is not known to the user manager although the indexer is installed; {hint}")
    elif state == "failed":
        reason = RESULTS.get(props.get("Result", ""), props.get("Result") or "unknown reason")
        say("warning", f"{unit} has failed ({reason}): new and changed files do not appear in search; {hint}")
    elif restarts >= 3:
        started = props.get("ActiveEnterTimestamp", "").lstrip("@")
        up_for = time.time() - int(started) if started.isdigit() and int(started) else None
        past, recovered, note = restart_outcome(props, up_for)
        say("warning", f"{unit} restarted {plural(restarts, 'time')} this boot: it crashed repeatedly{note}; {hint}",
            past=past, recovered=recovered)
        return props.get("ActiveState") == "active"
    elif running(props):
        return True
    else:
        say("info", f"{unit} is {state or 'not running'}; it starts with the desktop session")
    return False


def miner_status(flags, bus_name, started):
    """Status, progress and pauses from the running miner. One look cannot tell a slow indexer from a stuck
    one, so a long busy spell is reported with how to compare over time, not as a fault."""
    call = ["busctl"] + flags + ["--no-pager", "--auto-start=no", "call", bus_name, MINER_PATH, MINER_INTERFACE]
    status = run(call + ["GetStatus"], timeout=10)
    if status is None:
        say("unchecked", "indexer status: busctl is not installed")
        return
    if status.returncode != 0:
        say("info", f"indexer status: not available over D-Bus ({failure('busctl', status)})")
        return
    quoted = re.search(r'"(.*)"', status.stdout)
    text = quoted.group(1) if quoted else status.stdout.strip()
    progress = run(call + ["GetProgress"], timeout=10)
    value = None
    if progress and progress.returncode == 0 and len(progress.stdout.split()) == 2:
        try:
            value = float(progress.stdout.split()[1])
        except ValueError:
            value = None
    pause = run(call + ["GetPauseDetails"], timeout=10)
    reasons = re.findall(r'"([^"]*)"', pause.stdout) if pause and pause.returncode == 0 else []
    if reasons:
        half = len(reasons) // 2
        say("info", f"indexing is paused by {', '.join(reasons[:half])} ({'; '.join(reasons[half:])}); a pause is "
                    "deliberate, not a fault")
    elif text.lower() == "idle" or (value is not None and value >= 1):
        say("ok", "the indexer is running and idle: everything set to be indexed is indexed")
    else:
        busy = time.time() - started if started else 0
        say("info", f"the indexer is busy: {text}" + (f", {value:.0%} done" if value is not None else "")
            + (f", {busy / 3600:.0f} h after it started; one look cannot tell slow from stuck: run this again later "
               "and compare the progress" if busy > BUSY_HOURS * 3600 else ""))


def index_log(machine, unit, programs, reset):
    """What the indexer and its extractor logged this boot, by kind, with crashes from coredumps."""
    if not machine.reach:
        say("unchecked", f"indexer log of {machine.user}: needs --sudo")
        return
    mine = [e for e in machine.user_log() if e.get("_SYSTEMD_USER_UNIT") == unit
            or (e.get("SYSLOG_IDENTIFIER") or e.get("_COMM") or "").startswith(programs)]
    counts = {}
    for entry in mine:
        for key, _, _, pattern, _ in INDEX_PATTERNS:
            if pattern.search(entry["MESSAGE"]):
                counts[key] = counts.get(key, 0) + 1
                break
    uid = str(machine.uid)
    dumps = [e for e in machine.journal("MESSAGE_ID=" + COREDUMP) or []
             if e.get("COREDUMP_UID") == uid and (e.get("COREDUMP_COMM") or "").startswith(programs)]
    if dumps:
        counts["crash"] = counts.get("crash", 0) + len(dumps)
    for key, level, title, _, advice in INDEX_PATTERNS:
        if counts.get(key):
            say(level, f"indexer: {title} ({counts[key]} this boot); " + advice.format(unit=unit, reset=reset),
                past=True, next_step=f"journalctl --user -b -u {unit}")
    if not counts:
        say("ok", "the indexer logged no database, watch, timeout or crash problems this boot")


def index_cache(machine, settings):
    """The index database: present, owned and writable by the account, and the free space the indexer needs."""
    environment = proxy_values_env(machine) if machine.reach else {}
    cache = (environment.get("XDG_CACHE_HOME") or f"{machine.target['home'].rstrip('/')}/.cache").rstrip("/")
    shown = f"{cache}/tracker3/files"
    path = machine.path(shown.lstrip("/"))
    try:
        st = path.stat()
    except OSError:
        say("info", f"no index database yet at {shown}; it is created when the indexer first runs")
        return
    if st.st_uid != machine.uid:
        say("warning", f"{shown} is owned by {owner_label(st.st_uid)}, not {machine.user}: the indexer cannot update "
                       f"its database ; run: sudo chown -R {machine.user} {cache}/tracker3")
        return
    blocked = inspector.access_check(machine.root, path, st, identity(machine), 7)
    if blocked and blocked[0] == "warning":
        say("warning", f"{machine.user} cannot write {shown}: the indexer cannot update its database",
            next_step=f"ls -ld {shown}")
        return
    size = sum(entry.stat().st_size for entry in path.glob("meta.db*") if entry.is_file())
    say("info", f"index database: {size / 2 ** 20:.0f} MiB in {shown}")
    limit = settings.get("low-disk-space-limit")
    if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 0:
        try:
            fs = os.statvfs(path)
        except OSError:
            return
        free = fs.f_bavail * 100 / fs.f_blocks if fs.f_blocks else 100
        if free < limit:
            say("info", f"the indexer pauses below {limit}% free space and {shown} has {free:.1f}% free, so indexing "
                        "is paused deliberately until space is freed")


def watches(machine):
    """inotify watches held by the account's processes against the per-user limit; the indexer and editors stop
    seeing changes when it runs out."""
    maximum = (machine.read("proc/sys/fs/inotify/max_user_watches") or "").strip()
    if not maximum.isdigit() or not machine.reach:
        return
    # A descriptor duplicated or inherited across fork shows the same instance's watches again, and nothing here
    # tells shared instances apart, so the total is an upper bound; the largest single instance is a sure minimum.
    used, largest = 0, 0
    for status in machine.path("proc").glob("[0-9]*/status"):
        try:
            matched = re.search(r"^Uid:\s+(\d+)", status.read_text(errors="replace"), re.M)
            if not matched or int(matched.group(1)) != machine.uid:
                continue
            for fd in (status.parent / "fd").iterdir():
                if os.readlink(fd) == "anon_inode:inotify":
                    info = (status.parent / "fdinfo" / fd.name).read_text(errors="replace")
                    count = sum(1 for line in info.splitlines() if line.startswith("inotify wd:"))
                    used, largest = used + count, max(largest, count)
        except OSError:
            continue
    limit = int(maximum)
    span = f"{largest} of {limit}" if used == largest else f"between {largest} and {used} of {limit}"
    if largest >= limit * 0.9:
        say("warning", f"{machine.user}'s programs hold at least {largest} of {limit} inotify watches: the indexer and "
                       "editors stop seeing changes; raise fs.inotify.max_user_watches (sysctl) or close what watches "
                       "most", next_step="inotify-info (apt install inotify-info)")
    elif used >= limit * 0.9:
        say("info", f"inotify watches of {machine.user}'s programs: {span} (descriptors shared between processes "
                    "count once per process), so they may be near the limit; see whether changes go unnoticed")
    else:
        say("info", f"inotify watches: {span} in use by {machine.user}'s programs")
