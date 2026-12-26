#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

required_commands=(git python3 shellcheck zsh)
for command_name in "${required_commands[@]}"; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Missing validation dependency: $command_name" >&2
        exit 1
    }
done

while IFS= read -r action_line; do
    [[ "$action_line" =~ uses:[[:space:]]+[^@[:space:]]+@[0-9a-f]{40}([[:space:]]|$) ]] || {
        echo "GitHub Action is not pinned to a full commit SHA: $action_line" >&2
        exit 1
    }
done < <(grep -RhE 'uses:[[:space:]]+[^[:space:]]+@' .github/workflows)

shell_scripts=(install.sh packages/install.sh scripts/*.sh scripts/linux/*.sh)
shellcheck "${shell_scripts[@]}"
for script in "${shell_scripts[@]}"; do
    bash -n "$script"
done

bash scripts/test-editor-state.sh
bash scripts/test-add-vim-plugin.sh
bash scripts/test-vim-plugin-declarations.sh
bash scripts/test-reconsider-coc-extensions.sh
bash scripts/test-converge-vim.sh
bash scripts/test-bootstrap-tools.sh
bash scripts/test-bootstrap-downloader.sh
bash scripts/test-legacy-migration.sh
bash scripts/test-first-run-bootstrap.sh
bash scripts/test-install-for-user.sh
bash scripts/test-proxy.sh
bash scripts/test-proxy-secrets.sh
bash scripts/linux/test-credentials.sh
bash scripts/linux/test-credentials-logs.sh
bash scripts/linux/test-credentials-config.sh
bash scripts/linux/test-credentials-platform.sh
bash scripts/linux/test-machine-status.sh
bash scripts/test-runtime-versions.sh
bash scripts/test-node-version.sh
bash scripts/test-dotconfig-review.sh
bash scripts/test-includes.sh
python3 scripts/test-multi-user-sync.py
bash scripts/test-apt-recovery.sh
bash scripts/test-package-freshness.sh
bash scripts/test-update-runtime-versions.sh
bash scripts/test-update-bootstrap-tools.sh
bash scripts/test-mise-archive-checksum.sh
bash scripts/test-chezmoi-archive-checksum.sh
bash scripts/test-open-refresh-pr.sh
bash scripts/test-report-automation-health.sh
bash scripts/test-report.sh
python3 scripts/test-compare-reports.py
bash scripts/test-release-cooldown.sh
bash scripts/test-update-oh-my-zsh.sh
bash scripts/test-zsh-completions.sh
bash scripts/test-update-vim-plug.sh

for script in home/dot_config/zsh/*.zsh; do
    zsh -n "$script"
done

bash scripts/generate-coc-extensions.sh
bash scripts/generate-native-packages.sh
bash scripts/generate-vim-plugin-lock.sh
python3 scripts/check-vim-plugin-declarations.py
git diff --exit-code -- \
    home/dot_vim/coc-extensions.vim \
    home/dot_vim/plugin-lock.vim \
    packages/Brewfile \
    packages/ubuntu.txt

read -r vim_plug_revision vim_plug_blob < versions/vim-plug
[[ "$vim_plug_revision" =~ ^[0-9a-f]{40}$ && "$vim_plug_blob" =~ ^[0-9a-f]{40}$ ]]
test "$(git hash-object home/dot_vim/autoload/plug.vim)" = "$vim_plug_blob"
grep -Fq "https://raw.githubusercontent.com/junegunn/vim-plug/$vim_plug_revision/plug.vim" home/dot_vimrc

test -s home/dot_vimrc
grep -q '^" dotconfig vimrc:' home/dot_vimrc
grep -q 'call plug#begin' home/dot_vimrc
grep -q 'source ~/.vim/plugin-lock.vim' home/dot_vimrc
grep -q 'call plug#end' home/dot_vimrc
test -s home/dot_vim/plugin-lock.vim
test -s home/dot_vim/coc-extensions.vim

extension_count="$(grep -vc '^#' versions/coc-extensions)"
generated_extension_count="$(grep -c '@[0-9]' home/dot_vim/coc-extensions.vim)"
test "$extension_count" = "$generated_extension_count"
awk 'NR > 1 && $2 !~ /^[0-9]+\.[0-9]+\.[0-9]+/ { exit 1 }' versions/coc-extensions
awk 'NR > 1 && (NF < 2 || $2 !~ /^GHSA-/) { exit 1 }' versions/coc-extensions-disabled

overlap="$(
    comm -12 \
        <(awk 'NR > 1 { print $1 }' versions/coc-extensions | LC_ALL=C sort) \
        <(awk 'NR > 1 { print $1 }' versions/coc-extensions-disabled | LC_ALL=C sort)
)"
[[ -z "$overlap" ]] || {
    echo "CoC extensions cannot be both active and quarantined: $overlap" >&2
    exit 1
}

awk '
    NR == 1 { next }
    NF != 2 || seen[$1]++ || $1 !~ /^[A-Za-z0-9_.-]+$/ ||
        $2 !~ /^[A-Za-z0-9_.\/-]+$/ || $2 ~ /(^|\/)\.\.(\/|$)/ { invalid = 1 }
    END { exit invalid }
' versions/vim-plugin-locations
while read -r mapped_name _home_relative_dir; do
    [[ -n "${mapped_name:-}" && "$mapped_name" != "#" ]] || continue
    awk -v name="$mapped_name" '$1 == name { found = 1 } END { exit !found }' versions/vim-plugins || {
        echo "Unknown plugin location: $mapped_name" >&2
        exit 1
    }
done < versions/vim-plugin-locations

plugin_count="$(grep -vc '^#' versions/vim-plugins)"
lock_count="$(grep -c '^call s:DotconfigPin' home/dot_vim/plugin-lock.vim)"
test "$plugin_count" = "$lock_count"
awk 'NR > 1 && $4 !~ /^[0-9a-f]{40}$/ { exit 1 }' versions/vim-plugins

awk '
    NR == 1 { next }
    NF != 3 { exit 1 }
    $2 == "-" && $3 == "-" { exit 1 }
' packages/packages.tsv

grep -Eq '^[0-9a-f]{40}$' versions/oh-my-zsh
awk '
    BEGIN {
        required["chezmoi"] = "version"
        required["chezmoi-linux-arm64-sha256"] = "digest"
        required["chezmoi-linux-amd64-sha256"] = "digest"
        required["chezmoi-darwin-arm64-sha256"] = "digest"
        required["chezmoi-darwin-amd64-sha256"] = "digest"
        required["homebrew-installer"] = "revision"
        required["mise"] = "version"
        required["mise-linux-arm64-sha256"] = "digest"
        required["mise-linux-x64-sha256"] = "digest"
        required["mise-macos-arm64-sha256"] = "digest"
        required["mise-macos-x64-sha256"] = "digest"
    }
    NR == 1 { next }
    NF != 2 || !($1 in required) || seen[$1]++ { invalid = 1; next }
    required[$1] == "revision" && $2 !~ /^[0-9a-f]{40}$/ { invalid = 1 }
    required[$1] == "version" && $2 !~ /^[0-9]+\.[0-9]+\.[0-9]+$/ { invalid = 1 }
    required[$1] == "digest" && $2 !~ /^[0-9a-f]{64}$/ { invalid = 1 }
    END {
        for (key in required) {
            if (seen[key] != 1) invalid = 1
        }
        exit invalid
    }
' versions/bootstrap-tools

# Every scheduled workflow must be watched by the automation health workflow, or its failures go unseen.
while IFS= read -r workflow_file; do
    [[ "$workflow_file" == .github/workflows/automation-health.yml ]] && continue
    workflow_name="$(sed -n 's/^name:[[:space:]]*//p' "$workflow_file" | head -n 1)"
    grep -Fxq -- "      - $workflow_name" .github/workflows/automation-health.yml || {
        echo "Scheduled workflow is not watched by automation-health.yml: $workflow_name" >&2
        exit 1
    }
done < <(grep -l '^[[:space:]]*schedule:' .github/workflows/*.yml)
while IFS= read -r watched_name; do
    grep -Fxq -- "name: $watched_name" < <(grep -h '^name:' .github/workflows/*.yml) || {
        echo "automation-health.yml watches a workflow that does not exist: $watched_name" >&2
        exit 1
    }
done < <(sed -n '/^    workflows:$/,/^    types:/s/^      - //p' .github/workflows/automation-health.yml)

if grep -RE 'curl[^|]*\|[[:space:]]*(sh|bash)' install.sh scripts .github/workflows; then
    echo "Refusing streamed remote script execution." >&2
    exit 1
fi

echo "Static validation passed"
