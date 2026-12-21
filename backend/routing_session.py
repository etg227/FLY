"""One acceleration run. Only its owner thread starts/stops the core and proxy."""

from __future__ import annotations

import threading

from .config import load_app_settings, update_app_settings
from .core_manager import DialFailureTracker
from .launcher import log_hints
from .selective import SelectivePlan
from .selective_watch import SelectiveWatch
from .mihomo_api import JapanNodeSelector, MihomoApi


SPOTIFY_DISCOVERY = "https://apresolve.spotify.com/?type=accesspoint&type=spclient&type=dealer"


def spotify_routes(data, domains):
    """Bounded diagnostic categories only. No hosts, IPs, URLs or credentials."""
    rows = data.get("connections") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return set()
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        meta, chains = row.get("metadata"), row.get("chains")
        if not isinstance(meta, dict) or not isinstance(chains, list):
            continue
        proc = str(meta.get("process") or meta.get("processPath") or "").replace("\\", "/").split("/")[-1]
        host = str(meta.get("host") or meta.get("sniffHost") or "").lower().rstrip(".")
        if proc.casefold() == "spotify.exe":
            kind = "客户端"
        elif host and any(host == d or host.endswith("." + d) for d in domains):
            kind = "服务域名"
        else:
            continue
        route = "FLY-JP" if "FLY-JP" in chains else "DIRECT" if "DIRECT" in chains else "其他"
        network = str(meta.get("network", "")).upper()
        if network not in ("TCP", "UDP"):
            network = "未知协议"
        try:
            received = int(row.get("download") or 0) > 0
        except (TypeError, ValueError, OverflowError):
            received = False
        seen.add((kind, route, network, received))
    return seen


def latency_targets(profiles):
    """Custom homepages are ranking hints, never a condition for starting."""
    required, optional = [], []
    for profile in profiles:
        urls = optional if profile.get("source") == "custom" else required
        urls.extend(profile.get("latency_test_urls", ()))
        if profile.get("source") == "builtin" and profile.get("id") == "spotify":
            optional.append(SPOTIFY_DISCOVERY)
    required = list(dict.fromkeys(u for u in required if u))
    return required, [u for u in dict.fromkeys(optional) if u and u not in required]


class RoutingSession:
    def __init__(self, paths, core, proxy, log, emit, *, selective=None):
        self.selective = selective
        self.paths, self.core, self.proxy = paths, core, proxy
        self.log, self.emit = log, emit
        self.cancel = threading.Event()
        self._wake = threading.Event()
        self._dial = DialFailureTracker()
        self._selection = threading.Lock()
        self._reason = None
        self._reason_lock = threading.Lock()
        self.selector = None
        self.spotify_domains = ()

    def stop(self, reason=None):
        """May be called from Tk, the process watcher or the watchdog."""
        with self._reason_lock:
            if not self.cancel.is_set():
                self._reason = reason
                self.cancel.set()
        self._wake.set()

    def _on_line(self, line):
        if self._dial.feed(line):
            self.log("[WATCH] 内核连续报告出站失败，立即重新检测。")
            self._wake.set()

    def _make_selector(self, settings, selected):
        required, optional = latency_targets(selected)
        fallback = None
        if self.selective is not None:
            # One selected service can be tested directly. With multiple rules
            # use the same lightweight probe for every node. Testing all sites
            # would make one offline site disable all other applications.
            optional = []
            if len(selected) != 1 or len(required) != 1:
                light = settings["latency_test_url"]
                fallback = next((url for url in required if url != light), None)
                required = [light]
        return JapanNodeSelector(
            MihomoApi(settings["controller_port"], settings["api_secret"]),
            self.log,
            keywords=settings["jp_keywords"],
            required_urls=required,
            optional_urls=optional,
            fallback_url=fallback,
            timeout_ms=settings["latency_timeout_ms"],
            light_url=settings["latency_test_url"],
            cancel_event=self.cancel,
            total_timeout_s=35,
        )

    def run(self, profiles, selected, tun, elevate):
        """Run in a worker. The UI starts a successor only after 'stopped'."""
        spotify = profiles.get("spotify") or {}
        if spotify.get("source") == "builtin":
            self.spotify_domains = tuple(spotify.get("domains", ()))
        proxy_enabled = False
        self.core.on_exit = lambda code: self.stop(f"内核异常退出（退出码 {code}）")
        self.core.on_line = self._on_line
        try:
            if self.cancel.is_set():
                return
            self.log("[FLY] 本次加速：" + "、".join(p["name"] for p in profiles.values()))
            self.emit(self, "status", "启动内核...")
            if self.selective is not None:
                plan = SelectivePlan.compile(profiles.values(), load_app_settings(self.paths))
                if not tun or plan != self.selective or tuple(selected) != plan.ids:
                    raise ValueError("选择性 TUN 配置与本次勾选项不一致。")
                self.core.start(list(profiles), elevate=elevate, cancel_event=self.cancel, selective=plan)
            else:
                self.core.start(list(profiles), elevate=elevate, cancel_event=self.cancel)
            if self.cancel.is_set():
                return
            self.emit(self, "status", "检测日本节点...")
            settings = load_app_settings(self.paths)
            selector = self._make_selector(settings, [profiles[pid] for pid in selected])
            if self.selective is not None:
                watchdog = SelectiveWatch(
                    selector, self._publish_node, self.stop, self._wake, self._selection,
                    on_pause=lambda: self.emit(self, "paused", None),
                )
                node = watchdog.start()
                watch = watchdog.run
            else:
                watch = self._watchdog
                node = selector.auto_select(
                    "FLY-JP",
                    wait_s=20,
                    preferred=settings.get("last_node") or None,
                    sticky_max_delay_ms=settings["sticky_max_delay_ms"],
                )
            if self.cancel.is_set():
                return
            if self.selective is None and not tun:
                self.proxy.enable(int(settings["mixed_port"]))
                proxy_enabled = True
            if self.cancel.is_set():
                return
            self.selector = selector
            self._publish_node(*node)
            if self.selective is None:
                log_hints(self.paths, selected, self.log, profiles=profiles)
            else:
                self.log("[FLY] 选择性 TUN 已就绪。未命中连接由内核直连，未启用系统代理或 DNS 劫持。")
            self.emit(self, "running", len(profiles))
            threading.Thread(target=watch, name="fly-watchdog", daemon=True).start()
            self.cancel.wait()
        except Exception as exc:
            if not self.cancel.is_set():
                self.log(f"[ERROR] {exc}")
                self.stop(f"启动失败：{exc}")
        finally:
            self.stop()
            # Each step must run even if a Windows registry operation fails.
            if proxy_enabled:
                try:
                    self.proxy.restore()
                except Exception as exc:
                    self._reason = f"系统代理恢复失败，请检查代理设置：{exc}"
                    self.log(f"[ERROR] {self._reason}")
            try:
                self.core.stop()
            except Exception as exc:
                self._reason = f"内核停止失败：{exc}"
                self.log(f"[ERROR] {self._reason}")
            self.core.on_line = self.core.on_exit = None
            self.emit(self, "stopped", self._reason)

    def _publish_node(self, name, delay):
        if self.cancel.is_set():
            return
        try:
            if self.selective is None:
                update_app_settings(self.paths, {"last_node": str(name)})
        except OSError as exc:
            self.log(f"[CONFIG] 无法保存节点：{exc}")
        self.emit(self, "node", (name, delay))

    def switch_node(self):
        if self.cancel.is_set() or not self.selector or not self._selection.acquire(False):
            return False

        def work():
            try:
                self._publish_node(*self.selector.cycle_next("FLY-JP"))
            except Exception as exc:
                self.emit(self, "switched", str(exc))
            else:
                self.emit(self, "switched", None)
            finally:
                self._selection.release()

        threading.Thread(target=work, name="fly-switch", daemon=True).start()
        return True

    def _watchdog(self):
        failures = 0
        while not self.cancel.is_set():
            urgent = self._wake.wait(60)
            self._wake.clear()
            if self.cancel.is_set():
                return
            with self._selection:
                if self.cancel.is_set():
                    return
                current = None
                try:
                    current = self.selector.api.get_group("FLY-JP").get("now")
                    if not current:
                        raise RuntimeError("没有当前节点")
                    if not urgent:
                        self.selector.measure_light(current)
                        failures = 0
                        continue
                except Exception as exc:
                    failures += 1
                    self.log(f"[WATCH] 健康检查失败（{failures}/3）：{exc}")
                    if not urgent and failures < 3:
                        continue
                failures = 0
                try:
                    node = self.selector.auto_select(
                        "FLY-JP", wait_s=10, exclude={current} if current else set()
                    )
                    self._publish_node(*node)
                except Exception as exc:
                    if self.cancel.is_set():
                        return
                    self.log(f"[WATCH] 无健康备用日本节点：{exc}")
                    if urgent:
                        self.stop("节点不可用，已停止加速。")
                        return
