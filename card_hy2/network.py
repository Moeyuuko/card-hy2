"""Remove the Linux routing state of the Card HY2 tunnel during recovery."""

import json
import subprocess

from config import ConfigError, RUNTIME, TUN, atomic_write

PENDING = RUNTIME / "recovery-rules.json"


def ip(*args):
    result = subprocess.run(["/usr/sbin/ip", *args], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ConfigError(result.stderr.strip() or "Could not inspect or update host routing")
    return result.stdout


def rules(family):
    entries = []
    for line in ip("-o", family, "rule", "show").splitlines():
        priority, _, body = line.partition(":")
        if priority.strip().isdigit() and 9000 <= int(priority) <= 9010:
            words = [word for word in body.split() if word not in ("[detached]", "[unresolved]")]
            entries.append([priority.strip(), *words])
    return entries


def tunnel_rules(family):
    entries = rules(family)
    # sing-tun installs this interface-specific jump alongside its lookup rules.
    jump = ["from", "all", "iif", TUN, "goto", "9010"]
    anchors = [row for row in entries if row[1:] == jump]
    tables = set()
    if has_tunnel():
        routes = json.loads(ip("-j", family, "route", "show", "table", "all", "dev", TUN))
        tables = {str(route["table"]) for route in routes
                  if route.get("table") not in (None, "main", "local", "default")}
    # If the device has disappeared, identify its table by the companion
    # local-traffic rule installed at a fixed offset from the interface jump.
    if anchors and not tables:
        pref = int(anchors[0][0]) + 1
        selector = ["not", "from", "all", "iif", "lo"] if family == "-4" else ["from", "all"]
        for row in entries:
            if (int(row[0]) == pref and row[1:-1] == selector + ["lookup"]
                    and row[-1].isdecimal() and int(row[-1]) not in (0, 253, 254, 255)):
                tables.add(row[-1])
    if not anchors and not tables:
        return []

    # Match the bundled core's selectors, never all entries at a priority.
    subnet = "100.100.100.100/30" if family == "-4" else "2001::ffff:ffff:ffff:fff0/126"
    lookups = set()
    for table in tables:
        lookups.update({
            f"from all lookup {table} suppress_prefixlength 0",
            f"from all to {subnet} lookup {table}",
            f"from {subnet} iif lo lookup {table}",
        })
        if family == "-4":
            lookups.add(f"not from all iif lo lookup {table}")
            lookups.add(f"from 0.0.0.0 iif lo lookup {table}")
        else:
            lookups.add(f"from all lookup {table}")
    shared = {
        "not from all dport 53 lookup main suppress_prefixlength 0",
        "from ::/1 iif lo goto 9010", "from 8000::/1 iif lo goto 9010",
    }
    found = []
    for row in entries:
        body = " ".join(row[1:])
        if body in lookups or (anchors and (body in shared or row == ["9010", "from", "all", "nop"])):
            found.append(row)
    return found + anchors


def has_tunnel():
    links = json.loads(ip("-j", "-d", "link", "show"))
    for link in links:
        if link["ifname"] == TUN:
            if link.get("linkinfo", {}).get("info_kind") != "tun":
                raise ConfigError("Another interface is using the Card HY2 tunnel name")
            return True
    return False


def remember_rules():
    saved = json.loads(PENDING.read_text()) if PENDING.exists() else {}
    for family in ("-4", "-6"):
        entries = saved.setdefault(family, [])
        for row in tunnel_rules(family):
            if row not in entries:
                entries.append(row)
    atomic_write(PENDING, json.dumps(saved).encode(), 0o600)


def disconnect():
    if has_tunnel():
        ip("link", "delete", "dev", TUN)
    saved = json.loads(PENDING.read_text())
    for family, entries in saved.items():
        remaining = rules(family)
        for priority, *selectors in entries:
            if [priority, *selectors] in remaining:
                ip(family, "rule", "del", "pref", priority, *selectors)
        if any(row in entries for row in rules(family)):
            raise ConfigError("Card HY2 routing rules are still active")
    if has_tunnel():
        raise ConfigError("Card HY2 tunnel is still active")
    PENDING.unlink()


def system_dns_works():
    try:
        result = subprocess.run(["getent", "ahosts", "example.com."],
                                capture_output=True, timeout=8)
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def restore_dns():
    if not system_dns_works():
        # resolved may still remember failures from the disconnected path.
        for verb in ("flush-caches", "reset-server-features"):
            try:
                subprocess.run(["resolvectl", verb], capture_output=True, timeout=3)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                break
        if not system_dns_works():
            raise ConfigError("TUN disconnected; system DNS lookup failed")
