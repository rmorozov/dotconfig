# dotconfig update, sync, rollback and apply

The installer deploys a `dotconfig` maintenance command into `~/.local/bin`.

Each account owns its checkout, reviewed revision, dotfiles, runtimes, and editor dependencies. Run `dotconfig sync` separately as each installed user, including a domain user whose NSS home is `/home/user`. No sudo is required for these per-user updates. From an administrator's terminal you can run:

```sh
sudo -iu localuser -- /bin/bash -c 'exec "$HOME/.local/bin/dotconfig" sync'
sudo -iu 'user@example.com' -- /bin/bash -c 'exec "$HOME/.local/bin/dotconfig" sync'
```

Review and confirm each account's changes at its prompt; keep terminal input attached. Each command uses that account's deployed source path and network configuration. These commands require an already completed installation; for a failed first installation, use `install.sh --user USER --resume` instead. Shared native packages need updating only once by the administrator with `dotconfig packages`. Pinned bootstrap binaries remain a separate `dotconfig bootstrap` operation per user. There is no automatic machine-wide fan-out: updating one user's checkout does not update another's, and `--resume` does not fetch new code.

Safely fast-forward the repository, review pulled repository changes and the rendered dotfile diff, and confirm before applying:

```sh
dotconfig update
```

To bring a machine fully onto the reviewed repository state in one pass, use:

```sh
dotconfig sync
```

Preview first with `dotconfig sync --dry-run`. It fetches upstream metadata and shows the incoming repository diff alongside the **current** machine's status, without pulling, applying, installing, or marking a commit reviewed. Rendered dotfile and dependency effects of incoming commits are checked during the normal review after the pull. The preview refuses dirty or diverged repositories.

The accepted commit is recorded in the clone's local Git config. If confirmation is declined, a later `update` or `sync` still shows the unreviewed changes and asks again, including when only scripts or manifests changed. A successful first installation records its initial commit. `dotconfig status` reports a pending review.

After the same pull, diff, and confirmation flow, `sync` installs the pinned mise runtimes, converges the exact Oh My Zsh revision, and installs the pinned Vim plugins and CoC extensions. If review is declined, the remaining convergence steps do not run. Native packages stay separate because Ubuntu may require `sudo` and package-manager changes deserve an explicit operation.

The individual operations remain available:

```sh
dotconfig apply
dotconfig packages
dotconfig bootstrap
dotconfig runtimes
dotconfig shell
dotconfig vim
dotconfig private
dotconfig path
```

## Recovering from an update

After you accept a newer repository commit, `dotconfig` retains the preceding accepted commit in local Git configuration. If the update causes trouble, run `dotconfig rollback` from a clean checkout. It shows the commit change and requires interactive confirmation, then checks out the previous accepted commit on a local rollback branch and reapplies its managed dotfiles. Your newer commit remains available on the original branch; the rollback branch tracks the same upstream, so `dotconfig update` can later review the latest state again.

Rollback does not downgrade native packages or automatically change installed runtimes, Oh My Zsh, or editor plugins. Inspect with `dotconfig status`, then run `dotconfig runtimes`, `dotconfig shell`, and `dotconfig vim` if you want those components to follow the restored pins. Bootstrap tools remain a separate explicit operation. A checkpoint becomes available after the first accepted update made with this version of `dotconfig`; earlier updates did not record one. If managed-dotfile application fails, the command leaves the repository on the rollback branch and keeps the reviewed marker unchanged for inspection.

Package updates are intentionally separate during routine updates because they may require `sudo` on Ubuntu and can make larger system changes. The lower-level chezmoi commands remain usable when needed:

```sh
chezmoi --source "$(dotconfig path)" diff
chezmoi --source "$(dotconfig path)" apply
```

[Back to the README](../../README.md)
