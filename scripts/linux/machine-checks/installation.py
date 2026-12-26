# --- Installation ----------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


CHEZMOI_PREFIXES = ("private_", "readonly_", "empty_", "executable_", "symlink_", "exact_", "create_", "modify_",
                    "encrypted_", "literal_")


def managed_targets():
    """Home-relative paths of the files this repository manages, from chezmoi source names."""
    repo = Path(__file__).resolve().parents[2]
    source = repo / ((repo / ".chezmoiroot").read_text().strip() if (repo / ".chezmoiroot").exists() else "")
    targets = []
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if not path.is_file() or any(part.startswith(".chezmoi") for part in relative.parts):
            continue
        parts = []
        for part in relative.parts:
            changed = True
            while changed:
                changed = False
                for prefix in CHEZMOI_PREFIXES:
                    if part.startswith(prefix):
                        part, changed = part[len(prefix):], True
            if part.startswith("dot_"):
                part = "." + part[4:]
            parts.append(part[:-5] if part.endswith(".tmpl") else part)
        targets.append(Path(*parts))
    return targets


def check_installation(machine):
    if not machine.target:
        return
    section(f"Installation ({machine.user})")
    if not machine.reach:
        say("unchecked", f"{machine.user}'s files need --sudo")
        return
    home, uid, who = home_path(machine), machine.uid, identity(machine)
    if not home.is_dir():
        return
    missing, foreign = [], []
    for relative in managed_targets():
        path = home / relative
        if not os.path.lexists(path):
            missing.append(str(relative))
            continue
        if path.is_symlink() and not path.exists():
            say("warning", f"~/{relative} is a broken symlink", next_step=f"ls -l ~/{relative}")
            continue
        st = path.lstat()
        if st.st_uid != uid:
            foreign.append((str(relative), st.st_uid))
        parent = path.parent
        if parent != home and parent.stat().st_uid != uid:
            foreign.append((str(relative.parent) + "/", parent.stat().st_uid))
        blocked = inspector.access_check(machine.root, parent, parent.stat(), who, 3)
        if blocked and blocked[0] == "warning":
            say("warning", f"{machine.user} cannot replace ~/{relative}: its directory is not writable for them, so "
                           "dotconfig apply fails", next_step=f"namei -l ~/{relative}")
    for relative, owner in sorted(set(foreign)):
        say("warning", f"~/{relative} is owned by {owner_label(owner)}, not "
                       f"{machine.user}; updates as {machine.user} cannot replace it; run: sudo chown "
                       f"{machine.user} ~/{relative}")
    if missing:
        say("info", f"{plural(len(missing), 'managed file')} not applied yet: {', '.join(missing[:5])}"
            + (" ..." if len(missing) > 5 else "") + "; see: dotconfig status")
    elif not foreign:
        say("ok", f"all {len(managed_targets())} managed files exist and belong to {machine.user}")
    for directory in (".local/bin", ".config/dotconfig", ".config/zsh"):
        for path in sorted((home / directory).glob("*")) if (home / directory).is_dir() else []:
            if path.is_symlink() and not path.exists():
                say("warning", f"~/{directory}/{path.name} is a broken symlink",
                    next_step=f"ls -l ~/{directory}/{path.name}")
    private = [home / ".zshrc.local"] + sorted(home.glob(".zshrc.*.local")) + \
        sorted((home / ".config/dotconfig").glob("*.local"))
    for path in private:
        if path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077:
            say("warning", f"~/{path.relative_to(home)} is readable or writable by other users; run: "
                           f"chmod 600 ~/{path.relative_to(home)}")
    repository(machine, home)
    completions(machine, home)


def chezmoi_configs(home):
    """chezmoi's own configuration files, not backups or editor copies beside them."""
    return [path for path in sorted((home / ".config/chezmoi").glob("chezmoi.*"))
            if path.suffix in (".toml", ".yaml", ".yml", ".json", ".jsonc")]


def checkout(machine, home):
    """The account's own dotconfig checkout and where that came from: the source directory its installed
    dotconfig command was rendered with, else chezmoi's sourceDir setting, else chezmoi's default. The same
    lookup runs on a fixture root and on the real machine."""
    candidates = []
    command = home / ".local/bin/dotconfig"
    try:
        matched = re.search(r"^SOURCE_DIR=(.+)$", command.read_text(errors="replace"), re.M)
        if matched:
            candidates.append((shlex.split(matched.group(1))[0], "~/.local/bin/dotconfig"))
    except (OSError, ValueError, IndexError):
        pass
    for config in chezmoi_configs(home):
        try:
            matched = re.search(r"""^\s*"?sourceDir"?\s*[=:]\s*["']?([^"'\n,]+)""", config.read_text(errors="replace"), re.M)
        except OSError:
            continue
        if matched:
            candidates.append((matched.group(1).strip(), f"~/.config/chezmoi/{config.name}"))
    candidates.append((machine.target["home"].rstrip("/") + "/.local/share/chezmoi", "the chezmoi default"))
    for value, source in candidates:
        if value.startswith("~/"):
            value = machine.target["home"].rstrip("/") + value[1:]
        if not value.startswith("/"):
            continue
        path = machine.path(value.lstrip("/"))
        # The source directory can sit below the repository root (.chezmoiroot).
        for repo in [path] + list(path.parents):
            if repo == machine.root or machine.root not in repo.parents:
                break
            if (repo / ".git").exists():
                return repo, source
    return None, None


def repository(machine, home):
    """Files in the dotconfig checkout that the account cannot rewrite, usually left by a sudo git command."""
    repo, source = checkout(machine, home)
    if repo is None:
        say("info", f"no dotconfig checkout found for {machine.user}")
        return
    say("info", f"dotconfig checkout: {inspector.shown(machine.root, repo)} (from {source})")
    if not (repo / ".git").is_dir():
        return
    foreign, examples = 0, []
    for count, path in enumerate((repo / ".git").rglob("*")):
        if count > 50000:
            break
        try:
            owner = path.lstat().st_uid
        except OSError:
            continue
        if owner != machine.uid:
            foreign += 1
            if len(examples) < 2:
                examples.append(str(path.relative_to(repo)))
    if foreign:
        say("warning", f"{plural(foreign, 'file')} in the dotconfig repository {'belongs' if foreign == 1 else 'belong'} to another account (often after "
                       f"sudo git); git pull as {machine.user} fails on them, e.g. {', '.join(examples)}",
            next_step=f"find {repo} ! -user {machine.user}")


def completions(machine, home):
    """compaudit judges ownership against the account that runs it, so it runs as the target, never as root."""
    omz = home / ".oh-my-zsh"
    if not omz.is_dir():
        return
    script = Path(__file__).resolve().parents[1] / "check-zsh-completions.sh"
    command = ["bash", str(script), str(omz)]
    if machine.privileged and machine.uid != 0 and machine.root == Path("/"):
        command = ["runuser", "-u", machine.user, "--", "env", f"HOME={machine.target['home']}"] + command
    elif machine.privileged and machine.root == Path("/"):
        return
    result = run(command, timeout=60)
    if result is None:
        say("unchecked", "Zsh completion permissions: bash or runuser is not installed")
    elif result.returncode == 0:
        say("ok", "Zsh completion directories pass compaudit")
    elif "Zsh completion audit failed" in result.stderr:
        paths = [line for line in result.stderr.splitlines() if line.startswith("/")]
        say("warning", f"Zsh completion audit failed for {plural(len(paths), 'path')}"
            + (f", e.g. {paths[0]}" if paths else "") + "; Zsh then asks before loading completions",
            next_step="zsh -ic compaudit")
    else:
        say("failed", "Zsh completion audit: " + failure("check-zsh-completions.sh", result))
