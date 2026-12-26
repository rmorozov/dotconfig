# dotconfig status, doctor, report and compare

Inspect a machine without changing it:

```sh
dotconfig status
dotconfig doctor
dotconfig report
dotconfig report --json
```

Both commands compare installed chezmoi and mise versions with `versions/bootstrap-tools`, as well as the installed vim-plug file, Vim plugin commits, and CoC extension versions with the committed manifests. `status` reports every category before returning failure on drift, rather than stopping at the first missing package; `doctor` includes the same editor checks in its prerequisite diagnosis.

`report` reads the local state without changing it. Its versioned JSON form includes the repository and reviewed commits, profile, expected and installed dependency revisions, and dotfile/package drift. It does not include hostnames, private file contents, or absolute paths. Keep exported reports local unless you explicitly decide to share their machine metadata. The report returns successfully when it finds drift; inspect the `state` fields to decide whether to sync.

Save a report on each machine and compare them locally:

```sh
dotconfig report --json > machine-a.json
dotconfig compare machine-a.json
dotconfig compare machine-a.json machine-b.json
```

With one file, `compare` measures this machine against the saved report; with two, it works offline. It shows profile and OS for context, then only differing repository, package, dotfile, and pinned dependency fields. Exit status is 0 when those states match, 1 when they differ, and 2 for invalid input. Platform and role differences are context, since they may be intentional. Reports now record each native package baseline capability, its installed state, and its local version. Comparisons check shared capability presence across macOS and Ubuntu; they compare package versions only on the same OS. Refresh older saved reports to include this detail. `dotconfig packages --plan` shows available upgrades using the local package metadata. Reports contain machine metadata, so copy and store them according to your local privacy policy.

For differing states, `compare` groups suggested checks by repository, packages, bootstrap tools, runtimes, shell, and editor. The suggestions identify commands to inspect or explicitly converge on the affected machine; they do not choose which machine should lead or run an installation.

[Back to the README](../../README.md)
