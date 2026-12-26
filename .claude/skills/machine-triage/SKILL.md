---
name: machine-triage
description: Use when the owner pastes output of dotconfig machine status or dotconfig creds from a real machine, to find the cause, propose the fix and keep the evidence as a test fixture.
---

# Triage a real machine report

The owner runs `dotconfig machine status [--sudo]` or `dotconfig creds status|check-logs` on a real Ubuntu 26.04
machine and pastes the output. The goal is both to help with that machine and to keep the evidence, so that later
changes are tested against reality.

1. Read the "Needs attention now" digest first, then the sections it names. Separate current problems from earlier
   incidents and from "not checked" limits.
2. For each current problem, name the most likely cause and the evidence for it, label anything inferred as a
   hypothesis, and give the next command that would confirm it. Prefer read-only commands. Ask before suggesting
   anything that changes the system.
3. Look for report defects: a false positive, a missed problem the owner describes, a wrong next step, a check that
   failed (exit 3) where it should have worked, or a log format that a rule did not match. Each one is a bug to fix
   in `scripts/linux/`.
4. For each report defect, add a fixture to `scripts/linux/test-machine-status.sh` or the matching
   `scripts/linux/test-credentials*.sh` built from the real lines, reduced to the minimum and with user names, host
   names, domains, addresses and any secret replaced by placeholders. Confirm the test fails before the fix and
   passes after it.
5. Never commit the pasted report itself, and never copy identifying details into fixtures, commit messages or pull
   request text.
6. Follow `AGENTS.md`: run `bash scripts/validate.sh`, then the `reviewer` subagent, before the pull request leaves
   draft.
