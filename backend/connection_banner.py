"""The desktop connection panel. The landscape is decorative and optional."""
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont

from .ui_theme import C, FONTS, status_color


class ConnectionBanner(tk.Canvas):
    surface = "#E4EFFE"

    def __init__(self, master, status, node, delay, mode):
        super().__init__(master, bg=self.surface, bd=0, highlightthickness=0, height=268)
        self._vars = status, node, delay, mode
        self._title = tkfont.Font(root=self, font=FONTS["h1"])
        try:
            self._image = tk.PhotoImage(master=self, file=str(Path(__file__).with_name("fuji.png")))
        except tk.TclError:
            self._image = None
        self.bind("<Configure>", self._paint)
        self._traces = [(v, v.trace_add("write", self._paint)) for v in self._vars]
        self.bind("<Destroy>", self._dispose)

    def _dispose(self, event):
        if event.widget == self:
            for variable, trace in self._traces:
                variable.trace_remove("write", trace)

    def _paint(self, *_):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        self.delete("all")
        if self._image:
            self.create_image(w, 0, anchor="ne", image=self._image)
        # Mask all four corners without resampling the illustration on resize.
        r = 20
        for x, dx in ((0, 1), (w, -1)):
            for y, dy in ((0, 1), (h, -1)):
                pts = [x, y]
                for i in range(r + 1):
                    pts.extend((x + i * dx, y + (r - (r*r - (i-r)**2)**.5) * dy))
                self.create_polygon(pts, fill=C["bg"], outline="")
        status, node, delay, mode = (v.get() for v in self._vars)
        active = "分流运行中" in status or "加速中" in status
        color = status_color(status)
        self.create_oval(35, 41, 45, 51, fill=color, outline="")
        label = {"已停止": "未连接", "分流运行中": "已连接"}.get(status, status)
        self.create_text(55, 46, anchor="w", text=label, font=FONTS["ui_b"], fill=color)
        title = node if active and node != "-" else "日本 · 自动选线"
        # Some subscriptions include long metadata in the server name.
        title = " ".join(title.split())
        if self._title.measure(title) > w - 488:
            title = title[:64]
            while title and self._title.measure(title + "…") > w - 488:
                title = title[:-1]
            title += "…"
        self.create_text(33, 94, anchor="w", text=title, font=self._title, fill=C["text"])
        text = "延迟 " + delay if active and delay != "-" else "优选低延迟节点"
        self.create_text(35, 139, anchor="w", text=text + "    /    " + mode,
                         font=FONTS["ui"], fill=C["subtext"])
