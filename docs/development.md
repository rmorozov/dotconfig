# Development and maintenance

## Repository layout

- `home/` is the chezmoi source state; see [configuration layers](#configuration-layers).
- `packages/` holds the native package baseline.
- `versions/` holds the authoritative dependency pins.
- `scripts/` holds the cross-platform installer, `dotconfig` helpers, maintenance automation and their tests.
- `scripts/linux/` holds the Ubuntu-only diagnostics behind `dotconfig creds` and `dotconfig machine`. `machine-status.py` keeps the shared helpers and the report flow; each check area is one file in `scripts/linux/machine-checks/`, listed in `CHECK_FILES`.
- `docs/` holds this guide, the installation guide and one page per command.
- `AGENTS.md`, `CLAUDE.md` and `.claude/` hold the instructions, subagents and skills for coding agents.

## Configuration layers

- `home/dot_zshrc.tmpl` becomes the small `~/.zshrc` orchestrator.
- `home/dot_config/zsh/common.zsh` contains shared shell behavior.
- `home/dot_config/zsh/darwin.zsh` and `linux.zsh` isolate platform-specific paths, plugins, and aliases.
- `home/dot_vimrc` becomes `~/.vimrc`.
- `home/dot_vimrc.local` and `home/dot_vimrc.local.bundles` contain personal Vim and CoC customization.
- `home/dot_vim/coc-settings.json` becomes `~/.vim/coc-settings.json`.
- `home/dot_config/private_dotconfig/` holds Git, tmux, SSH and Claude Code defaults that the user's own files include; see [includes](commands/includes.md). A default must never beat a value the user set, even through a different key: `pull.ff = only` is left out because it breaks a user's `pull.rebase = true`, tmux `mode-keys` because it silences bindings for the other copy mode, and SSH `ConnectTimeout` because it also limits a password prompt at a jump host. The SSH file keeps its `private_` prefix: `ssh` can refuse to run when the file is group-writable.
- `~/.zshrc.local` is loaded when present but is never committed.

## Maintaining dependency lists

Files under `versions/` are authoritative; generated Vim files say so in their first line and should not be edited directly. CI regenerates them and fails when a manifest change was not propagated. It also compares every Git-backed `Plug` declaration in `home/dot_vimrc` and the local bundles with `versions/vim-plugins`; adding or removing a plugin there needs a matching manifest update (use `scripts/add-vim-plugin.sh`).

Use the helpers for additions:

```sh
scripts/add-native-package.sh jq jq jq
scripts/add-native-package.sh capability homebrew-formula ubuntu-package
scripts/add-coc-extension.sh coc-example
scripts/add-coc-extension.sh coc-example 1.2.3
scripts/add-vim-plugin.sh owner/repository
scripts/add-vim-plugin.sh owner/repository release-branch
scripts/add-vim-plugin.sh owner/repository HEAD .vim/custom-checkout
```

Use `-` when a native package is intentionally absent on one platform. Each helper rejects duplicate capability or dependency names, updates its authoritative manifest, and regenerates deployed files. The Vim and CoC helpers also resolve an exact current revision or version. Existing pinned dependencies are refreshed by the nightly workflows. Runtimes remain simple keys in `home/dot_config/mise/config.toml`; Zsh plugins are grouped in the shared and platform-specific Zsh modules.

## Validation

Run the same static checks locally before pushing:

```sh
bash scripts/validate.sh
```

The validator discovers shell scripts and Zsh modules automatically, checks generated dependency files, and validates pinned manifests. Adding another script does not require maintaining a parallel filename list in CI.

GitHub Actions additionally runs:

- ShellCheck and Bash/Zsh syntax checks;
- package-manifest script validation;
- structural checks for the Vim configuration;
- installation and executable version checks for every committed mise runtime pin in an isolated home on both platforms;
- a real chezmoi apply into an isolated temporary home;
- ShellCheck of the rendered `dotconfig` command;
- native jobs on Ubuntu 26.04 and Apple Silicon macOS 26.
- live `dotconfig creds` and `dotconfig machine status` jobs on Ubuntu 26.04 when `scripts/linux/` or the validation workflow changes, and always on `master` and in the weekly run.

## Repository maintenance automation

The repository has independent maintenance loops for validation and controlled upgrades:

Nightly discovery does not mean nightly installation. Each stream force-updates one stable automation branch and pull request, so a later run supersedes an unmerged proposal instead of creating a queue. If the latest discovery matches the base branch, the workflow closes the now-obsolete automation PR and deletes its branch. Updates remain exact pins and are never deployed to machines automatically: each machine applies them only through `dotconfig update` or `dotconfig sync`. Refresh pull requests can merge themselves once validation passes; see [auto-merge of refresh pull requests](#auto-merge-of-refresh-pull-requests).

All refresh workflows use `scripts/open-refresh-pr.sh` for the shared commit, force-push, and PR-upsert behavior. The local validator exercises that helper against an isolated bare Git repository and a fake `gh` client.

The helper explicitly dispatches platform validation and the advisory audit for every bot-authored PR. Human-authored PRs also run both checks. Keeping the advisory check present on every proposal lets branch protection require it without blocking unrelated refreshes. The audit runs against the proposed commit; the independent nightly audit still checks committed pins. Per-ref concurrency prevents different nightly proposals from canceling one another's audit.

Refresh PR descriptions include the changed-file summary and a bounded diff of version manifests and runtime pins. Each nightly replacement refreshes that summary, so it reflects the current proposed commit. Review the full diff for generated configuration and executable code changes before merging.

The CoC refresh, advisory audit, and quarantine review workflows use the exact Node version in `home/dot_config/mise/config.toml` rather than the runner's preinstalled Node or a moving major alias.

The nightly advisory audit builds a temporary npm lock from the exact CoC extension versions with lifecycle scripts disabled, then runs `npm audit` at high severity. This detects published npm advisories, including affected transitive dependencies. It cannot prove that a new release is trustworthy, and it does not cover Vim Git commits or vulnerabilities managed by macOS/Ubuntu package repositories.

- every pull request validates Ubuntu 26.04 and Apple Silicon macOS 26;
- a failed scheduled run of any workflow opens one `automation-health` issue for that workflow, which gets a comment on each further failure and closes on the next successful scheduled run; cancelled runs are ignored, and the validator fails if a scheduled workflow is missing from `.github/workflows/automation-health.yml`;
- the same target-platform validation runs every Monday even when the repository has not changed, exposing operating-system or upstream installer breakage;
- GitHub Actions are executed from immutable full commit SHAs; validator rejects mutable tag references;
- Dependabot checks those pinned Actions daily and groups proposed SHA updates into a reviewable pull request;
- refreshes of chezmoi, mise, the Homebrew installer, Oh My Zsh, vim-plug, Vim plugins and CoC extensions observe a release cooldown (`scripts/release-cooldown.sh`): they adopt only stable releases that have been published for at least 7 days, so a compromised or broken upstream release is usually withdrawn before it is proposed. GitHub releases and npm versions use the server-side publish time; npm versions must still be listed (unpublished ones are skipped) and not above the `latest` tag. Git-pinned components use first-parent commits whose own date and every earlier first-parent date are 7 days old; commit dates are set by the committer, so this delays ordinary changes but does not stop a deliberately backdated push. Pins never move backwards. Set `DOTCONFIG_RELEASE_COOLDOWN_DAYS` (0 disables it) when running a refresh script to take an urgent fix sooner. Runtimes are exempt: Node.js, Go and Python security releases are adopted at the next nightly refresh;
- the bootstrap refresh workflow proposes exact chezmoi/mise releases, their archive SHA-256 pins, and the immutable Homebrew installer revision each night;
- the runtime refresh workflow proposes new exact Node.js LTS, Go, and Python 3.14 pins each night;
- the Oh My Zsh refresh workflow proposes a new exact upstream revision each night;
- the Vim plugin and CoC extension workflows propose exact reviewed editor dependency updates.

None of these workflows upgrade packages or plugins on personal machines; those changes remain explicit through `dotconfig packages` and normal configuration review.

## Auto-merge of refresh pull requests

The nightly refresh workflows (bootstrap tools, runtimes, Oh My Zsh, vim-plug, Vim plugins, CoC extensions) enable GitHub auto-merge on their pull request when both of these hold:

- the repository variable `DOTCONFIG_AUTO_MERGE_REFRESH` is `true`;
- an active ruleset on `master` requires at least `ubuntu-26.04 / work` and `macos-26 / personal`. `scripts/open-refresh-pr.sh` reads the branch rules and leaves auto-merge off otherwise, or when it cannot read them, because without required checks a pull request could merge before validation runs. Auto-merge is tied to the commit that run pushed.

Auto-merged refreshes are validated by CI but not read by a person: for Vim plugins and Oh My Zsh, the diff a machine sees at `dotconfig update` is only a revision change, not the upstream code. The quarantine review workflow never enables auto-merge: restoring a previously vulnerable CoC extension stays a human decision. Dependabot pull requests are not affected.

To turn it on:

1. Settings, General, Pull Requests: enable **Allow auto-merge**.
2. Settings, Rules, Rulesets: add a branch ruleset targeting `master` that requires these status checks: `ubuntu-26.04 / work`, `macos-26 / personal`, `CoC npm dependency audit`, `changed areas`, `ubuntu-26.04 / sssd live` and `ubuntu-26.04 / machine live`. Skipped live jobs count as passing. Leave "require branches to be up to date" off, so one merged refresh does not stall the others. Do not require approvals: an approval requirement holds every refresh until someone approves it, and you cannot approve your own pull requests. The ruleset also applies to your own pull requests (a macOS run cancelled for runner capacity must be re-run before merging) and blocks direct pushes to `master`.
3. Settings, Secrets and variables, Actions, Variables: add `DOTCONFIG_AUTO_MERGE_REFRESH` with the value `true`.

Merges made with the workflow token do not start other workflows, so `master` is validated again by the weekly scheduled run and the next pull request.

## Agent roles

Coding agents follow [AGENTS.md](../AGENTS.md) (`CLAUDE.md` imports it). It defines an implementer (the main session), an independent `reviewer` subagent that checks every pull request before it leaves draft, a `dependency-keeper` subagent for failed automation pull requests, and a `machine-triage` skill that turns real `machine status` and `creds` reports into fixtures. The subagents are in `.claude/agents/`, each with its own model and effort; the skill is in `.claude/skills/`.

[Back to the README](../README.md)
