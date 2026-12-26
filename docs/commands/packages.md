# dotconfig packages

The authoritative `packages/packages.tsv` manifest maps equivalent capabilities to their Homebrew and Ubuntu package names. `packages/Brewfile` and `packages/ubuntu.txt` are generated from it.

- Git, Curl and Zsh
- Vim
- tmux, fzf, ripgrep and The Silver Searcher
- Universal Ctags

Chezmoi and mise are installed from the checksum-verified bootstrap manifest on both platforms and checked by `dotconfig status` and `doctor`. Node.js, Go, and Python are intentionally absent from the native manifests. Their exact shared versions live in `home/dot_config/mise/config.toml`, and `dotconfig runtimes` installs any missing pins.

GUI applications, corporate tooling, Docker, and machine-role-specific packages are deliberately excluded for now.

To check package drift without installing anything:

```sh
bash packages/install.sh --check
```

On macOS this uses `brew bundle check`; on Ubuntu it queries the installed dpkg state.

To see available updates for the native package baseline without changing installed packages:

```sh
dotconfig packages --outdated
```

For a broader preview of missing packages and proposed changes, run `dotconfig packages --plan`. It uses Homebrew's bundle check and baseline formula list on macOS, and simulates installing the baseline plus required dependencies on Ubuntu. It does not install packages or refresh repository metadata.

Review native package updates about once a week, and sooner when your OS vendor announces a relevant security fix: refresh the machine's package metadata with `brew update` or `sudo apt-get update`, run `dotconfig packages --plan`, then run `dotconfig packages` when you accept the changes. On Ubuntu, also use the operating system's regular security update mechanism for packages outside this small baseline. Homebrew's plan lists baseline formula updates but cannot predict every dependency change. Native repositories choose versions independently per machine; this check is a review routine, not an exact lock or a vulnerability assessment.

On macOS this queries Homebrew for formulae in the shared manifest. On Ubuntu it filters a simulated apt upgrade to the manifest packages and uses the local apt cache; run `sudo apt-get update` separately if the cache is stale. This reports available versions, not confirmed vulnerabilities. Native upgrades remain an explicit machine operation.

[Back to the README](../../README.md)
