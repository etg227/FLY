"""Desktop controls exercised with temporary settings and no network or tray."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    import main
except ImportError as exc:
    if exc.name not in ("tkinter", "_tkinter") or os.name == "nt":
        raise
    raise unittest.SkipTest("tkinter unavailable") from exc

from backend.config import Paths, load_app_settings, update_app_settings


class WindowTests(unittest.TestCase):
    def test_restore_window_previously_on_left_monitor(self):
        root = Mock()
        root.winfo_screenwidth.return_value = 1920
        root.winfo_screenheight.return_value = 1080
        main.FlyApp._restore_geometry(Mock(root=root), "510x760+-1500+40")
        root.geometry.assert_called_once_with("510x760")


class DesktopTests(unittest.TestCase):
    def setUp(self):
        try:
            root = main.tk.Tk()
        except main.tk.TclError as exc:
            if os.name == "nt":
                raise
            self.skipTest(str(exc))
        self.root = root
        self.errors = []
        root.report_callback_exception = lambda *exc: self.errors.append(exc)
        self.paths = Paths(Path(self.enterContext(tempfile.TemporaryDirectory())))
        shutil.copytree(main.PATHS.rules, self.paths.rules)
        main.ensure_private_files(self.paths)
        update_app_settings(self.paths, {"game_exes": {
            "nikke": r"C:\Games\Alternative.exe", "spotify": r"C:\Games\Ignored.exe",
        }})
        self.enterContext(patch.object(main, "PATHS", self.paths))
        self.enterContext(patch.object(main.win_tray, "available", return_value=False))
        self.enterContext(patch.object(main.FlyApp, "refresh_status"))
        self.enterContext(patch.object(main.CoreManager, "cleanup_orphans"))
        self.enterContext(patch.object(main.SystemProxy, "restore_orphan"))
        self.app = main.FlyApp(root)
        self.addCleanup(self.close)
        root.update()

    def close(self):
        self.app.on_close()
        timeout = self.root.after(3000, self.root.quit)
        try:
            self.root.mainloop()
        finally:
            self.root.after_cancel(timeout)
        self.assertTrue(self.app._destroyed)
        self.assertFalse(self.errors, self.errors)

    def test_layout_and_shortcuts_preserve_rule_selection(self):
        root, app = self.root, self.app
        root.geometry("478x660+0+0")
        root.update()
        self.assertGreater(app.dock.actions.winfo_y(), app.dock.tools[0].winfo_y() + 50)
        self.assertTrue(app.start_btn.winfo_ismapped())
        app.stack.event_generate("<Button-1>", x=12, y=15)
        root.update()
        self.assertEqual(app._page, "profiles")
        self.assertEqual(app._cols, 1)
        app.search.insert(0, "ALTERNATIVE.EXE")
        self.assertEqual(app.visible_ids, ["nikke"])
        app._select_visible(False)
        app.filter_var.set("Ignored.exe")
        self.assertEqual(app.visible_ids, [])
        app.filter_var.set("spotify.exe")
        self.assertEqual(app.visible_ids, ["spotify"])
        app._escape()
        self.assertFalse(app.filter_var.get())
        self.assertEqual(set(app.selected_profiles()), set(app.profile_vars) - {"nikke"})
        app._escape()
        self.assertEqual(app._page, "home")
        app._toggle_layout()
        root.update()
        if root.winfo_screenwidth() >= 800:
            self.assertGreater(app.dock.actions.winfo_x(), app.dock.tools[-1].winfo_x())
            self.assertLess(abs(app.dock.actions.winfo_y() - app.dock.tools[0].winfo_y()), 10)
        self.assertTrue(app.start_btn.winfo_ismapped())
        app._save_ui_state()
        self.assertNotIn("nikke", load_app_settings(self.paths)["selective_profiles"])

    def test_settings_search_does_not_cut_text_and_escape_discards(self):
        app, root = self.app, self.root
        app.source_var.set("待配置")
        root.update()
        link = app.connection.bbox("link")
        self.assertIsNotNone(link)
        x, y = (link[0]+link[2])//2, (link[1]+link[3])//2
        app.connection.event_generate("<Motion>", x=x, y=y)
        app.connection.event_generate("<Button-1>", x=x, y=y)
        root.update()
        self.assertEqual(app._page, "settings")
        field = app._panel.sub_text
        draft = "https://example.invalid/draft"
        field.insert("1.0", draft)
        field.mark_set("insert", "1.4")
        field.focus_force()
        root.update()
        field.event_generate("<Control-k>")
        root.update()
        self.assertEqual(field.get("1.0", "end-1c"), draft)
        self.assertIs(root.focus_get(), app.search)
        app.search.insert(0, "dmm.com")
        self.assertEqual(app._page, "profiles")
        self.assertIn("dmm", app.visible_ids)
        app.open_settings()
        self.assertEqual(field.get("1.0", "end-1c"), draft)
        app._escape()
        self.assertIsNone(app._panel)
        app.open_settings()
        self.assertEqual(app._panel.sub_text.get("1.0", "end-1c"), "")
        app._panel.exe_vars["nikke"].set(r"C:\Games\Renamed.exe")
        app._save_settings()
        self.assertEqual(app._page, "home")
        app.filter_var.set("renamed.exe")
        self.assertEqual(app.visible_ids, ["nikke"])
