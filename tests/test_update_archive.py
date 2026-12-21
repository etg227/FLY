"""Regression test for lazy PYZ imports after a full update."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zlib

import main
import backend.self_update as updater


class UpdateArchiveTests(unittest.TestCase):
    def test_old_offsets_stay_valid_until_mainloop_returns(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            target, pending = d / "launcher.exe", d / "launcher.exe.new"
            old = b"old" + zlib.compress(b"encodings.idna")
            new = b"new-runtime-with-shifted-offsets" + zlib.compress(b"new module")
            target.write_bytes(old)
            pending.write_bytes(new)
            events = []

            def lazy_import(*args):
                self.assertEqual(zlib.decompress(target.read_bytes()[3:]), b"encodings.idna")
                events.append("import")

            def close_guard():
                self.assertEqual(target.read_bytes(), new)
                events.append("unlock")

            def run_app(*args):
                # Exercise the real constructor up to the first core initialization.
                with mock.patch.object(main, "CoreManager", side_effect=StopIteration):
                    with self.assertRaises(StopIteration):
                        original(*args)
                lazy_import()

            original = main.FlyApp
            root = mock.Mock()
            root.mainloop.side_effect = lazy_import
            guard = mock.Mock()
            guard.acquire.return_value = True
            guard.close.side_effect = close_guard
            with mock.patch.object(main, "PATHS", main.Paths(d)), \
                 mock.patch.object(main, "open", mock.mock_open(), create=True), \
                 mock.patch.object(main, "SingleInstance", return_value=guard), \
                 mock.patch.object(main.tk, "Tk", return_value=root), \
                 mock.patch.object(main, "FlyApp", side_effect=run_app), \
                 mock.patch.object(updater, "_IS_WINDOWS", True):
                main.main()
            self.assertEqual(events, ["import", "import", "unlock"])
            self.assertFalse(pending.exists())
