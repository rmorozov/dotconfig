# --- Network, time, and domain login ---------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def check_network(machine):
    section("Network and time")
    result = run(["nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general"])
    if result is None:
        say("unchecked", "NetworkManager state: nmcli is not installed")
    elif result.returncode == 8:
        say("warning", "NetworkManager is not running; Wi-Fi, VPN and connectivity are unmanaged",
            next_step="systemctl status NetworkManager.service")
    elif broken("NetworkManager state", "nmcli", result):
        state, _, connectivity = result.stdout.strip().partition(":")
        if state.startswith("connected") and connectivity in ("full", "unknown", ""):
            say("ok", f"NetworkManager {state}" + (f", connectivity {connectivity}" if connectivity else ""))
        else:
            say("warning", f"NetworkManager {state or 'unknown'}, connectivity {connectivity or 'unknown'}"
                + ("; a captive portal may need a login" if connectivity == "portal" else ""),
                    next_step="nmcli general status; nmcli device")
        active = run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"])
        if broken("active connections", "nmcli", active):
            vpns = [line.split(":")[0] for line in active.stdout.splitlines()
                    if re.search(r":(vpn|wireguard|tun)(:|$)", line)]
            say("info", "VPN active: " + ", ".join(vpns) if vpns else "no VPN connection active")
            machine.vpns = vpns
    route = run(["ip", "-o", "route", "show", "default"])
    if broken("default route", "ip route", route) and not route.stdout.strip():
        say("warning", "no default route; nothing outside the local network is reachable",
            next_step="ip route; nmcli device")
    dns = run(["resolvectl", "dns"])
    if broken("DNS servers", "resolvectl", dns):
        servers = sorted({server for line in dns.stdout.splitlines() for server in line.partition(":")[2].split()})
        say("info" if servers else "warning", "DNS servers: " + ", ".join(servers) if servers else
            "no DNS servers configured")
    time = run(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "NTP"])
    if broken("clock synchronization", "timedatectl", time):
        values = dict(line.split("=", 1) for line in time.stdout.splitlines() if "=" in line)
        if values.get("NTPSynchronized") == "yes":
            say("ok", "clock synchronized with NTP")
        else:
            say("warning", "clock not synchronized with NTP" + (" (NTP is off)" if values.get("NTP") == "no" else "")
                + "; Kerberos refuses tickets when the clock is off by more than 5 minutes",
                    next_step="timedatectl timesync-status")
    check_domain(machine)


def check_domain(machine):
    if not machine.path("etc/sssd/sssd.conf").exists() and not machine.path("etc/sssd").is_dir():
        return
    result = run(["systemctl", "is-active", "sssd.service"])
    state = result.stdout.strip() if result else ""
    if state == "active":
        say("ok", "sssd is running")
    elif result is not None:
        say("warning", f"sssd is {state or 'not running'}; domain logins fail; see: systemctl status sssd")
    if not machine.privileged:
        say("unchecked", "SSSD caches and login logs need root; run: dotconfig machine status --sudo")
        return
    days = 7
    uptime = (machine.read("proc/uptime") or "").split()
    if machine.boot == 0 and uptime:
        days = max(1, -(-int(float(uptime[0])) // 86400))
    scripts = Path(__file__).resolve().parent
    # The status helper reads configuration as it is now; the log helper reports what happened, so its problems are
    # earlier incidents.
    levels = {"warning": "warning", "possible cause": "warning", "check failed": "failed", "not checked": "unchecked"}
    for title, command, past, next_step in (
            ("dotconfig creds status", [scripts / "credentials-inspect.py", "inspect"], False,
             "sudo sssctl config-check"),
            (f"dotconfig creds check-logs --days {days}", [scripts / "credentials-logs.py", "--days", str(days)], True,
             f"sudo dotconfig creds check-logs --days {days} --examples 5")):
        print(f"  {title}:")
        result = run(["python3"] + [str(part) for part in command] + [str(machine.root)], timeout=CREDS_TIMEOUT)
        for line in (result.stdout + result.stderr).splitlines():
            label, _, text = line.partition(": ")
            level = levels.get(label)
            if level and text:
                say(level, ("hypothesis: " if label == "possible cause" else "") + text, past=past,
                    next_step=next_step, where=f"{SECTION[0]} ({title})", indent="    ")
            else:
                print(f"    {line}" if line.strip() else "")
        if result.returncode == 124:
            say("failed", f"{title} did not finish within {CREDS_TIMEOUT:g} s; domain login health is not assessed")
        elif result.returncode != 0:
            say("failed", f"{title} exited {result.returncode}; its findings above are incomplete")
