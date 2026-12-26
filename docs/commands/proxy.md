# dotconfig proxy

For a local Kerberos-aware proxy such as Px, cntlm-gss, or proxy-detox listening on `127.0.0.1:3128`, start that service with your usual machine-specific setup, then run:

```sh
dotconfig proxy on
dotconfig proxy status
dotconfig proxy off
```

The built-in endpoint is `http://127.0.0.1:3128` for HTTP and HTTPS requests, with localhost bypassed. Dotconfig does not start the service, acquire Kerberos tickets, or probe connectivity. If the proxy stops or its ticket expires, requests through it fail until you restore the service or turn the switch off. For a new machine before `dotconfig` is installed, run `bash scripts/proxy.sh on` before `bash install.sh`.

Extend the bypass list in `~/.config/dotconfig/no-proxy.local`, one entry per line. Blank lines and `#` comments are ignored, duplicate entries are removed, and `localhost,127.0.0.1,::1` remain in the list:

```sh
mkdir -p ~/.config/dotconfig
chmod 700 ~/.config/dotconfig
cat > ~/.config/dotconfig/no-proxy.local <<'EOF'
# Internal services that should bypass the local proxy
.internal.example
git.internal.example
EOF
chmod 600 ~/.config/dotconfig/no-proxy.local
dotconfig proxy on
```

Run `dotconfig proxy on` again after editing the list to update the persistent files and current managed Zsh shell. Other shells should be restarted. Different clients interpret bypass patterns differently; verify domain suffixes or CIDR entries against the tools you use. To change the local proxy port or set additional environment variables, optionally use `~/.config/dotconfig/proxy.local` as private shell code. Both optional files should have mode `0600`; their contents are never committed or displayed by `status`.

On Ubuntu, `on` also adds a marked block to `/etc/environment` if it has no existing proxy assignments, and creates `/etc/apt/apt.conf.d/10-proxy.conf` if the APT configuration directory has no proxy settings. Both operations require `sudo`. APT ignores `no_proxy` once a proxy is configured, so exact host names from the bypass list are written as `DIRECT` entries; domain suffixes and CIDR ranges cannot be expressed there. It adds a marked block to the current user's `~/.npmrc` if that file has no proxy keys; this applies on both platforms. `off` removes only dotconfig's blocks and deletes a file only when that block was its sole content. Existing settings are preserved and can remain effective after `off`. The system environment takes effect for new login sessions; APT and npm read their configuration on the next invocation. This does not configure system services already running, nor does it change macOS system-wide proxy settings.

The loader exports the local endpoint and optional profile overrides to curl, Git, Homebrew, mise, npm and other tools that honor proxy environment variables. It also sets `NODE_USE_ENV_PROXY=1` so the built-in `fetch` of Node.js 24 uses the proxy. [docs/proxy-clients.md](../proxy-clients.md) lists how each client reads these settings and the known gaps. For APT without persistent proxy settings, dotconfig passes them through `sudo --preserve-env`; a restrictive local sudo policy may require a separate APT setup. Only credential-free loopback proxy URLs are allowed in the persisted files. Existing proxy settings inside Git, npm, APT or other tools can take precedence and are not edited by this switch. Before the first on/off command, existing environment settings remain untouched. An explicit `off` removes inherited proxy environment variables from managed shells and dotconfig operations, including `ALL_PROXY`.

[Back to the README](../../README.md)
