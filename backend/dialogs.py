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
from .ui_theme import C, FONTS, style_toplevel, toast


class SettingsWindow(tk.Toplevel):
    def __init__(self, master, paths, profiles, on_saved):
        super().__init__(master)
        self.paths = paths
        self.title("FLY · 设置")
        self.geometry("680x560")
        self.minsize(600, 524)
        style_toplevel(self)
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
        style.configure("Settings.TNotebook", background=C["bg"], borderwidth=0)
        style.configure("Settings.TNotebook.Tab", font=FONTS["ui_b"], padding=(16, 9),
                        background=C["bg"], foreground=C["subtext"], borderwidth=0)
        style.map("Settings.TNotebook.Tab",
                  padding=[("selected", (16, 9)), ("!selected", (16, 9))],
                  background=[("selected", C["accent_bg"]), ("active", C["card_alt"])],
                  foreground=[("selected", C["accent"]), ("active", C["text"])])
        style.configure("Browse.TButton", background=C["card_alt"], foreground=C["accent"])
        style.configure("Preferences.TFrame", background=C["card"])
        style.configure("Preferences.TLabel", background=C["card"])
        style.configure("Preferences.TRadiobutton", background=C["card"])
        style.map("Preferences.TRadiobutton", background=[("active", C["card"])])
        style.configure("Preferences.TCheckbutton", background=C["card"])
        style.map("Preferences.TCheckbutton", background=[("active", C["card"])])

        body = ttk.Frame(self, padding=(20, 18))
        body.pack(fill="both", expand=True)
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(16, 0))
        ttk.Button(footer, text="保存设置", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(footer, text="取消", command=self.destroy).pack(side="right", padx=(0, 10))
        ttk.Label(footer, text="节点和进程设置将在下次连接时生效。", foreground=C["subtext"],
                  font=FONTS["small"]).pack(side="left")

        self.tabs = ttk.Notebook(body, style="Settings.TNotebook")
        self.tabs.pack(fill="both", expand=True)
        self.source_tab = self._tab("节点来源")
        self._source_controls()
        if self.tun_profiles:
            self.exe_tab = self._tab("应用进程")
            self._exe_controls()
        self.options_tab = self._tab("连接与偏好")
        self._option_controls()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Control-s>", lambda e: self.save())

    def _tab(self, name):
        frame = ttk.Frame(self.tabs, padding=20, style="Preferences.TFrame")
        self.tabs.add(frame, text=name)
        return frame

    @staticmethod
    def _label(parent, text, heading=False, **kwargs):
        return ttk.Label(parent, text=text, style="Preferences.TLabel",
                         font=FONTS["h3" if heading else "ui"],
                         foreground=C["text" if heading else "subtext"], **kwargs)

    def _source_controls(self):
        tab = self.source_tab
        self._label(tab, "选择节点来源", heading=True).pack(anchor="w")
        top = ttk.Frame(tab, style="Preferences.TFrame")
        top.pack(fill="x", pady=(12, 0))
        ttk.Radiobutton(top, text=r"本地文件   private\nodes.yaml", style="Preferences.TRadiobutton",
                        variable=self.mode, value="file").pack(side="left")
        ttk.Button(top, text="打开文件", style="Browse.TButton", command=self._open_nodes).pack(side="right")
        tk.Frame(tab, height=1, bg=C["border"]).pack(fill="x", pady=14)
        ttk.Radiobutton(tab, text="Clash / Mihomo 订阅", style="Preferences.TRadiobutton",
                        variable=self.mode, value="subscription").pack(anchor="w")
        self._label(tab, "每行粘贴一个订阅链接，多个订阅将合并使用。").pack(anchor="w", pady=(5, 10))
        self._label(tab, "订阅凭据保存在本机 private 目录，请勿分享。").pack(
            side="bottom", anchor="w", pady=(10, 0))
        area = ttk.Frame(tab, style="Preferences.TFrame")
        area.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(area, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.sub_text = tk.Text(
            area, height=4, width=1, wrap="char", font=FONTS["mono"], relief="flat",
            bd=0, bg=C["card"], fg=C["text"], insertbackground=C["text"],
            highlightthickness=1, highlightbackground=C["border"], highlightcolor=C["accent"],
            padx=10, pady=8, undo=True, yscrollcommand=scrollbar.set,
        )
        self.sub_text.pack(fill="both", expand=True)
        scrollbar.configure(command=self.sub_text.yview)
        self.sub_text.insert("1.0", "\n".join(self._sub_urls))
        self.sub_text.edit_reset()
        self.sub_text.edit_modified(False)
        self.sub_text.bind("<<Modified>>", self._edited_urls)
        self.sub_text.bind("<Tab>", lambda e: self._leave_urls())

    def _leave_urls(self):
        self.sub_text.tk_focusNext().focus_set()
        return "break"

    def _edited_urls(self, _event):
        if self.sub_text.edit_modified():
            if self.sub_text.get("1.0", "end-1c").strip():
                self.mode.set("subscription")
            self.sub_text.edit_modified(False)

    def _open_nodes(self):
        try:
            os.startfile(str(self.paths.nodes_yaml))
        except OSError:
            toast(self, r"请用文本编辑器打开 private\nodes.yaml。", "warn")

    def _exe_controls(self):
        tab = self.exe_tab
        self._label(tab, "附加进程（可选）", heading=True).pack(anchor="w")
        self._label(tab, "留空使用内置规则。添加 EXE 只匹配进程名，不会启动应用。").pack(anchor="w", pady=(6, 12))
        self._label(tab, "按需分流只匹配 Spotify.exe。为 Spotify 添加的进程仅在兼容模式生效。",
                    wraplength=490).pack(side="bottom", anchor="w", pady=(12, 0))
        scroll = ttk.Scrollbar(tab, orient="vertical")
        canvas = tk.Canvas(tab, bg=C["card"], bd=0, highlightthickness=0, width=1, height=1,
                           yscrollcommand=scroll.set)
        scroll.configure(command=canvas.yview)
        scroll.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        fields = ttk.Frame(canvas, style="Preferences.TFrame")
        window = canvas.create_window(0, 0, window=fields, anchor="nw")
        fields.columnconfigure(1, weight=1)
        fields.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        def show_row(event):
            top = event.widget.winfo_y()
            bottom = top + event.widget.winfo_height()
            first = canvas.canvasy(0)
            if top < first or bottom > first + canvas.winfo_height():
                canvas.yview_moveto(max(0, top - 6) / max(1, fields.winfo_height()))

        def wheel(event):
            if fields.winfo_height() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        for row, profile in enumerate(self.tun_profiles):
            pid = profile["id"]
            name = self._label(fields, profile["name"], wraplength=160)
            name.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=2)
            entry = ttk.Entry(fields, width=12, textvariable=self.exe_vars[pid])
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            browse = ttk.Button(fields, text="浏览…", style="Browse.TButton", width=6,
                                command=lambda pid=pid: self.browse(pid))
            browse.grid(row=row, column=2, padx=10, pady=2)
            entry.bind("<FocusIn>", show_row)
            browse.bind("<FocusIn>", show_row)
            for widget in (entry, name, browse):
                widget.bind("<MouseWheel>", wheel)
        fields.bind("<MouseWheel>", wheel)
        canvas.bind("<MouseWheel>", wheel)

    def _option_controls(self):
        tab = self.options_tab
        self._label(tab, "日本节点自动选择", heading=True).pack(anchor="w")
        self._label(tab, "按需分流启动时选择测速通过且延迟最低的日本节点。每 60 秒复测当前节点和部分备选节点，连接异常或备选明显更快时自动切换。",
                    wraplength=480).pack(anchor="w", pady=(8, 12))
        form = ttk.Frame(tab, style="Preferences.TFrame")
        form.pack(fill="x")
        for row, (text, variable, note) in enumerate((
            ("测速超时", self.timeout, "1,000 至 30,000 毫秒"),
            ("沿用上次节点", self.sticky, "仅兼容模式，延迟不高于此值时沿用"),
        )):
            self._label(form, text).grid(row=row, column=0, sticky="w", pady=7)
            ttk.Entry(form, textvariable=variable, width=8).grid(row=row, column=1, padx=10)
            self._label(form, "ms").grid(row=row, column=2, padx=(0, 14))
            self._label(form, note, wraplength=240).grid(row=row, column=3, sticky="w")
        if win_tray.available():
            tk.Frame(tab, height=1, bg=C["border"]).pack(fill="x", pady=18)
            self._label(tab, "系统托盘", heading=True).pack(anchor="w")
            ttk.Checkbutton(tab, variable=self.close_to_tray, style="Preferences.TCheckbutton",
                            text="关闭或最小化窗口时收进系统托盘").pack(anchor="w", pady=(10, 5))
            self._label(tab, "右键点击托盘图标，选择「退出 FLY」即可完全退出。").pack(anchor="w")

    def browse(self, pid):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Windows 可执行文件", "*.exe"), ("所有文件", "*.*")])
        if p:
            self.exe_vars[pid].set(p)

    def save(self):
        try:
            timeout = int(self.timeout.get().strip())
            sticky = int(self.sticky.get().strip())
            if not 1000 <= timeout <= 30000 or not 100 <= sticky <= 60000:
                raise ValueError
        except ValueError:
            self.tabs.select(self.options_tab)
            toast(self, "请设置测速超时为 1000–30000 ms，沿用阈值为 100–60000 ms。", "err")
            return
        urls = [u.strip() for u in self.sub_text.get("1.0", "end").splitlines() if u.strip()]
        if self.mode.get() == "subscription" and (not urls or not all(map(_valid_http_url, urls))):
            self.tabs.select(self.source_tab)
            self.sub_text.focus_set()
            toast(self, "请填写有效的 HTTP 或 HTTPS 订阅链接，每行一个。", "err")
            return
        values = {}
        for pid, var in self.exe_vars.items():
            value = var.get().strip()
            name = Path(value).name if value else ""
            if any(ch in name for ch in (",", "#", "\n", "\r")):
                self.tabs.select(self.exe_tab)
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
        toast(self.master, "设置已保存。", "ok")
        self.destroy()


class CustomSitesWindow(tk.Toplevel):
    def __init__(self, master, paths, on_saved):
        super().__init__(master)
        self.paths = paths
        self.title("FLY - 添加/管理加速网站")
        self.geometry("640x520")
        style_toplevel(self)
        self.on_saved = on_saved

        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="添加要加速的网站", font=FONTS["h3"]).pack(anchor="w")
        ttk.Label(
            f,
            text="粘贴网址（或直接填域名），自动生成分流配置并出现在主界面列表；只保存在本机，不会上传。",
            wraplength=600,
        ).pack(anchor="w", pady=(4, 8))

        form = ttk.Frame(f)
        form.pack(fill="x")
        ttk.Label(form, text="网址").pack(side="left")
        self.url_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.url_var).pack(side="left", fill="x", expand=True, padx=(8, 12))
        ttk.Label(form, text="名称(可选)").pack(side="left")
        self.name_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.name_var, width=16).pack(side="left", padx=(8, 12))
        ttk.Button(form, text="添加", style="Accent.TButton", command=self.add_site).pack(side="left")

        ttk.Label(f, text="我的加速网站：", font=FONTS["ui_b"]).pack(anchor="w", pady=(14, 4))
        self.listf = ttk.Frame(f)
        self.listf.pack(fill="both", expand=True)
        self.refresh_list()

        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(10, 0))
        ttk.Label(bottom, text="站点由第三方运营，请遵守所在地法律与站点条款。", foreground="#888").pack(
            side="left"
        )
        ttk.Button(bottom, text="高级编辑 (JSON)...", command=self.open_json_editor).pack(side="right")

    def refresh_list(self):
        for child in self.listf.winfo_children():
            child.destroy()
        self.customs = load_custom_profiles(self.paths)
        if not self.customs:
            ttk.Label(self.listf, text="（还没有添加过网站）", foreground="#888").pack(anchor="w")
        for p in self.customs:
            row = ttk.Frame(self.listf)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=p["name"], width=24).pack(side="left")
            ttk.Label(row, text=" / ".join(p.get("domains", [])[:3]), foreground="#888").pack(
                side="left", padx=(6, 0)
            )
            ttk.Button(
                row,
                text="删除",
                width=6,
                command=lambda pid=p["id"], name=p["name"]: self.remove_site(pid, name),
            ).pack(side="right")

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
        self.title("FLY - 本地自定义配置")
        self.geometry("780x650")
        style_toplevel(self)
        self.on_saved = on_saved
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="本地 JSON 配置编辑器", font=FONTS["h3"]).pack(anchor="w")
        ttk.Label(
            f,
            text="内容保存在 private\\custom_profiles.json，永远不会被提交。domains / processes / ip_cidrs / ports 只写你明确要代理的流量；注意 ports 是全系统级按端口匹配（如填 443 等于全部 HTTPS），请谨慎使用。",
            wraplength=740,
        ).pack(anchor="w", pady=(4, 8))
        self.text = tk.Text(
            f,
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
        self.text.pack(fill="both", expand=True)
        current = {
            "profiles": [
                {k: v for k, v in p.items() if k not in ("source", "invalid_values")}
                for p in load_custom_profiles(self.paths)
            ]
        }
        if not current["profiles"]:
            current = self.TEMPLATE
        self.text.insert("1.0", json.dumps(current, ensure_ascii=False, indent=2))
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="保存本地配置", style="Accent.TButton", command=self.save).pack(side="right")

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
