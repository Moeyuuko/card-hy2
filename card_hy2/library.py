"""Node metadata, copies and explicit, non-pruning subscription updates."""

import base64
import hashlib
import subprocess
from urllib.parse import urlsplit

from config import (ConfigError, SETTINGS, node_path, operation_lock, read_yaml,
                    remember, settings, write_yaml)
from node_qr import parse_uri


def metadata(profile):
    data = profile.get("card_hy2")
    return dict(data) if isinstance(data, dict) else {}


def info(name):
    try:
        data = metadata(read_yaml(node_path(name)))
    except (ConfigError, OSError):
        return name, ""
    return str(data.get("label") or name), str(data.get("group") or "")


def copy_node(name):
    profile = read_yaml(node_path(name))
    data = metadata(profile)
    data.pop("source", None)
    data["label"] = (data.get("label") or name)[:40] + " (copy)"
    profile["card_hy2"] = data
    for number in range(1, 10000):
        key = f"{name[:22]}-copy{number}"
        if not node_path(key).exists():
            return key, profile
    raise ConfigError("Node already exists")


def fetch(url):
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or any(
                ch.isspace() or ord(ch) < 32 or ch in '"\\' for ch in url):
            raise ValueError
    except ValueError:
        raise ConfigError("Use an HTTPS subscription URL") from None
    # Keep private URLs out of argv, process listings and errors.
    try:
        response = subprocess.run(
            ["curl", "-q", "-g", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
             "--max-time", "25", "--max-filesize", "1048576", "--config", "-"],
            input=f'url = "{url}"\n'.encode(), capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ConfigError("Subscription download failed") from None
    return response.stdout


def parse_feed(data):
    if len(data) > 1048576:
        raise ConfigError("Subscription too large")
    try:
        if b"://" not in data:
            compact = b"".join(data.split())
            data = base64.b64decode(compact + b"=" * (-len(compact) % 4), altchars=b"-_", validate=True)
        lines = data.decode("utf-8-sig").splitlines()
    except ValueError:
        raise ConfigError("Invalid subscription") from None
    entries = {}
    for line in lines:
        uri = line.strip()
        if not uri.startswith(("hy2://", "hysteria2://")):
            continue
        name, profile = parse_uri(uri)
        label = metadata(profile).get("label") or name
        if label in entries or len(entries) >= 256:
            raise ConfigError("Duplicate names or too many nodes")
        entries[label] = profile
    if not entries:
        raise ConfigError("No HY2 nodes found")
    return entries


def subscribe(url=None):
    previous = settings().get("subscription", "")
    url = url or previous
    entries = parse_feed(fetch(url))
    with operation_lock():
        options = settings()
        if options.get("subscription", "") != previous:
            raise ConfigError("Subscription changed")
        updates = {}
        for label, profile in entries.items():
            source = hashlib.sha256((url + "\0" + label).encode()).hexdigest()
            key = "sub-" + source[:20]
            path = node_path(key)
            old = metadata(read_yaml(path)) if path.exists() else {}
            if path.exists() and old.get("source") != source:
                raise ConfigError("Node already exists")
            profile["card_hy2"] = {"label": label, "group": "Subscription", **old, "source": source}
            updates[path] = profile
        remember(SETTINGS, *updates)
        for path, profile in updates.items():
            write_yaml(path, profile)
        options["subscription"] = url
        if not options.get("node"):
            options["node"] = next(iter(updates)).stem
        write_yaml(SETTINGS, options)
    return len(entries)
