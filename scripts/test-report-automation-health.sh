#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
test_root="$(mktemp -d)"
trap 'rm -rf "$test_root"' EXIT
fake_bin="$test_root/bin"
gh_log="$test_root/gh.log"
mkdir -p "$fake_bin"
# These variables belong to the generated fake gh script, not this test process.
# shellcheck disable=SC2016
printf '%s\n' \
    '#!/usr/bin/env bash' \
    'printf "%s\\n" "$*" >> "$GH_LOG"' \
    'if [[ "$1 $2" == "issue list" ]]; then cat "$GH_OPEN_ISSUE_FILE"; fi' \
    > "$fake_bin/gh"
chmod +x "$fake_bin/gh"

report() {
    PATH="$fake_bin:$PATH" GH_LOG="$gh_log" GH_OPEN_ISSUE_FILE="$test_root/open" \
        WORKFLOW_NAME="Refresh Vim plugins" CONCLUSION="$1" RUN_URL="https://example.invalid/run/$2" \
        bash "$REPO_ROOT/scripts/report-automation-health.sh" > "$test_root/out"
}

# First failure: create the label if needed and open the issue.
: > "$test_root/open"
report failure 1
test "$(head -n 1 "$gh_log" | cut -d ' ' -f 1-4)" = 'label create automation-health --force'
grep -q '^issue list --state open --label automation-health ' "$gh_log"
grep -q '^issue create --label automation-health --title Automation health: Refresh Vim plugins is failing --body .*run/1' "$gh_log"

# Further failure: comment on the open issue instead of opening another.
printf '%s\n' 7 > "$test_root/open"
: > "$gh_log"
report timed_out 2
grep -q '^issue comment 7 --body Failed again: https://example.invalid/run/2$' "$gh_log"
if grep -q '^issue create' "$gh_log"; then exit 1; fi

# Cancelled runs change nothing.
: > "$gh_log"
report cancelled 3
if grep -Eq '^issue (create|comment|close)' "$gh_log"; then exit 1; fi

# Recovery closes the issue.
: > "$gh_log"
report success 4
grep -q '^issue close 7 --comment Recovered: https://example.invalid/run/4$' "$gh_log"

# Success with nothing open does nothing.
: > "$test_root/open"
: > "$gh_log"
report success 5
if grep -Eq '^issue (create|comment|close)' "$gh_log"; then exit 1; fi

echo "Automation health reporting passed"
