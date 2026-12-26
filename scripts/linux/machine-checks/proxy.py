# --- Proxy and TLS ---------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


PROXY_KEYS = ("http_proxy", "https_proxy", "no_proxy")
CA_KEYS = ("SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "GIT_SSL_CAINFO",
           "NODE_EXTRA_CA_CERTS")
DEFAULT_PROXY = "http://127.0.0.1:3128"


def userinfo(url):
    """The credentials part of a proxy URL, to compare and never to print; "" when there is none."""
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        return ""
    return netloc.rsplit("@", 1)[0] if "@" in netloc else ""


def redact(url):
    """A proxy URL without its credentials."""
    try:
        parts = urlsplit(url)
        if parts.username or parts.password:
            return parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]).geturl()
    except ValueError:
        return "<unparsable URL>"
    return url


def proxy_contexts(machine):
    """(label, consequence, variables) for each environment a program of the target can inherit."""
    contexts = []
    if not machine.privileged and machine.user == machine.invoker:
        contexts.append(("this shell", "commands run from this shell", dict(os.environ)))
    flags = machine.user_flags() if machine.reach else None
    result = run(["systemctl"] + flags + ["show-environment"]) if flags else None
    if result is not None and result.returncode == 0:
        values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        contexts.append(("the user manager", "desktop apps and user services", values))
    elif flags:
        say("unchecked", "user manager environment: " + failure("systemctl show-environment", result))
    environment = machine.read("etc/environment")
    if environment is not None:
        values = {}
        for line in environment.splitlines():
            matched = re.match(r"^\s*(?:export\s+)?(\w+)=(.*)$", line)
            if matched:
                values[matched.group(1)] = matched.group(2).strip().strip("\"'")
        contexts.append(("/etc/environment", "new login sessions", values))
    return contexts


def check_proxy(machine, probes):
    section("Proxy and TLS")
    configured, endpoint, bypass = "unmanaged", DEFAULT_PROXY, ""
    if machine.target and machine.reach:
        state = home_path(machine) / ".config/dotconfig"
        mode = (state / "proxy.mode")
        try:
            configured = mode.read_text().strip() or "unmanaged"
        except OSError:
            pass
        try:
            local = (state / "proxy.local").read_text()
            matched = re.search(r"https_proxy=[\"']?([^\"'\s]+)", local)
            endpoint = matched.group(1) if matched else endpoint
            matched = re.search(r"no_proxy=[\"']?([^\"'\s]+)", local)
            bypass = matched.group(1) if matched else ""
        except OSError:
            pass
        say("info", f"dotconfig proxy is {configured}" + (f" ({redact(endpoint)})" if configured == "on" else ""))
    elif machine.target:
        say("unchecked", f"{machine.user}'s proxy setting needs --sudo")
    contexts = proxy_contexts(machine)
    for label, consequence, values in contexts:
        lower = {key: values.get(key) for key in PROXY_KEYS}
        upper = {key: values.get(key.upper()) for key in PROXY_KEYS}
        for key in ("http_proxy", "https_proxy"):
            if lower[key] and upper[key] and lower[key] != upper[key]:
                say("warning", f"{label}: {key}={redact(lower[key])} but {key.upper()}={redact(upper[key])}; tools "
                               "that read different cases go to different proxies", next_step="dotconfig proxy status")
        if lower["no_proxy"] and upper["no_proxy"] and lower["no_proxy"] != upper["no_proxy"]:
            say("info", f"{label}: no_proxy and NO_PROXY differ, so bypasses depend on the tool")
        https = lower["https_proxy"] or upper["https_proxy"]
        if configured == "on" and not https:
            say("warning", f"{label} has no https_proxy although dotconfig proxy is on: {consequence} connect "
                           "directly and fail where only the proxy is allowed", next_step="dotconfig proxy status")
        elif configured == "on" and https.rstrip("/") != endpoint.rstrip("/"):
            proxy_match(label, https, endpoint)
        elif configured == "off" and https:
            say("warning", f"{label} still sets https_proxy={redact(https)} although dotconfig proxy is off",
                next_step="dotconfig proxy status")
        for key in CA_KEYS:
            if values.get(key):
                ca_file(machine, label, key, values[key])
    if contexts:
        say("info", "environments inspected: " + ", ".join(label for label, _, _ in contexts))
    if configured == "on":
        listener(endpoint)
    routes = probe_routes(contexts, configured, endpoint, bypass) if probes else []
    for probe in probes:
        for labels, route in routes:
            probe_endpoint(machine, probe, labels, route)


def proxy_match(label, https, endpoint):
    """An environment's proxy against proxy.local's: the redacted URLs hide the credentials, so those are compared
    apart, and never printed."""
    ours, theirs = userinfo(endpoint), userinfo(https)
    if redact(https).rstrip("/") != redact(endpoint).rstrip("/"):
        say("warning", f"{label} uses proxy {redact(https)}, not the configured {redact(endpoint)}",
            next_step="dotconfig proxy status")
    elif ours and not theirs:
        say("info", f"{label} uses the configured proxy {redact(https)} without the credentials in proxy.local")
    elif theirs and theirs != ours:
        say("warning", f"{label} uses the configured proxy {redact(https)} with "
            + ("other credentials than proxy.local" if ours else "credentials that proxy.local does not set")
            + "; the proxy may refuse them", next_step="dotconfig proxy status")
    else:
        say("ok", f"{label} uses the configured proxy {redact(https)}")


def ca_file(machine, label, key, value):
    path = machine.path(value.lstrip("/"))
    if not path.exists():
        say("warning", f"{label}: {key}={value} does not exist; TLS fails for tools that use it",
            next_step=f"ls -l {value}")
    elif machine.target:
        blocked = inspector.access_check(machine.root, path, path.stat(), identity(machine), 4)
        if blocked and blocked[0] == "warning":
            say("warning", f"{label}: {key}={value} is not readable by {machine.user}", next_step=f"namei -l {value}")


def listener(endpoint):
    try:
        parts = urlsplit(endpoint)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        say("warning", "the configured proxy URL cannot be parsed", next_step="dotconfig proxy status")
        return
    if host not in ("127.0.0.1", "localhost", "::1"):
        say("info", f"proxy {host}:{port} is remote and not contacted without --probe")
        return
    try:
        with socket.create_connection((host, port), timeout=2):
            say("ok", f"a proxy listens on {host}:{port}")
    except OSError as exc:
        say("warning", f"nothing listens on {host}:{port} ({exc.strerror or exc}); with the proxy on, every proxied "
                       "connection fails until the local proxy (Px, cntlm-gss) runs",
                           next_step="dotconfig proxy status")


def resolve(host, port, timeout=5):
    """getaddrinfo with a deadline; (addrinfo entries, error). The entries are reused to connect, so DNS is asked
    once and only within this deadline."""
    found = {}

    def lookup():
        try:
            found["addresses"] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            found["error"] = exc
    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        return None, f"no answer within {timeout} s"
    if "error" in found:
        return None, str(found["error"])
    return found["addresses"], None


def connect(addresses, timeout=5):
    """A TCP connection to the first resolved address that answers, all attempts sharing one deadline."""
    deadline = time.monotonic() + timeout
    error = OSError("no address")
    for index, (family, kind, proto, _, address) in enumerate(addresses):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sock = socket.socket(family, kind, proto)
        # Later addresses keep a share of the deadline, so one silent address cannot use it all.
        sock.settimeout(max(remaining / (len(addresses) - index), 0.5))
        try:
            sock.connect(address)
            return sock, None
        except OSError as exc:
            sock.close()
            error = exc
    return None, error


def response_header(sock, timeout=5, limit=16384):
    """The proxy's complete response header to CONNECT; tunnel data starts only after its blank line."""
    deadline, data = time.monotonic() + timeout, b""
    while b"\r\n\r\n" not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise OSError(f"no complete response header within {timeout} s")
        if len(data) > limit:
            raise OSError(f"response header longer than {limit} bytes")
        sock.settimeout(remaining)
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("connection closed before the response header ended")
        data += chunk
    header, _, rest = data.partition(b"\r\n\r\n")
    return header.decode("latin-1", "replace"), rest


def bypassed(host, no_proxy):
    for entry in no_proxy.split(","):
        entry = entry.strip().lower()
        if entry == "*":
            return True
        entry = entry[2:] if entry.startswith("*.") else entry.lstrip(".")
        if entry and (host.lower() == entry or host.lower().endswith("." + entry)):
            return True
    return False


def probe_routes(contexts, configured, endpoint, bypass):
    """(labels, values) for each distinct proxy, bypass and trust setting the account's programs would use, so
    each probe takes the route of a real environment and says which."""
    routes = []
    for label, _, values in contexts:
        route = {key: values.get(key) or values.get(key.upper()) or "" for key in PROXY_KEYS}
        route.update({key: values.get(key, "") for key in CA_KEYS})
        for labels, known in routes:
            if known == route:
                labels.append(label)
                break
        else:
            routes.append(([label], route))
    if configured == "on" and not any(route["https_proxy"].rstrip("/") == endpoint.rstrip("/") for _, route in routes):
        route = dict.fromkeys(PROXY_KEYS + CA_KEYS, "")
        route.update(https_proxy=endpoint, no_proxy=bypass)
        routes.append((["the dotconfig proxy setting, which no inspected environment uses yet"], route))
    if not routes:
        routes.append((["a direct connection, as no environment was inspected"], dict.fromkeys(PROXY_KEYS + CA_KEYS, "")))
    return routes


def trust(machine, route, name):
    """A verifying TLS context from this route's own SSL_CERT_FILE and SSL_CERT_DIR (OpenSSL's variables), else
    OpenSSL's built-in locations, never this diagnostic process's environment. None when the account cannot
    read what it is told to trust."""
    defaults = ssl.get_default_verify_paths()
    cafile = machine.path(route["SSL_CERT_FILE"].lstrip("/")) if route["SSL_CERT_FILE"] else None
    capath = machine.path(route["SSL_CERT_DIR"].lstrip("/")) if route["SSL_CERT_DIR"] else None
    for key, path, want in (("SSL_CERT_FILE", cafile, 4), ("SSL_CERT_DIR", capath, 5)):
        if path is None:
            continue
        if not path.exists():
            say("warning", f"{name}: {key}={route[key]} does not exist, so TLS fails here",
                next_step="dotconfig proxy status")
            return None
        if machine.target:
            blocked = inspector.access_check(machine.root, path, path.stat(), identity(machine), want)
            if blocked and blocked[0] == "warning":
                say("warning", f"{name}: {key}={route[key]} is not readable by {machine.user}, so TLS fails here",
                    next_step=f"namei -l {route[key]}")
                return None
    if cafile is None and capath is None:
        cafile = defaults.openssl_cafile if os.path.isfile(defaults.openssl_cafile) else None
        capath = defaults.openssl_capath if os.path.isdir(defaults.openssl_capath) else None
    if cafile is None and capath is None:
        say("unchecked", f"{name}: no trusted certificate locations found to verify with")
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile=str(cafile) if cafile else None, capath=str(capath) if capath else None)
    except (ssl.SSLError, OSError) as exc:
        say("warning", f"{name}: the trusted certificates cannot be loaded ({clean(str(exc), 120)})",
            next_step=f"openssl x509 -noout -subject -in {cafile}" if cafile else f"ls -l {capath}")
        return None
    return context


def probe_endpoint(machine, probe, labels, route):
    """DNS, TCP, proxy CONNECT and a verified TLS handshake, each bounded, so a failure names its stage."""
    host, _, port = probe.rpartition(":") if probe.count(":") == 1 else (probe, "", "443")
    port = int(port) if port.isdigit() else 443
    name = f"probe {host}:{port} ({', '.join(labels)})"
    proxy = route["https_proxy"] if not bypassed(host, route["no_proxy"]) else ""
    try:
        via = urlsplit(proxy) if proxy else None
        connect_host, connect_port = (via.hostname, via.port or 80) if via else (host, port)
    except ValueError:
        say("warning", f"{name}: the proxy URL {redact(proxy)} cannot be parsed", next_step="dotconfig proxy status")
        return
    if via and via.scheme != "http":
        say("unchecked", f"{name}: probing through a {via.scheme} proxy is not supported")
        return
    others = [f"{key}={route[key]}" for key in CA_KEYS[2:] if route[key]]
    if others:
        say("info", f"{name}: verified with OpenSSL's SSL_CERT_FILE and SSL_CERT_DIR; tools that read "
                    f"{', '.join(others)} use those instead, which this probe does not exercise")
    context = trust(machine, route, name)
    if context is None:
        return
    addresses, error = resolve(connect_host, connect_port)
    if error:
        say("warning", f"{name}: DNS for {connect_host} failed ({error})", next_step=f"resolvectl query {connect_host}")
        return
    raw, error = connect(addresses)
    if raw is None:
        say("warning", f"{name}: TCP connection to {connect_host}:{connect_port} failed ({error.strerror or error})",
            next_step=f"nc -vz {connect_host} {connect_port}")
        return
    with raw:
        if via:
            try:
                raw.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
                header, early = response_header(raw)
            except OSError as exc:
                say("warning", f"{name}: the proxy did not answer CONNECT ({exc.strerror or exc})",
                    next_step=f"curl -v -x {redact(proxy)} https://{host}:{port}/")
                return
            status = header.split("\r\n", 1)[0]
            code = status.split()[1] if len(status.split()) > 1 else "?"
            if not code.startswith("2"):
                hint = {"407": "the proxy wants authentication: a Kerberos ticket (kinit) or its own credentials",
                        "403": "the proxy policy refuses this destination",
                        "502": "the proxy could not reach the destination"}.get(code, "the proxy refused the tunnel")
                say("warning", f"{name}: proxy answered {clean(status, 80)}; {hint}",
                    next_step="klist" if code == "407" else f"curl -v -x {redact(proxy)} https://{host}:{port}/")
                return
            if early:
                say("warning", f"{name}: the proxy sent data before the TLS handshake began; it does not tunnel",
                    next_step=f"curl -v -x {redact(proxy)} https://{host}:{port}/")
                return
        raw.settimeout(5)
        try:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                say("ok", f"{name}: TLS verified ({tls.version()})" + (f" through proxy {via.hostname}" if via else ""))
        except ssl.SSLCertVerificationError as exc:
            say("warning", f"{name}: certificate not trusted ({exc.verify_message}); hypotheses: a TLS-inspecting "
                           "proxy whose CA this environment does not trust, or a server misconfiguration",
                next_step=f"openssl s_client -connect {host}:{port} -servername {host} -showcerts"
                          + (f" -proxy {via.hostname}:{connect_port}" if via else ""))
        except (ssl.SSLError, OSError) as exc:
            say("warning", f"{name}: TLS handshake failed ({clean(str(exc), 120)})",
                next_step=f"openssl s_client -connect {host}:{port} -servername {host}"
                          + (f" -proxy {via.hostname}:{connect_port}" if via else ""))
