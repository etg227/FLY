"""Check the shipped Spotify profile through FLY's production rule generator."""

from pathlib import Path
import shutil
import tempfile
import unittest

from backend.config import Paths, ensure_private_files, list_routing_profiles, validate_profile
from backend.mihomo_config import build_runtime_config


class SpotifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = Paths(Path(tmp.name))
        shutil.copytree(Path(__file__).resolve().parents[1] / "rules", self.paths.app / "rules")
        ensure_private_files(self.paths)
        self.profiles = {p["id"]: p for p in list_routing_profiles(self.paths)}

    def config(self, ids):
        _, cfg, _ = build_runtime_config(self.paths, ids)
        return cfg.read_text(encoding="utf-8")

    def test_service_switch_does_not_enable_spotify_or_tun(self):
        spotify = self.profiles["spotify"]
        self.assertFalse(spotify["always_on"])
        self.assertFalse(validate_profile(spotify))
        self.assertTrue(spotify["latency_test_urls"])
        cfg = self.config([pid for pid, p in self.profiles.items() if p["always_on"]])
        self.assertNotIn("spotify", cfg.lower())
        self.assertIn("tun:\n  enable: false", cfg)

    def test_desktop_web_and_audio_only(self):
        cfg = self.config(["spotify"])
        self.assertIn("tun:\n  enable: true", cfg)
        self.assertIn("PROCESS-NAME,Spotify.exe,FLY-JP", cfg)
        for host in ("spotify.com", "scdn.co", "spotifycdn.com", "audio-ak-spotify-com.akamaized.net"):
            self.assertIn(f"DOMAIN-SUFFIX,{host},FLY-JP", cfg)
        for rule in (
            "DOMAIN-KEYWORD,",
            "DOMAIN-SUFFIX,akamaized.net,",
            "DOMAIN-SUFFIX,fastly.net,",
            "DST-PORT,443,FLY-JP",
            "PROCESS-NAME,chrome.exe",
            "IN-PORT,",
        ):
            self.assertNotIn(rule, cfg)
        self.assertLess(cfg.index("192.168.0.0/16,DIRECT"), cfg.index("Spotify.exe"))
        self.assertTrue(cfg.rstrip().endswith("- MATCH,DIRECT"))
        self.assertEqual(cfg.count("- MATCH,"), 1)
