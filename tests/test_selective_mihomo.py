"""Optional loopback-only smoke test with a trusted pinned Mihomo binary."""
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from backend.config import Paths, ensure_private_files, load_app_settings, load_profile_rules
from backend.selective import SelectivePlan
from backend.selective_watch import SelectiveWatch
from backend.mihomo_api import JapanNodeSelector, MihomoApi
from backend.mihomo_config import build_runtime_config


class _Node(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        # No real upstream socket or hostname resolution.
        if self.path != "probe.invalid:80":
            self.send_error(502)
            return
        self.send_response(200)
        self.end_headers()
        self.handle_one_request()

    def do_HEAD(self):
        time.sleep(self.server.delay)
        self.send_response(204)
        self.end_headers()

    do_GET = do_HEAD


@unittest.skipUnless(os.getenv("FLY_TEST_MIHOMO"), "Specify a trusted executable for a live local core")
class LiveCoreTests(unittest.TestCase):
    def test_health_order_pause_and_recovery(self):
        servers = [ThreadingHTTPServer(("127.0.0.1", 0), _Node) for _ in range(2)]
        for server in servers:
            self.addCleanup(server.server_close)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
        a, b = servers
        a.delay, b.delay = 0.30, 0.02
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths = Paths(Path(tmp.name))
        ensure_private_files(paths)
        shutil.copytree(Path(__file__).resolve().parents[1] / "rules", paths.rules)
        providers = "".join(
            f"  - {{name: JP{i}, type: http, server: 127.0.0.1, port: {s.server_port}}}\n"
            for i, s in enumerate(servers)
        )
        paths.nodes_yaml.write_text(
            "proxies:\n" + providers + "  - {name: JapanDirect, type: direct}\n", encoding="utf-8"
        )
        settings = load_app_settings(paths)
        ids = ["spotify", "dmm", "twitter"]
        plan = SelectivePlan.compile(load_profile_rules(paths, ids), settings)
        home, cfg, _ = build_runtime_config(paths, ids, selective=plan)
        cmd = [os.environ["FLY_TEST_MIHOMO"], "-d", str(home), "-f", str(cfg)]
        subprocess.run(cmd + ["-t"], timeout=15, stdout=subprocess.DEVNULL, check=True)
        # Validate the actual TUN config above, then run the selector without
        # creating an adapter or changing the test machine's routing table.
        original = cfg.read_text(encoding="utf-8")
        marker = "tun:\n  enable: true"
        self.assertEqual(original.count(marker), 1)
        cfg.write_text(original.replace(marker, "tun:\n  enable: false"), encoding="utf-8")
        port, secret = settings["controller_port"], settings["api_secret"]
        api = MihomoApi(port, secret)
        selector = JapanNodeSelector(
            api, lambda *_: None, keywords=settings["jp_keywords"], required_urls=["http://probe.invalid/a"],
            cancel_event=threading.Event(), timeout_ms=1100,
        )
        with subprocess.Popen(cmd, stdout=subprocess.DEVNULL) as child:
            try:
                for _ in range(50):
                    try:
                        if api.get_group()["all"]:
                            break
                    except Exception:
                        pass
                    time.sleep(.1)
                else:
                    self.fail("selector group did not become ready")
                tun = api.active_config()["tun"]
                self.assertEqual(tun["dns-mode"], "disabled")
                self.assertEqual(tun["dns-hijack"], [])
                self.assertEqual(set(api.get_group()["all"]), {"REJECT", "JP0", "JP1"})
                self.assertEqual(api.get_group()["now"], "REJECT")
                watch = SelectiveWatch(selector, lambda *_: None, self.fail,
                                      threading.Event(), threading.Lock())
                self.assertEqual(watch.start()[0], "JP1")
                for a.delay, b.delay, expected in ((.02, .3, "JP0"), (1.6, 1.6, "REJECT"),
                                                    (1.6, .03, "JP1")):
                    watch._check(False)
                    self.assertEqual(api.get_group()["now"], expected)
            finally:
                child.terminate()
                child.wait(timeout=5)
