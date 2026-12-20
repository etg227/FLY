"""Exercise the production packer and updater without building a real Windows exe."""

import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

try:
    import launcher
    from scripts import build_launcher as build
except ImportError as exc:
    if exc.name not in ("tkinter", "_tkinter"):
        raise
    launcher = None


@unittest.skipIf(launcher is None, "needs tkinter")
class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        cls.bundle = work / "bundle"
        cls.payload = cls.bundle / "bootstrap"
        cls.runtime = build._prepare_payload(cls.payload)
        (cls.payload / "core").mkdir()
        (cls.payload / "core" / "mihomo-verified.zip").write_bytes(b"not distributed separately")
        cls.exe = work / "launcher.exe"
        cls.exe.write_bytes(b"MZ" + b"-" * 100_000)
        build._build_updates(cls.payload, cls.exe, cls.runtime)
        cls.small = f"FLY-app-{cls.runtime}.zip"
        cls.assets = {p.name: p for p in work.glob("*.zip*")}
        cls.version = launcher.local_version(cls.payload)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in ("runtime", "private", "core"):
            (self.root / folder).mkdir()
            (self.root / folder / "marker").write_bytes(b"keep")
        self.ui = mock.Mock()
        patch = mock.patch.object(launcher.sys, "_MEIPASS", str(self.bundle), create=True)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, {"FLY_ATTEST_GH": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def apply(self, version=None):
        with mock.patch.object(launcher, "fetch", side_effect=lambda path, ui: path.read_bytes()) as fetch:
            launcher.apply_release_update(self.root, self.assets, self.ui, version or self.version)
        return [call.args[0].name for call in fetch.call_args_list]

    def test_both_payloads_ship_manifest_and_exclude_local_state(self):
        self.assertEqual(len(self.assets), 4)
        for filename in (self.small, launcher.UPDATE_ASSET):
            data = self.assets[filename].read_bytes()
            digest = launcher._parse_sha256(self.assets[filename + ".sha256"].read_bytes(), filename)
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                self.assertFalse(
                    any(n.startswith(("private/", "runtime/", "core/")) or "__pycache__" in n for n in names)
                )
                self.assertIn("rules/spotify.json", names)
                self.assertIn("backend/routing_session.py", names)
                self.assertEqual("launcher.exe.new" in names, filename == launcher.UPDATE_ASSET)
                self.assertEqual(json.loads(zf.read("update-manifest.json"))["runtime_id"], self.runtime)

    def test_light_update_keeps_user_state_and_does_not_download_exe(self):
        self.assertEqual(self.apply(), [self.small + ".sha256", self.small])
        self.assertFalse((self.root / "launcher.exe.new").exists())
        self.assertEqual(launcher.local_version(self.root), self.version)
        for name in ("runtime", "private", "core"):
            self.assertEqual((self.root / name / "marker").read_bytes(), b"keep")

    def test_missing_compatible_build_uses_full_package(self):
        with mock.patch.object(launcher, "_embedded_bootstrap_dir", return_value=None):
            self.assertEqual(self.apply(), [launcher.CHECKSUM_ASSET, launcher.UPDATE_ASSET])
        self.assertEqual((self.root / "launcher.exe.new").read_bytes(), self.exe.read_bytes())

    def test_rule_change_reuses_runtime_but_new_import_and_launcher_change_do_not(self):
        import shutil

        payload = self.root / "copy"
        shutil.copytree(self.payload, payload)
        (payload / "rules" / "extra.json").write_text("{}")
        self.assertEqual(build.runtime_id(payload), self.runtime)
        (payload / "backend" / "extra.py").write_text("import new_external_dependency")
        self.assertNotEqual(build.runtime_id(payload), self.runtime)
        (payload / "backend" / "extra.py").unlink()
        (payload / "launcher.py").write_text("# changed")
        self.assertNotEqual(build.runtime_id(payload), self.runtime)

    def test_replayed_version_refused_before_install(self):
        with self.assertRaisesRegex(RuntimeError, "VERSION"):
            self.apply("1234.0.0")
        self.assertFalse((self.root / "VERSION").exists())

    def test_strict_verification_rejects_before_extraction(self):
        with (
            mock.patch.dict(os.environ, {"FLY_ATTEST_GH": str(self.exe)}),
            mock.patch.object(launcher.subprocess, "run", return_value=mock.Mock(returncode=1)) as run,
            mock.patch.object(launcher, "_transactional_install") as install,
        ):
            with self.assertRaisesRegex(RuntimeError, "签名验证失败"):
                self.apply()
            args = run.call_args.args[0]
            self.assertIn("etg227/FLY/.github/workflows/release.yml", args)
            self.assertIn("refs/heads/main", args)
            install.assert_not_called()

    def test_failed_recovery_never_overwrites_backup_or_runs_partial_install(self):
        txn = self.root / "runtime" / launcher.TXN_NAME
        txn.mkdir()
        (txn / "journal.json").write_text("{")
        with mock.patch.object(launcher, "seed_embedded_bootstrap") as seed:
            with self.assertRaisesRegex(RuntimeError, "保留备份"):
                launcher.run_flow(self.root, self.ui)
            seed.assert_not_called()
