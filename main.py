from __future__ import annotations
import argparse, os, queue, re, sys, threading, time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

from backend.config import (
    Paths, ensure_private_files, list_routing_profiles, needs_tun,
    load_app_settings, load_node_source,
    node_source_is_configured, app_version,
    drain_config_warnings, profile_has_effect, update_app_settings
)
from backend.core_installer import (
    VALID, MISSING, REPAIRABLE, INVALID, TRANSIENT,
    install_core as download_core,
)
from backend.core_manager import CoreManager
from backend.dialogs import SettingsWindow, CustomSitesWindow
from backend.routing_session import RoutingSession, spotify_routes
from backend.instance_lock import SingleInstance
from backend.mihomo_api import MihomoApi
from backend.privacy import redact_log_line
from backend.subscription import check_subscription, fmt_bytes, fmt_speed, quota_from_userinfo
from backend.usage_stats import ConnectionMeter, UsageStore
from backend.app_icon import photo_rows, write_icons
from backend import win_tray
from backend.system_proxy import SystemProxy
from backend.self_update import schedule_launcher_replace
from backend.windows_admin import is_admin
from backend.ui_theme import (
    C, FONTS, ICONS, Card, Hero, MiniBars, NavItem, ProfileTile, QuotaBars, RoundButton, SpeedChart,
    StatTile, StatusPill, SwitchRow, ToastHost, apply_theme, autohide, autowrap, rounded_rect, slide_in,
    toast,
)

APP_DIR = Path(__file__).resolve().parent
PATHS = Paths(APP_DIR)

class FlyApp:
    def __init__(self, root, initial_games=None, autostart=False):
        ensure_private_files(PATHS)
        self.root = root
        self.version = app_version(PATHS)
        self.root.title(f"FLY v{self.version} - Selective Routing")
        self.root.geometry("1080x760")
        self.root.minsize(960, 700)

        self.logs = queue.Queue()
        self._log_lock = threading.Lock()
        self._log_file = None
        self._log_path = PATHS.runtime / "fly.log"
        self._log_pending = 0
        try:
            PATHS.runtime.mkdir(parents=True, exist_ok=True)
            if self._log_path.exists() and self._log_path.stat().st_size > 2 * 1024 * 1024:
                old = PATHS.runtime / "fly.log.1"
                try: old.unlink(missing_ok=True)
                except OSError: pass
                self._log_path.replace(old)
            self._log_file = open(self._log_path, "a", encoding="utf-8")
            self._log_file.write(f"\n===== FLY v{self.version} 会话开始 {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            self._log_file.flush()
        except OSError:
            pass
        if (PATHS.app / "launcher.exe.new").is_file():
            self.log("[UPDATE] 新启动器已就绪，将在完全退出 FLY 后替换。")
        self.core = CoreManager(PATHS, self.log)
        self.sysproxy = SystemProxy(PATHS.runtime / "sysproxy_backup.json", self.log)
        self._callbacks = queue.SimpleQueue()
        self._session = None
        self._restart = False
        self._closing = False
        self._destroyed = False
        self._core_installing = False
        self._core_verifying = False
        self._core_verify_retry_after = 0.0
        self._autostart_deadline = time.time() + 30 if autostart else 0.0
        self._sub_fetching = False
        self._sub_last = 0.0

        self.profiles = []
        self.profile_by_id = {}
        self.profile_vars = {}
        self.always_on = []
        self.initial_ids = set(initial_games or [])

        app = load_app_settings(PATHS)
        self.services_var = tk.BooleanVar(value=bool(app.get("services_enabled", True)))
        self.status_var = tk.StringVar(value="已停止")
        self.core_var = tk.StringVar()
        self.source_var = tk.StringVar()
        self.node_var = tk.StringVar(value="-")
        self.delay_var = tk.StringVar(value="-")
        self.usage = UsageStore(PATHS.runtime / "usage.json")
        self._session_usage = [0, 0]

        self.tray = None
        self._status_text = ""
        self._ui_save_job = None
        self._icons = write_icons(PATHS.runtime / "icons")
        self._apply_window_icon()
        self._restore_geometry(app.get("window_geometry", ""))

        self.build()
        self.reload_profiles(first=True)
        self.show_page(app.get("last_page", "home"), animate=False)
        self.refresh_status()
        self.root.after(100, self.flush_logs)
        self.root.after(25, self._dispatch)
        self._setup_tray()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_request)

        self.log(f"FLY v{self.version} 就绪。")
        self.log("安全原则：未命中所选业务规则的连接最终 MATCH,DIRECT；TUN 模式 DNS 由本地 Mihomo 接管，DIRECT 出口使用系统解析。")
        self.log("[LOG] runtime\\fly.log 为自动脱敏诊断日志，可用于反馈；不要发送 private\\ 目录。")
        for warning in drain_config_warnings():
            self.log("[CONFIG] " + warning)
        self.sysproxy.restore_orphan()
        threading.Thread(target=self.core.cleanup_orphans,daemon=True).start()
        if autostart:
            self.log("[FLY] Autostart requested (admin relaunch).")
            self.root.after(300, self._autostart_when_core_ready)

    def build(self):
        apply_theme(self.root)
        shell = tk.Frame(self.root, bg=C["bg"]); shell.pack(fill="both", expand=True)

        # ---- 左侧导航栏 ----
        nav = tk.Frame(shell, bg=C["nav"], width=200); nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        brand = tk.Frame(nav, bg=C["nav"]); brand.pack(fill="x", padx=20, pady=(24, 28))
        mark = tk.Canvas(brand, width=36, height=36, bg=C["nav"], highlightthickness=0, bd=0)
        rounded_rect(mark, 0, 0, 36, 36, 10, fill=C["accent"], outline="")
        mark.create_text(18, 18, text="F", fill="#FFFFFF", font=FONTS["h3"])
        mark.pack(side="left")
        names = tk.Frame(brand, bg=C["nav"]); names.pack(side="left", padx=(12, 0))
        tk.Label(names, text="FLY", font=FONTS["h3"], bg=C["nav"], fg="#FFFFFF").pack(anchor="w")
        tk.Label(names, text=f"v{self.version}", font=FONTS["small"],
                 bg=C["nav"], fg=C["nav_text"]).pack(anchor="w")
        self.nav_items = {}
        for key, icon, text in (("home", "home", "主页"), ("profiles", "profiles", "分流配置"),
                                ("log", "log", "运行日志"), ("about", "about", "分流保证")):
            item = NavItem(nav, icon, text, lambda k=key: self.show_page(k))
            item.pack(fill="x", padx=10, pady=2)
            self.nav_items[key] = item
        bottom = tk.Frame(nav, bg=C["nav"]); bottom.pack(side="bottom", fill="x", pady=(0, 18))
        NavItem(bottom, "settings", "节点 / 应用设置", self.open_settings).pack(fill="x", padx=10)
        tk.Label(bottom, text="未命中规则 → DIRECT", font=FONTS["small"], bg=C["nav"],
                 fg=C["muted"]).pack(anchor="w", padx=24, pady=(12, 0))

        # ---- 页面容器 ----
        host = tk.Frame(shell, bg=C["bg"]); host.pack(side="left", fill="both", expand=True)
        self.pages = {}
        self._page = None
        for key in self.nav_items:
            self.pages[key] = tk.Frame(host, bg=C["bg"], padx=24, pady=22)
        self._build_home(self.pages["home"])
        self._build_profiles(self.pages["profiles"])
        self._build_log(self.pages["log"])
        self._build_about(self.pages["about"])
        # 通知堆在主页“一键加速”按钮上方的右下角
        ToastHost(self.root, right=24, bottom=110)
        self._render_usage(animate_bars=True)

    def show_page(self, key, animate=True):
        if key not in self.pages:
            key = "home"
        if key == self._page:
            return
        first = self._page is None or not animate
        self._page = key
        self._schedule_ui_save()
        for k, page in self.pages.items():
            if k != key:
                page.place_forget()
        if first:
            self.pages[key].place(x=0, y=0, relwidth=1, relheight=1)
        else:
            slide_in(self.pages[key])
        for k, item in self.nav_items.items():
            item.set_selected(k == key)

    def _page_header(self, page, title, subtitle):
        head = tk.Frame(page, bg=C["bg"]); head.pack(fill="x", pady=(0, 14))
        tk.Label(head, text=title, font=FONTS["h2"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(head, text=subtitle, font=FONTS["ui"], bg=C["bg"], fg=C["subtext"],
                 justify="left", wraplength=760).pack(anchor="w", pady=(4, 0))
        return head

    def _card_title(self, card, icon, text):
        row = tk.Frame(card.body, bg=card.fill); row.pack(fill="x")
        tk.Label(row, text=ICONS.get(icon, ""), font=FONTS["icon_s"], bg=card.fill,
                 fg=C["accent"]).pack(side="left")
        tk.Label(row, text=text, font=FONTS["small"], bg=card.fill, fg=C["subtext"]).pack(side="left", padx=(6, 0))
        return row

    def _kv(self, parent, label, var, bold=False, wrap=0):
        row = tk.Frame(parent, bg=parent.cget("bg")); row.pack(fill="x", pady=(8, 0))
        tk.Label(row, text=label, width=8, anchor="w", font=FONTS["ui"], bg=row.cget("bg"),
                 fg=C["subtext"]).pack(side="left", anchor="n")
        value = tk.Label(row, textvariable=var, anchor="w", justify="left", wraplength=wrap,
                         font=FONTS["ui_b"] if bold else FONTS["ui"], bg=row.cget("bg"), fg=C["text"])
        value.pack(side="left", fill="x", expand=True)
        if wrap:
            autowrap(value)
        return row

    def _build_home(self, page):
        hero = Hero(page, "FLY",
                    "只让勾选的应用/服务走日本线路，其余流量保持本地直连。",
                    badge=f"v{self.version}", height=140)
        hero.pack(fill="x")
        hero.bind_side("日本节点", self.node_var, "延迟", self.delay_var)
        hero.place_widget(StatusPill(hero, self.status_var, on_dark=True, bg=C["accent2"]), y=18)

        # 底部操作栏（BakaXL 式：左侧次要操作，右侧大启动按钮）
        bar = tk.Frame(page, bg=C["bg"]); bar.pack(side="bottom", fill="x", pady=(16, 0))
        self.start_btn = RoundButton(bar, text="一键加速", subtitle="", command=self.start_accel,
                                     kind="accent", width=240, height=66, radius=14, font=FONTS["big"],
                                     busy=True)
        # 启动过程中按钮显示转圈 + 流光，副标题实时显示当前步骤
        self.status_var.trace_add("write", lambda *_: self.start_btn.configure(busy_text=self.status_var.get()))
        self.start_btn.pack(side="right")
        left = tk.Frame(bar, bg=C["bg"]); left.pack(side="left", fill="y")
        RoundButton(left, text="停止", icon="stop", kind="danger", command=self.stop_accel,
                    width=96, height=40).pack(side="left", pady=(14, 0))
        self.switch_btn = RoundButton(left, text="换日本节点", icon="swap", command=self.switch_node,
                                      width=132, height=40, busy=True)
        self.switch_btn.pack(side="left", padx=(10, 0), pady=(14, 0))
        RoundButton(left, text="刷新状态", icon="refresh", command=self.refresh_status,
                    width=118, height=40).pack(side="left", padx=(10, 0), pady=(14, 0))

        grid = tk.Frame(page, bg=C["bg"]); grid.pack(fill="both", expand=True, pady=(16, 0))
        grid.columnconfigure(0, weight=1, uniform="c"); grid.columnconfigure(1, weight=1, uniform="c")

        back = Card(grid, pad=14); back.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        head = self._card_title(back, "chip", "后端")
        RoundButton(head, text="设置", command=self.open_settings, width=64, height=28, radius=8,
                    font=FONTS["small"]).pack(side="right")
        self._kv(back.body, "内核", self.core_var, bold=True)
        self._kv(back.body, "节点来源", self.source_var, wrap=300)

        traffic = Card(grid); traffic.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 16))
        self._card_title(traffic, "speed", "实时流量")
        self.speed_chart = SpeedChart(traffic.body, fmt_speed, interval_ms=2000, height=64)
        self.speed_chart.pack(fill="x", pady=(10, 0))
        self.quota_bars = QuotaBars(traffic.body, fmt_bytes)
        self.quota_bars.pack(fill="x", pady=(12, 0))

        stats = Card(grid); stats.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=(0, 16))
        head = self._card_title(stats, "chip", "用量统计")
        tk.Label(head, text="走日本节点的流量", font=FONTS["small"], bg=stats.fill,
                 fg=C["muted"]).pack(side="right")
        tiles = tk.Frame(stats.body, bg=stats.fill); tiles.pack(fill="x", pady=(10, 0))
        self.stat_tiles = {}
        for i, (key, title) in enumerate((("session", "本次"), ("today", "今日"), ("month", "本月"))):
            tiles.columnconfigure(i, weight=1, uniform="t")
            tile = StatTile(tiles, title, fmt_bytes); tile.grid(row=0, column=i, sticky="ew")
            self.stat_tiles[key] = tile
        self.week_bars = MiniBars(stats.body, fmt_bytes, height=58)
        self.week_bars.pack(fill="x", pady=(10, 0))

        sel = Card(grid, pad=14); sel.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        head = self._card_title(sel, "profiles", "本次加速")
        link = tk.Label(head, text="管理分流配置 ›", font=FONTS["small"], bg=sel.fill, fg=C["accent"],
                        cursor="hand2")
        link.pack(side="right")
        link.bind("<Button-1>", lambda e: self.show_page("profiles"))
        self.selection_var = tk.StringVar(value="-")
        autowrap(tk.Label(sel.body, textvariable=self.selection_var, font=FONTS["ui"], bg=sel.fill,
                          fg=C["text"], anchor="w", justify="left", wraplength=360)).pack(fill="x", pady=(8, 0))

    def _build_profiles(self, page):
        head = self._page_header(page, "分流配置",
                                 "可多选，同时加速。只有勾选配置里显式声明的域名 / IP / 进程会走日本线路，其余流量一律直连。")
        RoundButton(head, text="添加加速网站", icon="add", kind="accent", command=self.open_custom_sites,
                    width=150, height=40).place(relx=1, rely=0, anchor="ne")

        svc = Card(page); svc.pack(fill="x", pady=(0, 14))
        self.services_cb = SwitchRow(svc.body, self.services_var, text="默认加速常用服务",
                                     command=self._services_toggled)
        self.services_cb.pack(fill="x")

        tk.Label(page, text="填个网址就能加自己的加速项，只保存在本机 private\\。",
                 font=FONTS["small"], bg=C["bg"], fg=C["muted"]).pack(side="bottom", anchor="w", pady=(10, 0))

        wrap = tk.Frame(page, bg=C["bg"]); wrap.pack(fill="both", expand=True)
        canvas = tk.Canvas(wrap, bg=C["bg"], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=autohide(sb, side="right", fill="y", before=canvas))
        canvas.pack(side="left", fill="both", expand=True)
        self.profiles_frame = tk.Frame(canvas, bg=C["bg"])
        self.profiles_frame.columnconfigure(0, weight=1, uniform="p")
        self.profiles_frame.columnconfigure(1, weight=1, uniform="p")
        win = canvas.create_window(0, 0, window=self.profiles_frame, anchor="nw")
        self.profiles_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width - 6))

        def wheel(e):
            if canvas.yview() != (0.0, 1.0):
                canvas.yview_scroll(-1 if (e.delta > 0 or e.num == 4) else 1, "units")
        canvas.bind("<Enter>", lambda e: (canvas.bind_all("<MouseWheel>", wheel),
                                          canvas.bind_all("<Button-4>", wheel), canvas.bind_all("<Button-5>", wheel)))
        canvas.bind("<Leave>", lambda e: (canvas.unbind_all("<MouseWheel>"),
                                          canvas.unbind_all("<Button-4>"), canvas.unbind_all("<Button-5>")))

    def _build_log(self, page):
        head = self._page_header(page, "运行日志",
                                 "runtime\\fly.log 为自动脱敏诊断日志，反馈问题时附上该文件即可；不要发送 private\\ 目录。")
        RoundButton(head, text="打开日志目录", icon="link", command=self._open_runtime_dir,
                    width=140, height=36).place(relx=1, rely=0, anchor="ne")
        box = tk.Frame(page, bg=C["log_bg"], padx=4, pady=4); box.pack(fill="both", expand=True)
        self.logbox = tk.Text(
            box, wrap="word", font=FONTS["mono"], height=14, state="disabled",
            bg=C["log_bg"], fg=C["log_fg"], insertbackground=C["log_fg"], relief="flat", bd=0,
            highlightthickness=0, padx=12, pady=10, selectbackground="#2F3A57", spacing1=1, spacing3=1
        )
        sb = ttk.Scrollbar(box, orient="vertical", command=self.logbox.yview, style="Log.Vertical.TScrollbar")
        self.logbox.pack(side="left", fill="both", expand=True)
        self.logbox.configure(yscrollcommand=autohide(sb, side="right", fill="y", before=self.logbox))
        self.logbox.tag_configure("time", foreground="#6F7A94")
        self.logbox.tag_configure("err", foreground="#FF7A7F")
        self.logbox.tag_configure("warn", foreground="#F5C062")
        self.logbox.tag_configure("ok", foreground="#5FD9A0")

    def _build_about(self, page):
        self._page_header(page, "分流保证", "FLY 的目标是正确的选择性分流，而不是承诺把低质量节点变快。")
        rules = Card(page); rules.pack(fill="x")
        for i, text in enumerate((
            "域名 / IP / 端口 / 进程规则全部显式声明，未命中业务规则的连接最终 MATCH,DIRECT；局域网/链路本地地址强制 DIRECT。",
            "标注“整浏览器”的配置使用 TUN 按浏览器进程匹配，不再把所有使用系统代理的软件一起送去日本线路。",
            "TUN 模式会由本机 Mihomo 接管 DNS，但 DIRECT 连接使用系统 DNS 重新解析；纯域名配置才使用 Windows 系统代理，停止或异常退出会自动还原。",
            "TUN 需要管理员时，UAC 只授权给哈希校验过的 mihomo 内核本体，FLY 程序自身始终保持普通权限。",
        )):
            row = tk.Frame(rules.body, bg=rules.fill); row.pack(fill="x", pady=(0 if i == 0 else 12, 0))
            tk.Label(row, text=ICONS.get("check", ""), font=FONTS["icon_s"], bg=rules.fill,
                     fg=C["ok"]).pack(side="left", anchor="n", padx=(0, 10))
            tk.Label(row, text=text, font=FONTS["ui"], bg=rules.fill, fg=C["text"], anchor="w",
                     justify="left", wraplength=700).pack(side="left", fill="x", expand=True)
        info = Card(page); info.pack(fill="x", pady=(14, 0))
        self._card_title(info, "about", f"关于 FLY v{self.version}")
        tk.Label(info.body, justify="left", anchor="w", wraplength=720, bg=info.fill, fg=C["subtext"],
                 font=FONTS["ui"], text=(
                     "FLY 是开源的 Mihomo 选择性代理 / 策略分流前端。FLY 不提供代理节点、VPS、会员、账号、付费、兑换码或任何网络服务；"
                     "订阅 URL、UUID 等凭据只保存在本机 private\\ 目录。")).pack(fill="x", pady=(8, 0))

    def toast(self, text, kind="info", title=None):
        try:
            hidden = not self.root.winfo_viewable()
        except tk.TclError:
            return
        if hidden and self._tray_ok():
            self.tray.balloon(title or "FLY", text, kind)
        else:
            toast(self.root, text, kind, title)

    def _render_usage(self, animate_bars=False):
        try:
            p, d = self._session_usage
            self.stat_tiles["session"].set(p, d)
            self.stat_tiles["today"].set(*self.usage.today())
            self.stat_tiles["month"].set(*self.usage.month())
            self.week_bars.set(self.usage.last_days(7))
        except (tk.TclError, KeyError, AttributeError):
            pass

    # ---- 界面记忆 ----
    def _restore_geometry(self, geo):
        m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", geo or "")
        if not m:
            return
        w, h, x, y = (int(v) for v in m.groups())
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = max(960, min(w, sw)), max(700, min(h, sh))
        # 上次在副屏、或屏幕分辨率变了导致窗口跑到屏幕外时，只恢复大小
        if -20 <= y <= sh - 80 and x + w >= 120 and x <= sw - 120:
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self.root.geometry(f"{w}x{h}")

    def _window_geometry(self):
        try:
            if self.root.state() == "normal":
                return self.root.wm_geometry()
        except tk.TclError:
            pass
        return None

    def _schedule_ui_save(self):
        if self._ui_save_job:
            try: self.root.after_cancel(self._ui_save_job)
            except tk.TclError: pass
        self._ui_save_job = self.root.after(600, self._save_ui_state)

    def _save_ui_state(self):
        self._ui_save_job = None
        updates = {"selected_profiles": self.selected_profiles(), "selection_saved": True,
                   "last_page": self._page or "home"}
        geo = self._window_geometry()
        if geo:
            updates["window_geometry"] = geo
        try:
            update_app_settings(PATHS, updates)
        except OSError as e:
            self.log(f"[CONFIG] 无法保存界面状态：{e}")

    # ---- 窗口图标 / 系统托盘 ----
    def _apply_window_icon(self):
        try:
            if os.name == "nt":
                self.root.iconbitmap(default=str(self._icons[0]))
            else:
                img = tk.PhotoImage(width=32, height=32)
                img.put(photo_rows(32))
                self.root.iconphoto(True, img)
                self._icon_img = img
        except (tk.TclError, OSError):
            pass

    def _setup_tray(self):
        self.status_var.trace_add("write", self._sync_tray)
        self.root.bind("<Unmap>", self._on_unmap, add="+")
        self.root.bind("<Configure>", lambda e: self._schedule_ui_save() if e.widget is self.root else None, add="+")
        if not win_tray.available():
            return
        try:
            tray = win_tray.TrayIcon(self._icons[0], f"FLY v{self.version}",
                                     on_activate=lambda: self._ui(self.show_window),
                                     menu=self._tray_menu, log=self.log)
            if tray.start():
                self.tray = tray
            if not tray.added:
                self.log("[TRAY] 托盘图标添加失败，关闭窗口将直接退出 FLY。")
        except Exception as e:
            self.log(f"[TRAY] 无法创建托盘图标：{e}")
            self.tray = None
        self._sync_tray()

    def _tray_ok(self):
        return bool(self.tray and self.tray.added)

    def _tray_menu(self):
        # 在托盘线程里调用：只读普通 Python 属性，不碰 Tk
        text = self._status_text
        running = "加速中" in text
        starting = any(k in text for k in ("启动", "检测"))
        return [
            ("显示 FLY", lambda: self._ui(self.show_window), True),
            None,
            ("一键加速", lambda: self._ui(self.start_accel), not running and not starting),
            ("换日本节点", lambda: self._ui(self.switch_node), running),
            ("停止加速", lambda: self._ui(self.stop_accel), running or starting),
            None,
            ("退出 FLY", lambda: self._ui(self.on_close), True),
        ]

    def _sync_tray(self, *_):
        try:
            self._status_text = self.status_var.get()
        except tk.TclError:
            return
        if self.tray:
            try:
                self.tray.set_tooltip(f"FLY · {self._status_text}")
                self.tray.set_icon(self._icons[1] if "加速中" in self._status_text else self._icons[0])
            except Exception:
                pass

    def _on_unmap(self, e):
        # 最小化时收进托盘，不占任务栏
        if e.widget is self.root and self._tray_ok() and load_app_settings(PATHS).get("close_to_tray", True):
            self.root.after_idle(self._hide_if_iconic)

    def _hide_if_iconic(self):
        try:
            if self.root.state() == "iconic":
                self.hide_to_tray()
        except tk.TclError:
            pass

    def hide_to_tray(self):
        self._save_ui_state()
        self.root.withdraw()
        s = load_app_settings(PATHS)
        if not s.get("tray_hint_shown"):
            self.tray.balloon("FLY 仍在后台运行", "已收进系统托盘。单击托盘图标打开窗口，右键可以退出。")
            update_app_settings(PATHS, {"tray_hint_shown": True})

    def show_window(self):
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            # Windows 不允许后台程序直接抢前台，短暂置顶一下再取消
            self.root.attributes("-topmost", True)
            self.root.after(120, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def on_close_request(self):
        if self._closing:
            return
        if self._tray_ok() and load_app_settings(PATHS).get("close_to_tray", True):
            self.hide_to_tray()
        else:
            self.on_close()

    def _open_runtime_dir(self):
        try:
            PATHS.runtime.mkdir(parents=True, exist_ok=True)
            os.startfile(str(PATHS.runtime))
        except (AttributeError, OSError) as e:
            self.log(f"[LOG] 无法打开日志目录：{e}")

    def _update_launch_hint(self, *_):
        names = [self.profile_by_id[pid]["name"] for pid in self.selected_profiles() if pid in self.profile_by_id]
        services = bool(self.services_var.get()) and bool(self.always_on)
        if names:
            short = "、".join(names[:2]) + (f" 等 {len(names)} 项" if len(names) > 2 else "")
        else:
            short = "常用服务" if services else "未选择分流配置"
        if names and services:
            short += " + 常用服务"
        self.start_btn.configure(subtitle=short)
        full = "、".join(names) if names else "（未勾选分流配置）"
        if services:
            full += "\n默认加速常用服务：" + "、".join(p["name"] for p in self.always_on)
        self.selection_var.set(full)

    def reload_profiles(self, first=False):
        previous = {pid for pid,var in self.profile_vars.items() if var.get()}
        self.profiles = list_routing_profiles(PATHS)
        self.profile_by_id = {r["id"]:r for r in self.profiles}
        self.always_on = [p for p in self.profiles if p.get("always_on")]
        selectable = [p for p in self.profiles if not p.get("always_on")]
        names = "、".join(p["name"] for p in self.always_on)
        self.services_cb.configure(
            text=f"默认加速常用服务：{names}" if names else "默认加速常用服务（无内置服务配置）")
        for child in self.profiles_frame.winfo_children():
            child.destroy()
        self.profile_vars = {}
        initial = self.initial_ids if first else previous
        if first and not initial:
            # 记住上次勾选：用户主动全部取消也要保持取消，只有从没保存过才默认勾第一个
            saved = load_app_settings(PATHS)
            ids = {p["id"] for p in selectable}
            if saved.get("selection_saved"):
                initial = {pid for pid in saved.get("selected_profiles", []) if pid in ids}
            elif selectable:
                initial = {selectable[0]["id"]}
        for i, profile in enumerate(selectable):
            pid = profile["id"]
            var = tk.BooleanVar(value=pid in initial)
            var.trace_add("write", self._update_launch_hint)
            var.trace_add("write", lambda *_: self._schedule_ui_save())
            self.profile_vars[pid] = var
            mode = "TUN" if needs_tun(profile) else "域名"
            if profile.get("full_browser"):
                mode = "整浏览器"
            tags = [mode] + (["自定义"] if profile.get("source")=="custom" else [])
            ProfileTile(self.profiles_frame, profile["name"], tags, var).grid(
                row=i//2, column=i%2, sticky="nsew", padx=(0 if i%2==0 else 6, 6 if i%2==0 else 0), pady=(0,12)
            )
        self._update_launch_hint()

    def selected_profiles(self):
        return [r["id"] for r in self.profiles if self.profile_vars.get(r["id"]) and self.profile_vars[r["id"]].get()]

    def _services_toggled(self):
        update_app_settings(PATHS, {"services_enabled": bool(self.services_var.get())})
        self._update_launch_hint()
        state="开启" if self.services_var.get() else "关闭"
        self.log(f"[SERVICES] 常用服务默认加速已{state}。")
        if self.core.is_running():
            self.log("[SERVICES] 正在加速中，重新点“一键加速”后生效。")

    def _rotate_log_locked(self):
        if not self._log_file or not self._log_path:
            return
        try:
            if self._log_path.stat().st_size <= 2 * 1024 * 1024:
                return
            self._log_file.flush(); self._log_file.close()
            old = PATHS.runtime / "fly.log.1"
            try: old.unlink(missing_ok=True)
            except OSError: pass
            self._log_path.replace(old)
            self._log_file = open(self._log_path, "a", encoding="utf-8")
            self._log_pending = 0
        except OSError:
            pass

    def log(self,msg):
        line=f"{time.strftime('%H:%M:%S')} {msg}"
        self.logs.put(line)
        if self._log_file:
            try:
                with self._log_lock:
                    if not self._log_file:
                        return
                    self._rotate_log_locked()
                    safe = redact_log_line(time.strftime("%m-%d ")+line)
                    self._log_file.write(safe+"\n")
                    self._log_pending += 1
                    if self._log_pending >= 20 or "[ERROR]" in line or "异常" in line:
                        self._log_file.flush(); self._log_pending = 0
            except OSError:
                pass

    def flush_logs(self):
        pending = []
        try:
            for _ in range(250):
                pending.append(self.logs.get_nowait())
        except queue.Empty:
            pass

        if pending:
            try:
                # Live log is display-only. FLY temporarily unlocks the widget
                # only while appending/trimming its own output, then locks it
                # again so keyboard input cannot modify diagnostic text.
                self.logbox.configure(state="normal")
                for x in pending:
                    stamp, _, rest = x.partition(" ")
                    self.logbox.insert("end", stamp+" ", "time")
                    self.logbox.insert("end", rest+"\n", self._log_tag(rest))
                rows = int(self.logbox.index("end-1c").split(".")[0])
                if rows > 2000:
                    self.logbox.delete("1.0", f"{rows-1800}.0")
                self.logbox.see("end")
            except (RuntimeError, tk.TclError):
                pass
            finally:
                try:
                    self.logbox.configure(state="disabled")
                except (RuntimeError, tk.TclError):
                    pass
        if not self._closing:
            self.root.after(100,self.flush_logs)

    @staticmethod
    def _log_tag(text):
        if "[ERROR]" in text or "异常" in text or "失败" in text:
            return "err"
        if "[WARN" in text or "[CONFIG]" in text or "警告" in text:
            return "warn"
        if "就绪" in text or "加速中" in text or "已选择" in text:
            return "ok"
        return ()

    def refresh_status(self):
        cached = self.core.verification_detail()
        if self._core_installing:
            self.core_var.set("自动下载/修复中...")
        elif cached and cached.state == VALID:
            self.core_var.set("就绪")
        elif cached and cached.state in (MISSING, REPAIRABLE, INVALID):
            self.core_var.set("需要修复")
            self._ensure_core()
        elif cached and cached.state == TRANSIENT:
            self.core_var.set("暂时无法校验")
        else:
            self.core_var.set("校验中...")
            if not self._core_verifying:
                self._core_verifying = True
                threading.Thread(target=self._verify_core_worker, daemon=True).start()

        ok,detail=node_source_is_configured(PATHS)
        self.source_var.set(f"就绪（{detail}）" if ok else f"未配置（{detail}）")
        for warning in drain_config_warnings():
            self.log("[CONFIG] " + warning)
        self._refresh_subscription_info()

    def _refresh_subscription_info(self, force=False):
        src=load_node_source(PATHS)
        if str(src.get("mode","file")).lower()!="subscription":
            self.quota_bars.message("本地节点模式（无订阅流量信息）"); return
        urls=[u for u in src.get("subscription_urls",[]) if u]
        if not urls:
            self.quota_bars.message("未填写订阅"); return
        if self._sub_fetching: return
        if not force and time.time()-self._sub_last<60: return
        self._sub_fetching=True
        if not self.quota_bars.winfo_children():
            self.quota_bars.message("正在查询订阅流量...")
        def work():
            items=[]
            try:
                for i,url in enumerate(urls,1):
                    tag=f"#{i}" if len(urls)>1 else ""
                    try:
                        ok,info,reason=check_subscription(url)
                        if not ok:
                            items.append((tag,None,f"订阅不可用（{reason}）"))
                        else:
                            items.append((tag,quota_from_userinfo(info),"订阅未提供流量信息"))
                    except Exception as e:
                        items.append((tag,None,f"查询失败（{type(e).__name__}）"))
            finally:
                self._sub_fetching=False
                self._sub_last=time.time()
            self._ui(lambda it=items:self.quota_bars.set(it) if it else self.quota_bars.message("订阅信息不可用"))
        threading.Thread(target=work,daemon=True).start()

    def _start_traffic_monitor(self):
        stop = self._session.cancel
        self._session_usage=[0, 0]
        self._render_usage()
        s=load_app_settings(PATHS)
        api=MihomoApi(int(s.get("controller_port",19090)), s.get("api_secret",""))
        threading.Thread(target=self._traffic_loop,args=(stop, api, self._session_usage, self._session.spotify_domains),daemon=True).start()

    def _traffic_loop(self, stop, api, totals, spotify_domains=()):
        reported = set()
        if spotify_domains:
            self.log("[SPOTIFY] 已开启连接采样。如客户端已打开，请从托盘完全退出 Spotify 后再打开。")
        last=None
        meter=ConnectionMeter("FLY-JP")
        last_save=time.time()
        try:
            while not stop.wait(2):
                if not self.core.is_running(): continue
                try:
                    data=api.connections()
                    up=int(data.get("uploadTotal",0)); down=int(data.get("downloadTotal",0))
                except Exception:
                    last=None; meter.reset(); continue
                now=time.time()
                if last:
                    dt=max(0.5, now-last[0])
                    speed=(max(0,down-last[2])/dt, max(0,up-last[1])/dt)
                    self._ui(lambda sp=speed: None if stop.is_set() else self.speed_chart.push(*sp))
                last=(now,up,down)
                proxied,direct=meter.feed(data)
                if stop.is_set(): break
                if spotify_domains:
                    routes = spotify_routes(data, spotify_domains)
                    for kind, route, network, received in sorted(routes - reported):
                        state = "已有回包" if received else "采样时暂无回包"
                        self.log(f"[SPOTIFY] {kind} {network} → {route} · {state}")
                    reported.update(routes)
                self.usage.add(proxied,direct)
                totals[0] += proxied
                totals[1] += direct
                self._ui(self._render_usage)
                if now-last_save>=30:
                    self.usage.save(); last_save=now
        finally:
            self.usage.save()

    def _verify_core_worker(self):
        try:
            result = self.core.verify_binary_status()
        finally:
            self._core_verifying = False

        if result.state == VALID:
            self._ui(lambda: self.core_var.set("就绪"))
            return

        if result.state == TRANSIENT:
            self._core_verify_retry_after = time.time() + 3.0
            self.log(f"[CORE] 完整性校验暂时无法完成：{result.detail}")
            self._ui(lambda: self.core_var.set("暂时无法校验"))
            return

        self.log(f"[CORE] 内核需要修复：{result.detail}")
        self._ui(lambda: self.core_var.set("需要修复"))
        self._ui(self._ensure_core)

    def _ensure_core(self):
        if self._core_installing or self._core_verifying:
            return
        if self.core.is_running():
            self.log("[CORE] 内核正在运行，本次自动修复已跳过。")
            return
        cached = self.core.verification_detail()
        if cached and cached.state == VALID:
            self.core_var.set("就绪")
            return

        self._core_installing=True
        self.core_var.set("自动下载/修复中...")
        self.log("[CORE] 正在使用固定可信归档修复/安装 Mihomo...")
        def work():
            try:
                download_core(PATHS,self.log)
                self.core.invalidate_verify_cache()
            except Exception as e:
                self.log(f"[CORE] 自动修复/下载失败：{e}（不会删除现有可执行文件）")
            finally:
                self._core_installing=False
                self._ui(self.refresh_status)
        threading.Thread(target=work,daemon=True).start()

    def _autostart_when_core_ready(self):
        if self._closing or not self._autostart_deadline:
            return
        if self.core.verified_state() is True:
            self.start_accel()
            return
        if self._autostart_deadline and time.time() >= self._autostart_deadline:
            self.log("[CORE] 管理员重启后的内核准备超过 30 秒，已取消自动启动；请查看内核状态后手动重试。")
            self.status_var.set("等待手动启动")
            return
        if (not self._core_installing and not self._core_verifying and
                time.time() >= self._core_verify_retry_after):
            self.refresh_status()
        self.root.after(500, self._autostart_when_core_ready)

    def open_settings(self):
        SettingsWindow(self.root, PATHS, self.profiles, self.refresh_status)

    def open_custom_sites(self):
        CustomSitesWindow(self.root, PATHS, self._custom_saved)

    def _custom_saved(self, select_id=None):
        self.reload_profiles(first=False)
        if select_id and select_id in self.profile_vars:
            self.profile_vars[select_id].set(True)
            self.log(f"[CUSTOM] 新增配置 {select_id} 已自动勾选；重新点“一键加速”即可生效。")
        else:
            self.log("[CUSTOM] 本地自定义配置已重新加载。")

    def start_accel(self):
        if self._closing or (self._session and (
                self._session.cancel.is_set() or self._session.selector is None)):
            return
        self._autostart_deadline = 0
        selected=self.selected_profiles()
        effective=list(selected)
        if self.services_var.get():
            effective+=[p["id"] for p in self.always_on if p["id"] not in effective]
        if not effective:
            self.toast("请至少勾选一个分流配置（或开启常用服务默认加速）。","warn"); return
        empty=[self.profile_by_id[p]["name"] for p in effective if not profile_has_effect(self.profile_by_id[p])]
        if empty:
            self.toast("以下配置没有任何有效分流规则，已拒绝启动："+"、".join(empty),"err"); return
        if self._core_verifying:
            self.toast("正在校验加速内核，请稍后再点一键加速。"); return
        if self._core_installing:
            self.toast("正在修复/安装加速内核，请完成后再点一键加速。"); return
        if self.core.verified_state() is not True:
            self.refresh_status()
            self.toast("加速内核尚未通过完整性校验；FLY 不会在验证前执行它。","warn"); return
        ok,_=node_source_is_configured(PATHS)
        if not ok:
            self.toast("请先在设置里配置你自己的节点/订阅。","warn"); return
        if self._session:
            self._request_stop(restart=True)
            return
        profiles = {pid: self.profile_by_id[pid] for pid in effective}
        tun = any(needs_tun(p) for p in profiles.values())
        elevate = tun and not is_admin()
        if elevate:
            self.log("[FLY] TUN 需要 UAC，仅授权给已验证的 mihomo.exe。")
        self.status_var.set("启动中...")
        self.start_btn.configure(state="disabled")
        self._session = RoutingSession(PATHS, self.core, self.sysproxy, self.log, self._session_event)
        threading.Thread(target=self._session.run, args=(profiles, selected, tun, elevate),
                         name="fly-session", daemon=True).start()

    def _ui(self, fn):
        # Tk.after itself can block a worker waiting for the Tcl interpreter.
        self._callbacks.put(fn)

    def _dispatch(self):
        for _ in range(100):
            try:
                callback = self._callbacks.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                self.root.report_callback_exception(*sys.exc_info())
            if self._destroyed:
                return
        self.root.after(25, self._dispatch)

    def _session_event(self, session, event, data):
        self._ui(lambda: self._apply_session_event(session, event, data))

    def _apply_session_event(self, session, event, data):
        if session is not self._session:
            return
        if event == "stopped":
            self._session = None
            if self._closing:
                self._finish_close()
                return
            self.speed_chart.idle()
            self.node_var.set("-")
            self.delay_var.set("-")
            self.start_btn.configure(state="normal")
            self.switch_btn.configure(state="normal")
            self.status_var.set("加速异常" if data else "已停止")
            restart, self._restart = self._restart, False
            if data:
                self.toast(data, "err", "加速已中断")
            elif restart:
                self.start_accel()
            else:
                self.log("[FLY] 加速已停止。")
        elif session.cancel.is_set() or self._closing:
            return
        elif event == "status":
            self.status_var.set(data)
        elif event == "node":
            name, delay = data
            self.node_var.set(name)
            self.delay_var.set(f"{delay} ms" if delay is not None else "unknown")
        elif event == "running":
            self.status_var.set(f"加速中（{data} 项）")
            self.start_btn.configure(state="normal")
            self._start_traffic_monitor()
            self._refresh_subscription_info(force=True)
        elif event == "switched":
            self.switch_btn.configure(state="normal")
            if data:
                self.toast(data, "err", "换节点失败")

    def switch_node(self):
        if self._closing or not self._session or not self._session.selector:
            self.toast("请先启动加速。")
        elif self._session.switch_node():
            self.switch_btn.configure(state="disabled")
        else:
            self.toast("正在进行节点检测/切换，请稍后再试。")

    def _request_stop(self, restart=False):
        self._autostart_deadline = 0
        self._restart = restart
        if self._session:
            self._session.stop()
            self.start_btn.configure(state="disabled")
            self.status_var.set("正在退出..." if self._closing else "停止中...")

    def stop_accel(self):
        self._request_stop()

    def on_close(self):
        if self._closing:
            return
        self._closing = True
        self._request_stop()
        if self._ui_save_job:
            self.root.after_cancel(self._ui_save_job)
        self._save_ui_state()
        if not self._session:
            self._finish_close()

    def _finish_close(self):
        def cleanup():
            try:
                self.usage.save()
                if self.tray:
                    self.tray.stop()
                with self._log_lock:
                    if self._log_file:
                        self._log_file.close()
                        self._log_file = None
            finally:
                self._ui(self._destroy)

        threading.Thread(target=cleanup, name="fly-close", daemon=True).start()

    def _destroy(self):
        self._destroyed = True
        self.root.destroy()


def main():
    p=argparse.ArgumentParser(add_help=False)
    p.add_argument("--games",default="")
    p.add_argument("--game",default="")
    p.add_argument("--autostart",action="store_true")
    p.add_argument("--takeover",action="store_true")
    args,_=p.parse_known_args()

    guard=SingleInstance()
    if not guard.acquire(wait_ms=10000 if args.takeover else 0):
        # FLY 可能正收在托盘里：直接把已运行的窗口叫出来，而不是弹“已在运行”
        if win_tray.signal_existing_instance():
            return
        try:
            r=tk.Tk(); r.withdraw()
            messagebox.showwarning("FLY","FLY 已经在运行。请使用现有窗口，避免两个实例互相修改系统代理。")
            r.destroy()
        except Exception:
            pass
        return
    try:
        ensure_private_files(PATHS)
        initial=[g.strip() for g in f"{args.games},{args.game}".split(",") if g.strip()]
        root=tk.Tk()
        FlyApp(root,initial,args.autostart)
        root.mainloop()
        # A frozen process can reopen its own EXE for every lazy PYZ import.
        # Keep the archive stable throughout the UI session, including tray mode.
        schedule_launcher_replace(PATHS.app)
    finally:
        guard.close()

if __name__=="__main__":
    try:
        main()
    except Exception:
        import traceback
        err=traceback.format_exc()
        try:
            PATHS.runtime.mkdir(parents=True,exist_ok=True)
            (PATHS.runtime/"error.log").write_text(err,encoding="utf-8")
        except OSError: pass
        try:
            r=tk.Tk(); r.withdraw()
            messagebox.showerror("FLY",f"启动失败（详情见 runtime\\error.log）：\n\n{err[-1500:]}")
        except Exception: pass
