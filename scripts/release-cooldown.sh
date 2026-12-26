#!/usr/bin/env bash
# Release cooldown for the nightly refreshes: adopt only upstream releases and commits that have been public for at
# least DOTCONFIG_RELEASE_COOLDOWN_DAYS days (default 7), so a compromised or broken release is usually yanked or
# fixed before a refresh proposes it. 0 disables the cooldown. Pins never move backwards: when the newest eligible
# release is older than the current pin, the current pin is kept. DOTCONFIG_NOW (Unix seconds) fixes "now" for tests.
#
# Source this file; it defines functions only.

cooldown_days() {
    local days="${DOTCONFIG_RELEASE_COOLDOWN_DAYS:-7}"
    [[ "$days" =~ ^[0-9]+$ ]] || {
        echo "DOTCONFIG_RELEASE_COOLDOWN_DAYS must be a whole number of days: $days" >&2
        return 1
    }
    printf '%s\n' "$days"
}

# The newest moment a release may have been published, as an ISO 8601 UTC timestamp that sorts as text.
cooldown_cutoff() {
    local days
    days="$(cooldown_days)" || return 1
    python3 -c '
import datetime, sys
now = datetime.datetime.fromtimestamp(int(sys.argv[1]), datetime.timezone.utc)
print((now - datetime.timedelta(days=int(sys.argv[2]))).strftime("%Y-%m-%dT%H:%M:%SZ"))
' "${DOTCONFIG_NOW:-$(date +%s)}" "$days"
}

cooldown_cutoff_epoch() {
    local days
    days="$(cooldown_days)" || return 1
    printf '%s\n' "$(( ${DOTCONFIG_NOW:-$(date +%s)} - days * 86400 ))"
}

# Prints the larger of two dotted versions.
newer_version() {
    printf '%s\n%s\n' "$1" "$2" | sort -t . -k 1,1n -k 2,2n -k 3,3n | tail -n 1
}

# cooled_github_release OWNER/REPO [CURRENT_VERSION]: the newest stable release published before the cutoff, as a
# version without a leading v.
cooled_github_release() {
    local repository="$1" current="${2:-}" cutoff releases candidate=""
    cutoff="$(cooldown_cutoff)" || return 1
    releases="$(gh api "repos/$repository/releases?per_page=50" \
        --jq '.[] | select((.draft | not) and (.prerelease | not)) | "\(.published_at) \(.tag_name | ltrimstr("v"))"')" ||
        return 1
    while read -r published version; do
        [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        [[ "$published" < "$cutoff" || "$published" == "$cutoff" ]] || continue
        candidate="$(newer_version "${candidate:-0.0.0}" "$version")"
    done <<< "$releases"
    [[ -n "$current" && "$current" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && candidate="$(newer_version "${candidate:-0.0.0}" "$current")"
    [[ -n "$candidate" && "$candidate" != 0.0.0 ]] || {
        echo "No release of $repository is older than the cooldown cutoff $cutoff" >&2
        return 1
    }
    printf '%s\n' "$candidate"
}

# cooled_git_revision REMOTE REF [CURRENT_COMMIT]: the newest first-parent commit of REF that is older than the cutoff.
# Commit dates are set by whoever commits, so a commit counts only from the newest date among it and its first-parent
# ancestors: a tip dated before its own parent does not jump the queue. A deliberately backdated push still passes;
# GitHub releases and npm versions use server-side publish times instead.
cooled_git_revision() {
    local remote="$1" ref="$2" current="${3:-}" days cutoff work history candidate
    days="$(cooldown_days)" || return 1
    if [[ "$days" == 0 ]]; then
        git ls-remote "$remote" "$ref" | awk 'NR == 1 { print $1 }'
        return
    fi
    cutoff="$(cooldown_cutoff_epoch)" || return 1
    work="$(mktemp -d)"
    git -C "$work" init -q
    if ! git -C "$work" fetch -q --filter=blob:none --depth=1000 "$remote" "$ref" 2>/dev/null; then
        rm -rf "$work"
        echo "Could not fetch $ref from $remote" >&2
        return 1
    fi
    # Oldest first: a running maximum of commit dates gives the earliest moment each commit can have been public.
    history="$(git -C "$work" log --first-parent --reverse --format='%H %ct' FETCH_HEAD)"
    rm -rf "$work"
    candidate="$(awk -v cutoff="$cutoff" -v current="$current" '
        { if ($2 > newest) newest = $2 }
        newest <= cutoff { eligible = $1; eligible_at = NR }
        $1 == current { current_at = NR }
        END {
            if (current_at && current_at >= eligible_at) print current
            else if (eligible) print eligible
        }
    ' <<< "$history")"
    [[ "$candidate" =~ ^[0-9a-f]{40}$ ]] || {
        echo "No commit of $ref in $remote is older than the cooldown cutoff" >&2
        return 1
    }
    printf '%s\n' "$candidate"
}

# cooled_npm_version PACKAGE [CURRENT_VERSION]: the newest stable version published before the cutoff that still
# exists and is not above the latest dist-tag. The registry keeps publish times of unpublished versions, which are
# often the withdrawn compromised ones, so only versions still listed count, the current pin included.
cooled_npm_version() {
    local package="$1" current="${2:-}" cutoff
    cutoff="$(cooldown_cutoff)" || return 1
    npm view "$package" time versions dist-tags --json --silent | python3 -c '
import json, re, sys
cutoff, current = sys.argv[1], sys.argv[2]
data = json.load(sys.stdin)
times, listed = data.get("time", {}), set(data.get("versions", []))
latest = data.get("dist-tags", {}).get("latest", "")
stable = re.compile(r"^\d+\.\d+\.\d+$")
def key(version):
    return tuple(int(part) for part in version.split("."))
if not stable.match(latest):
    sys.exit("no stable latest dist-tag")
usable = lambda v: stable.match(v) and v in listed and key(v) <= key(latest)
eligible = [v for v, t in times.items() if usable(v) and t[:19] + "Z" <= cutoff]
if usable(current):
    eligible.append(current)
if not eligible:
    sys.exit("no version is older than the cooldown cutoff " + cutoff)
print(max(eligible, key=key))
' "$cutoff" "$current"
}
