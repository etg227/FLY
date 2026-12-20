import os
from pathlib import Path
import tempfile
import subprocess
import sys
import threading
import unittest
from unittest import mock

from backend import core_manager, elevated_launch, instance_lock
from backend.config import Paths
from backend.core_manager import CoreManager


class WindowsGuards(unittest.TestCase):
    def setUp(self):
        self.api = mock.Mock()
        self.handle = 2**40 + 123
        self.api.CreateMutexW.return_value = self.handle
        self.guard = instance_lock.SingleInstance()
        self.guard._api = self.api
        self.addCleanup(self.guard.close)
        for name, value in [("set_last_error", None), ("get_last_error", 183)]:
            patch = mock.patch.object(instance_lock.ctypes, name, return_value=value, create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def test_abandoned_mutex_is_owned_and_released(self):
        self.api.WaitForSingleObject.return_value = instance_lock.WAIT_ABANDONED
        self.assertTrue(self.guard.acquire(20))
        self.api.WaitForSingleObject.assert_called_once_with(self.handle, 20)
        self.api.CloseHandle.assert_not_called()
        self.guard.close()
        self.api.ReleaseMutex.assert_called_once_with(self.handle)
        self.api.CloseHandle.assert_called_once_with(self.handle)

    def test_timeout_and_wait_error_both_close_unowned_handles(self):
        self.api.WaitForSingleObject.return_value = instance_lock.WAIT_TIMEOUT
        self.assertFalse(self.guard.acquire())
        self.api.WaitForSingleObject.return_value = instance_lock.WAIT_FAILED
        with self.assertRaises(OSError):
            self.guard.acquire()
        self.assertEqual(self.api.CloseHandle.call_count, 2)
        self.api.ReleaseMutex.assert_not_called()

    def test_uac_and_file_errors_use_captured_error_only(self):
        with (
            mock.patch.object(instance_lock.ctypes, "WinDLL", create=True, return_value=self.api),
            mock.patch.object(instance_lock.ctypes, "get_last_error", side_effect=[1223, 32]),
        ):
            self.api.ShellExecuteExW.return_value = False
            self.api.CreateFileW.return_value = None
            win = elevated_launch._real_backend()
            self.assertEqual(win.shell_execute_elevated("x", "", None), (None, 1223))
            self.assertEqual(win.open_read_lock("y"), (None, 32))
            self.api.GetLastError.assert_not_called()

    def test_unassigned_job_closed_with_diagnostic(self):
        log = mock.Mock()
        core = CoreManager(Paths(Path(".")), log)
        self.api.CreateJobObjectW.return_value = self.handle
        self.api.AssignProcessToJobObject.return_value = False
        with (
            mock.patch.object(core_manager, "os", name="nt") as system,
            mock.patch.object(core_manager, "_job_api", return_value=self.api),
            mock.patch.object(
                core_manager.ctypes, "WinError", return_value=OSError(5, "denied"), create=True
            ),
        ):
            system.name = "nt"
            core._assign_job(mock.Mock(_handle=self.handle + 1))
        self.api.CloseHandle.assert_called_once_with(self.handle)
        self.assertIsNone(core._job)
        self.assertIn("denied", log.call_args.args[0])

    def test_stale_reader_cannot_stop_new_log_stream(self):
        core = CoreManager(Paths(Path(".")), mock.Mock())
        core.process = mock.Mock()
        core._stream_stop = threading.Event()
        core._notify_exit(mock.Mock())
        self.assertFalse(core._stream_stop.is_set())


@unittest.skipUnless(os.name == "nt", "native Windows file lock")
class NativeWindowsTests(unittest.TestCase):
    def test_job_closes_a_real_child_process(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as child:
            log = mock.Mock()
            core = CoreManager(Paths(Path(".")), log)
            try:
                core._assign_job(child)
                self.assertIsNotNone(core._job, log.call_args)
                self.assertIsNone(child.poll())
                core._close_job()
                child.wait(timeout=5)
            finally:
                if child.poll() is None:
                    child.kill()
                core._close_job()

    def test_native_missing_file_reports_current_error(self):
        win = elevated_launch._real_backend()
        with tempfile.TemporaryDirectory() as tmp:
            instance_lock.ctypes.set_last_error(1223)
            self.assertEqual(win.open_read_lock(Path(tmp) / "missing"), (None, 2))
