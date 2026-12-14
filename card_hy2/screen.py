"""CardputerZero screen controller shared by HOME and ZeroDesk."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from math import ceil
from pathlib import Path
import subprocess
import sys
import syslog
from time import monotonic

from PIL import Image, ImageDraw, ImageFont

import controller
import diagnostics
import library
from config import ConfigError, node_names, node_path, operation_lock, read_yaml, settings
from device_screen import (
    BACKSPACE, DOWN, ENTER, ESC, KEY_C, KEY_F, KEY_U, KEY_X, KEY_Z, LEFT, RIGHT, SHORTCUTS,
    SIZE, TAB, UP, DeviceError,
    keyboard_fds, open_display, read_keys,
)
from node_editor import NodeDraft, OBFS_MODES
from node_qr import CAMERA_PREVIEW_SIZE, CameraScan, qr_image, share_uri
from screen_locale import LANGUAGES, read_language, save_language, translate

FONT_DIR = Path("/usr/share/fonts/opentype/noto")
SC_FACE = 2
PAGES = {
    "tools": "Node tools", "groups": "Group", "stats": "Diagnostics",
    "nodes": "Nodes", "more": "More", "language": "Language",
    "add": "Add node", "scan": "Scan QR", "share": "Node QR",
}
MORE = ("Language", "LAN sharing", "Start at boot", "Restore network",
        "Diagnostics", "Auto reconnect", "Set subscription", "Refresh subscription")
TOOLS = ("Test connection", "Copy node", "Group")
ADD = ("Manual entry", "Scan QR")
SCROLL_INTERVAL = 0.12
ESC_HOLD_SECONDS = 1.0
BG = "#10161c"
PANEL = "#18222a"
PRIMARY = "#f1f4f6"
MUTED = "#a9b7c2"
GOLD = "#f6b83e"
GREEN = "#78d4ad"
ERROR = "#ff9c88"
LINE = "#384650"
EXPECTED_ERRORS = (ConfigError, OSError, subprocess.SubprocessError)
FIELDS = {
    "label": "Display name", "group": "Group", "url": "HTTPS subscription URL",
    "name": "Node name", "server": "Server address", "auth": "Auth",
    "sni": "TLS SNI", "tls_insecure": "TLS verification", "obfs": "Obfuscation",
    "password": "Obfs password",
}


def log(message, priority=syslog.LOG_INFO):
    syslog.syslog(priority, message)


def update_mode():
    with operation_lock():
        next_mode = "tun" if settings()["mode"] == "socks" else "socks"
        controller.change_setting("mode", next_mode)


def toggle_service():
    with operation_lock():
        if controller.unit_state() in ("active", "activating"):
            controller.unit("stop")
        else:
            controller.apply(start=True)


def toggle_reconnect():
    with operation_lock():
        controller.change_setting("reconnect", not settings().get("reconnect", True))


def amount(value):
    for suffix in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or suffix == "TiB":
            return f"{value:.1f}{suffix}"
        value /= 1024


def select_node(name):
    with operation_lock():
        controller.choose(name)


def delete_node(name):
    with operation_lock():
        controller.remove(name)
        return node_names()


def scroll_offset(overflow, tick):
    steps = ceil(overflow / 4)
    phase = tick % (2 * steps + 16)
    return min(overflow, max(0, min(phase - 8, 2 * steps + 16 - phase)) * 4)


class NodeForm:
    def __init__(self, name=None, *, seed=None, suggested=""):
        self.url = False
        self.draft = NodeDraft(name, seed=seed)
        if suggested:
            self.draft.fields["name"] = suggested
        self.name = name
        self.index = 0
        self.cursor = len(self.value)
        self.error = ""

    @property
    def fields(self):
        if self.url:
            return ["url"]
        return ([] if self.name else ["name"]) + ["server", "auth", "sni", "tls_insecure", "obfs"] + (
            ["password"] if self.draft.fields["obfs"] != "off" else []
        ) + ["label", "group"]

    @property
    def field(self):
        return self.fields[self.index]

    @property
    def value(self):
        value = self.draft.fields[self.field]
        if self.field == "tls_insecure":
            return "Off" if value else "On"
        return "" if value is None else str(value)

    def set_value(self, text, cursor):
        self.draft.fields[self.field] = text
        self.cursor = cursor
        self.error = ""

    def advance(self, change):
        if change > 0:
            self.draft.validate(self.field)
            if self.field == "name" and node_path(self.value).exists():
                raise ConfigError("Node already exists")
        self.index = max(0, self.index + change)
        self.cursor = len(self.value)
        self.error = ""

    def input(self, key, text, control):
        value = self.value
        if self.field == "tls_insecure":
            if key in (LEFT, RIGHT):
                self.draft.fields[self.field] = not self.draft.fields[self.field]
                self.error = ""
            return
        if self.field == "obfs":
            if key in (LEFT, RIGHT):
                current = OBFS_MODES.index(value) if value in OBFS_MODES else 0
                mode = OBFS_MODES[(current + (-1 if key == LEFT else 1)) % len(OBFS_MODES)]
                self.draft.set_obfs(mode)
                self.cursor = len(mode)
                self.error = ""
            return
        if control and key == KEY_U:
            self.set_value("", 0)
        elif key == BACKSPACE and self.cursor:
            self.set_value(value[:self.cursor - 1] + value[self.cursor:], self.cursor - 1)
        elif key == LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key == RIGHT:
            self.cursor = min(len(value), self.cursor + 1)
        elif text and len(value) < 1024:
            self.set_value(value[:self.cursor] + text + value[self.cursor:], self.cursor + len(text))


class Painter:
    def __init__(self, font_dir=FONT_DIR, face=SC_FACE):
        self.small = ImageFont.truetype(str(font_dir / "NotoSansCJK-Regular.ttc"), 12, index=face)
        self.label = ImageFont.truetype(str(font_dir / "NotoSansCJK-Bold.ttc"), 12, index=face)
        self.title = ImageFont.truetype(str(font_dir / "NotoSansCJK-Bold.ttc"), 18, index=face)
        self.animating = False

    def text(self, draw, xy, value, *, width=292, color=PRIMARY, font=None, anchor=None):
        font = font or self.small
        value = " ".join(str(value).split())[:320]
        measured = ceil(draw.textlength(value, font))
        if measured <= width:
            draw.text(xy, value, font=font, fill=color, anchor=anchor)
            return
        self.animating = True
        x, y = xy
        direction, vertical = anchor or "la"
        if direction == "r":
            x -= width
        elif direction == "m":
            x -= width // 2
        left_anchor = "l" + vertical
        _, top, _, bottom = draw.textbbox((0, y), value, font=font, anchor=left_anchor)
        size = (width, max(1, bottom - top))
        layer = Image.new("RGBA", size)
        offset = scroll_offset(measured - width, self.tick)
        ImageDraw.Draw(layer).text((-offset, y - top), value, font=font, fill=color, anchor=left_anchor)
        self.canvas.paste(layer, (x, top), layer)

    def frame(self, ui, tick=0):
        self.tick = tick
        self.animating = False
        if ui.page == "scan" and ui.scan_preview_ready:
            return self.live_camera_frame(ui)
        self.canvas = Image.new("RGB", SIZE, BG)
        draw = ImageDraw.Draw(self.canvas)
        heading = ("Edit node" if ui.form.name else "Add node") if ui.form else PAGES.get(ui.page, "Card HY2")
        if ui.form and ui.form.url:
            heading = "Set subscription"
        self.text(draw, (12, 5), ui.tr(heading), font=self.title)
        if "Delete node" in ui.jobs:
            self.text(draw, (307, 14), ui.tr("Deleting…"), color=GOLD, anchor="rm")
        elif ui.confirm or ui.form or ui.page == "scan":
            if "Save node" not in ui.jobs:
                self.text(draw, (307, 14), ui.tr("ESC Cancel"), color=MUTED, anchor="rm")
        elif ui.page == "home":
            self.text(draw, (307, 12), "0.0.5", color=MUTED, anchor="rm")
        else:
            if ui.page == "nodes" and ui.jobs:
                self.text(draw, (235, 14), ui.tr(next(iter(ui.jobs))), width=150, color=GOLD, anchor="rm")
            elif ui.page == "nodes" and ui.message:
                message, failed = ui.message
                self.text(draw, (235, 14), message, width=150, color=ERROR if failed else GREEN, anchor="rm")
            elif ui.page == "nodes" and ui.nodes:
                self.text(draw, (230, 14), ui.tr("F ↑ X ↓   TAB Tools"), font=self.label, anchor="rm")
            right = 303 - ui.qr.width if ui.page == "share" and ui.qr else 307
            self.text(draw, (right, 14), ui.tr("ESC Back"), color=MUTED, anchor="rm")
        draw.line((0, 30, 319, 30), fill=LINE)
        if ui.form:
            self.node_form(draw, ui)
        elif ui.confirm:
            label, heading, detail, _ = ui.confirm
            deleting = label == "Delete node"
            self.text(draw, (12, 48), ui.tr(heading), font=self.label)
            self.text(draw, (12, 74), detail[0] if deleting else ui.tr(detail[0]), color=GOLD if deleting else MUTED)
            self.text(draw, (12, 94), ui.tr(detail[1]), color=ERROR if deleting else MUTED)
            self.footer(draw, ("", "", ui.tr("Delete" if deleting else "Confirm"), "", ""))
        elif ui.page == "home":
            self.home(draw, ui)
        elif ui.page == "scan":
            self.text(draw, (12, 54), ui.tr("Starting camera"))
        elif ui.page == "stats":
            self.stats(draw, ui)
        elif ui.page == "share":
            self.share_view(draw, ui)
        else:
            self.list_page(draw, ui)
        return self.canvas

    def stats(self, draw, ui):
        current = ui.status
        tun = current.get("applied_mode") == "tun"
        scope = "TUN traffic" if tun else "Service IP traffic"
        self.text(draw, (12, 35), ui.tr(scope), color=GOLD)
        for i, label in enumerate(("↑", "↓")):
            value = "--"
            if "bytes" in current:
                value = amount(current["rate"][i]) + "/s    " + amount(current["bytes"][i])
            self.text(draw, (12, 56 + i*20), label + "   " + value)
        address = ", ".join(ui.addresses) or "--"
        self.text(draw, (12, 99), "SOCKS   " + address)
        error = current.get("last_error") or ui.status_error or "--"
        self.text(draw, (12, 124), ui.tr("Last error") + "   " + ui.tr(error), color=MUTED)

    def home(self, draw, ui):
        tr = ui.tr
        if not ui.jobs:
            self.text(draw, (264, 12), tr("Hold ESC to exit"), color=MUTED, anchor="rm")
        current = ui.status
        if current:
            state = current["state"]
            pill = f"{tr(state.upper())}   PID {current['pid']}"
            self.text(draw, (12, 36), pill, width=218,
                      color=GREEN if state == "active" else GOLD, font=self.label)
            self.text(draw, (306, 43), current["mode"].upper(), color=MUTED, anchor="rm")
            installed = current["installed"] or tr("Missing")
            running = current["running_version"]
            core = tr("Core {value}", value=installed)
            if current.get("bundled"):
                core += " · " + tr("Bundled")
            if running and running != installed:
                core += tr("  Running {value}", value=running)
            self.text(draw, (12, 56), core)
            self.text(draw, (12, 75), tr("Selected  {value}", value=current.get("selected_label") or current["selected"] or tr("None")))
            applied = current["applied"]
            if current["recovery"]:
                tail = tr("Recovery active")
            elif applied:
                tail = tr("Running  {value}", value=f"{current.get('applied_label') or applied} ({current['applied_mode']})")
            else:
                tail = tr("Boot  {value}", value=tr(current["boot"]))
            self.text(draw, (12, 94), tail, color=MUTED)
        elif ui.status_error:
            self.text(draw, (12, 41), tr(ui.status_error), color=ERROR)
        if current.get("state") == "failed" and current.get("last_error") and not ui.jobs and not current.get("recovery"):
            self.text(draw, (12, 115), tr(current["last_error"]), color=ERROR)
        elif current.get("substate") == "retrying":
            self.text(draw, (12, 115), tr("Reconnecting") + "  " + tr(current.get("last_error", "")), color=GOLD)
        elif current.get("substate") == "slow":
            self.text(draw, (12, 115), tr("Connection is slow; still connecting"), color=GOLD)
        elif ui.jobs:
            job = tr("Restoring network") if "Restore network" in ui.jobs else tr(next(iter(ui.jobs)))
            self.text(draw, (12, 115), job, color=GOLD)
        elif current.get("state") == "active" and current.get("applied_share") and current.get("applied_mode") == "socks" and not (ui.message and ui.message[1]):
            self.text(draw, (12, 115), "SOCKS   " + (", ".join(ui.addresses) or "--"), color=GOLD)
        elif ui.message:
            message, failed = ui.message
            self.text(draw, (12, 115), message, color=ERROR if failed else GREEN)
        elif current.get("substate") == "cancelled":
            self.text(draw, (12, 115), tr("Connection cancelled"), color=MUTED)
        elif current and current["result"] not in ("success", "--"):
            self.text(draw, (12, 115), tr("Service result: {value}", value=current["result"]), color=ERROR)
        self.footer(draw, tuple(map(tr, ui.home_actions())), primary=None)

    def footer(self, draw, actions, *, primary=6):
        draw.rectangle((0, 136, 319, 169), fill=PANEL)
        draw.line((0, 136, 319, 136), fill=LINE)
        for number, x, action in zip(range(4, 9), (49, 105, 161, 217, 273), actions):
            if action:
                self.text(draw, (x, 147), action, width=54, font=self.label, anchor="mm")
                key = f"OK / {number}" if number == primary else number
                self.text(draw, (x, 162), key, color=MUTED, anchor="mm")

    def list_page(self, draw, ui):
        items = ui.items()
        if not items:
            self.text(draw, (12, 42), ui.tr("No saved nodes"), font=self.label)
            self.text(draw, (12, 65), ui.tr("Press 5 to add a node."), color=MUTED)
        is_nodes = ui.page == "nodes"
        visible = 4 if is_nodes or ui.page == "language" else 3
        start = max(0, ui.cursor - visible + 1)
        more = ui.page in ("more", "groups")
        row_height = 29 if more else 24
        for index, (name, label, selected) in enumerate(items[start:start + visible + int(more)], start):
            y = 35 + (index - start) * row_height
            if index == ui.cursor:
                draw.rounded_rectangle((8, y, 311, y + 21), radius=4, fill=PANEL, outline=GOLD)
            width = 222 if selected else 284
            if is_nodes and name in ui.latencies:
                ms = ui.latencies[name]
                elapsed = f"{ms} ms"
                color = GREEN if ms < 100 else GOLD if ms < 300 else ERROR
                width = 240 - 15 - 10 - ceil(draw.textlength(elapsed, self.small))
                self.text(draw, (240, y + 10), elapsed, color=color, anchor="rm")
            self.text(draw, (15, y + 3), label, width=width)
            if selected:
                self.text(draw, (302, y + 10), ui.tr("Selected"), color=GREEN, anchor="rm")
        if ui.page in ("more", "add"):
            xy = (235, 14) if ui.page == "more" else (12, 113)
            placement = {"anchor": "rm", "width": 150} if ui.page == "more" else {}
            if ui.jobs:
                self.text(draw, xy, ui.tr(next(iter(ui.jobs))), color=GOLD, **placement)
            elif ui.message:
                message, failed = ui.message
                self.text(draw, xy, message, color=ERROR if failed else GREEN, **placement)
        if is_nodes and ui.jobs:
            actions = ()
        elif is_nodes:
            actions = ("Select", "Add", "Edit", "Delete", "Share") if items else ("", "Add")
        else:
            actions = ("F ↑", "X ↓", "Confirm" if ui.can_select() else "", "")
        self.footer(draw, tuple(map(ui.tr, actions)), primary=4 if is_nodes else 6)

    def node_form(self, draw, ui):
        form = ui.form
        self.text(draw, (12, 39), ui.tr(FIELDS[form.field]), font=self.label)
        self.text(draw, (307, 46), f"{form.index + 1}/{len(form.fields)}", color=MUTED, anchor="rm")
        draw.rounded_rectangle((10, 61, 309, 94), radius=4, fill=PANEL, outline=GOLD)
        choice = form.field in ("obfs", "tls_insecure")
        value = "•" * len(form.value) if form.field in ("auth", "password", "url") else form.value
        if form.field == "tls_insecure":
            value = ui.tr(value)
        cursor = min(form.cursor, len(value))
        start = max(0, cursor - 64)
        while draw.textlength(value[start:cursor], self.small) > 277:
            start += 1
        end = min(len(value), cursor + 64)
        while draw.textlength(value[start:end], self.small) > 280:
            end -= 1
        draw.text((18, 70), value[start:end], font=self.small, fill=PRIMARY)
        if not choice:
            caret = 18 + int(draw.textlength(value[start:cursor], self.small))
            draw.line((caret, 68, caret, 87), fill=GOLD)
        help_text = ("Left / Right: change value" if choice else
                     "Left / Right: cursor  ·  Ctrl+U clears")
        if "Save node" in ui.jobs:
            self.text(draw, (12, 104), ui.tr("Save node"), color=GOLD)
        else:
            self.text(draw, (12, 104), form.error or ui.tr(help_text), color=ERROR if form.error else MUTED)
            if not form.error and not form.url:
                self.text(draw, (12, 120), ui.tr("Up / Down: fields"), color=MUTED)
        draw.line((0, 136, 319, 136), fill=LINE)
        if "Save node" in ui.jobs:
            return
        action = "OK Save" if form.index == len(form.fields) - 1 else "OK Next"
        self.text(draw, (307, 152), ui.tr(action), color=GOLD, anchor="rm", font=self.label)

    def share_view(self, draw, ui):
        width = 292
        if ui.qr:
            left = 313 - ui.qr.width
            self.canvas.paste(ui.qr, (left, 2))
            width = left - 18
        self.text(draw, (12, 44), ui.node_label(ui.share_name), width=width, font=self.label)
        label = "Scan with another device." if ui.qr else "The QR contains node credentials."
        self.text(draw, (12, 72), ui.tr(label), width=width, color=MUTED)
        if ui.message:
            self.text(draw, (12, 104), ui.message[0], width=width, color=ERROR)
        self.footer(draw, ("", "", "" if ui.qr else ui.tr("Show QR"), "", ""))

    def live_camera_frame(self, ui):
        self.canvas = Image.new("RGB", SIZE, BG)
        draw = ImageDraw.Draw(self.canvas)
        left, height = CAMERA_PREVIEW_SIZE
        draw.line((left, 0, left, height), fill=LINE)
        self.text(draw, (left + 10, 9), ui.tr("Scan QR"), font=self.label)
        self.text(draw, (left + 10, 36), ui.tr(ui.scan.capture_status), width=120, color=GOLD)
        zoom = f"{ui.scan.zoom:g}×" if ui.scan.zoom_max > 1 else "—"
        ev = f"{ui.scan.ev:+.1f}" if ui.scan.ev_limits != (0, 0) else "—"
        zoom_label, ev_label = ui.tr("Zoom"), ui.tr("EV")
        self.text(draw, (left + 10, 63), f"{zoom_label} {zoom}")
        self.text(draw, (left + 10, 84), f"{ui.tr('Exposure')} {ev}")
        self.text(draw, (left + 10, 110), ui.tr("ESC Cancel"), color=MUTED)
        self.footer(draw, (f"{zoom_label} −", f"{zoom_label} +", ui.tr("Capture"),
                           f"{ev_label} −", f"{ev_label} +"))
        return self.canvas


class Screen:
    def __init__(self, worker):
        self.worker = worker
        self.language = read_language()
        self.status = {}
        self.status_error = ""
        self.page = "home"
        self.nodes = []
        self.catalog = {}
        self.group = None
        self.latencies = {}
        self.addresses = []
        self.node_cursor = 0
        self.repeat_origin = None
        self.cursor = 0
        self.form = None
        self.share_name = ""
        self.qr = None
        self.scan = None
        self.scan_task = None
        self.scan_preview_ready = False
        self.scan_status = None
        self.confirm = None
        self.jobs = {}
        self.exit_hold = None
        self.message = None
        self.dirty = True

    def tr(self, message, **values):
        return translate(self.language, message, **values)

    def home_actions(self):
        state = self.status.get("state")
        proxy = {"active": "Stop", "activating": "Cancel"}.get(state, "Start")
        if self.jobs:
            cancel = state == "activating" and "Cancel" not in self.jobs
            return ("", "", "Cancel" if cancel else "", "", "More")
        return ("Nodes", "Mode" if self.status else "", proxy, "Core", "More")

    def can_select(self):
        if self.page == "add":
            return ADD[self.cursor] != "Scan QR" or self.scan_task is None
        if self.page == "more":
            item = MORE[self.cursor]
            if item == "Restore network":
                return item not in self.jobs
            return item in ("Language", "Diagnostics") or not self.jobs
        return True

    def load_nodes(self, names, group=None):
        self.catalog = {name: library.info(name) for name in names}
        self.nodes = [name for name, (_, tag) in self.catalog.items() if group is None or tag == group]
        self.group = group
        if not self.nodes and self.catalog:
            self.nodes = list(self.catalog)
            self.group = None

    def node_label(self, name):
        label, group = self.catalog.get(name, (name, ""))
        prefix = f"[{group}] " if group else ""
        return prefix + label

    def items(self):
        if self.page == "nodes":
            return [(name, self.node_label(name), name == self.status.get("selected")) for name in self.nodes]
        if self.page == "tools":
            return [(key, self.tr(key), False) for key in TOOLS]
        if self.page == "groups":
            groups = sorted({tag for _, tag in self.catalog.values() if tag})
            return [(None, self.tr("All nodes"), self.group is None)] + [
                (tag, tag, tag == self.group) for tag in groups]
        if self.page == "more":
            enabled = self.tr("On" if self.status.get("share_lan") else "Off")
            if self.status.get("mode") != "socks":
                enabled = self.tr("SOCKS only")
            sharing = self.tr("LAN sharing: {value}", value=enabled)
            boot = self.tr("On" if self.status.get("boot") == "enabled" else "Off")
            labels = {"LAN sharing": sharing, "Start at boot": self.tr("Start at boot: {value}", value=boot)}
            state = "On" if self.status.get("reconnect", True) else "Off"
            labels["Auto reconnect"] = self.tr("Auto reconnect") + "  " + self.tr(state)
            return [(item, labels.get(item, self.tr(item)), False) for item in MORE]
        if self.page == "add":
            return [(item, self.tr(item), False) for item in ADD]
        return [(code, label, code == self.language) for code, label in LANGUAGES]

    def open(self, page, cursor=0):
        if self.page == "nodes":
            self.node_cursor = self.cursor
        if page == "nodes":
            self.message = None
        self.page = page
        self.cursor = cursor
        self.dirty = True

    def refresh(self):
        try:
            current, error = controller.status_snapshot(timeout=2), ""
        except PermissionError:
            current, error = {}, "Use the device administrator account"
        except EXPECTED_ERRORS as exc:
            current, error = {}, str(exc)
        shared = current.get("applied_share") and current.get("applied_mode") == "socks"
        addresses = diagnostics.addresses() if shared else []
        if addresses != self.addresses:
            self.addresses = addresses
            self.dirty = True
        # Don't reset marquee scrolling for traffic-only updates on other pages.
        if self.page != "stats":
            current.pop("bytes", None)
            current.pop("rate", None)
        if (current, error) != (self.status, self.status_error):
            self.status, self.status_error = current, error
            self.dirty = True

    def start(self, label, work):
        if label in self.jobs or (self.jobs and label not in ("Restore network", "Cancel")):
            return
        self.message = None
        self.jobs[label] = self.worker.submit(work)
        self.dirty = True

    def complete(self):
        self.complete_scan()
        for label, task in tuple(self.jobs.items()):
            if not task.done():
                continue
            del self.jobs[label]
            try:
                result = task.result()
            except controller.ConnectionCancelled:
                if not self.message or not self.message[1]:
                    self.message = (self.tr("Connection cancelled"), False)
            except Exception as exc:
                detail = str(exc)
                message = self.tr(detail) if detail else self.tr("{action} failed", action=self.tr(label))
                self.message = (message, True)
                if label == "Save node" and self.form:
                    self.form.error = message
                log(f"{label} failed: {detail}", syslog.LOG_ERR)
            else:
                message = "Host networking restored" if label == "Restore network" else f"{label} complete"
                self.message = (
                    self.tr(message) if label == "Restore network" else
                    self.tr("{action} complete", action=self.tr(label)), False,
                )
                if label == "Delete node":
                    self.load_nodes(result, self.group)
                    self.cursor = min(self.cursor, max(0, len(result) - 1))
                    self.message = (self.tr("Node deleted"), False)
                elif label == "Test connection":
                    name, ms = result
                    self.latencies[name] = ms
                    self.message = None if self.page == "nodes" else (f"{ms} ms", False)
                elif label == "Refresh subscription":
                    self.latencies.clear()
                    self.message = (self.tr("Updated nodes") + f" {result}", False)
                elif label == "LAN sharing":
                    self.message = (self.tr("LAN sharing enabled" if result else "LAN sharing disabled"), False)
                elif label == "Start at boot":
                    self.message = (self.tr("Boot startup enabled" if result else "Boot startup disabled"), False)
                log(message)
                if label == "Save node":
                    self.latencies.pop(result, None)
                    self.form = None
                    self.open("home")
                    if self.status.get("applied") == result and self.status.get("state") == "active":
                        self.confirm = ("Reconnect", "Reconnect now?", (
                            "Saved the running node.", "ESC keeps this connection.",
                        ), lambda name=result: controller.reapply_node(name))
            self.refresh()
            self.dirty = True

    def select_item(self, value):
        if self.page == "nodes":
            self.open("home")
            self.start("Select node", lambda: select_node(value))
        elif self.page == "tools":
            name = self.nodes[self.node_cursor]
            if value == "Group":
                self.open("groups")
                return
            self.open("nodes", self.node_cursor)
            if value == "Test connection":
                self.latencies.pop(name, None)
                self.start(value, lambda: (name, diagnostics.probe(name)))
            else:
                try:
                    key, seed = library.copy_node(name)
                    self.edit_node(seed=seed, suggested=key)
                except EXPECTED_ERRORS as exc:
                    self.message = (self.tr(str(exc)), True)
        elif self.page == "groups":
            self.load_nodes(list(self.catalog), value)
            self.open("nodes")
        elif self.page == "language":
            try:
                save_language(value)
            except OSError as exc:
                self.message = (self.tr("Error: {value}", value=str(exc)), True)
                self.open("home")
                log(f"Could not store screen language: {exc}", syslog.LOG_ERR)
            else:
                self.language = value
                self.open("more", MORE.index("Language"))
        elif self.page == "add":
            if value == "Manual entry":
                self.edit_node()
            elif value == "Scan QR" and not self.scan_task:
                self.scan = CameraScan()
                self.scan_preview_ready = False
                self.scan_status = None
                self.scan_task = self.worker.submit(self.scan.run)
                self.open("scan")
        elif value == "Diagnostics":
            self.open("stats")
            self.refresh()
        elif value == "Auto reconnect":
            self.start(value, toggle_reconnect)
        elif value == "Set subscription":
            self.form = NodeForm()
            self.form.url = True
            self.form.draft.fields["url"] = ""
            self.dirty = True
        elif value == "Refresh subscription":
            self.start(value, library.subscribe)
        elif value == "Language":
            self.open("language", next(index for index, (code, _) in enumerate(LANGUAGES)
                                       if code == self.language))
        elif value == "LAN sharing":
            self.start(value, controller.toggle_lan_sharing)
        elif value == "Start at boot":
            self.start(value, controller.toggle_autostart)
        elif value == "Restore network" and value not in self.jobs:
            self.confirm = (value, "Restore host network?", (
                "Stops the proxy and clears applied settings.",
                "Saved nodes and the core stay on this device.",
            ), controller.recover)
            self.dirty = True

    def edit_node(self, name=None, *, seed=None, suggested=""):
        try:
            self.form = NodeForm(name, seed=seed, suggested=suggested)
        except EXPECTED_ERRORS as exc:
            self.message = (self.tr(str(exc)), True)
            self.open("home")
        self.dirty = True

    def complete_scan(self):
        if not self.scan_task:
            return
        if not self.scan_task.done():
            if self.page == "scan":
                ready = self.scan.preview is not None
                status = self.scan.capture_status
                if (ready, status) != (self.scan_preview_ready, self.scan_status):
                    self.scan_preview_ready, self.scan_status = ready, status
                    self.dirty = True
            return
        task = self.scan_task
        self.scan = None
        self.scan_task = None
        self.scan_preview_ready = False
        self.scan_status = None
        if self.page != "scan":
            return
        self.open("add", ADD.index("Scan QR"))
        try:
            result = task.result()
        except EXPECTED_ERRORS as exc:
            self.message = (self.tr(str(exc)), True)
            log(f"QR scan: {exc}", syslog.LOG_ERR)
        else:
            if result:
                suggested, profile = result
                self.edit_node(seed=profile, suggested=suggested)

    def share_key(self, button, back):
        if back:
            self.qr = None
            self.message = None
            self.open("nodes", self.node_cursor)
        elif button == 6 and not self.qr:
            try:
                profile = read_yaml(node_path(self.share_name))
                label = self.catalog.get(self.share_name, (self.share_name, ""))[0]
                self.qr = qr_image(share_uri(label, profile), limit=132)
            except EXPECTED_ERRORS as exc:
                self.message = (self.tr(str(exc)), True)
            self.dirty = True

    def form_key(self, key, text, control):
        if "Save node" in self.jobs:
            return
        form = self.form
        try:
            if key == ESC:
                self.form = None
            elif form.url and key == ENTER:
                url = form.value.strip()
                if not url:
                    raise ConfigError("Use an HTTPS subscription URL")
                self.form = None
                self.start("Refresh subscription", lambda: library.subscribe(url))
            elif key == UP:
                form.advance(-1)
            elif key in (ENTER, TAB, DOWN):
                if form.index < len(form.fields) - 1:
                    form.advance(1)
                elif key == ENTER:
                    for field in form.fields:
                        form.draft.validate(field)
                    self.start("Save node", form.draft.save)
            else:
                form.input(key, text, control)
        except EXPECTED_ERRORS as exc:
            form.error = self.tr(str(exc))
        self.dirty = True

    def key(self, key, text="", repeat=False, control=False):
        if "Delete node" in self.jobs:
            return True
        if self.page == "stats":
            if key == ESC:
                self.open("more", MORE.index("Diagnostics"))
            return True
        if (self.page == "nodes" and self.nodes and not self.form and not self.confirm
                and key == TAB and not repeat):
            if not self.jobs:
                self.open("tools")
            return True
        # A held shortcut must not move a new menu or type into a text field.
        choice = self.form is not None and self.form.field in ("tls_insecure", "obfs")
        field = self.form.field if self.form and text else None
        origin = (key, self.page, bool(self.confirm), self.form is not None, field)
        if repeat and origin != self.repeat_origin:
            return True
        if not repeat:
            self.repeat_origin = origin
        if self.form:
            if not control and choice:
                key = {KEY_F: UP, KEY_X: DOWN, KEY_Z: LEFT, KEY_C: RIGHT}.get(key, key)
            if not repeat or key in (BACKSPACE, LEFT, RIGHT, UP, DOWN) or text:
                self.form_key(key, text, control)
            return True
        button = SHORTCUTS.get(key)
        back = key == ESC
        if key == ENTER and (self.page != "home" or self.confirm):
            button = 4 if self.page == "nodes" and not self.confirm else 6
        if self.page == "nodes" and self.message and not repeat:
            self.message = None
            self.dirty = True
        # Keep the original number shortcuts alongside common navigation.
        if self.page in ("nodes", "more", "add", "language", "tools", "groups") and not self.confirm:
            prev, following = (2, 3) if self.page == "nodes" else (4, 5)
            if key == UP or (key == KEY_F and not control):
                button = prev
            elif key == DOWN or (key == KEY_X and not control):
                button = following
            if button in (prev, following):
                count = len(self.items())
                if count > 1:
                    self.cursor = (self.cursor + (-1 if button == prev else 1)) % count
                    self.dirty = True
                return True
        if repeat:
            return True
        if self.page == "scan":
            if back:
                self.scan.cancelled.set()
                self.open("add", ADD.index("Scan QR"))
            elif self.scan_preview_ready and button == 6:
                self.scan.request_capture()
                self.dirty = True
            elif self.scan_preview_ready and button in (4, 5, 7, 8):
                self.scan.adjust(button)
                self.dirty = True
            return True
        if self.page == "share":
            self.share_key(button, back)
            return True
        if self.confirm:
            if button == 6 or back:
                label, _, _, work = self.confirm
                self.confirm = None
                self.dirty = True
                if button == 6:
                    if label != "Delete node":
                        self.open("home")
                    self.start(label, work)
            return True
        if self.page != "home":
            items = self.items()
            if back:
                if self.page == "language":
                    self.open("more", MORE.index("Language"))
                elif self.page in ("add", "tools"):
                    self.open("nodes", self.node_cursor)
                elif self.page == "groups":
                    self.open("tools", TOOLS.index("Group"))
                else:
                    self.open("home")
            elif self.page != "nodes":
                if items and button == 6 and self.can_select():
                    self.select_item(items[self.cursor][0])
            elif self.jobs:
                return True
            elif items and button == 4:
                self.select_item(items[self.cursor][0])
            elif button == 5:
                self.message = None
                self.open("add")
            elif items and button == 6:
                self.edit_node(items[self.cursor][0])
            elif items and button == 7:
                name = items[self.cursor][0]
                label = self.catalog.get(name, (name, ""))[0]
                self.confirm = ("Delete node", "Delete this node?", (
                    name if label == name else f"{label} ({name})", "This cannot be undone.",
                ), lambda: delete_node(name))
                self.dirty = True
            elif items and button == 8:
                self.share_name = items[self.cursor][0]
                self.message = None
                self.open("share")
            return True
        if button not in range(4, 9) or not self.home_actions()[button - 4]:
            return True
        if button == 8:
            self.open("more", MORE.index("Restore network") if self.jobs else 0)
        elif button == 6 and self.status.get("state") == "activating":
            self.start("Cancel", controller.cancel_connection)
        elif button == 4:
            try:
                self.load_nodes(node_names())
                selected = self.status.get("selected")
                self.open("nodes", self.nodes.index(selected) if selected in self.nodes else 0)
            except EXPECTED_ERRORS as exc:
                self.message = (self.tr("Error: {value}", value=str(exc)), True)
        elif button == 5 and self.status:
            if self.status["mode"] == "socks":
                self.confirm = ("Mode", "Select TUN mode?", (
                    "Routes this device's TCP and UDP traffic.",
                    "Takes effect the next time settings apply.",
                ), update_mode)
            else:
                self.start("Mode", update_mode)
        elif button == 6:
            self.start("Proxy", toggle_service)
        elif button == 7:
            self.confirm = ("Core update", "Check for core updates?", (
                "Uses GitHub and the running SOCKS proxy.",
                "A running proxy may restart after updating.",
            ), controller.update)
        self.dirty = True
        return True

    def exit_due(self, now):
        return self.exit_hold is not None and now >= self.exit_hold[1] and not self.jobs

    def handle_key(self, device, event, now):
        if event.code == ESC:
            if event.released:
                if self.exit_hold is not None and device == self.exit_hold[0]:
                    exiting = self.exit_due(now)
                    self.exit_hold = None
                    return not exiting
                return True
            if event.repeat:
                return True
            if self.page == "home" and not self.form and not self.confirm:
                if not self.jobs and self.exit_hold is None:
                    self.exit_hold = (device, now + ESC_HOLD_SECONDS)
                return True
        self.exit_hold = None
        return self.key(event.code, event.text, event.repeat, event.control)


def run():
    from config import repair_if_needed
    repair_if_needed()
    painter = Painter()
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as worker:
        display, pixels = stack.enter_context(open_display())
        keys, cardputer = keyboard_fds(stack)
        modifiers = {}
        ui = Screen(worker)
        next_status = 0.0
        scroll_started = monotonic()
        last_tick = -1
        last_preview = None
        log("Screen controller started")
        while True:
            ui.complete()
            now = monotonic()
            if ui.page != "scan" and ui.exit_hold is None and now >= next_status:
                ui.refresh()
                next_status = monotonic() + 2.0
            if ui.dirty:
                scroll_started = now
            tick = int((now - scroll_started) / SCROLL_INTERVAL)
            preview = ui.scan.preview if ui.page == "scan" and ui.scan_preview_ready else None
            redraw = ui.dirty or (painter.animating and last_tick != tick)
            if redraw:
                painter.frame(ui, tick)
                ui.dirty = False
                last_tick = tick
            if redraw or preview is not last_preview:
                if preview is not None:
                    painter.canvas.paste(preview, (0, 0))
                display.show(pixels, painter.canvas, camera=preview is not None)
                last_preview = preview
            timeout = 1 / 60 if ui.page == "scan" else SCROLL_INTERVAL if painter.animating else 0.15
            if ui.exit_hold is not None:
                timeout = min(timeout, max(0, ui.exit_hold[1] - monotonic()))
            for device, event in read_keys(keys, timeout, modifiers, cardputer):
                if not ui.handle_key(device, event, monotonic()):
                    break
            else:
                if not ui.exit_due(monotonic()):
                    continue
            log("Screen controller closed")
            return


if __name__ == "__main__":
    syslog.openlog("card-hy2-screen")
    try:
        run()
    except KeyboardInterrupt:
        pass
    except (DeviceError, OSError, ValueError, ImportError) as error:
        log(str(error), syslog.LOG_ERR)
        sys.exit(f"Card HY2 screen: {error}")
