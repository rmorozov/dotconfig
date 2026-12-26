# dotconfig

Shared Vim, Zsh, runtime, and command-line configuration for current Apple Silicon macOS and Ubuntu machines.

## Model

The repository separates three kinds of state:

- `home/` is the chezmoi source state deployed into the home directory.
- `packages/` describes a common command-line capability baseline using native package managers.
- `~/.zshrc.local` remains unmanaged for machine-specific or sensitive settings.

macOS and Ubuntu are kept behaviorally close, but package names and system integration remain native to each platform.

## Machine profiles

On first bootstrap, chezmoi asks for two stable attributes:

- role: `personal` or `work`;
- host type: `laptop`, `desktop`, or `server`.

The rendered shell exports these as `DOTCONFIG_ROLE` and `DOTCONFIG_HOST_TYPE`. The selected role also enables an optional private file:

```text
~/.zshrc.personal.local
~/.zshrc.work.local
```

These files are deliberately unmanaged. They are suitable for corporate paths, proxy configuration, internal certificate locations, and other settings that must not enter the public repository. The existing `~/.zshrc.local` remains the shared per-machine override.

Use `dotconfig private` to create or edit the active role-specific file. New files are created with mode `0600`, and existing files are tightened to that mode before the editor opens. `dotconfig doctor` reports private override files that are accessible to group or other users.

Run `dotconfig status` or `dotconfig doctor` to see the active profile. To change it later, edit the chezmoi configuration with `chezmoi edit-config`, then run `dotconfig apply`.

## Private configuration

The repository never reads private override contents into Git. Keep ordinary machine-specific values in `~/.zshrc.local` and role-specific or sensitive values in `~/.zshrc.personal.local` or `~/.zshrc.work.local`.

This is local secret hygiene, not secret synchronization. Do not commit passwords, tokens, private keys, or corporate configuration. Cross-machine encrypted synchronization requires a separately backed-up encryption identity and is intentionally deferred until that key-storage policy is chosen.

## Quick start

Clone the repository, then run:

```sh
bash install.sh
```

Open a new terminal and run `dotconfig doctor`. [docs/install.md](docs/install.md) explains each installation stage and the options.

## Commands

The installer deploys the `dotconfig` maintenance command into `~/.local/bin`. Run `dotconfig sync` to bring a machine onto the reviewed repository state; every command below has its own page.

| Command | What it does | Guide |
| --- | --- | --- |
| `status`, `doctor`, `report`, `compare` | Show drift, diagnose prerequisites, snapshot and compare machines | [inspect](docs/commands/inspect.md) |
| `update`, `sync`, `rollback`, `apply` | Review and apply repository changes, converge pins, undo an update | [sync](docs/commands/sync.md) |
| `packages` | Apply or inspect the native package baseline | [packages](docs/commands/packages.md) |
| `bootstrap` | Install the reviewed chezmoi and mise versions | [install](docs/install.md) |
| `runtimes` | Install the pinned Node.js, Go and Python | [runtimes](docs/commands/runtimes.md) |
| `shell` | Install the pinned Oh My Zsh revision and check completion security | [shell](docs/commands/shell.md) |
| `vim` | Install the pinned Vim plugins and CoC extensions | [vim](docs/commands/vim.md) |
| `private` | Create or edit the active role's private shell file | [machine profiles](#machine-profiles) |
| `includes` | Connect the managed Git, tmux, SSH and Claude Code defaults to your own files | [includes](docs/commands/includes.md) |
| `proxy` | Enable, disable or inspect the machine-local network proxy | [proxy](docs/commands/proxy.md) |
| `creds` | Ubuntu: inspect or clear SSSD and Kerberos login caches, check their logs | [creds](docs/commands/creds.md) |
| `machine` | Ubuntu: report machine health (units, boot and login, logs, disks, desktop, domain) | [machine](docs/commands/machine.md) |
| `path` | Print the source repository path | |

## Further reading

- [Installation](docs/install.md): stages, verbose diagnostics, migrating an older installation, installing for an account without sudo.
- [Development and maintenance](docs/development.md): repository layout, configuration layers, dependency manifests, validation and the nightly refresh workflows.
- [Proxy client inventory](docs/proxy-clients.md) and [legacy migration guide](docs/legacy-migration.md).
- [AGENTS.md](AGENTS.md): instructions and roles for coding agents working in this repository.
