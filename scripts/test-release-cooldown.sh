#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/release-cooldown.sh
source "$REPO_ROOT/scripts/release-cooldown.sh"
test_root="$(mktemp -d)"
trap 'rm -rf "$test_root"' EXIT

epoch() { python3 -c 'import datetime, sys; print(int(datetime.datetime.fromisoformat(sys.argv[1]).timestamp()))' "$1"; }
fails() { if "$@" > /dev/null 2>&1; then echo "Expected failure: $*" >&2; exit 1; fi; }
export DOTCONFIG_RELEASE_COOLDOWN_DAYS=7

# Git: the newest first-parent commit before the cutoff; a commit merged from a side branch is not a state of the
# branch, even when its own date qualifies.
remote="$test_root/upstream"
git init -q "$remote"
git -C "$remote" config user.name test
git -C "$remote" config user.email test@example.com
git -C "$remote" checkout -q -b main
commit() {
    GIT_AUTHOR_DATE="$1T12:00:00+00:00" GIT_COMMITTER_DATE="$1T12:00:00+00:00" \
        git -C "$remote" commit -q --allow-empty -m "$2"
    git -C "$remote" rev-parse HEAD
}
first="$(commit 2026-01-01 first)"
second="$(commit 2026-01-05 second)"
git -C "$remote" checkout -q -b side "$first"
side="$(commit 2026-01-07 side)"
git -C "$remote" checkout -q main
GIT_AUTHOR_DATE="2026-01-09T12:00:00+00:00" GIT_COMMITTER_DATE="2026-01-09T12:00:00+00:00" \
    git -C "$remote" merge -q --no-ff -m merge side
newest="$(commit 2026-01-12 newest)"

export DOTCONFIG_NOW
DOTCONFIG_NOW="$(epoch 2026-01-15T00:00:00+00:00)"
test "$(cooled_git_revision "$remote" main)" = "$second"
test "$(cooled_git_revision "$remote" main "$newest")" = "$newest"
test "$(cooled_git_revision "$remote" main "$first")" = "$second"
test "$(cooled_git_revision "$remote" main 0000000000000000000000000000000000000000)" = "$second"
[[ "$side" != "$second" ]]
DOTCONFIG_NOW="$(epoch 2026-01-03T00:00:00+00:00)"
fails cooled_git_revision "$remote" main

# A tip dated before its parent counts from its parent's date, so backdating does not skip the cooldown.
backdated="$(commit 2026-01-02 backdated)"
DOTCONFIG_NOW="$(epoch 2026-01-15T00:00:00+00:00)"
test "$(cooled_git_revision "$remote" main)" = "$second"
DOTCONFIG_NOW="$(epoch 2026-01-20T00:00:00+00:00)"
test "$(cooled_git_revision "$remote" main)" = "$backdated"
DOTCONFIG_NOW="$(epoch 2026-01-15T00:00:00+00:00)"
test "$(DOTCONFIG_RELEASE_COOLDOWN_DAYS=0 cooled_git_revision "$remote" main)" = "$backdated"

# GitHub releases: stable versions only, compared numerically; the current pin is never moved backwards.
fake_bin="$test_root/bin"
mkdir -p "$fake_bin"
# The fakes read their answers from files named by variables of the test, expanded when they run.
# shellcheck disable=SC2016
printf '%s\n' '#!/usr/bin/env bash' 'cat "$GH_RELEASES"' > "$fake_bin/gh"
# shellcheck disable=SC2016
printf '%s\n' '#!/usr/bin/env bash' 'cat "$NPM_TIMES"' > "$fake_bin/npm"
chmod +x "$fake_bin/gh" "$fake_bin/npm"
export PATH="$fake_bin:$PATH" GH_RELEASES="$test_root/releases" NPM_TIMES="$test_root/times.json"
printf '%s\n' \
    '2026-02-27T00:00:00Z 1.11.0' \
    '2026-02-18T00:00:00Z 1.10.0' \
    '2026-02-12T00:00:00Z 1.9.0' \
    '2026-02-01T00:00:00Z 1.2.0' \
    '2026-02-01T00:00:00Z nightly' > "$GH_RELEASES"
DOTCONFIG_NOW="$(epoch 2026-03-01T00:00:00+00:00)"
test "$(cooled_github_release owner/tool)" = 1.10.0
test "$(cooled_github_release owner/tool 1.9.0)" = 1.10.0
test "$(cooled_github_release owner/tool 1.11.0)" = 1.11.0
DOTCONFIG_NOW="$(epoch 2026-01-01T00:00:00+00:00)"
fails cooled_github_release owner/tool
DOTCONFIG_RELEASE_COOLDOWN_DAYS=bad fails cooled_github_release owner/tool

# npm: prerelease versions, the created/modified entries, unpublished versions (still in the time map) and versions
# above the latest dist-tag are ignored, also as the current pin.
printf '%s\n' '{"time": {"created": "2025-01-01T00:00:00.000Z", "modified": "2026-02-28T00:00:00.000Z",' \
    '"1.0.0": "2025-06-01T10:00:00.000Z", "1.2.0": "2026-02-20T10:00:00.000Z",' \
    '"1.2.5": "2026-02-21T10:00:00.000Z", "2.0.0-beta.1": "2026-02-01T10:00:00.000Z",' \
    '"1.3.0": "2026-02-27T10:00:00.000Z", "3.0.0": "2026-01-01T10:00:00.000Z"},' \
    '"versions": ["1.0.0", "1.2.0", "2.0.0-beta.1", "1.3.0", "3.0.0"],' \
    '"dist-tags": {"latest": "1.3.0", "next": "3.0.0"}}' > "$NPM_TIMES"
DOTCONFIG_NOW="$(epoch 2026-03-01T00:00:00+00:00)"
test "$(cooled_npm_version coc-example)" = 1.2.0
test "$(cooled_npm_version coc-example 1.0.0)" = 1.2.0
test "$(cooled_npm_version coc-example 1.3.0)" = 1.3.0
test "$(cooled_npm_version coc-example 1.2.5)" = 1.2.0
test "$(cooled_npm_version coc-example 3.0.0)" = 1.2.0
DOTCONFIG_NOW="$(epoch 2025-03-01T00:00:00+00:00)"
fails cooled_npm_version coc-example

echo "Release cooldown tests passed"
