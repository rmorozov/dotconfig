#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST="$REPO_ROOT/versions/vim-plugins"
# shellcheck source=scripts/release-cooldown.sh
source "$REPO_ROOT/scripts/release-cooldown.sh"
updated="$(mktemp)"
trap 'rm -f "$updated"' EXIT

printf '%s\n' '# name repository ref commit' > "$updated"
while read -r name repository ref current_commit; do
    [[ -n "${name:-}" && "$name" != "#" ]] || continue
    revision="$(cooled_git_revision "$repository" "$ref" "$current_commit")" || revision=""
    [[ "$revision" =~ ^[0-9a-f]{40}$ ]] || {
        echo "Could not resolve $name from $repository ($ref)" >&2
        exit 1
    }
    printf '%s %s %s %s\n' "$name" "$repository" "$ref" "$revision" >> "$updated"
done < "$MANIFEST"

mv "$updated" "$MANIFEST"
trap - EXIT
bash "$REPO_ROOT/scripts/generate-vim-plugin-lock.sh"
