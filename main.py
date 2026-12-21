from __future__ import annotations
import argparse, os, queue, re, sys, threading, time
from pathlib import Path, PureWindowsPath
import tkinter as tk
from tkinter import ttk, messagebox

from backend.config import (
    Paths, ensure_private_files, list_routing_profiles, needs_tun,
    load_app_settings, load_node_source, selective_selection,
    node_source_is_configured, app_version,
    drain_config_warnings, profile_has_effect, update_app_settings
)
from backend.core_installer import (
    VALID, MISSING, REPAIRABLE, INVALID, TRANSIENT,
    install_core as download_core,
)
from backend.core_manager import CoreManager
from backend.dialogs import SettingsPanel, CustomSitesWindow
from backend.routing_session import RoutingSession, spotify_routes
from backend.selective import SelectivePlan, available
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
from backend.desktop import ActionButton, ConnectionView, Dock, RuleSearch, RuleStack, Tool
from backend.rule_tile import ProfileTile
from backend.ui_theme import (
    C, FONTS, ICONS, Card, MiniBars, QuotaBars, RoundButton, SpeedChart,
    StatTile, SwitchRow, ToastHost, apply_theme, autohide, slide_in, stop_anim,
    toast,
)

APP_DIR = Path(__file__).resolve().parent
PATHS = Paths(APP_DIR)

class FlyApp:
    def __init__(self, root, initial_games=None, autostart=False):
        ensure_private_files(PATHS)
        self.root = root
        self.version = app_version(PATHS)
        self.root.title(f"FLY   ·   v{self.version}")
        self.root.minsize(478, 660)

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
        self._active_rules = None
        self._rule_revision = 0
        self._editing_many = False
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
        # Every fresh launch starts selective. Never inherit the old default
        # service bundle or silently re-enable Windows-wide capture.
        self.selective = True
        self.selective_var = tk.BooleanVar(value=True)
        self.mode_label = tk.StringVar(value="按需分流  ·  TUN")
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
        self._log_job = self.root.after(100, self.flush_logs)
        self.root.after(25, self._dispatch)
        self._setup_tray()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_request)

        self.log(f"FLY v{self.version} 就绪。")
        self.log("[FLY] 按需分流使用 TUN。未命中时由 Mihomo 直连，不劫持 DNS。")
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

        self._page = None
        self._panel = None
        self.filter_var = tk.StringVar()
        bar = tk.Frame(shell, bg=C["bg"], height=58)
        bar.pack(fill="x", padx=14)
        bar.pack_propagate(False)
        self.home_tool = Tool(bar, "plane", "", self._go_home)
        self.home_tool.pack(side="left", padx=(0, 6))
        control = RuleSearch(bar, self.filter_var, self._search_enter, self._escape)
        self.search = control.entry
        control.pack(side="left", padx=(0, 4))
        Tool(bar, "about", "", lambda: self.show_page("about")).pack(side="right")
        Tool(bar, "layout", "", self._toggle_layout).pack(side="right")
        self.refresh_tool = Tool(bar, "refresh", "", self._refresh)
        self.refresh_tool.pack(side="right")
        self._add_tips(bar, ("主页", "关于 FLY", "切换横竖布局", "刷新内核与订阅"))

        host = tk.Frame(shell, bg=C["bg"])
        host.pack(fill="both", expand=True)
        self.pages = {}
        for i, key in enumerate(("home", "profiles", "usage", "log", "about", "settings"), 1):
            self.pages[key] = tk.Frame(host, bg=C["bg"], padx=22, pady=6)
            self.root.bind(f"<Control-Key-{i}>", lambda _, k=key: self.show_page(k))
        self._build_home(self.pages["home"])
        self._build_profiles(self.pages["profiles"])
        self._build_usage(self.pages["usage"])
        self._build_log(self.pages["log"])
        self._build_about(self.pages["about"])
        self._page_header(self.pages["settings"], "设置", "")
        self.filter_var.trace_add("write", self._search_changed)
        self._bind_search(self.root, self.search)
        self.root.bind("<Control-s>", self._save_settings)
        self.root.bind("<Escape>", self._escape)
        self.root.bind("<Alt-Left>", self._escape)
        self.toasts = ToastHost(self.root, right=18, bottom=100)
        self._render_usage(animate_bars=True)

    def _add_tips(self, bar, labels):
        tip = tk.Label(self.root, fg="white", bg=C["text"], font=FONTS["small"], padx=9, pady=5)
        widgets = [w for w in bar.winfo_children() if isinstance(w, Tool)]
        for widget, label in zip(widgets, labels):
            def show(e, w=widget, text=label):
                tip.configure(text=text if w != self.home_tool or self._page=="home" else "返回主页")
                x = w.winfo_rootx() - self.root.winfo_rootx()
                tip.place(x=min(x, self.root.winfo_width()-tip.winfo_reqwidth()-10), y=50)
                tip.lift()
            widget.bind("<Enter>", show, add="+")
            for event in ("<Leave>", "<ButtonPress-1>", "<Unmap>"):
                widget.bind(event, lambda _: tip.place_forget(), add="+")

    def _refresh(self):
        self.refresh_status()
        self._refresh_subscription_info(force=True)
        self.toast("已刷新节点来源，正在检查内核与订阅。")

    def _toggle_layout(self):
        win = self.root
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = (510, 760) if win.winfo_width() >= 728 else (1050, 710)
        w, h = min(w, sw), min(h, max(660, sh-72))
        x = max(0, min(sw-w, win.winfo_x()+(win.winfo_width()-w)//2))
        y = max(0, min(sh-h-55, win.winfo_y()))
        if win.state() == "zoomed":
            win.state("normal")
        win.geometry(f"{w}x{h}+{x}+{y}")
        self._schedule_ui_save()

    def _bind_search(self, *widgets):
        # Intercept before the Tk Text/Entry class bindings (Ctrl+K cuts to end of line).
        for widget in widgets:
            for key in ("<Control-f>", "<Control-k>"):
                widget.bind(key, self._find_rule)

    def _go_home(self):
        if self._page == "settings":
            self._close_settings()
        else:
            self.show_page("home")

    def _escape(self, _=None):
        if self.filter_var.get():
            self.filter_var.set("")
        else:
            self._go_home()
            self.root.focus_set()
        return "break"

    def _search_enter(self, _):
        self.show_page("profiles", animate=False)
        return "break"

    def _search_changed(self, *_):
        if self.filter_var.get():
            self.show_page("profiles", animate=False)
        self._draw_profiles()

    def show_page(self, key, animate=True):
        if key not in self.pages:
            key = "home"
        if key == self._page:
            return
        if key == "settings" and self._panel is None:
            self._panel = SettingsPanel(self.pages[key], PATHS, self.profiles,
                                        self._settings_saved, self._close_settings)
            self._panel.pack(fill="both", expand=True, pady=(0, 14))
            self._bind_search(self._panel.sub_text, *self._panel.exe_entries.values(),
                              *(row[0] for row in self._panel.timing_entries))
        first = self._page is None or not animate
        self._page = key
        self._position_toasts()
        if key != "profiles" and self.filter_var.get():
            self.filter_var.set("")
        self.home_tool.icon = "plane" if key == "home" else "back"
        self.home_tool._paint(False)
        if self.root.focus_get() != self.search or key != "profiles":
            self.root.focus_set()
        self._schedule_ui_save()
        for k, page in self.pages.items():
            stop_anim(page, "slide")
            if k != key:
                page.place_forget()
        if first:
            self.pages[key].place(x=0, y=0, relwidth=1, relheight=1)
        else:
            slide_in(self.pages[key])

    def _page_header(self, page, title, subtitle):
        head = tk.Frame(page, bg=C["bg"])
        head.pack(fill="x", pady=(0, 14))
        tk.Label(head, text=title, font=FONTS["h2"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        if subtitle:
            label = tk.Label(head, text=subtitle, font=FONTS["ui"], bg=C["bg"], fg=C["subtext"],
                             anchor="w", justify="left", wraplength=400)
            label.pack(fill="x", pady=(6, 0))
            label.bind("<Configure>", lambda e: label.configure(wraplength=max(150, e.width-10)))
        return head

    @staticmethod
    def _card_title(card, text, action=None, command=None):
        row = tk.Frame(card.body, bg=card.fill)
        row.pack(fill="x")
        tk.Label(row, text=text, font=FONTS["h3"], bg=card.fill, fg=C["text"]).pack(side="left")
        if action:
            RoundButton(row, text=action, command=command, kind="ghost", width=90, height=32,
                        font=FONTS["ui"]).pack(side="right")
        return row

    def _scroll_area(self, page):
        """Scroll just the hovered viewport, including when nested widgets have focus."""
        canvas = tk.Canvas(page, bg=C["bg"], highlightthickness=0, bd=0, yscrollincrement=28)
        sb = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=autohide(sb, side="right", fill="y", before=canvas))
        canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(canvas, bg=C["bg"])
        window = canvas.create_window(0, 0, window=body, anchor="nw")
        body.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width - 4))

        def wheel(e):
            if not canvas.winfo_ismapped() or canvas.yview() == (0.0, 1.0):
                return
            target = self.root.winfo_containing(e.x_root, e.y_root)
            if target == canvas or str(target).startswith(str(canvas) + "."):
                canvas.yview_scroll(-1 if e.delta > 0 or e.num == 4 else 1, "units")
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind(event, wheel, add="+")
        return canvas, body

    def _position_toasts(self):
        bottom = self.dock.winfo_reqheight() + 16 if self._page == "home" else 100
        if self.toasts.bottom != bottom:
            self.toasts.bottom = bottom
            self.toasts._restack()

    def _build_home(self, page):
        self.selection_var = tk.StringVar()
        self.web_summary = tk.StringVar()
        self.client_status = tk.StringVar()
        self.pending_var = tk.StringVar()
        self._pending_stop = False
        self.scope = tk.StringVar()
        self.note = tk.StringVar()
        self.speeds = tk.StringVar()
        head = tk.Frame(page, bg=C["bg"])
        head.pack(fill="x", pady=(10, 0))
        profiles = lambda: self.show_page("profiles")
        self.stack = RuleStack(head, profiles)
        self.stack.pack(side="right", anchor="n")
        preview = tk.Label(page, bg=C["text"], fg="white", font=FONTS["small"],
                           padx=12, pady=8, justify="left", wraplength=310)

        def preview_rules(_):
            preview.configure(text=f"应用   {self.selection_var.get()}\n网站   {self.web_summary.get()}")
            preview.place(relx=1, y=58, anchor="ne")
            preview.lift()

        self.stack.bind("<Enter>", preview_rules, add="+")
        for event in ("<Leave>", "<Button-1>", "<Unmap>"):
            self.stack.bind(event, lambda _: preview.place_forget(), add="+")
        hour = time.localtime().tm_hour
        greeting = "早上好" if 5 <= hour < 12 else "下午好" if 12 <= hour < 18 else "晚上好"
        tk.Label(head, text=greeting, font=FONTS["h2"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        summary = tk.Label(head, textvariable=self.scope, bg=C["bg"], fg=C["subtext"],
                           font=FONTS["ui"], cursor="hand2")
        summary.pack(anchor="w", pady=(4,0))
        summary.bind("<Button-1>", lambda _: profiles())
        self.dock = Dock(page, (
            ("settings", "设置", self.open_settings),
            ("profiles", "分流", profiles),
            ("usage", "流量", lambda: self.show_page("usage")),
            ("log", "日志", lambda: self.show_page("log")),
        ))
        self.dock.pack(side="bottom", pady=(0, 4))
        page.bind("<Configure>", lambda e: self.dock.fit(e.width - 44))
        self.dock.bind("<Configure>", lambda _: self._position_toasts(), add="+")
        self.start_btn = ActionButton(self.dock.actions, self.start_accel)
        self.stop_btn = ActionButton(self.dock.actions, self.stop_accel, stop=True)
        self.connection = ConnectionView(page, self.status_var, self.node_var, self.delay_var,
                                         self.note, self.open_settings)
        self.connection.pack(fill="x", expand=True, pady=3)
        self.live_row = tk.Frame(page, bg=C["bg"], height=43, width=400)
        self.live_row.pack(pady=(0, 4))
        self.live_row.pack_propagate(False)
        self.speed_text = tk.Label(self.live_row, bg=C["bg"], font=FONTS["ui"], fg=C["subtext"],
                                   textvariable=self.speeds)
        self.switch_btn = RoundButton(self.live_row, text="换节点", icon="swap",
                                      command=self.switch_node, width=105, height=38, busy=True)
        self.status_var.trace_add("write", self._sync_actions)
        for v in (self.client_status, self.source_var, self.core_var):
            v.trace_add("write", self._hint_changed)
        self._sync_actions()

    def _hint_changed(self, *_):
        state, core, source = self.status_var.get(), self.core_var.get(), self.source_var.get()
        if self.pending_var.get():
            hint = self.pending_var.get()
        elif "重试" in state:
            hint = "已暂停规则内的新连接"
        elif self.client_status.get():
            hint = self.client_status.get()
        elif any(word in state for word in ("检测", "启动", "停止中", "退出")):
            hint = "请稍候"
        elif source.startswith("待配置"):
            hint = "添加订阅或本地节点  ›"
        elif self._session:
            hint = ""
        elif core and core != "就绪":
            hint = "内核" + core
        else:
            hint = "按需分流  ·  使用本机 DNS" if self.selective else "兼容模式  ·  系统代理或 TUN"
        if self.note.get() != hint:
            self.note.set(hint)

    def _sync_actions(self, *_):
        state = self.status_var.get()
        running = any(t in state for t in ("加速中", "分流运行中", "重试"))
        stopping = "停止中" in state or "退出" in state
        starting = "启动" in state or "检测" in state
        for button in (self.start_btn, self.stop_btn):
            button.place_forget()
        self.speed_text.pack_forget()
        self.switch_btn.pack_forget()
        self._hint_changed()
        if running or starting or stopping:
            self.stop_btn.configure(text="停止中…" if stopping else "取消连接" if starting else "停止加速",
                                    subtitle="日本 · 自动选线", state="disabled" if stopping else "normal")
            pending = bool(running and self.pending_var.get() and not self._pending_stop)
            self.stop_btn.place(x=0, y=0, relwidth=.48 if pending else 1, relheight=1)
            if running:
                self.switch_btn.pack(side="right", padx=(8, 12))
                self.speed_text.pack(side="left", fill="x", expand=True)
                if pending:
                    self.start_btn.configure(text="重新应用", subtitle="")
                    self.start_btn.place(relx=.51, y=0, relwidth=.49, relheight=1)
        else:
            self.start_btn.configure(text="一键加速", subtitle="日本 · 自动选线")
            self.start_btn.place(x=0, y=0, relwidth=1, relheight=1)

    def _push_speed(self, down, up):
        self.speeds.set(f"↓  {fmt_speed(down)}      ↑  {fmt_speed(up)}")
        self.speed_chart.push(down, up)

    def _build_usage(self, page):
        self._page_header(page, "流量统计", "按本机记录统计代理与直连流量，订阅剩余额度以服务商为准。")
        _, body = self._scroll_area(page)
        live = Card(body, pad=16, radius=16)
        live.pack(fill="x", pady=(0, 12))
        self._card_title(live, "实时速率")
        self.speed_chart = SpeedChart(live.body, fmt_speed, interval_ms=2000, height=80)
        self.speed_chart.pack(fill="x", pady=(10, 0))
        stats = Card(body, pad=16, radius=16)
        stats.pack(fill="x")
        tiles = tk.Frame(stats.body, bg=stats.fill)
        tiles.pack(fill="x")
        self.stat_tiles = {}
        for i, (key, title) in enumerate((("session", "本次代理"), ("today", "今日代理"), ("month", "本月代理"))):
            tiles.columnconfigure(i, weight=1, uniform="t")
            tile = StatTile(tiles, title, fmt_bytes)
            tile.grid(row=0, column=i, sticky="ew")
            self.stat_tiles[key] = tile
        tk.Frame(stats.body, bg=C["border"], height=1).pack(fill="x", pady=20)
        self._card_title(stats, "近 7 天代理流量")
        self.week_bars = MiniBars(stats.body, fmt_bytes, height=140)
        self.week_bars.pack(fill="x", pady=(14, 0))
        quota = Card(body, pad=20, radius=16)
        quota.pack(fill="x", pady=(16, 0))
        self._card_title(quota, "订阅用量", "刷新", lambda: self._refresh_subscription_info(force=True))
        self.quota_bars = QuotaBars(quota.body, fmt_bytes)
        self.quota_bars.pack(fill="x", pady=(12, 0))

    def _build_profiles(self, page):
        head = tk.Frame(page, bg=C["bg"])
        head.pack(fill="x", pady=(0, 16))
        tk.Label(head, text="分流规则", font=FONTS["h2"], bg=C["bg"], fg=C["text"]).pack(side="left")
        self.count_var = tk.StringVar()
        tk.Label(head, textvariable=self.count_var, fg=C["accent"], bg=C["bg"],
                 font=FONTS["ui_b"]).pack(side="left", padx=15)
        RoundButton(head, text="管理网站", icon="add", kind="secondary", command=self.open_custom_sites,
                    width=110, height=38).pack(side="right")
        pending = tk.Frame(page, bg=C["bg"])
        pending.pack(fill="x")
        self.apply_rules = RoundButton(pending, text="重新应用", kind="accent", command=self.start_accel,
                                       width=112, height=40)
        self.pending_label = tk.Label(pending, textvariable=self.pending_var, fg=C["warn"],
                                      bg=C["bg"], font=FONTS["small"])

        svc = Card(page, pad=14)
        svc.pack(fill="x", pady=(0, 16))
        row = tk.Frame(svc.body, bg=svc.fill)
        row.pack(fill="x")
        self.mode_switch = SwitchRow(row, self.selective_var, text="按需分流", command=self._mode_changed)
        self.mode_switch.pack(side="left")
        self.mode_help = tk.Label(row, bg=svc.fill, fg=C["subtext"], font=FONTS["ui"], anchor="w")
        self.mode_help.pack(side="left", padx=(16, 0), fill="x", expand=True)
        self.mode_help.configure(wraplength=230, font=FONTS["small"], justify="left")
        self._wrap_label(self.mode_help)
        self.services_cb = SwitchRow(svc.body, self.services_var, text="默认加速常用服务",
                                     command=self._services_toggled)
        self._wrap_label(self.services_cb.lb)
        tools = tk.Frame(page, bg=C["bg"])
        tools.pack(fill="x", pady=(0, 12))
        self._cols = 1
        self.bulk_label = tk.Label(tools, bg=C["bg"], fg=C["muted"], font=FONTS["small"])
        for value, label in ((False, "全不选"), (True, "全选")):
            RoundButton(tools, text=label, width=76, height=34,
                        command=lambda v=value: self._select_visible(v)).pack(side="right", padx=(8, 0))
        self.bulk_label.pack(side="left")
        wrap = tk.Frame(page, bg=C["bg"])
        wrap.pack(fill="both", expand=True)
        self.profile_canvas, self.profiles_frame = self._scroll_area(wrap)
        self.profile_canvas.bind("<Configure>", self._profile_width, add="+")

    @staticmethod
    def _wrap_label(label):
        label.bind("<Configure>", lambda e: label.configure(wraplength=max(70, e.width-6)), add="+")

    def _profile_width(self, event):
        cols = max(1, min(3, (event.width-4)//283))
        if self._cols != cols:
            self._cols = cols
            self._draw_profiles()

    def _find_rule(self, _event):
        self.search.focus_set()
        self.search.selection_range(0, "end")
        return "break"

    def _select_visible(self, value):
        self._editing_many = True
        try:
            for pid in self.visible_ids:
                var = self.profile_vars[pid]
                if var.get() != value:
                    var.set(value)
        finally:
            self._editing_many = False
        self._update_launch_hint()
        self._schedule_ui_save()

    def _build_log(self, page):
        head = self._page_header(page, "运行日志",
                                 "日志已自动脱敏。反馈时只需提供 fly.log，请勿分享 private 文件夹。")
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
        self.logbox.tag_configure("time", foreground="#93A7C3")
        self.logbox.tag_configure("err", foreground="#FF7A7F")
        self.logbox.tag_configure("warn", foreground="#F5C062")
        self.logbox.tag_configure("ok", foreground="#5FD9A0")

    def _build_about(self, page):
        head = self._page_header(page, "关于 FLY", f"Windows   /   v{self.version}")
        RoundButton(head, text="刷新", command=self._refresh, width=88, height=36).place(relx=1, y=1, anchor="ne")
        _, page = self._scroll_area(page)
        health = Card(page)
        health.pack(fill="x", pady=(0, 14))
        for caption, var in (("内核", self.core_var), ("节点来源", self.source_var), ("模式", self.mode_label)):
            row = tk.Frame(health.body, bg=health.fill)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=caption, font=FONTS["ui"], bg=health.fill, fg=C["muted"]).pack(side="left")
            tk.Label(row, textvariable=var, font=FONTS["ui"], bg=health.fill, fg=C["text"],
                     wraplength=270, justify="right").pack(side="right")
        rules = Card(page); rules.pack(fill="x")
        for i, text in enumerate((
            "应用按 EXE 进程匹配。单独勾选 Spotify 只加速桌面客户端，不包含网页播放器。FLY 不会自动启动应用或打开网页。",
            "网站按浏览器连接中能识别的域名及其子域匹配。加密握手等情况可能导致域名无法识别，未匹配的连接会直连。",
            "按需分流不劫持 DNS。其他连接也可能进入虚拟网卡，再由 Mihomo 直连。必要时仅为校验过的内核请求管理员权限。",
            "启动时检测日本节点，运行中每 60 秒检查可用性。主页单独显示 Spotify 客户端是否有代理回包。",
            "切换到兼容模式可使用整浏览器等旧版规则。兼容模式可能启用系统代理或接管 DNS。",
        )):
            row = tk.Frame(rules.body, bg=rules.fill); row.pack(fill="x", pady=(0 if i == 0 else 12, 0))
            tk.Label(row, text=ICONS.get("check", ""), font=FONTS["icon_s"], bg=rules.fill,
                     fg=C["ok"]).pack(side="left", anchor="n", padx=(0, 10))
            label = tk.Label(row, text=text, font=FONTS["ui"], bg=rules.fill, fg=C["text"], anchor="w",
                     justify="left", wraplength=350)
            label.pack(side="left", fill="x", expand=True)
            self._wrap_label(label)
        info = Card(page); info.pack(fill="x", pady=(14, 0))
        self._card_title(info, f"关于 FLY v{self.version}")
        legal = tk.Label(info.body, justify="left", anchor="w", wraplength=350, bg=info.fill, fg=C["subtext"],
                 font=FONTS["ui"], text=(
                     "FLY 是开源的 Mihomo 选择性代理 / 策略分流前端。FLY 不提供代理节点、VPS、会员、账号、付费、兑换码或任何网络服务；"
                     "订阅 URL、UUID 等凭据只保存在本机 private\\ 目录。"))
        legal.pack(fill="x", pady=(8, 0))
        self._wrap_label(legal)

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
        m = re.fullmatch(r"(\d+)x(\d+)((?:\+-?|-)\d+)((?:\+-?|-)\d+)", geo or "")
        if not m:
            height = min(760, max(660, self.root.winfo_screenheight() - 92))
            self.root.geometry(f"510x{height}")
            return
        w, h, x, y = (int(v.removeprefix("+")) for v in m.groups())
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = max(478, min(w, sw)), max(660, min(h, sh-72))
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
        if self._editing_many or self._closing:
            return
        if self._ui_save_job:
            try: self.root.after_cancel(self._ui_save_job)
            except tk.TclError: pass
        self._ui_save_job = self.root.after(600, self._save_ui_state)

    def _save_ui_state(self):
        if self._ui_save_job:
            self.root.after_cancel(self._ui_save_job)
            self._ui_save_job = None
        updates = {"last_page": "home" if self._page == "settings" else self._page or "home"}
        if self.selective:
            updates.update(selective_profiles=self.selected_profiles(),
                           selective_known_profiles=list(self.profile_vars))
        else:
            updates.update(selected_profiles=self.selected_profiles(), selection_saved=True)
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
        running = any(k in text for k in ("加速中", "分流运行中", "正在重试"))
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
                active = "加速中" in self._status_text or "分流运行中" in self._status_text
                self.tray.set_icon(self._icons[1] if active else self._icons[0])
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
        if self._editing_many:
            return
        selected = self.selected_profiles()
        items = [self.profile_by_id[pid] for pid in selected]
        if self.services_var.get():
            items += self.always_on
        apps = [p["name"] for p in items if needs_tun(p)]
        sites = [p["name"] for p in items if not needs_tun(p)]
        self.count_var.set(f"已选 {len(selected)} / {len(self.profile_vars)}")
        self.scope.set(f"已选 {len(apps)} 个应用和 {len(sites)} 组网站")
        self.stack.set(items)

        def summary(names):
            if not names:
                return "未选择"
            text = "、".join(names[:2])
            if len(text) > 24:
                text = names[0][:22] + ("…" if len(names[0]) > 22 else "")
            return text if len(names) == 1 else f"{text}   ·   {len(names)} 项"

        # Surface the desktop route that has its own live traffic indicator.
        if "Spotify" in apps:
            apps.insert(0, apps.pop(apps.index("Spotify")))
        self.selection_var.set(summary(apps))
        self.web_summary.set(summary(sites))
        changed = self._session and self._active_rules != self._rule_state()
        self._pending_stop = bool(changed and not items)
        self.pending_var.set("未选择规则，请停止当前加速" if self._pending_stop else
                             "更改将在重新应用后生效" if changed else "")
        if changed:
            self.apply_rules.configure(text="停止加速" if self._pending_stop else "重新应用",
                                       command=self.stop_accel if self._pending_stop else self.start_accel)
            self.pending_label.pack(side="left")
            self.apply_rules.pack(side="right", pady=(0, 8))
        else:
            self.pending_label.pack_forget()
            self.apply_rules.pack_forget()
        self._sync_actions()

    def _rule_state(self):
        return (tuple(self.selected_profiles()), self.services_var.get(), self._rule_revision)

    def _mode_changed(self):
        if self._session is not None:
            self.selective_var.set(self.selective)
            self.toast("请先停止加速再切换模式。", "warn")
            return
        if not self.selective_var.get() and not messagebox.askyesno(
                "切换到兼容模式",
                "兼容模式会在加速时开启 Windows 系统代理或 TUN 并接管部分 DNS。"
                "其他应用也可能经过 Mihomo。确定切换吗？", parent=self.root):
            self.selective_var.set(True)
            return
        self._save_ui_state()
        self.selective = bool(self.selective_var.get())
        self.initial_ids.clear()
        self.reload_profiles(first=True)
        self.log("[FLY] " + self.mode_label.get())

    def reload_profiles(self, first=False):
        previous = {pid for pid,var in self.profile_vars.items() if var.get()}
        self.profiles = list_routing_profiles(PATHS)
        saved = load_app_settings(PATHS)
        self.game_exes = saved.get("game_exes", {})
        self.profile_by_id = {r["id"]:r for r in self.profiles}
        if self.selective:
            self.mode_label.set("按需分流  ·  TUN")
            self.always_on = []
            self.services_cb.pack_forget()
            self.mode_help.configure(text="按 EXE 或浏览器域名分流，不劫持 DNS。未命中的连接经 Mihomo 直连。")
            selectable = [p for p in self.profiles if available(p)]
        else:
            self.mode_label.set("兼容模式 · 系统代理 / TUN")
            self.mode_help.configure(text="兼容模式会影响系统网络。重新打开 FLY 后默认回到按需分流。")
            self.always_on = [p for p in self.profiles if p.get("always_on")]
            selectable = [p for p in self.profiles if not p.get("always_on")]
            names = "、".join(p["name"] for p in self.always_on)
            self.services_cb.configure(text="默认加速常用服务：" + (names or "无"))
            self.services_cb.pack(fill="x", pady=(10, 0))
        previous_ids = set(self.profile_vars)
        self.profile_vars = {}
        initial = self.initial_ids if first else previous
        if first and not initial:
            initial = (selective_selection(saved, [p["id"] for p in selectable])
                       if self.selective else set(saved.get("selected_profiles", [])))
        elif not first and self.selective:
            initial = previous | ({p["id"] for p in selectable} - previous_ids)
        for profile in selectable:
            pid = profile["id"]
            var = tk.BooleanVar(value=pid in initial)
            var.trace_add("write", self._update_launch_hint)
            var.trace_add("write", lambda *_: self._schedule_ui_save())
            self.profile_vars[pid] = var
        self._draw_profiles()
        self._update_launch_hint()
        self._schedule_ui_save()

    def _draw_profiles(self):
        for child in self.profiles_frame.winfo_children():
            child.destroy()
        cols = self._cols
        for col in range(3):
            active = col < cols
            self.profiles_frame.columnconfigure(col, weight=1 if active else 0, uniform="rule" if active else "")
        term = self.filter_var.get().strip().casefold()
        visible = []
        for p in self.profiles:
            if p["id"] not in self.profile_vars:
                continue
            extra = self.game_exes.get(p["id"], "")
            if self.selective and (p["id"] == "spotify" or not needs_tun(p)):
                extra = ""
            values = (p["id"], p["name"], *p.get("domains", []), *p.get("processes", []),
                      PureWindowsPath(extra).name)
            if not term or any(term in v.casefold() for v in values):
                visible.append(p)
        self.visible_ids = [p["id"] for p in visible]
        self.bulk_label.configure(text=f"仅对 {len(visible)} 个搜索结果生效" if term else "应用与网站")
        row = 0
        for is_app, title in ((True, "应用"), (False, "网站")):
            group = [p for p in visible if needs_tun(p) == is_app]
            if not group:
                continue
            tk.Label(self.profiles_frame, text=f"{title}   {len(group)}", fg=C["subtext"],
                     bg=C["bg"], font=FONTS["ui_b"]).grid(row=row, column=0, sticky="w", pady=(3,8))
            row += 1
            for i, p in enumerate(group):
                names = p.get("processes" if is_app else "domains") or []
                detail = names[0] if names else ("整浏览器" if p.get("full_browser") else "自定义")
                if len(names)>1:
                    detail += f"  +{len(names)-1}"
                tile = ProfileTile(self.profiles_frame, p["name"], [detail], self.profile_vars[p["id"]], profile_id=p["id"])
                tile.grid(row=row+i//cols, column=i%cols, sticky="nsew",
                          padx=(0 if i%cols == 0 else 5, 0 if i%cols == cols-1 else 5), pady=(0, 9))
            row += (len(group) + cols - 1) // cols
        if not visible:
            tk.Label(self.profiles_frame, text="没有匹配的应用或网站", fg=C["muted"],
                     bg=C["bg"], font=FONTS["ui"]).grid(columnspan=cols, pady=24)
        self.profile_canvas.yview_moveto(0)

    def selected_profiles(self):
        return [r["id"] for r in self.profiles if self.profile_vars.get(r["id"]) and self.profile_vars[r["id"]].get()]

    def _services_toggled(self):
        update_app_settings(PATHS, {"services_enabled": bool(self.services_var.get())})
        self._update_launch_hint()
        state="开启" if self.services_var.get() else "关闭"
        self.log(f"[SERVICES] 常用服务默认加速已{state}。")
        if self.core.is_running():
            self.log("[SERVICES] 正在加速中，重新应用后生效。")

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
            self._log_job = self.root.after(100, self.flush_logs)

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
        self.source_var.set(detail if ok else f"待配置（{detail}）")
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
        threading.Thread(
            target=self._traffic_loop,
            args=(stop, api, self._session_usage, self._session.spotify_domains,
                  self._session.selective is not None),
            name="fly-traffic", daemon=True,
        ).start()

    def _traffic_loop(self, stop, api, totals, spotify_domains=(), desktop_only=False):
        reported = set()
        if spotify_domains:
            self.log("[SPOTIFY] 正在采样新连接。若客户端仍在复用旧连接，切换歌曲后再观察。")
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
                    self._ui(lambda sp=speed: None if stop.is_set() else self._push_speed(*sp))
                last=(now,up,down)
                proxied,direct=meter.feed(data)
                if stop.is_set(): break
                if spotify_domains:
                    routes = spotify_routes(data, () if desktop_only else spotify_domains)
                    for kind, route, network, received in sorted(routes - reported):
                        state = "已有回包" if received else "采样时暂无回包"
                        self.log(f"[SPOTIFY] {kind} {network} → {route} · {state}")
                    if ("客户端", "FLY-JP", "TCP", True) in routes:
                        self._ui(lambda: self._confirm_spotify(stop))
                    reported.update(routes)
                self.usage.add(proxied,direct)
                totals[0] += proxied
                totals[1] += direct
                self._ui(self._render_usage)
                if now-last_save>=30:
                    self.usage.save(); last_save=now
        finally:
            self.usage.save()

    def _confirm_spotify(self, stop):
        text = "Spotify 客户端 · 已观察到节点回包"
        if (not stop.is_set() and "重试" not in self.status_var.get()
                and self.client_status.get() != text):
            self.client_status.set(text)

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
        def finish(repaired):
            self._core_installing = False
            if self._closing:
                return
            if repaired:
                self.refresh_status()
                return
            # refresh_status() would immediately retry a failed download.
            self._autostart_deadline = 0
            if (PATHS.app / "launcher.exe.new").is_file():
                hint = "内核修复失败。请完全退出 FLY（含系统托盘），再打开 launcher.exe，使用新版内置内核。"
                self.core_var.set("请退出并重开 FLY")
                self.log(f"[UPDATE] {hint}")
                self.toast(hint, "warn")
            else:
                self.core_var.set("修复失败，请重试")

        def work():
            repaired = False
            try:
                download_core(PATHS,self.log)
                self.core.invalidate_verify_cache()
                repaired = True
            except Exception as e:
                self.log(f"[CORE] 自动修复/下载失败：{e}（不会删除现有可执行文件）")
            finally:
                self._ui(lambda: finish(repaired))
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
        self.show_page("settings")

    def _save_settings(self, _=None):
        if self._page == "settings" and self._panel:
            self._panel.save()
            return "break"

    def _close_settings(self):
        self.show_page("home")
        if self._panel:
            self._panel.destroy()
            self._panel = None

    def _settings_saved(self):
        self.game_exes = load_app_settings(PATHS).get("game_exes", {})
        if self._session:
            self._rule_revision += 1
            self._update_launch_hint()
        self._close_settings()
        self.refresh_status()
        self.toast("设置已保存。", "ok")

    def open_custom_sites(self):
        CustomSitesWindow(self.root, PATHS, self._custom_saved)

    def _custom_saved(self, select_id=None):
        self._rule_revision += 1
        self.reload_profiles(first=False)
        if select_id and select_id in self.profile_vars:
            self.profile_vars[select_id].set(True)
            self.log(f"[CUSTOM] 新增配置 {select_id} 已自动勾选；重新应用即可生效。")
        else:
            self.log("[CUSTOM] 本地自定义配置已重新加载。")

    def start_accel(self):
        if self._closing or (self._session and (
                self._session.cancel.is_set() or self._session.selector is None)):
            return
        self._autostart_deadline = 0
        selected=self.selected_profiles()
        effective=list(selected)
        if not self.selective and self.services_var.get():
            effective+=[p["id"] for p in self.always_on if p["id"] not in effective]
        if not effective:
            self.show_page("profiles")
            self.toast("请至少选择一个应用或网站。", "warn")
            return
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
            self.open_settings()
            return
        if self._session:
            self._request_stop(restart=True)
            return
        profiles = {pid: self.profile_by_id[pid] for pid in effective}
        selective = None
        if self.selective:
            try:
                selective = SelectivePlan.compile(profiles.values(), load_app_settings(PATHS))
            except ValueError as exc:
                self.toast(str(exc), "err")
                return
        tun = self.selective or any(needs_tun(p) for p in profiles.values())
        elevate = tun and not is_admin()
        if elevate:
            self.log("[FLY] TUN 需要 UAC，仅授权给已验证的 mihomo.exe。")
        self.show_page("home")
        self._active_rules = self._rule_state()
        self.status_var.set("启动中...")
        self.start_btn.configure(state="disabled")
        self._session = RoutingSession(PATHS, self.core, self.sysproxy, self.log, self._session_event, selective=selective)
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
            self.client_status.set("")
            self._update_launch_hint()
            self.speed_chart.idle()
            self.speeds.set("")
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
        elif event == "paused":
            self.status_var.set("无可用节点 · 正在重试")
            self.client_status.set("")
            self.node_var.set("已暂停")
            self.delay_var.set("-")
        elif event == "node":
            if session.selective is not None:
                if "重试" in self.status_var.get() and session.selective.spotify:
                    self.client_status.set("Spotify 客户端 · 已恢复测速")
                self.status_var.set("分流运行中")
            name, delay = data
            self.node_var.set(name)
            self.delay_var.set(f"{delay} ms" if delay is not None else "unknown")
        elif event == "running":
            self.status_var.set("分流运行中" if session.selective else f"加速中（{data} 项）")
            self.start_btn.configure(state="normal")
            self._update_launch_hint()
            if session.selective and session.selective.spotify:
                self.client_status.set("Spotify 客户端 · 等待节点回包")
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
        self.root.after_cancel(self._log_job)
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
