"""Run with PYTHONPATH=card_hy2 python3 -m unittest discover -s tests."""

import unittest
from unittest.mock import Mock, patch

import screen as s
from device_screen import decode_key


class ScreenKeys(unittest.TestCase):
    def setUp(self):
        self.ui = s.Screen(Mock())
        self.ui.nodes = ["one", "two", "three"]

    def press(self, code, repeat=False):
        self.ui.handle_key(1, decode_key(set(), code, 2 if repeat else 1), 0)

    def test_navigation(self):
        for page in ("nodes", "add", "more", "language"):
            with self.subTest(page=page):
                self.ui.open(page)
                self.press(s.KEY_X)
                self.assertEqual(self.ui.cursor, 1)
                self.press(s.KEY_X, repeat=True)
                self.assertEqual(self.ui.cursor, 2 % len(self.ui.items()))
                self.press(s.UP)
                self.assertEqual(self.ui.cursor, 1)
                self.press(s.KEY_F)
                self.assertEqual(self.ui.cursor, 0)
                self.press(s.DOWN)
                self.assertEqual(self.ui.cursor, 1)

    def test_node_return_and_shortcuts(self):
        self.ui.open("nodes")
        self.press(3)  # 2
        self.assertEqual(self.ui.cursor, 2)
        self.press(6)  # 5
        self.press(6, repeat=True)
        self.assertEqual((self.ui.page, self.ui.cursor), ("add", 0))
        self.press(6)  # 5
        self.assertEqual(self.ui.cursor, 1)
        self.press(s.ESC)
        self.assertEqual((self.ui.page, self.ui.cursor), ("nodes", 2))
        self.press(9)  # 8
        with patch.object(s, "read_yaml", return_value={"server": "example.org", "auth": "sample"}):
            self.press(s.ENTER)
        self.assertIsNotNone(self.ui.qr)
        self.press(s.ESC)
        self.assertEqual(self.ui.cursor, 2)
        self.press(s.ENTER)
        self.assertIn("Select node", self.ui.jobs)

    def test_node_select_edit_and_empty_list(self):
        self.ui.open("nodes", 1)
        self.press(7)  # 6
        self.assertEqual(self.ui.form.name, "two")
        self.press(s.ESC)
        self.press(5)  # 4
        self.assertIn("Select node", self.ui.jobs)
        self.ui.jobs.clear()
        self.ui.nodes = []
        self.ui.open("nodes")
        for code in (5, 7, 8, 9, s.ENTER):
            self.press(code)
            self.assertEqual(self.ui.page, "nodes")
            self.assertFalse(self.ui.confirm)
        self.press(6)  # 5
        self.assertEqual(self.ui.page, "add")

    def test_form(self):
        self.ui.open("add")
        self.press(s.ENTER)
        for key in (s.KEY_F, s.KEY_X, s.KEY_Z, s.KEY_C, 5, 6, 7, 8, 9):
            self.press(key)
        self.assertEqual(self.ui.form.value, "fxzc45678")
        self.press(s.ENTER)
        self.assertEqual(self.ui.form.field, "server")
        self.ui.form.index = 4
        self.press(s.KEY_C)
        self.assertEqual(self.ui.form.value, "Off")
        self.press(s.KEY_F)
        self.press(s.KEY_F, repeat=True)
        self.assertEqual(self.ui.form.value, "")
        self.press(s.ESC)
        self.assertIsNone(self.ui.form)

    def test_scan(self):
        self.ui.open("scan")
        self.ui.scan = Mock()
        self.press(s.ENTER)
        self.ui.scan.request_capture.assert_not_called()
        self.ui.scan_preview_ready = True
        self.press(s.ENTER)
        self.press(s.ENTER, repeat=True)
        self.ui.scan.request_capture.assert_called_once()
        self.press(s.ESC)
        self.assertEqual((self.ui.page, self.ui.cursor), ("add", 1))

    def test_busy_and_confirm(self):
        self.press(s.ENTER)
        self.assertFalse(self.ui.jobs)
        self.ui.jobs["Proxy"] = Mock()
        self.ui.status = {"state": "activating"}
        self.assertEqual(self.ui.home_actions(), ("", "", "Cancel", "", "More"))
        self.press(8)
        self.assertFalse(self.ui.confirm)
        self.press(9)
        self.press(s.ENTER)
        self.press(s.ENTER, repeat=True)
        self.assertTrue(self.ui.confirm)
        self.press(s.ESC)
        self.assertEqual(self.ui.cursor, 3)
        self.press(7)
        self.press(s.ENTER)
        self.assertIn("Restore network", self.ui.jobs)

    @patch.object(s.Screen, "refresh")
    @patch.object(s, "log")
    def test_delete_nodes(self, _log, _refresh):
        import config
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from concurrent.futures import ThreadPoolExecutor, wait

        with TemporaryDirectory() as tmp, ThreadPoolExecutor(1) as worker:
            root = Path(tmp)
            nodes = root / "nodes"
            nodes.mkdir()
            (root / "operation.lock").touch()
            settings = root / "settings.yaml"
            applied = root / "applied.yaml"
            settings.write_text("mode: socks\nnode: a\n")
            applied.write_text("node: b\n")
            for name in ("a", "b", "c"):
                (nodes / f"{name}.yaml").write_text("{}")
            with patch.multiple(config, ETC=root, NODES=nodes, SETTINGS=settings, APPLIED=applied), \
                    patch.multiple(s.controller, APPLIED=applied, SETTINGS=settings), \
                    patch.object(s.controller, "unit_state", return_value="active") as state:
                ui = self.ui
                ui.worker = worker
                ui.nodes = config.node_names()
                ui.open("nodes", 2)
                self.press(8)
                self.assertEqual(ui.confirm[2][0], "c")
                self.press(8, repeat=True)
                self.press(s.ESC)
                self.assertEqual(ui.cursor, 2)
                self.assertEqual(config.node_names(), ["a", "b", "c"])

                def confirm(key):
                    self.press(8)
                    self.press(key)
                    self.press(s.ESC)
                    wait(list(ui.jobs.values()))
                    ui.complete()
                    self.assertEqual(ui.page, "nodes")
                    self.assertEqual(ui.nodes, config.node_names())

                confirm(s.ENTER)
                self.assertEqual((ui.nodes, ui.cursor), (["a", "b"], 1))
                confirm(7)
                self.assertTrue(ui.message[1])
                self.assertEqual(ui.nodes, ["a", "b"])
                state.return_value = "inactive"
                confirm(7)
                confirm(s.ENTER)
                self.assertFalse(applied.exists())
                self.assertIsNone(config.settings()["node"])
                self.assertEqual((ui.nodes, ui.cursor), ([], 0))
                self.press(8)
                self.assertIsNone(ui.confirm)
