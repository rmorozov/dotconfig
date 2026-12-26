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


def git_file():
    if os.environ.get("GIT_CONFIG_GLOBAL"):
        return Path(os.environ["GIT_CONFIG_GLOBAL"])
    # Git reads the XDG file before ~/.gitconfig, so an include in ~/.gitconfig would override it.
    xdg = config_home() / "git/config"
    return xdg if os.path.lexists(xdg) else Path.home() / ".gitconfig"


def tmux_file():
    return first_existing(Path.home() / ".tmux.conf", config_home() / "tmux/tmux.conf")


def ssh_file():
    return Path.home() / ".ssh/config"


def claude_file():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "CLAUDE.md"


# name: (user's file, include block, pattern of an active include, whether the block goes first)
TOOLS = {
    "git": (git_file, f"# {NOTE.format(where='below')}\n[include]\n\tpath = ~/.config/dotconfig/gitconfig\n",
            r"^\s*path\s*=.*\.config/dotconfig/gitconfig\b", True),
    "tmux": (tmux_file, f"# {NOTE.format(where='below')}\nsource-file -q ~/.config/dotconfig/tmux.conf\n",
             r"^\s*source(?:-file)?\s.*\.config/dotconfig/tmux\.conf\b", True),
    # "Match all" ends the Host block above, which would otherwise limit the include to its hosts.
    "ssh": (ssh_file, f"# {NOTE.format(where='above')}\nMatch all\n    Include ~/.config/dotconfig/ssh_config\n",
            r"^\s*Include[\s=].*\.config/dotconfig/ssh_config\b", False),
    "claude": (claude_file, "@~/.config/dotconfig/claude.md\n",
               r"^[^`]*@\S*\.config/dotconfig/claude\.md\b", True),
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


def connected(name, text):
    return re.search(TOOLS[name][2], text or "", re.M | re.I) is not None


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
    locate, block, _, first = TOOLS[name]
    path = locate()
    text = read(path)
    if connected(name, text):
        print(f"{name}: already connected in {shown(path)}")
        return
    if not text:
        result = block
    elif first:
        result = block + "\n" + text
    else:
        result = text + ("" if text.endswith("\n") else "\n") + "\n" + block
    write(path, result)
    print(f"{name}: {'created' if text is None else 'added the include to'} {shown(path)}")


def status(name):
    path = TOOLS[name][0]()
    text = read(path)
    if connected(name, text):
        print(f"{name}: connected in {shown(path)}")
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
