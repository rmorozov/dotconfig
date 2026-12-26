#!/usr/bin/env python3
"""Ubuntu 26.04 machine health for dotconfig machine status: what failed, why, and how long boot and login took.

Everything here is read-only and runs unprivileged. A check that needs root or the system journal says so as
"not checked" instead of failing or calling sudo. Files under /proc, /sys, /etc, /run and /var are read from the
inspected root so fixtures can exercise them; commands are found on PATH. Log lines are quoted with values of
settings named like passwords or secrets hidden, but they can include user and host names.
"""

import argparse
import ast
import email.utils
import glob
import json
import os
import pwd
import re
import importlib.util
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

_spec = importlib.util.spec_from_file_location("credentials_inspect", Path(__file__).with_name("credentials-inspect.py"))
inspector = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inspector)

# A problem is current state ("warning"), a logged incident not seen to clear ("earlier"), or one that cleared
# afterwards ("recovered"); the summary and exit status count them apart.
LABELS = {"unchecked": "not checked", "failed": "check failed"}
PROBLEMS = ("warning", "earlier", "recovered")
# Text that already tells the reader what to run next.
NEXT_MARKERS = ("see: ", "run: ", "to rule it out: ", "try: ")
# A sensitive key, bare or quoted as in JSON or Python reprs, and its value: a quoted value up to its closing quote,
# escaped quotes included, else the rest of the line, since an unquoted value may contain spaces.
PRIVATE_VALUE = re.compile(r"""((?:\\?["'])?\b\w*(?:authtok|password|passwd|secret|token)\w*(?:\\?["'])?\s*[=:]\s*)"""
                           r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\S.*$)""", re.I)
COUNTS = {}
FINDINGS = []
SECTION = [""]

# Journal message IDs from systemd's catalog.
SYSTEM_STARTUP = "b07a249cd024414a82dd00cd181378ff"
USER_STARTUP = "eed00a68ffd84e31882105fd973abdd1"
UNIT_STARTED = "39f53479d3a045ac8e11786248231fbf"
COREDUMP = "fc2e22bc6ee647b6b90729ab34a250b1"

GRAPHICAL_PAM = re.compile(r"^(gdm-(?!launch-environment)\S+|login|sddm|lightdm)$")
SLOW_LOGIN_SECONDS = 30
CREDS_TIMEOUT = float(os.environ.get("DOTCONFIG_MACHINE_CREDS_TIMEOUT", "300"))
# Resolving one account's groups longer than this makes every login, sudo and file-access check wait.
SLOW_GROUPS = float(os.environ.get("DOTCONFIG_MACHINE_SLOW_GROUPS", "2"))


def say(level, message, past=False, recovered=None, next_step=None, where=None, indent=""):
    """Print one finding. past: the evidence is a logged event (this boot or the one before), not current state;
    recovered: the condition was seen to clear afterwards (True), or not; next_step: the command to look further,
    added when the message does not already name one; where: what reported it, when not the section itself."""
    if next_step and level == "warning" and not any(marker in message for marker in NEXT_MARKERS):
        message += f"; see: {next_step}"
    if level == "warning" and past:
        level = "recovered" if recovered else "earlier"
    COUNTS[level] = COUNTS.get(level, 0) + 1
    FINDINGS.append((level, where or SECTION[0], message))
    print(f"{indent}{LABELS.get(level, level)}: {message}")


def incident(message, recovered=None, next_step=None):
    """A problem known from the logs: something that happened, which may or may not still hold."""
    say("warning", message, past=True, recovered=recovered, next_step=next_step)


def section(title):
    SECTION[0] = title
    print(f"\n{title}:")


def run(command, timeout=60):
    """Run a read-only command; None when it is not installed. A timeout reads as exit status 124."""
    if not shutil.which(command[0]):
        return None
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", check=False,
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        # The full command, so a stalled query can be rerun by hand.
        return subprocess.CompletedProcess(command, 124, "", f"timed out after {timeout} s: {shlex.join(command)}")


def failure(name, result):
    if result is None:
        return f"{name} is not installed"
    lines = [line.strip() for line in (result.stderr + "\n" + result.stdout).splitlines() if line.strip()]
    return f"{name} exited {result.returncode}: {clean(lines[0]) if lines else 'no output'}"


def broken(what, name, result, ok=(0,)):
    """Report a diagnostic that is installed but did not work, so the assessment is marked incomplete. True when
    result is usable; False when the tool is missing (not applicable here) or failed."""
    if result is None:
        return False
    if result.returncode in ok:
        return True
    say("failed", f"{what}: {failure(name, result)}")
    return False


def clean(text, limit=200):
    text = PRIVATE_VALUE.sub(r"\1<hidden>", " ".join(str(text).split()))
    return text if len(text) <= limit else text[:limit - 3] + "..."


def seconds(usec):
    value = usec / 1e6
    if value >= 60:
        return f"{int(value // 60)} min {value % 60:.0f} s"
    return f"{value:.1f} s"


# How long a restarted service must have stayed up since its last start before it counts as recovered.
STABLE = 600


def uptime_seconds(machine):
    value = (machine.read("proc/uptime") or "").split()
    return float(value[0]) if value else None


def up_since_boot(props, uptime):
    """Seconds a unit has been active, from its monotonic start time; None when that is unknown."""
    entered = props.get("ActiveEnterTimestampMonotonic", "")
    if uptime is None or not entered.isdigit() or int(entered) == 0:
        return None
    return max(0.0, uptime - int(entered) / 1e6)


def restart_outcome(props, up_for):
    """(past, recovered, note) for a unit that restarted. A unit restarting now is a current problem; one that runs
    counts as recovered only after STABLE seconds up, since a crash loop is also active between crashes."""
    state, sub = props.get("ActiveState", ""), props.get("SubState", "")
    if sub == "auto-restart" or state in ("activating", "deactivating"):
        return False, None, f"; it is restarting now ({sub or state})"
    if state != "active":
        return True, False, f"; it is {state or 'not running'} now"
    if up_for is None:
        return True, False, "; it runs now, but how long it has stayed up is unknown"
    if up_for < STABLE:
        return True, False, f"; it runs, but only {seconds(up_for * 1e6)} since its last start"
    return True, True, f"; it has run {seconds(up_for * 1e6)} since its last start"


def owner_label(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"uid {uid}"


def plural(count, word):
    return f"{count} {word}" + ("" if count == 1 else "s")


def invoking_uid(user):
    """The UID of the account that ran sudo; None when unknown."""
    if os.environ.get("SUDO_UID", "").isdigit():
        return int(os.environ["SUDO_UID"])
    try:
        return pwd.getpwnam(user).pw_uid
    except (KeyError, TypeError):
        return None


def resolve_account(name):
    """The account as NSS resolves it, the way login sees it: name, uid, gid, home, shell and all group ids.
    Domain accounts come from SSSD here, so the home is never guessed from the login name."""
    if not name:
        return None
    result = run(["getent", "passwd", name])
    if result is None or result.returncode != 0:
        return None
    fields = result.stdout.strip().split("\n")[0].split(":")
    if len(fields) < 7 or not fields[2].isdigit() or not fields[3].isdigit():
        return None
    started = time.monotonic()
    groups = run(["id", "-G", fields[0]])
    took = time.monotonic() - started
    gids = tuple(int(g) for g in groups.stdout.split() if g.isdigit()) if groups and groups.returncode == 0 else ()
    return {"name": fields[0], "uid": int(fields[2]), "gid": int(fields[3]), "home": fields[5], "shell": fields[6],
            "gids": gids or (int(fields[3]),), "groups_took": took}


class Machine:
    def __init__(self, root, boot, target=None):
        self.root = Path(root)
        self.boot = boot
        self.system_journal = None
        override = os.environ.get("DOTCONFIG_MACHINE_TEST_PRIVILEGED")
        self.privileged = override == "1" if override is not None else os.geteuid() == 0
        self.user = os.environ.get("SUDO_USER") if self.privileged else None
        self.user = self.user or os.environ.get("USER") or ""
        self.uid = invoking_uid(self.user) if self.privileged else os.getuid()
        self.kernel_entries = None
        self.hinted = False
        self.journal_failures = set()
        self.free_kib = {}
        self.vpns = None
        self.rules = None
        self.user_entries = None
        self.manager_environment = None
        self.settings_noted = False
        self.invoker = self.user
        # The account the user-level checks inspect: --user, else whoever ran the command (through sudo or not).
        self.target = resolve_account(target or self.user)
        if self.target:
            self.user, self.uid = self.target["name"], self.target["uid"]
        elif target:
            self.user, self.uid = target, None
        # Without root, another account's files, manager and environment are out of reach.
        self.reach = self.privileged or self.user == self.invoker

    def path(self, relative):
        return self.root / relative

    def read(self, relative):
        try:
            return self.path(relative).read_text(errors="replace")
        except OSError:
            return None

    def journal(self, *args, user=False):
        """Journal entries as dicts for this boot, oldest first; None when journalctl is missing or fails."""
        command = ["journalctl", "--no-pager", "-q", "-o", "json", "-b", str(self.boot)]
        result = run(command + (["--user"] if user else []) + list(args), timeout=120)
        if result is None:
            return None
        if result.returncode not in (0, 1) and not result.stdout:
            if "No such boot" not in result.stderr and "not available" not in result.stderr:
                key = failure("journalctl", result)
                if key not in self.journal_failures:
                    self.journal_failures.add(key)
                    say("failed", "journal query: " + key)
            return None
        entries = []
        for line in result.stdout.splitlines():
            if not line.startswith("{"):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("MESSAGE")
            if isinstance(message, list):
                entry["MESSAGE"] = bytes(value & 0xFF for value in message).decode(errors="replace")
            elif not isinstance(message, str):
                entry["MESSAGE"] = ""
            entries.append(entry)
        return entries

    def sees_system_journal(self):
        """Whether the system journal is readable: PID 1 logs in every boot, but only root, adm and
        systemd-journal members see it."""
        if self.system_journal is None:
            entries = self.journal("-n", "1", "_PID=1")
            self.system_journal = bool(entries)
        return self.system_journal

    def journal_hint(self):
        if self.privileged:
            return "the journal has no system entries for this boot; is systemd-journald running?"
        if self.hinted:
            return "needs the system journal (see above)"
        self.hinted = True
        return ("the system journal is not readable by this account; run dotconfig machine status --sudo, or add "
                "the account to the adm group (sudo usermod -aG adm $USER, then log in again)")

    def expectations(self):
        """The override files, read (and their mistakes reported) once."""
        if self.rules is None:
            self.rules = expectation_overrides(self)
        return self.rules

    def user_log(self):
        """The account's own warnings and errors this boot, from its processes; empty when out of reach."""
        if self.user_entries is None:
            reachable = self.uid is not None and self.reach
            self.user_entries = (self.journal("-p", "4", f"_UID={self.uid}", user=not self.privileged) or []
                                 if reachable else [])
        return self.user_entries

    def user_flags(self):
        """systemctl flags that reach the invoking user's manager, also from root under sudo."""
        if not self.privileged:
            return ["--user"]
        return ["--user", "-M", f"{self.user}@"] if self.user and self.user != "root" else None


# --- Check areas ------------------------------------------------------------------------------------------------

# One file per area in machine-checks/, executed here in this order. They share this module's helpers and state
# (findings, counts, the current section), and a fixture that replaces a helper such as run() on this module
# replaces it for every area. The order is the definition order of the former single file.
CHECK_FILES = ("system", "timing", "services", "journal", "kernel", "storage", "account", "installation", "proxy",
               "expected", "network", "domain", "desktop", "desktop_components", "polkit", "indexing", "packages",
               "hardware")
for _name in CHECK_FILES:
    _path = Path(__file__).resolve().with_name("machine-checks") / f"{_name}.py"
    exec(compile(_path.read_text(encoding="utf-8"), str(_path), "exec"), globals())
del _name, _path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=int, default=0, help="journal boot offset: 0 this boot, -1 the one before")
    parser.add_argument("--examples", type=int, default=1, help="log lines to quote per finding")
    parser.add_argument("--user", help="account whose installation, session and environment are inspected")
    parser.add_argument("--probe", action="append", default=[], metavar="HOST[:PORT]",
                        help="also test DNS, connection, proxy and TLS to this endpoint (bounded, verification kept)")
    parser.add_argument("--probe-domain", action="store_true",
                        help="also look up the DNS records clients use to find the domain controllers")
    parser.add_argument("root", nargs="?", default="/")
    args = parser.parse_args()
    machine = Machine(args.root, args.boot, args.user)
    if args.boot != 0:
        print(f"Journal sections read boot {args.boot}; disk, memory, network, and unit state are current.")
    check_system(machine)
    check_account(machine)
    check_timing(machine)
    check_services(machine)
    check_expected(machine)
    check_journal(machine, args.examples)
    check_kernel(machine, args.examples)
    check_storage(machine)
    check_memory(machine)
    check_load(machine)
    check_network(machine)
    check_domain_login(machine, args.probe_domain)
    check_desktop(machine)
    check_polkit(machine)
    check_indexing(machine)
    check_proxy(machine, args.probe)
    check_installation(machine)
    check_packages(machine)
    check_hardware(machine)
    digest()
    text, status = summary(COUNTS)
    print(f"\nSummary: {text}")
    return status


def digest():
    """Current problems again, together, then where the earlier incidents are: the report above is long, and
    what still holds is what to act on first."""
    current = [(where, message) for level, where, message in FINDINGS if level == "warning"]
    earlier = {}
    for level, where, _ in FINDINGS:
        if level in ("earlier", "recovered"):
            earlier[where] = earlier.get(where, 0) + 1
    if current:
        section("Needs attention now")
        for where, message in current:
            print(f"  - {where}: {clean(message, 160)}")
    if earlier:
        print("\nEarlier incidents (lines marked earlier or recovered above): "
              + ", ".join(f"{count} in {where}" for where, count in earlier.items()))


def summary(counts):
    """The verdict and exit status: 1 problems found, 3 assessment incomplete (a diagnostic failed) without
    problems, 0 healthy within the checked scope. Not checked items are expected limits, not failures."""
    warnings, earlier, recovered, failed, unchecked = (counts.get(level, 0) for level in
                                                       ("warning", "earlier", "recovered", "failed", "unchecked"))
    incomplete = f"assessment incomplete: {plural(failed, 'check')} failed" if failed else ""
    limits = f"{unchecked} not checked (need --sudo, or not applicable)" if unchecked else ""
    history = ", ".join(part for part in (f"{earlier} earlier not seen to recover" if earlier else "",
                                          f"{recovered} earlier and recovered" if recovered else "") if part)
    if warnings or earlier:
        found = ", ".join(part for part in (f"{warnings} current" if warnings else "", history) if part)
        return "; ".join(part for part in (f"problems found: {found}", incomplete, limits) if part), 1
    if failed:
        return "; ".join(part for part in (incomplete, "no problems found in what was checked", history, limits)
                         if part), 3
    return "; ".join(part for part in ("healthy within the checked scope", history, limits) if part), 0


if __name__ == "__main__":
    raise SystemExit(main())
