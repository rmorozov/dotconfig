# dotconfig includes

dotconfig deploys defaults for Git, tmux, SSH and Claude Code into `~/.config/dotconfig/`. They do nothing until your own files include them, because those files may already hold your name, hosts and habits:

```sh
dotconfig includes              # show which defaults are connected; changes nothing
dotconfig includes add git      # connect one: git, tmux, ssh or claude
dotconfig includes add all      # connect all four
```

`add` puts one short block into your file and keeps every other line. A missing file is created, a symlinked file is edited where it really lives, and running `add` again changes nothing.

Think of the defaults as house rules and your file as the note on your own door: where they disagree, your note wins. Each tool resolves disagreements differently, so the block goes where that holds:

| Tool | Your file | Block goes | Why |
| --- | --- | --- | --- |
| Git | `~/.config/git/config` if it exists, else `~/.gitconfig` | At the top | The last value wins |
| tmux | `~/.tmux.conf`, or `~/.config/tmux/tmux.conf` if only that exists | At the top | The last value wins |
| SSH | `~/.ssh/config` | At the end | The first value wins |
| Claude Code | `~/.claude/CLAUDE.md` | At the top | Order carries no priority; Claude reads both |

A setting that some tool later appends to `~/.ssh/config`, below the block, loses to the defaults. Move the block back to the end if that matters.

## What the defaults do

- **Git** ([source](../../home/dot_config/private_dotconfig/gitconfig)): `main` for new repositories, pushing a new branch without `--set-upstream`, pruning deleted remote branches, conflicts that show the common ancestor, remembered conflict resolutions, and the diff shown while writing a commit message. Git also refuses to commit until you set `user.name` and `user.email`, instead of guessing them from the host name. How `git pull` handles diverged branches is left to you.
- **tmux** ([source](../../home/dot_config/private_dotconfig/tmux.conf)): mouse support, 50,000 lines of history, no delay after Esc, Vi keys in copy mode, windows counted from 1, and splits that open in the current directory.
- **SSH** ([source](../../home/dot_config/private_dotconfig/private_ssh_config)): a dead connection is noticed after about two minutes, connecting gives up after 15 seconds, and an unlocked key stays in the running agent for 8 hours. Host key checking and agent forwarding keep OpenSSH's own defaults.
- **Claude Code** ([source](../../home/dot_config/private_dotconfig/claude.md)): tells Claude, in every project on the machine, that these files are managed here and which files are private. `~/.claude/settings.json` is not managed, because Claude Code writes to it and it has no include.

To change a default for every machine, edit its source. To change it on one machine, set it in your own file.

To disconnect, delete the block from your file. After a rollback to a revision without these defaults, all four tools ignore the missing file.

[Back to the README](../../README.md)
