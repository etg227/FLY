from __future__ import annotations
import ctypes, hashlib, json, os, socket, subprocess, threading, time
from ctypes import wintypes as w
from .mihomo_api import MihomoApi
from pathlib import Path
from .config import Paths, load_app_settings
from .core_installer import (
    VALID, MISSING, REPAIRABLE, INVALID, TRANSIENT,
    core_archive_path, inspect_core,
)
from .mihomo_config import build_runtime_config, redact_runtime_config
from .core_log_stream import start_stream
from .elevated_launch import (ElevationCancelled, ElevationError, launch_elevated,
                              lock_launch_inputs)

class CoreError(RuntimeError): pass

class DialFailureTracker:
    """Track real outbound failures reported by mihomo."""
    def __init__(self, group="FLY-JP", window=20.0, trigger=5, cooldown=15.0, clock=time.time):
        self.group, self.window, self.trigger, self.cooldown = group, window, trigger, cooldown
        self._clock = clock
        self._fails = []
        self._last_trigger = 0.0
        self._lock = threading.Lock()

    def feed(self, line):
        if f"dial {self.group}" not in line or "error:" not in line:
            return False
        with self._lock:
            now = self._clock()
            self._fails = [t for t in self._fails if now - t < self.window]
            self._fails.append(now)
            if len(self._fails) < self.trigger or now - self._last_trigger <= self.cooldown:
                return False
            self._last_trigger = now
            self._fails.clear()
            return True

    def reset(self):
        with self._lock:
            self._fails.clear()
            self._last_trigger = 0.0

def _job_api():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    api.CreateJobObjectW.restype = w.HANDLE
    api.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    api.SetInformationJobObject.restype = w.BOOL
    api.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    api.AssignProcessToJobObject.restype = w.BOOL
    api.CloseHandle.argtypes = (w.HANDLE,)
    api.CloseHandle.restype = w.BOOL
    return api


def _create_kill_on_close_job(api):
    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in
                    ("ReadOperationCount","WriteOperationCount","OtherOperationCount",
                     "ReadTransferCount","WriteTransferCount","OtherTransferCount")]
    class BASIC_LIMITS(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32)]
    class EXTENDED_LIMITS(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMITS),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    info = EXTENDED_LIMITS()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    if not api.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        err = ctypes.get_last_error()
        api.CloseHandle(job)
        raise ctypes.WinError(err)
    return job


def _port_is_free(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        sock.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()

class CoreManager:
    def __init__(self, paths: Paths, log, on_exit=None, on_line=None):
        self.paths, self.log = paths, log
        self.process = None
        self.reader_thread = None
        self._job = None
        self._stopping = False
        self._starting = False
        self.on_exit = on_exit
        self.on_line = on_line
        self._cleanup_lock = threading.Lock()
        self._verify_lock = threading.Lock()
        self._verify_cache = None
        self._stream_stop = None

    def is_installed(self):
        return self.paths.core_exe.exists() and core_archive_path(self.paths).exists()

    @staticmethod
    def _path_fingerprint(path):
        try:
            st = Path(path).stat()
            return (True, getattr(st, "st_dev", 0), getattr(st, "st_ino", 0),
                    st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        except FileNotFoundError:
            return (False,)
        except OSError:
            return None

    def _verify_fingerprint(self):
        return (self._path_fingerprint(self.paths.core_exe),
                self._path_fingerprint(core_archive_path(self.paths)))

    def invalidate_verify_cache(self):
        with self._verify_lock:
            self._verify_cache = None

    def verify_binary_status(self, force=False):
        """Single-flight integrity verification without executing mihomo.exe."""
        with self._verify_lock:
            fp = self._verify_fingerprint()
            if not force and self._verify_cache and self._verify_cache[0] == fp:
                return self._verify_cache[1]

            result = inspect_core(self.paths)
            # Transient read/sharing failures must never become sticky. Missing,
            # repairable and invalid states may be cached until files change.
            if result.state == TRANSIENT or fp is None or None in fp:
                self._verify_cache = None
            else:
                self._verify_cache = (self._verify_fingerprint(), result)
            return result

    def verify_binary(self, timeout=8):
        # timeout is kept for call-site compatibility; verification is pure I/O.
        return self.verify_binary_status().state == VALID

    def verified_state(self):
        """Return True/False for a cached verdict, None when verification is needed."""
        with self._verify_lock:
            fp = self._verify_fingerprint()
            cached = self._verify_cache
            if not cached or cached[0] != fp:
                return None
            result = cached[1]
            if result.state == VALID:
                return True
            if result.state in (MISSING, REPAIRABLE, INVALID):
                return False
            return None

    def verification_detail(self):
        with self._verify_lock:
            fp = self._verify_fingerprint()
            if self._verify_cache and self._verify_cache[0] == fp:
                return self._verify_cache[1]
        return None

    def is_running(self): return self.process is not None and self.process.poll() is None
    def _flags(self): return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def _assign_job(self, proc):
        if os.name != "nt":
            return
        try:
            api = _job_api()
            job = _create_kill_on_close_job(api)
            try:
                if not api.AssignProcessToJobObject(job, int(proc._handle)):
                    raise ctypes.WinError(ctypes.get_last_error())
            except Exception:
                api.CloseHandle(job)
                raise
            self._job = (api, job)
        except Exception as e:
            self.log(f"[CORE] Job 绑定失败（强杀 FLY 后可能留下内核进程）：{e}")

    def _close_job(self):
        if self._job is not None:
            api, job = self._job
            self._job = None
            api.CloseHandle(job)

    def cleanup_orphans(self):
        if os.name != "nt" or not self.is_installed():
            return
        with self._cleanup_lock:
            if self.process is not None:
                return
            self._cleanup_orphans_locked()

    def _cleanup_orphans_locked(self):
        exe = str(self.paths.core_exe.resolve()).replace("'", "''")
        ps = ("$p = Get-Process -Name mihomo -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.Path -eq '{exe}' }}; "
              "if ($p) { $p | Stop-Process -Force; ($p | Measure-Object).Count }")
        try:
            r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=6,
                               creationflags=self._flags())
            n = (r.stdout or "").strip()
            if n and n != "0":
                self.log(f"[CORE] 清理了 {n} 个上次残留的内核进程。")
                time.sleep(0.3)
        except Exception as e:
            self.log(f"[CORE] 残留进程检查已跳过：{e}")

    def _on_line_safe(self, line):
        if self.on_line:
            try: self.on_line(line)
            except Exception: pass

    def _watch_exit(self, proc):
        """提权进程没有管道可读——直接等句柄发信号。"""
        try:
            proc.wait(timeout=None)
        except Exception:
            pass
        self._notify_exit(proc)

    @staticmethod
    def _close_stdout(proc):
        stream = getattr(proc, "stdout", None)
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass

    def _read_output(self, proc):
        try:
            if proc.stdout:
                for line in proc.stdout:
                    line = line.rstrip()
                    if not line:
                        continue
                    self.log("[CORE] " + line)
                    if self.on_line:
                        try: self.on_line(line)
                        except Exception: pass
        except Exception as e:
            if not self._stopping:
                self.log(f"[CORE] log reader stopped: {e}")
        finally:
            self._close_stdout(proc)
            self._notify_exit(proc)

    def _notify_exit(self, proc):
        if self._stopping or proc is not self.process:
            return
        try:
            code = proc.wait(timeout=2)
        except Exception:
            code = proc.poll()
        with self._cleanup_lock:
            if self._stopping or proc is not self.process:
                return
            if self._stream_stop is not None:
                self._stream_stop.set()
                self._stream_stop = None
            self.process = None
            self._close_job()
            starting = self._starting
            on_exit = self.on_exit
        if hasattr(proc, "close"):
            try: proc.close()
            except Exception: pass
        if starting:
            self.log(f"[CORE] 内核在启动阶段退出（exit code: {code}）。")
            return
        self.log(f"[CORE] 内核意外退出（exit code: {code}）——加速已中断。")
        if on_exit:
            try: on_exit(code)
            except Exception as e: self.log(f"[CORE] exit handler failed: {e}")

    def validate(self, home, cfg, force_verify=False):
        result = self.verify_binary_status(force=force_verify)
        if result.state != VALID:
            raise CoreError("Mihomo 内核文件无效或损坏，请重新安装固定版本内核。")
        self.log("[CORE] 正在验证生成的配置...")
        try:
            checked = subprocess.run(
                [str(self.paths.core_exe), "-t", "-d", str(home), "-f", str(cfg)],
                cwd=str(self.paths.app),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=self._flags(), timeout=15
            )
        except subprocess.TimeoutExpired as e:
            raise CoreError("Mihomo 配置验证超时。") from e
        output = (checked.stdout or "").strip()
        if output:
            for line in output.splitlines():
                self.log("[CHECK] " + line)
        if checked.returncode != 0:
            detail = "\n".join(output.splitlines()[-8:]) if output else "无详细输出"
            raise CoreError("Mihomo 拒绝生成的配置：\n" + detail)

    def _preflight_ports(self, settings):
        occupied = [p for p in (settings.get("mixed_port"), settings["controller_port"]) if p and not _port_is_free(p)]
        if occupied:
            raise CoreError(
                "FLY 所需本地端口已被其他程序占用：" + ", ".join(map(str, occupied)) +
                "。请关闭另一份 FLY/Clash/Mihomo，或修改端口后重试。")

    def _controller_ready(self, port, secret):
        try:
            with MihomoApi(port, secret).open_response("GET", "/version", timeout=0.5) as resp:
                if resp.status != 200:
                    return False
                data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
                return isinstance(data, dict) and bool(data)
        except Exception:
            return False

    @staticmethod
    def _selective_ready(port, secret):
        try:
            cfg = MihomoApi(port, secret).active_config()
            tun = cfg["tun"]
            return (cfg["mode"] == "rule" and tun["enable"] is True
                    and tun["auto-route"] is True and tun.get("strict-route") is not True
                    and tun.get("dns-mode") == "disabled" and not tun.get("dns-hijack")
                    and not any(cfg.get(p) for p in ("port", "mixed-port", "socks-port", "redir-port")))
        except Exception:
            return False

    @staticmethod
    def _sha256_path(path):
        h = hashlib.sha256()
        with Path(path).open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def start(self, game_ids, elevate=False, cancel_event=None, *, selective=None):
        """Start Mihomo; elevated TUN launches only the verified core binary.

        Elevated startup holds Windows read locks on the executable, generated
        config and their path directories from the final verification through
        controller authentication. A same-user process can therefore only make
        startup fail; it cannot swap the verified inputs before runas.
        """
        def check_cancelled():
            if cancel_event is not None and cancel_event.is_set():
                raise CoreError("启动已取消。")

        self.stop()
        check_cancelled()
        self.log("[CORE] 检查残留进程...")
        self.cleanup_orphans()
        check_cancelled()
        settings = load_app_settings(self.paths)
        if selective is not None:
            settings = dict(settings, mixed_port=None)
        self._preflight_ports(settings)

        self.log("[CORE] 生成运行配置...")
        home, cfg, sensitive_urls, expected_cfg_hash = build_runtime_config(
            self.paths, game_ids, log=self.log, with_digest=True, cancel_event=cancel_event,
            selective=selective)

        launch_guard = None
        ready = False
        try:
            check_cancelled()
            if elevate:
                try:
                    launch_guard = lock_launch_inputs([self.paths.core_exe, cfg])
                except ElevationError as e:
                    raise CoreError(
                        f"无法锁定已验证内核/配置，已拒绝提权启动：{e}") from e

                # The digest comes from the in-memory generated configuration,
                # not from a post-write reread. Compare again only after the
                # Windows deny-write/delete locks are held.
                try:
                    actual_cfg_hash = self._sha256_path(cfg)
                except OSError as e:
                    raise CoreError(f"无法读取锁定后的运行配置：{e}") from e
                if actual_cfg_hash.lower() != expected_cfg_hash.lower():
                    raise CoreError(
                        "运行配置在生成后、提权启动前发生变化，已拒绝启动。")

            # For elevated launch force a fresh core hash verification *inside*
            # the file/path lock; cached metadata can never authorize runas.
            self.validate(home, cfg, force_verify=elevate)

            with self._cleanup_lock:
                check_cancelled()
                self._preflight_ports(settings)
                self._stopping = False
                self._starting = True
                args = ["-d", str(home), "-f", str(cfg)]
                if elevate:
                    self.log("[CORE] TUN 需要管理员权限：即将弹出 UAC，对象是锁定且已重新验证的 mihomo.exe 本体。")
                    try:
                        self.process = launch_elevated(
                            self.paths.core_exe, args, cwd=str(self.paths.app))
                    except ElevationCancelled as e:
                        self._starting = False
                        raise CoreError(
                            "已在 UAC 提示中取消授权；TUN 配置需要管理员权限才能启动内核。") from e
                    except ElevationError as e:
                        self._starting = False
                        raise CoreError(
                            f"提权启动内核失败（{e}）。也可以手动以管理员身份运行 FLY 后重试。") from e
                else:
                    self.process = subprocess.Popen(
                        [str(self.paths.core_exe)] + args,
                        cwd=str(self.paths.app),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace",
                        creationflags=self._flags()
                    )

            proc = self.process
            self._assign_job(proc)
            port = int(settings["controller_port"])
            secret = settings["api_secret"]
            if proc.stdout is not None:
                self.reader_thread = threading.Thread(
                    target=self._read_output, args=(proc,), daemon=True,
                    name="core-stdout-reader")
                self.reader_thread.start()
            else:
                self._stream_stop, _ = start_stream(
                    port, secret,
                    on_line=self._on_line_safe, log=self.log,
                    alive=lambda p=proc: p is self.process and not self._stopping and p.poll() is None)
                self.reader_thread = threading.Thread(
                    target=self._watch_exit, args=(proc,), daemon=True,
                    name="core-elevated-wait")
                self.reader_thread.start()

            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                check_cancelled()
                if proc.poll() is not None or self.process is not proc:
                    code = proc.poll()
                    self._starting = False
                    self.stop()
                    raise CoreError(f"Mihomo 启动失败，exit code: {code}")
                if (self._controller_ready(port, secret) and
                        (selective is None or self._selective_ready(port, secret))):
                    self._starting = False
                    ready = True
                    break
                if cancel_event is None:
                    time.sleep(0.2)
                else:
                    cancel_event.wait(0.2)

            if not ready:
                self._starting = False
                code = proc.poll()
                self.stop()
                if selective is not None:
                    raise CoreError(f"选择性 TUN 未就绪或 DNS 配置不符。请检查内核和控制端口 {port}。")
                raise CoreError(
                    f"Mihomo API 未在预期端口通过身份验证（controller={port}, exit={code}）。"
                    "端口可能被占用或内核启动失败。")
        except Exception:
            self._starting = False
            if self.process is not None:
                self.stop()
            raise
        finally:
            if launch_guard is not None:
                launch_guard.close()

            # Scrub the diagnostic copy on cancellation and UAC failure too.
            # Never rewrite an unexpected file that replaced the generated one.
            try:
                if self._sha256_path(cfg) == expected_cfg_hash:
                    redact_runtime_config(cfg, sensitive_urls)
            except OSError:
                self.log("[CORE] 无法清理运行配置中的敏感信息。")
        self.log("[CORE] Mihomo API 身份验证通过，内核就绪。")

    @staticmethod
    def _terminate_and_wait(proc):
        try:
            proc.terminate()
            return proc.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired):
            pass

        # Closing the Windows job may have started an asynchronous exit.
        # Even if Windows denies kill(), wait on the original process handle.
        try:
            proc.kill()
        except OSError:
            pass
        return proc.wait(timeout=2)

    def stop(self):
        with self._cleanup_lock:
            self._stopping = True
            self._starting = False
            if self._stream_stop is not None:
                self._stream_stop.set()
                self._stream_stop = None
            proc, self.process = self.process, None
            reader, self.reader_thread = self.reader_thread, None
            # Close the per-run job before joining a reader. A successful
            # assignment also covers a denied TerminateProcess on UAC handles.
            self._close_job()
        if not proc:
            return

        try:
            exited = proc.poll() is not None
            if not exited:
                self.log("[CORE] Stopping Mihomo...")
                exited = self._terminate_and_wait(proc) is not None
        except (OSError, subprocess.TimeoutExpired):
            exited = False

        # A normal Popen reader should observe EOF after process exit. Give it
        # a short chance to drain remaining logs, then close stdout explicitly
        # so repeated start/stop cycles never rely on GC to release pipe handles.
        if reader is not None and reader is not threading.current_thread():
            try: reader.join(timeout=1.0)
            except Exception: pass
        if exited or reader is None:
            self._close_stdout(proc)
        if reader is not None and reader is not threading.current_thread() and reader.is_alive():
            try: reader.join(timeout=0.5)
            except Exception: pass

        if not exited:
            # The process may have exited while the reader was draining.
            try:
                exited = proc.poll() is not None
            except OSError:
                pass
        if not exited:
            # Keep the process handle for a retry. Never close a handle while
            # another thread is still waiting for the elevated process.
            self.process, self.reader_thread = proc, reader
            raise CoreError("无法结束内核，请在任务管理器中检查 mihomo.exe。")
        if hasattr(proc, "close"):
            proc.close()
        self.log("[CORE] Stopped.")

