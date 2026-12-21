"""Settings and local profile editors."""

import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import win_tray
from .config import (
    _valid_http_url,
    ensure_private_files,
    list_routing_profiles,
    load_app_settings,
    load_custom_profiles,
    load_node_source,
    needs_tun,
    profile_from_url,
    profile_has_effect,
    save_custom_profiles,
    save_json,
    update_app_settings,
    validate_profile,
)
from .ui_theme import C, FONTS, autohide, style_toplevel, toast


def _size_dialog(dialog, master, width, height):
    """Keep dialogs usable with a narrow app window or a small display."""
    available = master.winfo_width()
    if available > 1:
        width = min(width, available)
    width = max(390, min(width, dialog.winfo_screenwidth() - 32))
    height = max(420, min(height, dialog.winfo_screenheight() - 96))
    dialog.geometry(f"{width}x{height}")
    dialog.minsize(390, 420)


class _ScrollingRows(ttk.Frame):
    """Vertical scrolling for a form, including keyboard focus and wheel input."""

    def __init__(self, master):
        super().__init__(master)
        ttk.Style(self).configure("Preferences.TFrame", background=C["card"])
        self.canvas = tk.Canvas(self, bg=C["card"], bd=0, highlightthickness=0, width=1, height=1)
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.configure(yscrollcommand=autohide(scroll, side="right", fill="y", before=self.canvas))
        self.rows = ttk.Frame(self.canvas, style="Preferences.TFrame")
        window = self.canvas.create_window(0, 0, window=self.rows, anchor="nw")
        self.rows.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self._bind(self.canvas)
        self._bind(self.rows)

    def bind_fields(self, parent=None):
        for widget in (parent or self.rows).winfo_children():
            self._bind(widget)
            self.bind_fields(widget)

    def _bind(self, widget):
        widget.bind("<FocusIn>", self._show_field)
        widget.bind("<MouseWheel>", lambda e: self._wheel(-1 if e.delta > 0 else 1))
        widget.bind("<Button-4>", lambda e: self._wheel(-1))
        widget.bind("<Button-5>", lambda e: self._wheel(1))

    def _show_field(self, event):
        top = event.widget.winfo_rooty() - self.rows.winfo_rooty()
        first = self.canvas.canvasy(0)
        if top < first or top + event.widget.winfo_height() > first + self.canvas.winfo_height():
            self.canvas.yview_moveto(max(0, top - 6) / max(1, self.rows.winfo_height()))

    def _wheel(self, step):
        if self.rows.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(step, "units")
        return "break"


class SettingsWindow(tk.Toplevel):
    """Standalone host for callers that don't have an in-window settings page."""

    def __init__(self, master, paths, profiles, on_saved):
        super().__init__(master)
        self.title("FLY · 设置")
        _size_dialog(self, master, 920, 500)
        style_toplevel(self)

        def saved():
            on_saved()
            toast(master, "设置已保存。", "ok")
            self.destroy()

        self.panel = SettingsPanel(self, paths, profiles, saved, self.destroy)
        self.panel.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Control-s>", lambda e: self.panel.save())


class _Category(tk.Canvas):
    """Keyboard-accessible sidebar choice with font-independent line icons."""

    def __init__(self, master, label, icon, command):
        super().__init__(master, width=176, height=54, bg=C["bg"], bd=0,
                         highlightthickness=0, takefocus=True, cursor="hand2")
        self.label, self.icon = label, icon
        self.compact = False
        self.selected = self.hover = False
        self.bind("<Button-1>", lambda e: command())
        self.bind("<Return>", lambda e: command())
        self.bind("<space>", lambda e: command())
        self.bind("<Enter>", lambda e: self.paint(True))
        self.bind("<Leave>", lambda e: self.paint(False))
        for event in ("<FocusIn>", "<FocusOut>", "<Configure>"):
            self.bind(event, lambda e: self.paint(self.hover))

    def paint(self, hover):
        self.hover = hover
        self.delete("all")
        fg = C["accent"] if self.selected or hover else C["text"]
        self.configure(bg=C["card"] if self.selected else C["nav_hi"] if hover else C["bg"])
        width, height = self.winfo_width(), self.winfo_height()
        if self.focus_get() is self:
            self.create_rectangle(2, 2, width - 3, height - 3, outline=fg, dash=(2, 3))
        if self.compact:
            self.create_text(width / 2, height / 2 - 1, text=self.label, fill=fg,
                             font=FONTS["ui_b" if self.selected else "ui"])
            if self.selected:
                self.create_line(width / 2 - 16, height - 2, width / 2 + 16, height - 2,
                                 fill=fg, width=3, capstyle="round")
            return
        if self.selected:
            self.create_rectangle(0, 10, 4, 44, fill=fg, outline="")
        if self.icon == "network":
            self.create_oval(21, 18, 39, 36, outline=fg, width=2)
            self.create_oval(26, 18, 34, 36, outline=fg)
            self.create_line(21, 27, 39, 27, fill=fg)
        elif self.icon == "apps":
            for x in (22, 32):
                for y in (19, 29):
                    self.create_rectangle(x, y, x + 6, y + 6, outline=fg, width=2)
        else:
            for x, y in ((25, 20), (34, 27), (28, 34)):
                self.create_line(21, y, 39, y, fill=fg, width=2)
                self.create_oval(x - 2, y - 2, x + 2, y + 2, outline=fg, fill=fg)
        self.create_text(54, 27, text=self.label, anchor="w", fill=fg,
                         font=FONTS["ui_b" if self.selected else "ui"])


class SettingsPanel(ttk.Frame):
    def __init__(self, master, paths, profiles, on_saved, on_cancel):
        super().__init__(master)
        self.paths = paths
        ensure_private_files(self.paths)
        src = load_node_source(self.paths)
        app = load_app_settings(self.paths)
        self.on_saved = on_saved
        self.mode = tk.StringVar(value=src.get("mode", "file"))
        self._sub_urls = list(src.get("subscription_urls", []))
        self.timeout = tk.StringVar(value=str(app.get("latency_timeout_ms", 5000)))
        self.sticky = tk.StringVar(value=str(app.get("sticky_max_delay_ms", 1000)))
        self.close_to_tray = tk.BooleanVar(value=bool(app.get("close_to_tray", True)))
        self.tun_profiles = [r for r in profiles if needs_tun(r)]
        exes = app.get("game_exes", {})
        self.exe_vars = {r["id"]: tk.StringVar(value=str(exes.get(r["id"], ""))) for r in self.tun_profiles}

        style = ttk.Style(self)
        style.configure("Browse.TButton", background=C["bg"], foreground=C["accent"])
        style.configure("Preferences.TFrame", background=C["card"])
        style.configure("Preferences.TLabel", background=C["card"])
        style.configure("Preferences.TRadiobutton", background=C["card"])
        style.map("Preferences.TRadiobutton", background=[("active", C["card"])])
        style.configure("Preferences.TCheckbutton", background=C["card"])
        style.map("Preferences.TCheckbutton", background=[("active", C["card"])])

        self.sidebar = ttk.Frame(self)
        self.sidebar.pack(side="left", fill="y")
        body = ttk.Frame(self, style="Preferences.TFrame")
        body.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(body, style="Preferences.TFrame")
        self.compact = None
        self.exe_labels = []
        self.categories = {}
        self.source_tab = self._category("节点来源", "network")
        self._source_controls()
        if self.tun_profiles:
            self.exe_tab = self._category("应用进程", "apps")
            self._exe_controls()
        self.options_tab = self._category("连接与偏好", "options")
        self._option_controls()
        self._select(self.source_tab)

        footer = self.footer = ttk.Frame(body, style="Preferences.TFrame", padding=(26, 12))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="保存设置", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(footer, text="取消", style="Browse.TButton", command=on_cancel).pack(side="right", padx=(0, 10))
        self.hint = ttk.Label(footer, style="Preferences.TLabel", foreground=C["subtext"], font=FONTS["small"])
        self.hint.pack(side="left")
        self.divider = tk.Frame(body, height=1, bg=C["border"])
        self.divider.pack(side="bottom", fill="x", padx=26)
        self.content.pack(fill="both", expand=True)
        self.bind("<Configure>", self._resize)

    def _resize(self, event):
        compact = event.width < 790
        if self.compact == compact:
            return
        self.compact = compact
        pad = 14 if compact else 26
        self.sidebar.pack_configure(side="top" if compact else "left", fill="x" if compact else "y")
        for frame, item in self.categories.items():
            frame.configure(padding=(pad, 12 if compact else 18, pad, 10))
            item.compact = compact
            item.configure(width=1 if compact else 176, height=42 if compact else 54)
            item.pack_configure(side="left" if compact else "top", expand=compact, fill="x")
        self.footer.configure(padding=(pad, 9 if compact else 12))
        self.divider.pack_configure(padx=pad)
        self.hint.configure(text="下次连接生效" if compact else "节点和进程设置将在下次连接时生效。")
        for label in self.exe_labels:
            label.configure(wraplength=115 if compact else 216)
        if self.exe_labels:
            self.spotify_hint.configure(wraplength=342 if compact else 560)
        self.watch_hint.configure(wraplength=342 if compact else 530)
        for label in self.timing_hints:
            label.configure(wraplength=112 if compact else 240)

    def _category(self, name, icon):
        frame = ttk.Frame(self.content, padding=(26, 18, 26, 12), style="Preferences.TFrame")
        item = _Category(self.sidebar, name, icon, lambda: self._select(frame, focus=True))
        item.pack(fill="x")
        self.categories[frame] = item
        for key, step in (("<Up>", -1), ("<Down>", 1), ("<Left>", -1), ("<Right>", 1)):
            item.bind(key, lambda event, delta=step: self._step(frame, delta))
        return frame

    def _step(self, current, delta):
        pages = list(self.categories)
        self._select(pages[(pages.index(current) + delta) % len(pages)], focus=True)

    def _select(self, page, focus=False):
        for frame, item in self.categories.items():
            item.selected = frame is page
            item.paint(item.hover)
            if frame is not page:
                frame.pack_forget()
        page.pack(fill="both", expand=True)
        if focus:
            self.categories[page].focus_set()

    @staticmethod
    def _label(parent, text, heading=False, **kwargs):
        return ttk.Label(parent, text=text, style="Preferences.TLabel",
                         font=FONTS["h3" if heading else "ui"],
                         foreground=C["text" if heading else "subtext"], **kwargs)

    def _source_controls(self):
        tab = self.source_tab
        self._label(tab, "选择节点来源", heading=True).pack(anchor="w")
        top = ttk.Frame(tab, style="Preferences.TFrame")
        top.pack(fill="x", pady=(8, 0))
        ttk.Radiobutton(top, text=r"本地文件   private\nodes.yaml", style="Preferences.TRadiobutton",
                        variable=self.mode, value="file").pack(side="left")
        ttk.Button(top, text="打开文件", style="Browse.TButton", command=self._open_nodes).pack(side="right")
        tk.Frame(tab, height=1, bg=C["border"]).pack(fill="x", pady=10)
        ttk.Radiobutton(tab, text="Clash / Mihomo 订阅", style="Preferences.TRadiobutton",
                        variable=self.mode, value="subscription").pack(anchor="w")
        self._label(tab, "每行粘贴一个订阅链接，多个订阅将合并使用。").pack(anchor="w", pady=(5, 10))
        self._label(tab, "订阅凭据保存在本机 private 目录，请勿分享。").pack(
            side="bottom", anchor="w", pady=(10, 0))
        area = ttk.Frame(tab, style="Preferences.TFrame")
        area.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(area, orient="vertical")
        self.sub_text = tk.Text(
            area, height=4, width=1, wrap="char", font=FONTS["mono"], relief="flat",
            bd=0, bg=C["card"], fg=C["text"], insertbackground=C["text"],
            highlightthickness=1, highlightbackground=C["border"], highlightcolor=C["accent"],
            padx=10, pady=8, undo=True,
        )
        self.sub_text.pack(fill="both", expand=True)
        scrollbar.configure(command=self.sub_text.yview)
        self.sub_text.configure(yscrollcommand=autohide(scrollbar, side="right", fill="y", before=self.sub_text))
        self.sub_text.insert("1.0", "\n".join(self._sub_urls))
        self.sub_text.edit_reset()
        self.sub_text.edit_modified(False)
        self.sub_text.bind("<<Modified>>", self._edited_urls)
        self.sub_text.bind("<Tab>", self._leave_urls)
        self.sub_text.bind("<Shift-Tab>", self._leave_urls)

    def _leave_urls(self, event):
        target = self.sub_text.tk_focusPrev() if event.state & 1 else self.sub_text.tk_focusNext()
        target.focus_set()
        return "break"

    def _edited_urls(self, _event):
        if self.sub_text.edit_modified():
            if self.sub_text.get("1.0", "end-1c").strip():
                self.mode.set("subscription")
            self.sub_text.edit_modified(False)

    def _open_nodes(self):
        try:
            os.startfile(str(self.paths.nodes_yaml))
        except (AttributeError, OSError):
            toast(self, r"请用文本编辑器打开 private\nodes.yaml。", "warn")

    def _exe_controls(self):
        tab = self.exe_tab
        self._label(tab, "附加进程（可选）", heading=True).pack(anchor="w")
        self._label(tab, "留空沿用内置规则。添加 EXE 不会启动应用。").pack(anchor="w", pady=(4, 8))
        self.spotify_hint = self._label(tab, "按需分流时，Spotify 只匹配 Spotify.exe。为它添加的进程仅在兼容模式下生效。")
        self.spotify_hint.pack(side="bottom", anchor="w", pady=(6, 0))
        scroller = _ScrollingRows(tab)
        scroller.pack(fill="both", expand=True)
        fields = scroller.rows
        fields.columnconfigure(1, weight=1)

        self.exe_entries = {}
        for row, profile in enumerate(self.tun_profiles):
            pid = profile["id"]
            name = self._label(fields, profile["name"], wraplength=216)
            self.exe_labels.append(name)
            name.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=2)
            entry = ttk.Entry(fields, width=12, textvariable=self.exe_vars[pid])
            self.exe_entries[pid] = entry
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            browse = ttk.Button(fields, text="浏览…", style="Browse.TButton", width=6,
                                command=lambda pid=pid: self.browse(pid))
            browse.grid(row=row, column=2, padx=(10, 0), pady=2)
        scroller.bind_fields()

    def _option_controls(self):
        scroller = _ScrollingRows(self.options_tab)
        scroller.pack(fill="both", expand=True)
        tab = scroller.rows
        self._label(tab, "日本节点自动选择", heading=True).pack(anchor="w")
        self.watch_hint = self._label(
            tab, "按需分流优先选择延迟最低的可用日本节点。\n每 60 秒复测当前和部分备选节点，连接异常或备选明显更快时自动切换。")
        self.watch_hint.pack(anchor="w", pady=(6, 10))
        form = ttk.Frame(tab, style="Preferences.TFrame")
        form.pack(fill="x")
        self.timing_entries = []
        self.timing_hints = []
        for row, (text, variable, low, high, note) in enumerate((
            ("测速超时", self.timeout, 1000, 30000, "1,000 – 30,000"),
            ("沿用上次节点", self.sticky, 100, 60000, "兼容模式上限"),
        )):
            self._label(form, text).grid(row=row, column=0, sticky="w", pady=7)
            entry = ttk.Entry(form, textvariable=variable, width=8)
            entry.grid(row=row, column=1, padx=10)
            self.timing_entries.append((entry, text, low, high))
            self._label(form, "ms").grid(row=row, column=2, padx=(0, 14))
            hint = self._label(form, note)
            hint.grid(row=row, column=3, sticky="w")
            self.timing_hints.append(hint)
        if win_tray.available():
            tk.Frame(tab, height=1, bg=C["border"]).pack(fill="x", pady=12)
            self._label(tab, "系统托盘", heading=True).pack(anchor="w")
            ttk.Checkbutton(tab, variable=self.close_to_tray, style="Preferences.TCheckbutton",
                            text="关闭或最小化窗口时收进系统托盘").pack(anchor="w", pady=(10, 5))
            self._label(tab, "右键点击托盘图标，选择「退出 FLY」。").pack(anchor="w")
        scroller.bind_fields()

    def browse(self, pid):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Windows 可执行文件", "*.exe"), ("所有文件", "*.*")])
        if p:
            self.exe_vars[pid].set(p)

    def save(self):
        timings = []
        for entry, label, low, high in self.timing_entries:
            try:
                value = int(entry.get().strip())
                if not low <= value <= high:
                    raise ValueError
            except ValueError:
                self._select(self.options_tab)
                entry.focus_set()
                entry.selection_range(0, "end")
                toast(self, f"请将{label}设为 {low}–{high} ms。", "err")
                return
            timings.append(value)
        timeout, sticky = timings
        urls = [u.strip() for u in self.sub_text.get("1.0", "end").splitlines() if u.strip()]
        if self.mode.get() == "subscription" and (not urls or not all(map(_valid_http_url, urls))):
            self._select(self.source_tab)
            self.sub_text.focus_set()
            toast(self, "请填写有效的 HTTP 或 HTTPS 订阅链接，每行一个。", "err")
            return
        values = {}
        for pid, var in self.exe_vars.items():
            value = var.get().strip()
            name = Path(value).name if value else ""
            if any(ch in name for ch in (",", "#", "\n", "\r")):
                self._select(self.exe_tab)
                self.exe_entries[pid].focus_set()
                toast(self, f"可执行文件名含分流规则不允许的字符：{name}", "err")
                return
            values[pid] = value
        save_json(
            self.paths.node_source,
            {"mode": self.mode.get(), "subscription_urls": urls, "subscription_url": urls[0] if urls else ""},
        )

        def mutate(app):
            exes = dict(app.get("game_exes", {}))
            exes.update(values)
            app["game_exes"] = exes
            app["latency_timeout_ms"] = timeout
            app["sticky_max_delay_ms"] = sticky
            app["close_to_tray"] = bool(self.close_to_tray.get())

        update_app_settings(self.paths, mutator=mutate)
        self.on_saved()


class CustomSitesWindow(tk.Toplevel):
    def __init__(self, master, paths, on_saved):
        super().__init__(master)
        self.paths = paths
        self.title("FLY · 自定义网站")
        _size_dialog(self, master, 640, 520)
        style_toplevel(self)
        self.on_saved = on_saved

        f = ttk.Frame(self, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="添加要加速的网站", font=FONTS["h3"]).pack(anchor="w")
        ttk.Label(f, text="输入网址或域名，自动创建本地分流规则。", foreground=C["subtext"]).pack(
            anchor="w", pady=(4, 12))

        form = ttk.Frame(f)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="网址").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.url_var = tk.StringVar()
        url = ttk.Entry(form, textvariable=self.url_var, width=10)
        url.grid(row=0, column=1, columnspan=2, sticky="ew")
        ttk.Label(form, text="名称（可选）").grid(row=1, column=0, sticky="w", padx=(0, 10))
        self.name_var = tk.StringVar()
        name = ttk.Entry(form, textvariable=self.name_var, width=10)
        name.grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=(8, 0))
        ttk.Button(form, text="添加", style="Accent.TButton", width=6,
                   command=self.add_site).grid(row=1, column=2, pady=(8, 0))
        for entry in (url, name):
            entry.bind("<Return>", lambda event: self.add_site())
        url.focus_set()

        bottom = ttk.Frame(f)
        bottom.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(bottom, text="编辑 JSON", width=10, command=self.open_json_editor).pack(side="right")
        ttk.Label(bottom, text="规则仅保存在本机。", foreground=C["subtext"]).pack(side="left")
        ttk.Label(f, text="我的加速网站", font=FONTS["ui_b"]).pack(anchor="w", pady=(16, 8))
        self.sites = _ScrollingRows(f)
        self.sites.pack(fill="both", expand=True)
        self.listf = self.sites.rows
        self.refresh_list()

    def refresh_list(self):
        for child in self.listf.winfo_children():
            child.destroy()
        self.customs = load_custom_profiles(self.paths)
        if not self.customs:
            ttk.Label(self.listf, text="尚未添加网站", background=C["card"],
                      foreground=C["subtext"]).pack(padx=12, pady=16)
        for p in self.customs:
            row = ttk.Frame(self.listf, style="Preferences.TFrame", padding=(12, 8))
            row.pack(fill="x")
            ttk.Button(
                row,
                text="删除",
                width=6,
                command=lambda pid=p["id"], name=p["name"]: self.remove_site(pid, name),
            ).pack(side="right")
            ttk.Label(row, text=p["name"], background=C["card"], font=FONTS["ui_b"]).pack(
                fill="x", padx=(0, 10))
            targets = p.get("domains") or p.get("processes") or [p["id"]]
            ttk.Label(row, text=" / ".join(targets[:3]), background=C["card"],
                      foreground=C["subtext"], font=FONTS["small"]).pack(fill="x", padx=(0, 10))
            tk.Frame(self.listf, height=1, bg=C["border"]).pack(fill="x", padx=12)
        self.sites.bind_fields()

    def add_site(self):
        try:
            profile = profile_from_url(self.url_var.get(), self.name_var.get())
        except Exception as e:
            toast(self, str(e), "err")
            return
        existing = load_custom_profiles(self.paths)
        taken = {p["id"] for p in list_routing_profiles(self.paths)}
        pid = profile["id"]
        n = 2
        while profile["id"] in taken:
            profile["id"] = f"{pid}-{n}"
            n += 1
        cleaned = [{k: v for k, v in p.items() if k not in ("source", "invalid_values")} for p in existing]
        cleaned.append(profile)
        save_custom_profiles(self.paths, cleaned)
        self.url_var.set("")
        self.name_var.set("")
        self.refresh_list()
        self.on_saved(profile["id"])
        toast(self, f"已添加「{profile['name']}」，并在主界面自动勾选。", "ok")

    def remove_site(self, pid, name):
        if not messagebox.askyesno("FLY", f"删除「{name}」？", parent=self):
            return
        cleaned = [
            {k: v for k, v in p.items() if k not in ("source", "invalid_values")}
            for p in load_custom_profiles(self.paths)
            if p["id"] != pid
        ]
        save_custom_profiles(self.paths, cleaned)
        self.refresh_list()
        self.on_saved()

    def open_json_editor(self):
        CustomProfilesWindow(self, self.paths, self._json_saved)

    def _json_saved(self):
        self.refresh_list()
        self.on_saved()


class CustomProfilesWindow(tk.Toplevel):
    TEMPLATE = {
        "profiles": [
            {
                "id": "my-jp-service",
                "name": "My JP Service",
                "category": "Custom",
                "launch_mode": "browser",
                "domains": ["example.jp"],
                "keywords": [],
                "ip_cidrs": [],
                "processes": [],
                "ports": [],
                "latency_test_urls": ["https://example.jp/"],
            }
        ]
    }

    def __init__(self, master, paths, on_saved):
        super().__init__(master)
        self.paths = paths
        self.title("FLY · 本地自定义配置")
        _size_dialog(self, master, 780, 650)
        style_toplevel(self)
        self.on_saved = on_saved
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="本地 JSON 配置编辑器", font=FONTS["h3"]).pack(anchor="w")
        note = ttk.Label(f, foreground=C["subtext"], wraplength=340,
                         text="保存在 private\\custom_profiles.json。\n兼容模式下，端口规则对所有应用生效，请谨慎填写。")
        note.pack(fill="x", pady=(4, 8))
        f.bind("<Configure>", lambda e: note.configure(wraplength=max(200, e.width - 32)))
        row = ttk.Frame(f)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(row, text="保存本地配置", style="Accent.TButton", command=self.save).pack(side="right")
        view = ttk.Frame(f)
        view.pack(fill="both", expand=True)
        view.columnconfigure(0, weight=1)
        view.rowconfigure(0, weight=1)
        self.text = tk.Text(
            view,
            width=1,
            height=1,
            wrap="none",
            font=FONTS["mono"],
            relief="flat",
            bd=0,
            bg=C["card"],
            highlightthickness=1,
            highlightbackground=C["border"],
            highlightcolor=C["accent"],
            padx=10,
            pady=8,
        )
        self.text.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(view, orient="vertical", command=self.text.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(view, orient="horizontal", command=self.text.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        current = {
            "profiles": [
                {k: v for k, v in p.items() if k not in ("source", "invalid_values")}
                for p in load_custom_profiles(self.paths)
            ]
        }
        if not current["profiles"]:
            current = self.TEMPLATE
        self.text.insert("1.0", json.dumps(current, ensure_ascii=False, indent=2))

    def save(self):
        try:
            data = json.loads(self.text.get("1.0", "end"))
            if not isinstance(data, dict) or not isinstance(data.get("profiles"), list):
                raise ValueError("顶层必须包含 profiles 数组。")
            ids = set()
            problems = []
            reserved = {p["id"] for p in list_routing_profiles(self.paths) if p.get("source") == "builtin"}
            for p in data["profiles"]:
                if not isinstance(p, dict):
                    raise ValueError("每个配置必须是对象。")
                pid = str(p.get("id", "")).strip()
                name = str(p.get("name", "")).strip()
                if not pid or not name:
                    raise ValueError("每个配置都需要 id 和 name。")
                if pid in reserved:
                    raise ValueError(f"配置 id 与内置配置冲突：{pid}")
                if pid in ids:
                    raise ValueError(f"配置 id 重复：{pid}")
                if "sort" in p:
                    try:
                        int(p["sort"])
                    except (TypeError, ValueError):
                        raise ValueError(f"配置 {pid} 的 sort 必须是整数。")
                if not profile_has_effect(p):
                    raise ValueError(
                        f"配置 {pid} 不含任何 domains/keywords/ip_cidrs/ports/processes/full_browser 规则。"
                    )
                ids.add(pid)
                problems += [f"{pid}: {x}" for x in validate_profile(p)]
            if problems:
                raise ValueError("以下字段不合法：\n" + "\n".join(problems[:10]))
            save_custom_profiles(self.paths, data["profiles"])
        except Exception as e:
            toast(self, str(e), "err", "配置 JSON 无效")
            return
        self.on_saved()
        toast(self.master, "自定义配置已保存到本机。", "ok")
        self.destroy()
