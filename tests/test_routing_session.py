"""No real proxy, processes, or network. Events control all race windows."""

import queue
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from backend.config import Paths, ensure_private_files, load_app_settings
from backend.routing_session import RoutingSession, latency_targets


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = Paths(Path(temp.name))
        ensure_private_files(self.paths)
        self.core, self.proxy, self.selector = mock.Mock(), mock.Mock(), mock.Mock()
        self.selector.auto_select.return_value = ("Tokyo", 11)
        self.running = threading.Event()
        self.events = []
        self.session = RoutingSession(self.paths, self.core, self.proxy, mock.Mock(), self.emit)
        self.profiles = {"one": {"name": "One", "id": "one", "latency_test_urls": ["https://one.jp/"]}}

    def emit(self, session, event, data):
        self.events.append((event, data))
        if event == "running":
            self.running.set()

    def start(self, selected=("one",), tun=False):
        self.session._make_selector = mock.Mock(return_value=self.selector)
        self.worker = threading.Thread(
            target=self.session.run, args=(self.profiles, selected, tun, tun), daemon=True
        )
        self.worker.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.session.stop)

    def finish(self):
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.events[-1][0], "stopped")
        self.core.stop.assert_called_once()

    def test_cancel_mid_selection_skips_proxy_and_old_success(self):
        entered = threading.Event()

        def select(*args, **kwargs):
            entered.set()
            self.session.cancel.wait(2)
            return "Tokyo", 42

        self.selector.auto_select.side_effect = select
        self.start()
        self.assertTrue(entered.wait(2))
        self.session.stop()
        self.finish()
        self.proxy.enable.assert_not_called()
        self.assertFalse(self.running.is_set())
        self.assertEqual(load_app_settings(self.paths)["last_node"], "")

    def test_cancel_during_registry_write_restores_before_core_stop(self):
        order = []
        self.proxy.enable.side_effect = lambda port: self.session.stop()
        self.proxy.restore.side_effect = lambda: order.append("restore")
        self.core.stop.side_effect = lambda: order.append("stop")
        self.start()
        self.finish()
        self.assertEqual(order, ["restore", "stop"])
        self.assertFalse(self.running.is_set())

    def test_unexpected_exit_restores_proxy_and_reports_reason(self):
        self.start(selected=())
        self.assertTrue(self.running.wait(2))
        self.assertEqual(self.session._make_selector.call_args.args[1], [])
        self.core.on_exit(9)
        self.finish()
        self.proxy.restore.assert_called_once()
        self.assertIn("9", self.events[-1][1])

    def test_tun_does_not_touch_system_proxy(self):
        self.start(tun=True)
        self.assertTrue(self.running.wait(2))
        self.session.stop()
        self.finish()
        self.assertFalse(self.proxy.mock_calls)
        self.assertTrue(self.core.start.call_args.kwargs["elevate"])

    def test_restore_failure_still_stops_core(self):
        self.proxy.restore.side_effect = OSError("denied")
        self.start()
        self.assertTrue(self.running.wait(2))
        self.session.stop()
        self.finish()
        self.assertIn("denied", self.events[-1][1])

    def test_watchdog_failure_does_not_leave_a_dead_proxy(self):
        self.start()
        self.assertTrue(self.running.wait(2))
        self.selector.api.get_group.return_value = {"now": "Tokyo"}
        self.selector.auto_select.side_effect = RuntimeError("no nodes")
        for _ in range(5):
            self.core.on_line("dial FLY-JP error: timeout")
        self.finish()
        self.proxy.restore.assert_called_once()
        self.assertIn("节点不可用", self.events[-1][1])

    def test_custom_probe_cannot_become_required(self):
        required, optional = latency_targets(
            [
                {"source": "custom", "latency_test_urls": ["https://mine/", "https://one.jp/"]},
                self.profiles["one"],
            ]
        )
        self.assertEqual(required, ["https://one.jp/"])
        self.assertEqual(optional, ["https://mine/"])

    def test_selective_all_rules_probe_cost_is_independent_of_site_count(self):
        settings = load_app_settings(self.paths)
        selected = [{"source": "builtin", "latency_test_urls": [f"https://{n}.example/"]}
                    for n in range(50)]
        selected.insert(0, {"source": "custom", "latency_test_urls": ["https://private.example/"]})
        self.session.selective = object()
        selector = self.session._make_selector(settings, selected)
        selector.api.delay = mock.Mock(return_value=50)
        self.assertEqual(selector.measure("Japan"), 50)
        selector.api.delay.assert_called_once_with(
            "Japan", settings["latency_test_url"], settings["latency_timeout_ms"])
        self.assertEqual(selector.optional_urls, [])
        selector.api.delay.reset_mock()
        selector.api.delay.side_effect = [TimeoutError(), 100]
        self.assertEqual(selector.measure("Japan"), 100)
        self.assertEqual([call.args[1] for call in selector.api.delay.call_args_list],
                         [settings["latency_test_url"], "https://0.example/"])

    def test_selective_fallback_is_never_a_private_custom_site(self):
        self.session.selective = object()
        selector = self.session._make_selector(load_app_settings(self.paths), [
            {"source": "custom", "latency_test_urls": ["https://private.example/"]},
        ])
        self.assertIsNone(selector.fallback_url)
        self.assertFalse(selector.optional_urls)

    def test_selective_single_service_and_legacy_require_service_probe(self):
        settings = load_app_settings(self.paths)
        targets = [self.profiles["one"], {"latency_test_urls": ["https://two.jp/"]}]
        for selective, selected in [(None, targets), (object(), targets[:1])]:
            self.session.selective = selective
            selector = self.session._make_selector(settings, selected)
            self.assertIsNone(selector.fallback_url)
            self.assertEqual(selector.required_urls, [p["latency_test_urls"][0] for p in selected])


try:
    import main
except ImportError as exc:
    if exc.name not in ("tkinter", "_tkinter"):
        raise
    main = None


@unittest.skipIf(main is None, "needs tkinter")
class UiLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.app = main.FlyApp.__new__(main.FlyApp)
        self.app.root = mock.Mock()
        self.app._callbacks = queue.SimpleQueue()
        self.app._closing = self.app._destroyed = False
        self.app._ui_save_job = None
        self.app._session = mock.Mock()
        self.app._save_ui_state = mock.Mock()
        self.app.start_btn, self.app.status_var = mock.Mock(), mock.Mock()

    def test_worker_post_never_calls_tk(self):
        seen = []
        worker = threading.Thread(target=self.app._ui, args=(lambda: seen.append(threading.get_ident()),))
        worker.start()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.app.root.mock_calls)
        self.app._dispatch()
        self.assertEqual(seen, [threading.get_ident()])

    def test_close_during_start_is_async_and_idempotent(self):
        self.app._finish_close = mock.Mock()
        session = self.app._session
        self.app.on_close()
        self.app.on_close()
        session.stop.assert_called_once()
        self.app._finish_close.assert_not_called()
        self.app._apply_session_event(session, "stopped", None)
        self.app._finish_close.assert_called_once()

    def test_stale_status_cannot_change_the_current_run(self):
        self.app._apply_session_event(mock.Mock(), "status", "old")
        self.app.status_var.set.assert_not_called()

    def test_real_tk_profiles_and_close(self):
        try:
            root = main.tk.Tk()
        except main.tk.TclError as exc:
            if main.os.name == "nt":
                raise
            self.skipTest(str(exc))
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(Path(tmp))
            shutil.copytree(main.PATHS.rules, paths.rules)
            with (
                mock.patch.object(main, "PATHS", paths),
                mock.patch.object(main.win_tray, "available", return_value=False),
                mock.patch.object(main.FlyApp, "refresh_status"),
                mock.patch.object(main.CoreManager, "cleanup_orphans"),
            ):
                app = main.FlyApp(root)
                self.assertTrue(app.profile_vars["spotify"].get())
                for var in app.profile_vars.values():
                    var.set(False)
                app.profile_vars["spotify"].set(True)
                self.assertIn("Spotify", app.selection_var.get())
                app.show_page("profiles", animate=False)
                root.update_idletasks()
                app.open_settings()
                app.open_custom_sites()
                app.on_close()
                root.after(3000, root.quit)
                root.mainloop()
                self.assertTrue(app._destroyed)
