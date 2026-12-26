# dotconfig runtimes

mise supplies the same runtime versions on macOS and Ubuntu:

- Node.js tracks the current LTS line;
- Go tracks the latest stable release;
- Python tracks the latest stable 3.14 patch release.

The committed file contains exact versions, so machines do not resolve moving aliases independently. `versions/runtime-channels` records each tool's refresh selector, executable, and version argument. To add a runtime, add one row there and its exact pin under `[tools]` in `home/dot_config/mise/config.toml`. The nightly updater checks that the lists agree, and platform CI executes each tool using the declared command. Installation and status checks use the exact pins even when invoked inside a project with its own mise configuration. The **Refresh runtime versions** workflow runs nightly, rewrites those pins from the allowed channels, and opens a pull request for review. After merging one, run `dotconfig update` and then `dotconfig runtimes` on each machine.

[Back to the README](../../README.md)
