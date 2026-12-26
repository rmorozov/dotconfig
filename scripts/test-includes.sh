#!/usr/bin/env bash
# The managed Git, tmux, SSH and Claude Code defaults, and the command that connects them to the user's own files.
set -Eeuo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source_dir="$repo_root/home/dot_config/private_dotconfig"
test_dir="$(mktemp -d)"
trap 'rm -rf "$test_dir"' EXIT
unset XDG_CONFIG_HOME CLAUDE_CONFIG_DIR GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM
umask 002

fail() {
    echo "test-includes: $*" >&2
    exit 1
}

# new_home NAME: a home with the defaults deployed the way chezmoi deploys them.
new_home() {
    HOME="$test_dir/$1"
    export HOME
    mkdir -p "$HOME/.config/dotconfig"
    cp "$source_dir/gitconfig" "$source_dir/tmux.conf" "$source_dir/claude.md" "$HOME/.config/dotconfig/"
    install -m 600 "$source_dir/private_ssh_config" "$HOME/.config/dotconfig/ssh_config"
}

includes() {
    python3 "$repo_root/scripts/includes.py" "$@"
}

mode_of() {
    python3 -c 'import os, sys; print(format(os.stat(sys.argv[1]).st_mode & 0o777, "o"))' "$1"
}

git_value() {
    GIT_CONFIG_NOSYSTEM=1 git config --global --includes --get "$1"
}

# ssh finds its configuration through the password database, not HOME, so tests name the file and point the include
# at the test home.
ssh_value() {
    sed "s|~/|$HOME/|" "$HOME/.ssh/config" > "$HOME/.ssh/config.test"
    chmod 600 "$HOME/.ssh/config.test"
    ssh -T -G -F "$HOME/.ssh/config.test" "$1" | awk -v key="$2" '$1 == key { print $2 }'
}

# An empty home: every file is created, private, and works.
new_home fresh
includes > "$test_dir/output"
[[ "$(grep -c 'not connected .*does not exist' "$test_dir/output")" == 4 ]] || fail 'status in an empty home'
[[ ! -e "$HOME/.gitconfig" && ! -e "$HOME/.ssh" ]] || fail 'status changed the home'
includes add all > /dev/null
[[ "$(git_value fetch.prune)" == true ]] || fail 'git does not read the defaults'
grep -Fxq '@~/.config/dotconfig/claude.md' "$HOME/.claude/CLAUDE.md" || fail 'claude import'
[[ "$(mode_of "$HOME/.ssh")" == 700 && "$(mode_of "$HOME/.ssh/config")" == 600 ]] || fail 'ssh modes'
includes > "$test_dir/output"
[[ "$(grep -c ': connected in ' "$test_dir/output")" == 4 ]] || fail 'status after add'

# Adding twice changes nothing.
cp "$HOME/.gitconfig" "$test_dir/gitconfig.before"
includes add all > "$test_dir/output"
[[ "$(grep -c 'already connected' "$test_dir/output")" == 4 ]] || fail 'second add'
cmp "$HOME/.gitconfig" "$test_dir/gitconfig.before"

# Existing files: every line survives, and the user's values win over the defaults.
new_home existing
mkdir -p "$HOME/.ssh" "$HOME/dotfiles"
printf '[user]\n\tname = Somebody\n[fetch]\n\tprune = false\n' > "$HOME/dotfiles/gitconfig"
chmod 640 "$HOME/dotfiles/gitconfig"
ln -s dotfiles/gitconfig "$HOME/.gitconfig"
printf 'set -g history-limit 7\n' > "$HOME/.tmux.conf"
printf 'ConnectTimeout 3\nHost build\n    User ci\n    ServerAliveInterval 5' > "$HOME/.ssh/config"
includes add all > /dev/null
[[ -L "$HOME/.gitconfig" && "$(mode_of "$HOME/dotfiles/gitconfig")" == 640 ]] || fail 'symlink or mode was replaced'
[[ "$(git_value fetch.prune)" == false && "$(git_value user.name)" == Somebody ]] || fail 'git: the user value must win'
[[ "$(git_value rerere.enabled)" == true ]] || fail 'git: defaults missing beside user values'
[[ "$(tail -n 1 "$HOME/.tmux.conf")" == 'set -g history-limit 7' ]] || fail 'tmux: the user line must come last'
grep -Fxq '    ServerAliveInterval 5' "$HOME/.ssh/config" || fail 'ssh: the last user line was damaged'

# Git reads the XDG file before ~/.gitconfig, so the include belongs in the XDG file when there is one.
new_home xdg
mkdir -p "$HOME/.config/git"
printf '[fetch]\n\tprune = false\n' > "$HOME/.config/git/config"
includes add git > /dev/null
[[ ! -e "$HOME/.gitconfig" && "$(git_value fetch.prune)" == false ]] || fail 'git: XDG file'

# An XDG file created after the include landed in ~/.gitconfig: reported, never included twice.
new_home later
includes add git > /dev/null
mkdir -p "$HOME/.config/git"
printf '[fetch]\n\tprune = false\n' > "$HOME/.config/git/config"
includes add git > "$test_dir/output"
grep -q '^git: already connected in ~/.gitconfig, which overrides ~/.config/git/config' "$test_dir/output" ||
    fail 'git: XDG file created later'
[[ "$(cat "$HOME/.config/git/config")" == $'[fetch]\n\tprune = false' ]] || fail 'git: included twice'

# A conditional include does not count, a byte order mark stays first, and missing defaults are reported.
new_home edge
printf '\357\273\277[includeIf "gitdir:/nope/"]\n\tpath = ~/.config/dotconfig/gitconfig\n' > "$HOME/.gitconfig"
includes add git > /dev/null
[[ "$(git_value fetch.prune)" == true ]] || fail 'git: conditional include or byte order mark'
rm "$HOME/.config/dotconfig/gitconfig"
includes > "$test_dir/output"
grep -q '^git: connected in ~/.gitconfig, but ~/.config/dotconfig/gitconfig is missing' "$test_dir/output" ||
    fail 'missing defaults not reported'

# As root in someone else's home, add would leave files their owner cannot read.
if [[ "$(id -u)" == 0 ]]; then
    new_home foreign
    chown 1234 "$HOME"
    if includes add git > /dev/null 2>&1; then
        fail 'root changed the files of another user'
    fi
    [[ ! -e "$HOME/.gitconfig" ]] || fail 'root wrote into the home of another user'
fi

# A commented-out include is not an active one; a broken symlink is reported and left alone.
new_home odd
printf '# source-file ~/.config/dotconfig/tmux.conf\n' > "$HOME/.tmux.conf"
includes > "$test_dir/output"
grep -q '^tmux: not connected' "$test_dir/output" || fail 'commented include counted as active'
ln -s missing "$HOME/.gitconfig"
if includes add all > "$test_dir/output" 2>&1; then
    fail 'broken symlink accepted'
fi
grep -Fxq 'git: ~/.gitconfig is a broken symlink' "$test_dir/output" || fail 'broken symlink message'
[[ -L "$HOME/.gitconfig" && ! -e "$HOME/missing" ]] || fail 'broken symlink was changed'
grep -q '^tmux: added the include' "$test_dir/output" || fail 'one failure must not stop the other tools'

if command -v ssh >/dev/null 2>&1; then
    HOME="$test_dir/existing"
    [[ "$(ssh_value build serveraliveinterval)" == 5 ]] || fail 'ssh: the host value must win'
    [[ "$(ssh_value elsewhere serveraliveinterval)" == 30 ]] || fail 'ssh: the include is captured by a Host block'
    [[ "$(ssh_value elsewhere connecttimeout)" == 3 ]] || fail 'ssh: the user global value must win'
    [[ "$(ssh_value build serveralivecountmax)" == 4 ]] || fail 'ssh: defaults missing for a named host'
fi

if command -v tmux >/dev/null 2>&1; then
    HOME="$test_dir/existing"
    socket="$test_dir/tmux.sock"
    env -u TMUX -u VISUAL EDITOR=nano tmux -S "$socket" -f "$HOME/.tmux.conf" new-session -d 'sleep 60'
    copy_keys="$(tmux -S "$socket" show-options -gv mode-keys)"
    limit="$(tmux -S "$socket" show-options -gv history-limit)"
    base="$(tmux -S "$socket" show-options -gv base-index)"
    tmux -S "$socket" kill-server
    [[ "$limit" == 7 && "$base" == 1 ]] || fail "tmux: history-limit $limit, base-index $base"
    [[ "$copy_keys" == emacs ]] || fail 'tmux: the defaults must not switch the copy mode key table'
    # Every line of the defaults must be accepted: a failing one is only visible with source-file.
    # A second socket, because the first server can still be shutting down.
    second_socket="$test_dir/tmux-defaults.sock"
    env -u TMUX tmux -S "$second_socket" -f /dev/null new-session -d 'sleep 60'
    tmux -S "$second_socket" source-file "$source_dir/tmux.conf" || fail 'tmux rejects a default'
    tmux -S "$second_socket" kill-server
fi

echo 'Includes tests passed'
