# Agent guide for dotconfig

Instructions for coding agents (Claude Code and others) working in this repository. Human documentation starts at
[README.md](README.md); the repository layout is in [docs/development.md](docs/development.md).

## What this repository is

Shared Zsh, Vim, runtime and command-line configuration for Apple Silicon macOS and Ubuntu 26.04, deployed with
chezmoi from `home/`, with exact pins in `versions/` and the `dotconfig` maintenance command. `scripts/linux/` holds
the Ubuntu-only diagnostics behind `dotconfig creds` and `dotconfig machine status`; they were proven on a real
domain-joined Ubuntu 26.04 laptop.

## Roles

Work is split by difficulty so that effort matches the task. The main session takes the role that fits the request;
the other roles are subagents in `.claude/agents/` and a skill in `.claude/skills/`.

| Role | Runs as | Model, effort | When |
| --- | --- | --- | --- |
| Implementer | The main session | Opus, high | Features and fixes the owner asks for |
| Independent reviewer | Subagent `reviewer` (no edit tools) | Opus, high | Before every pull request leaves draft |
| Dependency keeper | GitHub auto-merge; subagent `dependency-keeper` | None; Sonnet, medium | Green bot PRs merge themselves; the subagent fixes red ones |
| Field triage | Skill `machine-triage` | Implementer's | The owner pastes `machine status` or `creds` output |
| Architect | The main session, on request | Opus or Fable, extra high | Direction and architecture reviews |

Rules for using them:

- **Reviewer (required):** after the implementation is pushed and local validation passes, run the `reviewer`
  subagent on the branch diff against `master`. Give it the diff range and the purpose of the change, not your own
  assessment. Fix every finding it marks P1 or P2, or answer it in the pull request description, before marking the
  pull request ready for review.
- **Dependency keeper:** call the `dependency-keeper` subagent for an automation pull request (branch
  `automation/*`, author `github-actions[bot]` or `dependabot[bot]`) whose checks failed. Do not use it for feature
  work.
- **Field triage:** when the owner pastes output of `dotconfig machine status` or `dotconfig creds`, use the
  `machine-triage` skill.
- Do not add roles without the owner's agreement: every handoff loses context.

## Conventions

- Base branch `master`. Pull requests are squash-merged as "Title (#N)". Open them as drafts. The owner reviews in
  depth on GitHub with [P1]/[P2] findings: fix each, reply on its thread, resolve it. Never merge without the owner's
  explicit "merge it"; automation pull requests merge through auto-merge when it is enabled.
- Validate locally with `bash scripts/validate.sh` (needs git, python3, shellcheck, zsh). It discovers scripts under
  `scripts/` and `scripts/linux/` automatically. Add new test scripts to it.
- Shell must run on macOS's Bash 3.2: no associative arrays, no `${var,,}`, no `mapfile`; an apostrophe in a comment
  inside `$( ... )` breaks parsing.
- macOS CI installs the latest ShellCheck from Homebrew and Ubuntu uses the older apt package, so new ShellCheck rules
  fail on macOS first. Under `pipefail`, write `grep -q PATTERN < <(command)`, not `command | grep -q` (SC2337).
  To check locally, download the ShellCheck release tarball from GitHub into `/tmp`.
- Credential and installation suites must pass as root and as an unprivileged user with `umask 002`.
- Never print secrets: status, logs, plans and errors redact proxy credentials and any value of a key named like a
  password, secret or token, in every quoting form.
- Diagnostics are passive by default: no credential prompts, no D-Bus auto-activation, no restarts or policy changes,
  network probes only when asked for and bounded. Root-only checks live behind `--sudo` and report "not checked"
  otherwise. Keep "check failed" (a diagnostic broke, exit 3) apart from "not checked" (an expected limit).
- `machine-status.py` keeps shared helpers and the report flow; each check area is a file in
  `scripts/linux/machine-checks/`, executed into its namespace in `CHECK_FILES` order. Fixtures replace helpers such as
  `run` on the module, which reaches every area.
- Do not write multi-line Python edits as nested heredocs inside a Bash heredoc; write edit scripts to a scratch file.
- When CI on macOS is cancelled with "job was not acquired by Runner", that is runner capacity: re-run the failed
  jobs once.
