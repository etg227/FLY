"""Named Windows mutexes shared by the standalone launcher and the GUI."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as w

ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 258
WAIT_FAILED = 0xFFFFFFFF


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (w.LPVOID, w.BOOL, w.LPCWSTR)
    kernel.CreateMutexW.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (w.HANDLE,)
    kernel.ReleaseMutex.restype = kernel.CloseHandle.restype = w.BOOL
    return kernel


class SingleInstance:
    def __init__(self, name=r"Local\FLY-etg227-main", *, wait_existing=True):
        self.name = name
        self.wait_existing = wait_existing
        self.handle = None
        self.owned = False
        self._api = _kernel() if os.name == "nt" else None

    def acquire(self, wait_ms=0):
        """The launcher rejects an existing object without a recursive wait."""
        api = self._api
        if api is None:
            self.owned = True
            return True
        if self.owned:
            return True
        ctypes.set_last_error(0)
        handle = api.CreateMutexW(None, True, self.name)
        err = ctypes.get_last_error()
        if not handle:
            raise OSError(err, ctypes.FormatError(err) or "CreateMutexW failed")
        try:
            if err == ERROR_ALREADY_EXISTS:
                if not self.wait_existing:
                    return False
                rc = api.WaitForSingleObject(handle, max(0, int(wait_ms)))
                if rc == WAIT_TIMEOUT:
                    return False
                if rc not in (WAIT_OBJECT_0, WAIT_ABANDONED):
                    raise OSError(ctypes.get_last_error(), "WaitForSingleObject failed")
            self.handle, self.owned = handle, True
            return True
        finally:
            if not self.owned:
                api.CloseHandle(handle)

    def close(self):
        handle, self.handle = self.handle, None
        self.owned = False
        if handle:
            try:
                self._api.ReleaseMutex(handle)
            finally:
                self._api.CloseHandle(handle)
