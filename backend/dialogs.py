"""Settings and local profile editors."""

import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import win_tray
from .config import (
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
        self.title("FLY - 节点 / 应用设置")
        self.geometry("740x740")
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

        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Button(f, text="保存", style="Accent.TButton", command=self.save).pack(
            side="bottom", anchor="e", pady=(14, 0)
        )
        box = ttk.LabelFrame(f, text="你的节点来源", padding=10)
        box.pack(fill="x")
        ttk.Radiobutton(box, text="本地 private\\nodes.yaml", variable=self.mode, value="file").pack(
            anchor="w"
        )
        ttk.Radiobutton(
            box,
            text="Clash/Mihomo 订阅 URL（可填多条，每行一个；节点合并使用，一家挂了自动用另一家）",
            variable=self.mode,
            value="subscription",
        ).pack(anchor="w", pady=(8, 0))
        self.sub_text = tk.Text(
            box,
            height=3,
            font=FONTS["mono"],
            relief="flat",
            bd=0,
            bg=C["card"],
            highlightthickness=1,
            highlightbackground=C["border"],
            highlightcolor=C["accent"],
            padx=8,
            pady=6,
        )
        self.sub_text.pack(fill="x", pady=(7, 0))
        self.sub_text.insert("1.0", "\n".join(self._sub_urls))
        ttk.Button(
            box, text="打开 nodes.yaml", command=lambda: os.startfile(str(self.paths.nodes_yaml))
        ).pack(anchor="w", pady=(10, 0))

        auto = ttk.LabelFrame(f, text="日本节点自动选择", padding=10)
        auto.pack(fill="x", pady=(12, 0))
        ttk.Label(
            auto,
            text="只筛选名称含 Japan / JPN / JP / 日本 / Tokyo / Osaka / 🇯🇵 的节点；选线与保活都会验证所选配置的服务目标，避免“Google 能通但游戏站点被挡”的假健康。",
            wraplength=650,
        ).pack(anchor="w")
        rr = ttk.Frame(auto)
        rr.pack(fill="x", pady=(10, 0))
        ttk.Label(rr, text="超时 (ms)").pack(side="left")
        ttk.Entry(rr, textvariable=self.timeout, width=10).pack(side="left", padx=(8, 18))
        ttk.Label(rr, text="延迟不超过").pack(side="left")
        ttk.Entry(rr, textvariable=self.sticky, width=10).pack(side="left", padx=(8, 4))
        ttk.Label(rr, text="ms 时沿用上次节点").pack(side="left")

        if self.tun_profiles:
            nk = ttk.LabelFrame(
                f, text="TUN 配置的可执行文件（可选，仅用于按进程名分流，不会自动启动游戏）", padding=10
            )
            nk.pack(fill="x", pady=(12, 0))
            for r in self.tun_profiles:
                rr = ttk.Frame(nk)
                rr.pack(fill="x", pady=(0, 6))
                ttk.Label(rr, text=r["name"], width=22).pack(side="left")
                ttk.Entry(rr, textvariable=self.exe_vars[r["id"]]).pack(side="left", fill="x", expand=True)
                ttk.Button(rr, text="浏览...", command=lambda pid=r["id"]: self.browse(pid)).pack(
                    side="left", padx=(8, 0)
                )

        if win_tray.available():
            ttk.Checkbutton(
                f,
                variable=self.close_to_tray,
                text="关闭或最小化窗口时收进系统托盘（右键托盘图标可退出 FLY）",
            ).pack(anchor="w", pady=(12, 0))
        ttk.Label(
            f,
            text="订阅 URL、UUID 等凭据只保存在本机 private\\ 目录，已被 Git 排除。FLY 不提供节点、账号、会员或 VPS 服务。",
            wraplength=670,
        ).pack(anchor="w", pady=(14, 0))

    def browse(self, pid):
        p = filedialog.askopenfilename(filetypes=[("Windows executable", "*.exe"), ("All files", "*.*")])
        if p:
            self.exe_vars[pid].set(p)

    def save(self):
        try:
            timeout = int(self.timeout.get().strip())
            sticky = int(self.sticky.get().strip())
            if timeout < 1000 or timeout > 30000 or sticky < 100:
                raise ValueError
        except ValueError:
            toast(self, "请输入有效数值：超时 1000–30000ms，沿用阈值 ≥100ms。", "err")
            return
        urls = [u.strip() for u in self.sub_text.get("1.0", "end").splitlines() if u.strip()]
        values = {}
        for pid, var in self.exe_vars.items():
            value = var.get().strip()
            name = Path(value).name if value else ""
            if any(ch in name for ch in (",", "#", "\n", "\r")):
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
