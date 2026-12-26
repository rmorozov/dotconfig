# This machine

Shell, Vim, Git, tmux and SSH defaults here are managed by [dotconfig](https://github.com/rmorozov/dotconfig) through
chezmoi.

- Do not edit deployed copies such as `~/.zshrc`, `~/.vimrc`, `~/.config/zsh/`, `~/.config/mise/config.toml` or the
  defaults in `~/.config/dotconfig/`: the next `dotconfig apply` overwrites them. Change the source under `home/` in the
  repository that `dotconfig path` prints.
- Settings for this machine only belong in `~/.zshrc.local`, `~/.gitconfig`, `~/.tmux.conf` and `~/.ssh/config`.
- Private files may hold credentials or internal host names: `~/.zshrc*.local`, `~/.config/dotconfig/*.local`,
  `~/.ssh/`, `~/.npmrc`, `~/.netrc`. Read them only when the task needs it, and do not copy their values into
  repositories, commits, logs or messages.
- `dotconfig status` shows drift and `dotconfig doctor` checks this machine. Both change nothing.
