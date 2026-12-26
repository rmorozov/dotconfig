# dotconfig vim

## Vim plugin revisions

The vim-plug manager itself is vendored at `home/dot_vim/autoload/plug.vim`, with its upstream commit and file hash recorded in `versions/vim-plug`. Its first-run fallback URL in the generated vimrc points to that exact commit. The **Refresh vim-plug** workflow proposes changes to both files nightly when upstream code changes; it stages the manager, pin, and fallback URL before updating the repository, and a later run repairs any interrupted partial update. The static validator checks that the vendored file and fallback URL match the pin.

Every Git-backed Vim plugin is pinned in `versions/vim-plugins`. Plugins installed outside vim-plug's default `~/.vim/plugged/<name>` directory are listed in `versions/vim-plugin-locations` using a home-relative path; `fzf` currently uses `~/.fzf`. Pass a home-relative directory as the third argument to `scripts/add-vim-plugin.sh` to create the matching Vim declaration and location entry together. Chezmoi deploys the generated `~/.vim/plugin-lock.vim`, which applies exact commit constraints before vim-plug finishes initialization. Existing `do` hooks therefore run against the pinned revision.

Run `dotconfig vim` to converge a machine. The installer, `dotconfig vim`, and `dotconfig sync` verify the installed vim-plug file, Vim plugin commits, and CoC extension versions before reporting success. The **Refresh Vim plugins** workflow resolves the configured upstream branch for each plugin nightly and opens a reviewable PR containing both the manifest and generated lock.

## CoC extension versions

Configured CoC extensions are installed as exact npm versions generated from `versions/coc-extensions`. They converge through the existing `dotconfig vim` command. The **Refresh CoC extensions** workflow proposes version bumps nightly without changing `coc.nvim` or `home/dot_vimrc`.

Extensions removed because of unresolved advisories remain recorded in `versions/coc-extensions-disabled`, together with the advisory that caused quarantine. The **Reconsider quarantined CoC extensions** workflow audits each package's latest release nightly with lifecycle scripts disabled. Vulnerable packages remain quiet and disabled; when a package resolves without high-severity npm advisories, automation removes it from quarantine and opens a reviewable PR restoring the same exact version it audited.

## The vimrc

`home/dot_vimrc` was generated once by [vim-bootstrap](https://github.com/editor-bootstrap/vim-bootstrap) for C, Python and Go with the molokai theme, and is now maintained in this repository like any other dotfile. It is no longer regenerated from the website: edit it directly, keep personal additions in `home/dot_vimrc.local` and `home/dot_vimrc.local.bundles`, and add plugins with `scripts/add-vim-plugin.sh` so the pins stay in step.

[Back to the README](../../README.md)
