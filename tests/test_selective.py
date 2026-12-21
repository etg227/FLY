"""Selective Windows TUN tests: no DNS interception, no implicit service bundle."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from backend.config import (
    Paths, ensure_private_files, list_routing_profiles, load_app_settings, load_profile_rules,
    profile_from_url, save_custom_profiles, selective_selection,
)
from backend.selective import SelectivePlan, available
from backend.mihomo_config import build_runtime_config
from backend.routing_session import RoutingSession, spotify_routes

ROOT = Path(__file__).resolve().parents[1]


class SelectiveTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.paths = Paths(Path(td.name))
        ensure_private_files(self.paths)
        shutil.copytree(ROOT / "rules", self.paths.rules)
        self.paths.nodes_yaml.write_text(
            "proxies:\n  - {name: JP01, type: http, server: 127.0.0.1, port: 5678}\n",
            encoding="utf-8",
        )
        self.settings = load_app_settings(self.paths)

    def plan(self, *ids):
        return SelectivePlan.compile(load_profile_rules(self.paths, ids), self.settings)

    def config(self, *ids):
        _, path, _ = build_runtime_config(self.paths, ids, selective=self.plan(*ids))
        return path.read_text(encoding="utf-8")

    def test_default_selection_builds_without_compatibility_only_rules(self):
        profiles = list_routing_profiles(self.paths)
        eligible = [p["id"] for p in profiles if available(p)]
        selected = selective_selection(self.settings, eligible)
        self.assertEqual(selected, set(eligible))
        self.assertTrue({"spotify", "nikke", "discord", "dmm", "twitter"}.issubset(selected))
        self.assertNotIn("dmm_full", selected)
        cfg = self.config(*eligible)
        self.assertIn("PROCESS-NAME,Spotify.exe,FLY-JP", cfg)
        self.assertIn("DOMAIN-SUFFIX,dmm.com", cfg)
        self.assertNotIn("PROCESS-NAME,chrome.exe,FLY-JP", cfg)
        self.assertNotIn("DOMAIN-SUFFIX,spotify.com", cfg)
        self.assertTrue(cfg.strip().endswith("- MATCH,DIRECT"))

    def test_tun_without_dns_capture_or_system_proxy(self):
        for ids in [("spotify",), ("dmm",), ("spotify", "dmm", "twitter")]:
            cfg = self.config(*ids)
            for forbidden in ("fake-ip-range:", "listen:", "mixed-port:", "any:53",
                              "youtube.com", "DOMAIN-KEYWORD", "dns.alidns.com"):
                self.assertNotIn(forbidden, cfg)
            for must in ("allow-lan: false", "tun:\n  enable: true", "dns:\n  enable: false",
                         "dns-mode: disabled", "dns-hijack: []", "strict-route: false",
                         "proxies:\n      - REJECT", "store-selected: false",
                         "exclude-type: 'direct|reject|pass'"):
                self.assertIn(must, cfg)
            self.assertEqual(cfg.count("MATCH,"), 1)
            self.assertTrue(cfg.strip().endswith("- MATCH,DIRECT"))
            rules = cfg.split("rules:\n")[1]
            self.assertTrue(rules.startswith("  - DST-PORT,53,DIRECT"))
            self.assertLess(rules.index("100.64.0.0/10,DIRECT"), rules.index("FLY-JP"))

    def test_spotify_is_process_only(self):
        cfg = self.config("spotify")
        self.assertIn("PROCESS-NAME,Spotify.exe,FLY-JP", cfg)
        self.assertNotIn("spotify.com", cfg)
        self.assertNotIn("chrome.exe", cfg)
        self.assertNotIn("sniffer:", cfg)
        self.assertNotIn("nikke.exe", cfg)
        self.assertNotIn("DOMAIN-SUFFIX,scdn.co", cfg)

    def test_browser_playback_never_counts_as_desktop_confirmation(self):
        connection = {"metadata": {"process": "chrome.exe", "host": "open.spotify.com", "network":"tcp"},
                      "download": 100, "chains": ["Japan", "FLY-JP"]}
        self.assertEqual(spotify_routes({"connections": [connection]}, ()), set())
        connection["metadata"]["process"] = "Spotify.exe"
        self.assertEqual(spotify_routes({"connections": [connection]}, ()),
                         {("客户端", "FLY-JP", "TCP", True)})

    def test_domain_rules_require_browser_and_host(self):
        cfg = self.config("dmm", "twitter")
        for host in ("dmm.com", "x.com"):
            for browser in ("chrome.exe", "msedge.exe", "firefox.exe"):
                self.assertIn(f"AND,((PROCESS-NAME,{browser}),(DOMAIN-SUFFIX,{host})),FLY-JP", cfg)
        for item in ("parse-pure-ip: true", "override-destination: false", "TLS:", "HTTP:", "QUIC:"):
            self.assertIn(item, cfg)
        for item in ("Spotify.exe", "spotify.com", "google.com", "PROCESS-NAME,chrome.exe,FLY-JP"):
            self.assertNotIn(item, cfg)

    def test_mixed_app_and_website(self):
        cfg = self.config("spotify", "dmm", "twitter", "nikke")
        self.assertIn("PROCESS-NAME,Spotify.exe,FLY-JP", cfg)
        self.assertIn("PROCESS-NAME,nikke.exe,FLY-JP", cfg)
        self.assertIn("DOMAIN-SUFFIX,dmm.com", cfg)
        self.assertNotIn("spotify.com", cfg)
        self.assertNotIn("nikke-en.com", cfg)

    def test_no_implicit_capture_or_expansion(self):
        for ids in ((), ("dmm_full",)):
            with self.assertRaises(ValueError):
                self.plan(*ids)
        with self.assertRaises(RuntimeError):
            build_runtime_config(self.paths, ["dmm", "twitter"], selective=self.plan("dmm"))
        self.settings["game_exes"] = {"spotify": r"C:\Apps\chrome.exe"}
        self.assertEqual(self.plan("spotify").processes, ("Spotify.exe",))

    def test_reject_unsafe_or_local_names(self):
        for host in ("x.com)", "home.arpa", "a.local", "test.lan", "a.localhost",
                     "a,REJECT", "x.com\n", "127.0.0.1", ".", "*.com", "a..com"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                SelectivePlan.compile([dict(id="example", name="X", domains=[host])], self.settings)
        for name in ("bad.exe,FLY-JP", "foo#test.exe", "*.exe", "a\nb.exe"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                SelectivePlan.compile([dict(id="app", name="X", processes=[name])], self.settings)

    def test_incompatible_custom_rules_do_not_break_default_selection(self):
        site = profile_from_url("https://example.org/")
        local = profile_from_url("http://printer.local/")
        app = dict(id="bad-app", name="Legacy", processes=["valid.exe", "foo*.exe"])
        save_custom_profiles(self.paths, [site, local, app])
        profiles = list_routing_profiles(self.paths)
        eligible = [p["id"] for p in profiles if available(p)]
        self.assertIn(site["id"], eligible)
        self.assertNotIn(local["id"], eligible)
        self.assertNotIn(app["id"], eligible)
        self.assertIn("example.org", self.plan(*eligible).domains)
        # Compatibility mode keeps the original custom rules intact.
        self.assertTrue({local["id"], app["id"]}.issubset(p["id"] for p in profiles))

    def test_session_does_not_touch_system_on_success_failure_or_stop(self):
        for fail in (False, True):
            profiles = {p["id"]: p for p in load_profile_rules(self.paths, ["dmm","spotify"])}
            core, proxy = Mock(), Mock()
            plan = self.plan(*profiles)
            events = []

            def emit(session, event, data):
                events.append(event)
                if event == "running":
                    session.stop()

            session = RoutingSession(self.paths, core, proxy, Mock(), emit, selective=plan)
            with patch("backend.routing_session.SelectiveWatch") as Watch:
                watch = Watch.return_value
                watch.start.return_value = ("Tokyo", 22)
                if fail:
                    watch.start.side_effect = RuntimeError("no nodes")
                session.run(profiles, list(profiles), True, True)
            self.assertEqual(bool("running" in events), not fail)
            self.assertEqual(events[-1], "stopped")
            core.start.assert_called_once_with(list(profiles), elevate=True,
                                               cancel_event=session.cancel, selective=plan)
            core.stop.assert_called_once()
            self.assertFalse(proxy.mock_calls)

    def test_no_fallback_to_system_proxy(self):
        profiles = {p["id"]: p for p in load_profile_rules(self.paths, ["dmm", "twitter"])}
        for selected, tun in [(["dmm"], True), (list(profiles), False)]:
            session = RoutingSession(self.paths, Mock(), Mock(), Mock(), Mock(), selective=self.plan(*profiles))
            session.run(profiles, selected, tun, False)
            session.core.start.assert_not_called()
            self.assertFalse(session.proxy.mock_calls)

    def test_runtime_requires_no_dns_hijack(self):
        from backend.core_manager import CoreManager
        tun = {"enable": True, "dns-mode": "disabled", "auto-route": True, "dns-hijack": []}
        with patch("backend.core_manager.MihomoApi") as api:
            for override in ({"enable": False}, {"dns-mode": "native"}, {"dns-mode": ""},
                             {"dns-hijack": ["0.0.0.0:53"]}, {"strict-route": True}, {}):
                api.return_value.active_config.return_value = {"mode":"rule", "tun":dict(tun, **override)}
                self.assertEqual(CoreManager._selective_ready(9999, "key"), not override)


class ModeTests(unittest.TestCase):
    def test_real_tk_mode_switch_never_inherits_common_services(self):
        try:
            import main
            root = main.tk.Tk()
        except ImportError:
            self.skipTest("tkinter unavailable")
        except main.tk.TclError as exc:
            if main.os.name == "nt":
                raise
            self.skipTest(str(exc))
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(Path(tmp))
            shutil.copytree(ROOT / "rules", paths.rules)
            ensure_private_files(paths)
            from backend.config import update_app_settings
            update_app_settings(paths, {"selected_profiles":["nikke"], "services_enabled":True})
            with (
                patch.object(main, "PATHS", paths),
                patch.object(main.win_tray, "available", return_value=False),
                patch.object(main.FlyApp, "refresh_status"),
                patch.object(main.CoreManager, "cleanup_orphans"),
                patch.object(main.messagebox, "askyesno", return_value=True),
            ):
                app = main.FlyApp(root)
                try:
                    self.assertTrue(app.selective)
                    self.assertEqual(set(app.selected_profiles()), set(app.profile_vars))
                    self.assertEqual(app.always_on, [])
                    self.assertIn("nikke", app.profile_vars)
                    self.assertNotIn("dmm_full", app.profile_vars)
                    app.show_page("profiles", animate=False)
                    app.filter_var.set("Spotify.exe")
                    self.assertEqual(app.visible_ids, ["spotify"])
                    app._select_visible(False)
                    self.assertEqual(set(app.selected_profiles()), set(app.profile_vars) - {"spotify"})
                    app.filter_var.set("not-a-real-domain.invalid")
                    app._select_visible(True)
                    self.assertFalse(app.profile_vars["spotify"].get())
                    app.filter_var.set("")
                    app._select_visible(True)
                    self.assertEqual(set(app.selected_profiles()), set(app.profile_vars))
                    app.show_page("usage", animate=False)
                    self.assertEqual(app._page, "usage")
                    app.show_page("home", animate=False)
                    self.assertTrue(app.start_btn.place_info())
                    self.assertFalse(app.stop_btn.place_info())
                    app._active_rules = app._rule_state()
                    app._session = Mock()
                    try:
                        app.status_var.set("分流运行中")
                        self.assertFalse(app.start_btn.place_info())
                        self.assertTrue(app.stop_btn.place_info())
                        app.profile_vars["spotify"].set(False)
                        self.assertTrue(app.start_btn.place_info())
                        self.assertEqual(app.start_btn.cget("text"), "重新应用")
                        app._select_visible(False)
                        self.assertFalse(app.start_btn.place_info())
                        self.assertEqual(app.apply_rules.cget("text"), "停止加速")
                    finally:
                        app._session = None
                        app.status_var.set("已停止")
                    selection = {"spotify", "twitter", "dmm"}
                    self.assertTrue(selection.issubset(app.profile_vars))
                    for pid, var in app.profile_vars.items():
                        var.set(pid in selection)
                    app.mode_switch._toggle()
                    self.assertFalse(app.selective)
                    self.assertEqual(app.selected_profiles(), ["nikke"])
                    app.mode_switch._toggle()
                    self.assertTrue(app.selective)
                    self.assertEqual(set(app.selected_profiles()), selection)
                    self.assertEqual(load_app_settings(paths)["selected_profiles"], ["nikke"])
                    for var in app.profile_vars.values():
                        var.set(False)
                    app.mode_switch._toggle()
                    app.mode_switch._toggle()
                    self.assertEqual(app.selected_profiles(), [])
                    custom = profile_from_url("https://example.org/")
                    save_custom_profiles(paths, [custom])
                    app.reload_profiles(first=False)
                    self.assertEqual(app.selected_profiles(), [custom["id"]])
                finally:
                    app.on_close()
                    root.after(3000, root.quit)
                    root.mainloop()
