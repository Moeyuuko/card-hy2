"""Service entry points, called by the dedicated systemd units."""

import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic

from config import APPLIED, ETC, RECOVERY, RUNTIME, TUN, ConfigError, atomic_write, effective_config, read_yaml, write_yaml
from control import ControlError, serve
from network import disconnect, remember_rules, restore_dns
from updater import current_core, install, rollback

SERVICE_ERRORS = (ConfigError, ControlError, OSError, ValueError, KeyError, subprocess.SubprocessError)


def run_core():
    if RECOVERY.exists():
        raise ConfigError("Network recovery is active")
    runtime = Path(os.environ["RUNTIME_DIRECTORY"])
    config = runtime / "client.yaml"
    applied = read_yaml(APPLIED)
    write_yaml(config, effective_config(applied), 0o600)
    core = current_core()
    if not core:
        raise ConfigError("The core is not installed")
    atomic_write(runtime / "version", core.version.encode(), 0o644)
    atomic_write(runtime / "mode", applied["mode"].encode(), 0o644)
    os.chdir(ETC)
    binary = str(core.binary)
    if RECOVERY.exists():
        raise ConfigError("Network recovery is active")
    os.execv(binary, [binary, "client", "-c", str(config)])


class Proxy:
    def __init__(self):
        self.process = None
        self.result = "success"
        self.tun = False
        self.slow_after = None
        self.recovered_failure = False

    def reap(self):
        if self.process is None:
            return
        code = self.process.poll()
        if code is None:
            if self.slow_after is not None and self.inbound_ready():
                self.slow_after = None
            return
        reason = f"exit {code}"
        if self.tun:
            try:
                self.failed_start()
            except SERVICE_ERRORS as error:
                reason += f"; network recovery failed: {error}"
            else:
                reason += "; host networking restored"
            print(reason, file=sys.stderr, flush=True)
        else:
            self.clear()
        self.result = reason

    def inbound_ready(self):
        if self.tun:
            return (Path("/sys/class/net") / TUN).exists()
        try:
            with socket.create_connection(("127.0.0.1", 1080), timeout=0.5) as connection:
                connection.sendall(b"\x05\x01\x00")
                return connection.recv(2) == b"\x05\x00"
        except OSError:
            return False

    def clear(self):
        self.process = None
        self.slow_after = None
        for name in ("mode", "version", "client.yaml"):
            (RUNTIME / name).unlink(missing_ok=True)

    def status(self):
        self.reap()
        if self.process is not None:
            if self.slow_after is not None:
                substate = "slow" if monotonic() >= self.slow_after else "connecting"
                return {"state": "activating", "substate": substate, "pid": self.process.pid, "result": self.result}
            return {"state": "active", "substate": "running", "pid": self.process.pid, "result": self.result}
        if self.result == "Connection cancelled":
            return {"state": "inactive", "substate": "cancelled", "pid": 0, "result": self.result}
        state = "inactive" if self.result == "success" else "failed"
        return {"state": state, "substate": "dead", "pid": 0, "result": self.result}

    def start(self):
        self.reap()
        if self.process is not None:
            return
        if RECOVERY.exists():
            raise ConfigError("Network recovery is active")
        if not APPLIED.is_file() or not current_core():
            raise ConfigError("Apply a node configuration and install the core first")
        self.clear()
        self.tun = read_yaml(APPLIED)["mode"] == "tun"
        self.recovered_failure = False
        self.process = subprocess.Popen([sys.executable, __file__, "run"])
        self.slow_after = monotonic() + 22
        self.result = "success"

    def stop(self):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.clear()
        self.result = "success"

    def restart(self):
        self.stop()
        self.start()

    def recover(self):
        try:
            remember_rules()
        finally:
            self.stop()
        # Startup can finish installing rules while the first snapshot runs.
        remember_rules()
        disconnect()

    def cancel(self):
        if self.process is None:
            return
        if self.tun:
            self.recover()
        else:
            self.stop()
        self.result = "Connection cancelled"
        if self.tun:
            restore_dns()

    def failed_start(self):
        if self.recovered_failure:
            return
        try:
            self.recover()
            restore_dns()
        except SERVICE_ERRORS as error:
            self.result = f"Network recovery failed: {error}"
            raise
        self.recovered_failure = True
        self.result = "Startup failed; host networking restored"

    def serve(self):
        serve({"status": self.status, "start": self.start, "stop": self.stop, "restart": self.restart,
               "cancel": self.cancel, "recover": self.recover, "failed-start": self.failed_start},
              SERVICE_ERRORS, tick=self.reap)


def run_update(action):
    result = subprocess.run([sys.executable, __file__, action], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=185)
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.returncode:
        detail = result.stderr.strip()
        raise ConfigError(detail or f"Core {action} failed; see journalctl")


def serve_updates():
    serve({"update": lambda: run_update("update"), "rollback": lambda: run_update("rollback")}, SERVICE_ERRORS)


if __name__ == "__main__":
    try:
        {
            "run": run_core, "update": install, "rollback": rollback,
            "proxy-control": lambda: Proxy().serve(), "update-control": serve_updates,
        }[sys.argv[1]]()
    except SERVICE_ERRORS as error:
        sys.exit(f"Card HY2: {error}")
