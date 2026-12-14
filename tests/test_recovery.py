import base64
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import config as c
import controller as ctl
import diagnostics
import library
import node_editor
import service
import screen


class Recovery(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = self.root = Path(stack.enter_context(TemporaryDirectory()))
        (root / "operation.lock").touch()
        (root / "nodes").mkdir()
        (root / "runtime").mkdir()
        for module in [c, ctl, library, node_editor, service]:
            for attr in ("SETTINGS", "APPLIED", "RECOVERY", "AUTOSTART", "NODES", "ETC", "RUNTIME"):
                if hasattr(module, attr):
                    filename = {"ETC": "", "NODES": "nodes", "RUNTIME": "runtime"}.get(attr, attr.lower())
                    stack.enter_context(patch.object(module, attr, root / filename))
        self.control = stack.enter_context(patch.object(ctl, "control", return_value={"state": "inactive"}))
        c.write_yaml(c.SETTINGS, dict(mode="socks", bypass=["192.0.2.0/24"], node="a", share_lan=True))
        for name in ("a", "b"):
            c.write_yaml(c.node_path(name), {"server": "example.org", "auth": name})
        c.write_yaml(c.APPLIED, c.selected_config())

    def test_boot_uses_latest_and_respects_flags(self):
        with c.operation_lock():
            ctl.choose("b")
        ctl.toggle_lan_sharing()
        ctl.toggle_autostart()
        ctl.boot()
        self.control.assert_called_with("boot")
        self.assertEqual(c.read_yaml(c.APPLIED), c.selected_config())
        self.assertFalse(c.selected_config()["share_lan"])
        with patch.object(ctl, "restore_dns"):
            ctl.recover()
        self.control.reset_mock()
        ctl.boot()
        self.control.assert_not_called()
        self.assertFalse(c.APPLIED.exists())
        self.assertEqual(c.settings()["node"], "b")
        self.assertEqual(c.settings()["bypass"], ["192.0.2.0/24"])

    def test_first_boot(self):
        c.APPLIED.unlink()
        ctl.toggle_autostart()
        ctl.boot()
        self.assertEqual(c.read_yaml(c.APPLIED)["node"], "a")
        self.control.assert_called_once_with("boot")

    def test_subscription_and_labels(self):
        raw = "hy2://xxx@example.org/#香港\nhy2://yyy@example.org/#Tokyo".encode()
        with patch.object(library, "fetch", return_value=base64.b64encode(raw)):
            self.assertEqual(library.subscribe("https://example.org/list"), 2)
            self.assertEqual(library.subscribe(), 2)
        keys = [x for x in c.node_names() if x.startswith("sub-")]
        self.assertEqual(len(keys), 2)
        self.assertIn("香港", [library.info(x)[0] for x in keys])
        name, profile = library.copy_node(keys[0])
        self.assertNotIn("source", profile["card_hy2"])
        draft = node_editor.NodeDraft(seed=profile)
        draft.fields.update(name=name, label="東京", group="海外")
        draft.save()
        self.assertEqual(library.info(name), ("東京", "海外"))
        with patch.object(library, "fetch", return_value=b"bad"):
            with self.assertRaises(c.ConfigError):
                library.subscribe()
        self.assertEqual(len(c.node_names()), 5)

    def test_reconnect_cancel(self):
        proxy = service.Proxy()
        proxy.process = Mock()
        proxy.process.poll.return_value = 1
        proxy.detail = "Network unreachable"
        proxy.reap()
        self.assertEqual(proxy.status()["substate"], "retrying")
        proxy.cancel()
        self.assertEqual(proxy.status()["substate"], "cancelled")
        self.assertIsNone(proxy.retry_at)
        self.assertFalse(proxy.marker.exists())

    def test_traffic(self):
        with patch.object(diagnostics, "counters", side_effect=[(100, 20), (160, 50), None]), \
                patch.object(diagnostics.time, "monotonic", side_effect=[1, 3, 5]):
            meter = diagnostics.Meter(False)
            meter.sample()
            self.assertEqual(meter.sample(), {"bytes": [60, 30], "rate": [30, 15]})
            self.assertEqual(meter.sample(), {})

    def test_reapply_failure(self):
        with patch.object(ctl, "unit_state", return_value="active"), patch.object(ctl, "current_core"), \
                patch.object(ctl, "check_ready", side_effect=[c.ConfigError("fault"), None]):
            with self.assertRaises(c.ConfigError), c.operation_lock():
                ctl.choose("b")
        self.assertEqual(c.settings()["node"], "a")
        self.assertEqual(c.read_yaml(c.APPLIED)["node"], "a")

    def test_tools(self):
        ui = screen.Screen(Mock())
        ui.load_nodes(["a", "b"])
        ui.open("nodes", 1)
        ui.key(screen.TAB)
        ui.key(screen.DOWN)
        ui.key(screen.ENTER)
        self.assertEqual(ui.form.value, "b-copy1")
        ui.key(screen.ESC)
        self.assertEqual((ui.page, ui.cursor), ("nodes", 1))
        ui.open("more")
        ui.select_item("Set subscription")
        ui.key(22, "u")
        self.assertEqual(ui.form.value, "u")
        ui.key(screen.ESC)
        self.assertIsNone(ui.form)

    @unittest.skipUnless(os.uname().sysname == "Linux", "fork fault injection on Linux")
    def test_power_loss(self):
        def crash(action, after):
            pid = os.fork()
            if not pid:
                sync = c.sync_dir
                def fail(directory):
                    nonlocal after
                    sync(directory)
                    after -= 1
                    if not after:
                        os._exit(73)
                c.sync_dir = fail
                try:
                    action()
                except BaseException:
                    os._exit(74)
                os._exit(0)
            self.assertEqual(os.waitpid(pid, 0)[1], 73 << 8)

        def delete():
            with c.operation_lock():
                ctl.remove("a")

        def refresh():
            with patch.object(library, "fetch", return_value=b"hy2://a@one/#one\nhy2://b@two/#two"):
                library.subscribe("https://example.org/feed")

        def save():
            draft = node_editor.NodeDraft("a")
            draft.fields["auth"] = "new"
            draft.save()

        for action, count in ((delete, 6), (refresh, 4), (save, 2)):
            for index in range(1, count+1):
                with self.subTest(action=action.__name__, index=index):
                    crash(action, index)
                    if index == count:
                        crash(ctl.boot, 1)
                    ctl.boot()
                    ctl.boot()
                    self.assertEqual(c.node_names(), ["a", "b"])
                    self.assertEqual(c.settings()["node"], "a")
                    self.assertEqual(c.read_yaml(c.APPLIED), c.selected_config())
                    self.assertNotIn("subscription", c.settings())
                    self.assertFalse((self.root / "pending.json").exists())
        crash(delete, 7)
        ctl.boot()
        self.assertEqual(c.node_names(), ["b"])
        self.assertFalse(c.APPLIED.exists())
        self.assertIsNone(c.settings()["node"])

    @unittest.skipUnless(os.uname().sysname == "Linux", "Linux restart tests")
    def test_interrupt_switch_and_recovery(self):
        for action, steps in (("switch", 4), ("recover", 6)):
            for step in range(1, steps + 1):
                with self.subTest(action=action, step=step):
                    c.RECOVERY.unlink(missing_ok=True)
                    c.write_yaml(c.SETTINGS, dict(mode="tun", bypass=["192.0.2.0/24"], node="a", share_lan=True))
                    c.write_yaml(c.APPLIED, c.selected_config())
                    pid = os.fork()
                    if not pid:
                        counter = [0]
                        def fail_after_sync(directory):
                            counter[0] += 1
                            if counter[0] == step:
                                os._exit(81)
                        with patch.object(c, "sync_dir", side_effect=fail_after_sync), \
                                patch.object(ctl, "unit_state", return_value="active"), \
                                patch.object(ctl, "current_core"), patch.object(ctl, "check_ready"), \
                                patch.object(ctl, "restore_dns"):
                            if action == "recover":
                                ctl.recover()
                            else:
                                with c.operation_lock():
                                    ctl.choose("b")
                        os._exit(82)
                    self.assertEqual(os.waitpid(pid, 0)[1], 81 << 8)
                    ctl.boot()
                    self.assertEqual(c.settings()["node"], "a")
                    self.assertEqual(c.settings()["mode"], "tun")
                    self.assertEqual(c.settings()["bypass"], ["192.0.2.0/24"])
                    if action == "recover":
                        self.assertTrue(c.RECOVERY.exists())
                        self.assertFalse(c.settings()["share_lan"])
                        self.assertFalse(c.APPLIED.exists())
                    else:
                        self.assertEqual(c.read_yaml(c.APPLIED), c.selected_config())

    def test_edit_running_node_confirmation(self):
        from concurrent.futures import ThreadPoolExecutor, wait
        with ThreadPoolExecutor(1) as worker, patch.object(screen.Screen, "refresh"), patch.object(screen, "log"):
            ui = screen.Screen(worker)
            ui.status = {"state": "active", "applied": "a"}
            ui.edit_node("a")
            ui.form.draft.fields.update(label="测试", group="Group A")
            ui.form.index = len(ui.form.fields)-1
            ui.key(screen.ENTER)
            wait(list(ui.jobs.values()))
            ui.complete()
            self.assertEqual(ui.confirm[0], "Reconnect")
            ui.key(screen.ESC)
            self.assertEqual(library.info("a"), ("测试", "Group A"))
            self.assertNotIn("card_hy2", c.effective_config(c.selected_config()))
            self.control.assert_not_called()

    def test_disabled_retry(self):
        c.write_yaml(c.SETTINGS, {**c.settings(), "reconnect": False})
        proxy = service.Proxy()
        proxy.process = Mock()
        proxy.process.poll.return_value = 1
        proxy.reap()
        self.assertEqual(proxy.status()["state"], "failed")
        self.assertIsNone(proxy.retry_at)

    def test_invalid_journal_fails_closed(self):
        (self.root / "pending.json").write_text('{"node:../bad":null}')
        with self.assertRaises(c.ConfigError):
            ctl.boot()
        self.control.assert_not_called()
        self.assertTrue((self.root / "pending.json").exists())
