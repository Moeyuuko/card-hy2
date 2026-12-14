"""Device diagnostics. Never return raw core output or profile secrets."""

import json
import os
import sys
from pathlib import Path
import socket
import subprocess
import tempfile
import time

from config import ConfigError, TUN, effective_config, node_path, read_yaml, write_yaml
from updater import current_core


def reason(line):
    line = line.lower()
    for label, words in (
        ("Port in use", ("address already in use",)),
        ("DNS lookup failed", ("no such host", "temporary failure in name resolution", "cannot resolve", "lookup ")),
        ("Authentication failed", ("authentication error", "authentication failed", "auth failed", "unauthorized", "status code: 401")),
        ("TLS verification failed", ("certificate", "x509:")),
        ("Network unreachable", ("network is unreachable", "no route to host")),
        ("Connection timeout", ("timeout", "timed out")),
        ("TUN unavailable", ("cannot create tun", "tun device", "create tun", "open /dev/net/tun")),
        ("Connection refused", ("connection refused",)),
    ):
        if any(word in line for word in words):
            return label
    return ""


def addresses():
    try:
        output = subprocess.check_output(["/usr/sbin/ip", "-j", "-4", "addr", "show", "up"],
                                         timeout=2, text=True)
        return [item["local"] + ":1080" for dev in json.loads(output) if dev["ifname"] != TUN
                for item in dev["addr_info"] if item["scope"] == "global"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return []


def counters(tun):
    try:
        if tun:
            root = Path("/sys/class/net") / TUN / "statistics"
            # Packets sent by the kernel into TUN are outbound user traffic.
            return tuple(int((root / name).read_text()) for name in ("tx_bytes", "rx_bytes"))
        result = subprocess.check_output(
            ["systemctl", "show", "card-hy2.service", "-p", "IPEgressBytes", "-p", "IPIngressBytes"],
            timeout=1, text=True, stderr=subprocess.DEVNULL)
        data = dict(line.split("=", 1) for line in result.splitlines())
        values = int(data["IPEgressBytes"]), int(data["IPIngressBytes"])
        if max(values) < 2**64 - 1:
            return values
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        pass
    return None


class Meter:
    def __init__(self, tun):
        self.tun = tun
        self.first = self.last = None
        self.when = 0
        self.data = {}

    def sample(self):
        now = time.monotonic()
        if self.last is not None and now - self.when < 1:
            return self.data
        current = counters(self.tun)
        if current is None:
            return {}
        if self.last is None or any(a < b for a, b in zip(current, self.last)):
            self.first = (0, 0) if self.tun else current
            self.last = current
        self.data = {"bytes": [a-b for a, b in zip(current, self.first)],
                     "rate": [int((a-b)/max(now-self.when, .001)) for a, b in zip(current, self.last)]}
        self.last, self.when = current, now
        return self.data


def probe(name):
    """Measure cold client start through authenticated SOCKS readiness."""
    core = current_core()
    if not core:
        raise ConfigError("Download the core first")
    profile = read_yaml(node_path(name))
    config = effective_config({"profile": profile, "mode": "socks"})
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            address = reserved.getsockname()
            config["socks5"]["listen"] = "%s:%d" % address
            path = Path(tmp) / "client.yaml"
            write_yaml(path, config, 0o600)
        start = time.monotonic()
        command = [str(core.binary), "client", "-c", str(path)]
        if sys.platform == "linux":
            command = [sys.executable, __file__, str(os.getpid()), *command]
        with subprocess.Popen(command, cwd=tmp, env={**os.environ, "HYSTERIA_DISABLE_UPDATE_CHECK": "1"},
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as process:
            try:
                while time.monotonic() - start < 12:
                    if process.poll() is not None:
                        raise ConfigError(reason(process.stderr.read().decode(errors="replace")) or "Probe failed")
                    try:
                        with socket.create_connection(address, timeout=.3) as conn:
                            conn.sendall(b"\x05\x01\x00")
                            if conn.recv(2) == b"\x05\x00" and process.poll() is None:
                                return round((time.monotonic() - start) * 1000)
                    except OSError:
                        pass
                    time.sleep(.025)
                raise ConfigError("Connection timeout")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(2)
                    except subprocess.TimeoutExpired:
                        process.kill()


if __name__ == "__main__":
    # Run prctl in the spawned interpreter, never in a threaded preexec_fn.
    import ctypes
    import signal

    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != int(sys.argv[1]):
        sys.exit(1)
    os.execv(sys.argv[2], sys.argv[2:])
