#!/usr/bin/env bash
# Keeps one open issue per scheduled workflow that is failing, so a broken nightly job is seen instead of silently
# failing for weeks. A failed scheduled run opens the issue or comments on it; the next successful scheduled run
# closes it. Cancelled and skipped runs (for example macOS runner capacity) change nothing.
set -Eeuo pipefail

: "${WORKFLOW_NAME:?}" "${CONCLUSION:?}" "${RUN_URL:?}"
label="automation-health"
title="Automation health: $WORKFLOW_NAME is failing"

# Listing by a label that does not exist yet can fail, so make sure it exists first (idempotent).
gh label create "$label" --force --color B60205 --description "A scheduled workflow is failing" >/dev/null

# The title reaches the filter through the environment, so quotes in a workflow name cannot break it.
open_issue="$(HEALTH_TITLE="$title" gh issue list --state open --label "$label" --limit 100 --json number,title \
    --jq '.[] | select(.title == env.HEALTH_TITLE) | .number' | head -n 1)"

case "$CONCLUSION" in
    failure | timed_out | startup_failure)
        if [[ -n "$open_issue" ]]; then
            gh issue comment "$open_issue" --body "Failed again: $RUN_URL"
        else
            gh issue create --label "$label" --title "$title" --body "$(printf '%s\n' \
                "The scheduled run of **$WORKFLOW_NAME** failed: $RUN_URL" \
                "" \
                "This issue gets a comment on each further failure and closes on the next successful scheduled run." \
                "For an automation pull request, see the dependency-keeper role in AGENTS.md.")"
        fi
        ;;
    success)
        if [[ -n "$open_issue" ]]; then
            gh issue close "$open_issue" --comment "Recovered: $RUN_URL"
        fi
        ;;
    *)
        echo "No change for conclusion $CONCLUSION."
        ;;
esac
