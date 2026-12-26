#!/usr/bin/env python3
"""Connect the defaults in ~/.config/dotconfig to the user's own Git, tmux, SSH and Claude Code files.

The user's files stay theirs: dotconfig adds one include and never edits it or anything else afterwards. The include
goes where the tool lets the user's own settings win: first where the last value counts, last where the first does.
"""

import argparse
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

NOTE = "dotconfig defaults; settings {where} this block win"


def first_existing(*paths):
    """The file a tool reads first among those that exist, else the first choice."""
    return next((path for path in paths if os.path.lexists(path)), paths[0])


def config_home():
    value = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(value) if value.startswith("/") else Path.home() / ".config"


def git_included(text):
    """Whether a plain [include] section names the defaults; one under [includeIf ...] applies only sometimes."""
    section = ""
    for line in text.splitlines():
        header = re.match(r"\s*\[([^\]]*)\]", line)
        if header:
            section, line = header.group(1).strip().lower(), line[header.end():]
        if section == "include" and re.match(r"\s*path\s*=.*\.config/dotconfig/gitconfig\b", line, re.I):
            return True
    return False


def git_file():
    if os.environ.get("GIT_CONFIG_GLOBAL"):
        return Path(os.environ["GIT_CONFIG_GLOBAL"])
    # Git reads the XDG file before ~/.gitconfig, so an include in ~/.gitconfig would override it.
    xdg, home = config_home() / "git/config", Path.home() / ".gitconfig"
    if os.path.lexists(xdg) and not (home.is_file() and git_included(read(home))):
        return xdg
    return home


def git_overridden(path):
    """An include in ~/.gitconfig is read after an XDG file that was created later, so it beats that file."""
    xdg = config_home() / "git/config"
    return path == Path.home() / ".gitconfig" and os.path.lexists(xdg)


def tmux_file():
    return first_existing(Path.home() / ".tmux.conf", config_home() / "tmux/tmux.conf")


def ssh_file():
    return Path.home() / ".ssh/config"


def claude_file():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "CLAUDE.md"


def matcher(pattern):
    return lambda text: re.search(pattern, text, re.M | re.I) is not None


# name: (user's file, include block, test for an active include, whether the block goes first, defaults file)
TOOLS = {
    "git": (git_file, f"# {NOTE.format(where='below')}\n[include]\n\tpath = ~/.config/dotconfig/gitconfig\n",
            git_included, True, "gitconfig"),
    "tmux": (tmux_file, f"# {NOTE.format(where='below')}\nsource-file -q ~/.config/dotconfig/tmux.conf\n",
             matcher(r"^\s*source(?:-file)?\s.*\.config/dotconfig/tmux\.conf\b"), True, "tmux.conf"),
    # "Match all" ends the Host block above, which would otherwise limit the include to its hosts.
    "ssh": (ssh_file, f"# {NOTE.format(where='above')}\nMatch all\n    Include ~/.config/dotconfig/ssh_config\n",
            matcher(r"^\s*Include[\s=].*\.config/dotconfig/ssh_config\b"), False, "ssh_config"),
    "claude": (claude_file, "@~/.config/dotconfig/claude.md\n",
               matcher(r"^[^`]*@\S*\.config/dotconfig/claude\.md\b"), True, "claude.md"),
}


def shown(path):
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


def read(path):
    """The file's text, or None when it does not exist. Bytes that are not UTF-8 survive the round trip."""
    if not os.path.lexists(path):
        return None
    if not path.exists():
        raise ValueError(f"{shown(path)} is a broken symlink")
    if not path.is_file():
        raise ValueError(f"{shown(path)} is not a regular file")
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as source:
        return source.read()


def connected(name, path, text):
    """How the include stands in the user's file, or None when it is not there."""
    if not TOOLS[name][2](text or ""):
        return None
    defaults = Path.home() / ".config/dotconfig" / TOOLS[name][4]
    if not defaults.is_file():
        return f"connected in {shown(path)}, but {shown(defaults)} is missing; run: dotconfig apply"
    if name == "git" and git_overridden(path):
        return (f"connected in {shown(path)}, which overrides {shown(config_home() / 'git/config')}; delete the block "
                "there and run: dotconfig includes add git")
    return f"connected in {shown(path)}"


def write(path, text):
    """Replace the file in one step. A symlink stays a symlink: the file it points to is replaced."""
    target = path.resolve()
    if not target.parent.is_dir():
        target.parent.mkdir(parents=True, mode=0o700)
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o600
    if target.exists() and not os.access(target, os.W_OK):
        raise ValueError(f"{shown(path)} is not writable")
    descriptor, temporary = tempfile.mkstemp(prefix=".dotconfig-include-", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", errors="surrogateescape", newline="") as output:
            output.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def add(name):
    locate, block, _, first, _ = TOOLS[name]
    path = locate()
    text = read(path)
    state = connected(name, path, text)
    if state:
        print(f"{name}: already {state}")
        return
    if not text:
        result = block
    elif first:
        # Git accepts a byte order mark only as the very first character.
        mark = "\ufeff" if text.startswith("\ufeff") else ""
        result = mark + block + "\n" + text[len(mark):]
    else:
        result = text + ("" if text.endswith("\n") else "\n") + "\n" + block
    write(path, result)
    print(f"{name}: {'created' if text is None else 'added the include to'} {shown(path)}")


def status(name):
    path = TOOLS[name][0]()
    text = read(path)
    state = connected(name, path, text)
    if state:
        print(f"{name}: {state}")
    else:
        print(f"{name}: not connected ({shown(path)}{'' if text is not None else ' does not exist'}); "
              f"run: dotconfig includes add {name}")


def main():
    parser = argparse.ArgumentParser(prog="dotconfig includes", description="Connect the managed Git, tmux, SSH and "
                                     "Claude Code defaults to your own configuration files.")
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("status", help="show which defaults are connected (default)")
    adding = actions.add_parser("add", help="add the include to your own files; everything else in them is kept")
    adding.add_argument("tools", nargs="+", choices=[*TOOLS, "all"], metavar="{" + ",".join([*TOOLS, "all"]) + "}")
    arguments = parser.parse_args()
    names, action = list(TOOLS), status
    if arguments.action == "add":
        # Replacing a file as root would hand it to root and lock its owner out.
        if os.geteuid() == 0 and Path.home().stat().st_uid != 0:
            print(f"{Path.home()} belongs to another user; run this as that user, without sudo", file=sys.stderr)
            return 1
        action = add
        if "all" not in arguments.tools:
            names = [name for name in TOOLS if name in arguments.tools]
    failed = False
    for name in names:
        try:
            action(name)
        except (OSError, ValueError) as error:
            print(f"{name}: {error}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
