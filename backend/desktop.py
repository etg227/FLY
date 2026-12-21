"""FLY desktop controls. No external fonts, artwork or web views required."""
from __future__ import annotations

import math
import time
import tkinter as tk
from tkinter import font as tkfont

from .rule_tile import _identity
from .ui_theme import C, FONTS, RoundButton, rounded_rect, stop_anim, loop, _mix


def glyph(cv, name, x, y, color, size=22):
    """A common 24-pixel line icon grid."""
    s = size / 24

    def coords(points):
        return [p * s + (x if i % 2 == 0 else y) for i, p in enumerate(points)]

    def line(*points):
        cv.create_line(*coords(points), width=max(1.5, 2*s), fill=color, capstyle="round", joinstyle="round")

    def ring(a, b, r):
        cv.create_oval(*coords((a-r, b-r, a+r, b+r)), outline=color, width=max(1.5, 2*s))

    if name == "search":
        ring(-2, -2, 7)
        line(3, 3, 9, 9)
    elif name == "back":
        line(4, -8, -4, 0, 4, 8)
    elif name == "layout":
        cv.create_rectangle(*coords((-10, -8, 10, 8)), width=2, outline=color)
        line(-3, -8, -3, 8)
        line(1, 0, 7, 0)
        line(4, -3, 7, 0, 4, 3)
    elif name == "log":
        cv.create_rectangle(*coords((-8, -10, 8, 10)), width=2, outline=color)
        for i in (-5, 0, 5):
            line(-4, i, 1 if i == 5 else 4, i)
    elif name == "settings":
        ring(0, 0, 3)
        ring(0, 0, 8)
        for i in range(8):
            a = i * math.pi / 4
            c, d = math.cos(a), math.sin(a)
            line(8*c, 8*d, 10.5*c, 10.5*d)
    elif name == "profiles":
        ring(-7, 7, 2.5)
        ring(-7, -7, 2.5)
        ring(7, -7, 2.5)
        line(-7, 4, -7, -4)
        line(-7, 3, 7, -1, 7, -4)
    elif name == "usage":
        for p, h in ((-7, 1), (0, -8), (7, -3)):
            line(p, 7, p, h)
        line(-10, 10, 10, 10)
    elif name == "about":
        ring(0, 0, 10)
        line(0, -1, 0, 5)
        line(0, -5, 0, -4.5)
    elif name == "close":
        line(-6, -6, 6, 6)
        line(-6, 6, 6, -6)
    elif name == "refresh":
        cv.create_arc(*coords((-9,-9,9,9)), start=50, extent=280, style="arc", outline=color, width=2)
        line(1,-6,7,-6,7,-11)
    elif name == "plane":
        cv.create_polygon(*coords((-11, -1, 11,-10, 4,11, -1,4, 6,-5, -4,2)), fill=color, outline="")
        cv.create_polygon(*coords((-3,5,-1,6,-3,9)), fill=color, outline="")


class Tool(tk.Canvas):
    """Clickable symbol with a visible keyboard focus state."""
    def __init__(self, master, icon, label, command, width=40, height=38, bg=None):
        self.surface = bg or master.cget("bg")
        super().__init__(master, width=width, height=height, bg=self.surface, cursor="hand2",
                         takefocus=True, highlightthickness=0, bd=0)
        self.icon, self.label, self.command = icon, label, command
        self.hover = False
        self.bind("<Enter>", lambda _: self._paint(True))
        self.bind("<Leave>", lambda _: self._paint(False))
        self.bind("<ButtonPress-1>", lambda _: self._press())
        self.bind("<ButtonRelease-1>", self._release)
        for event in ("<Return>", "<space>"):
            self.bind(event, self._key)
        for event in ("<FocusIn>", "<FocusOut>", "<Configure>"):
            self.bind(event, lambda _: self._paint(self.hover))
        self.pressed = False

    def _key(self, _):
        self.command()
        return "break"

    def _press(self):
        self.pressed = True
        self._paint(True)

    def _release(self, e):
        pressed, self.pressed = self.pressed, False
        self._paint(self.hover)
        if pressed and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.command()

    def _paint(self, hover):
        self.hover = hover
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 5:
            return
        focus = self.focus_get() is self
        if hover or focus:
            rounded_rect(self, 2, 2, w-2, h-2, 14, fill=C["accent_bg"],
                         outline=C["accent"] if focus else "")
        color = C["accent"] if hover or focus else C["subtext"]
        if self.icon == "plane":
            rounded_rect(self, w/2-15, h/2-15, w/2+15, h/2+15, 14, fill=C["accent"], outline="")
            color = "white"
        glyph(self, self.icon, w/2, h/2 - (9 if self.label else 0) + int(self.pressed), color, 21)
        if self.label:
            self.create_text(w/2, h/2+14, text=self.label, font=FONTS["small"], fill=color)


class RuleSearch(tk.Canvas):
    def __init__(self, parent, variable, on_enter, on_escape):
        super().__init__(parent, bg=parent.cget("bg"), bd=0, highlightthickness=0, width=220, height=38)
        self.variable = variable
        self.entry = tk.Entry(self, font=FONTS["ui"], relief="flat", bg=C["card"], fg=C["text"],
                              textvariable=variable, highlightthickness=0, insertbackground=C["accent"], bd=0)
        self.entry.place(x=37, rely=.5, relwidth=1, width=-72, anchor="w")
        self.placeholder = tk.Label(self, text="搜索应用或网站", font=FONTS["ui"], bg=C["card"],
                                    fg=C["muted"], cursor="xterm", padx=0)
        self.placeholder.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.bind("<Button-1>", self._click)
        self.bind("<Configure>", self._paint)
        self.entry.bind("<Return>", on_enter)
        self.entry.bind("<Escape>", on_escape)
        for event in ("<FocusIn>", "<FocusOut>"):
            self.entry.bind(event, self._paint)
        variable.trace_add("write", self._paint)

    def _click(self, e):
        if e.x >= self.winfo_width()-32:
            self.variable.set("")
        self.entry.focus_set()

    def _paint(self, *_):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        focus = self.focus_get() is self.entry
        rounded_rect(self, 1, 1, w-1, h-1, 18, fill=C["card"], outline=C["accent"] if focus else C["border"])
        glyph(self, "search", 20, h/2, C["muted"], 17)
        if self.variable.get():
            glyph(self, "close", w-17, h/2, C["muted"], 16)
        if not focus and not self.variable.get():
            self.placeholder.place(x=37, rely=.5, anchor="w")
        else:
            self.placeholder.place_forget()


class RuleStack(tk.Canvas):
    """The selected profiles form the home shortcut to the full rule list."""
    def __init__(self, master, command):
        super().__init__(master, width=132, height=46, bg=C["bg"], highlightthickness=0, bd=0,
                         takefocus=True, cursor="hand2")
        self.bind("<Button-1>", lambda _: command())
        for event in ("<Return>", "<space>"):
            self.bind(event, lambda _: command())
        for event in ("<FocusIn>", "<FocusOut>", "<Enter>", "<Leave>"):
            self.bind(event, self._focus)

    def _focus(self, e):
        self.delete("focus")
        if e.type == tk.EventType.Enter or self.focus_get() is self:
            rounded_rect(self, 1, 1, self.winfo_reqwidth()-2, 44, 20, outline=C["accent"], fill="", tags="focus")

    def set(self, items):
        self.delete("all")
        order = ("spotify", "twitter", "discord", "youtube")
        by_id = {p["id"]: p for p in items}
        preferred = [by_id.pop(pid) for pid in order if pid in by_id]
        top = (preferred + list(by_id.values()))[:3]
        for i, p in enumerate(top):
            x = 7 + 27*i
            self.create_oval(x-2, 4, x+36, 42, fill=C["bg"], outline="")
            before = set(self.find_all())
            _identity(self, p["id"], p["name"])
            for item in set(self.find_all()) - before:
                self.move(item, x, 6)
        count = len(items) - len(top)
        if count or not top:
            x = 7 + len(top)*27
            self.create_oval(x, 6, x+34, 40, fill="#E0EBFE", outline=C["bg"], width=2)
            self.create_text(x+17, 23, text=f"+{count}" if count else "+", fill=C["accent"], font=FONTS["small"])
        self.configure(width=14 + max(0, len(top) - 1 + bool(count))*27 + 34)


class ConnectionView(tk.Canvas):
    """Only real session information is shown. No persistent activity when idle."""
    def __init__(self, parent, state, node, delay, note, show_settings):
        super().__init__(parent, bg=C["bg"], bd=0, highlightthickness=0, height=255)
        self.variables = state, node, delay, note
        self._title_font = tkfont.Font(root=self, font=(FONTS["ui"][0], -29, "bold"))
        self._traces = [(v, v.trace_add("write", self.paint)) for v in self.variables]
        self._started = None
        self.bind("<Destroy>", self._dispose)
        self.bind("<Configure>", self.paint)
        self.tag_bind("link", "<Button-1>", lambda _: show_settings())
        self.tag_bind("link", "<Enter>", lambda _: self.configure(cursor="hand2"))
        self.tag_bind("link", "<Leave>", lambda _: self.configure(cursor=""))

    def _dispose(self, e):
        if e.widget is self:
            for var, trace in self._traces:
                var.trace_remove("write", trace)

    def tick(self, _):
        if self._started is not None:
            seconds = int(time.monotonic()-self._started)
            self.itemconfigure("time", text=f"{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}")

    def paint(self, *_):
        w, h = self.winfo_width(), self.winfo_height()
        state, node, delay, note = (v.get() for v in self.variables)
        active = "分流运行中" in state or "加速中" in state
        busy = "启动" in state or "检测" in state or "重试" in state
        if active and self._started is None:
            self._started = time.monotonic()
            loop(self, "time", self.tick, 500)
        elif not active and "重试" not in state:
            self._started = None
            stop_anim(self, "time")
        if w < 10:
            return
        self.delete("all")
        x = w//2
        y = h//2 - 64
        color = C["ok"] if active else C["err"] if "异常" in state else C["accent"]
        self.create_oval(x-41, y-41, x+41, y+41, fill=_mix(color, C["bg"], .9), outline="")
        glyph(self, "plane", x-1, y-1, color, 43)
        if busy:
            self.create_arc(x-41, y-41, x+41, y+41, start=10, extent=110,
                            style="arc", outline=color, width=3, tags="spinner")
            loop(self, "spin", lambda t: self.itemconfigure("spinner", start=-(t*265)%360), 30)
        else:
            stop_anim(self, "spin")
        title = "已连接" if active else "未连接" if state == "已停止" else state.rstrip(".")
        self.create_text(x, y+73, text=title, font=self._title_font, fill=C["text"])
        if active:
            self.create_text(x, y+110, text="", font=FONTS["value"], fill=C["ok"], tags="time")
            self.tick(0)
            label = node
            if len(label)>30:
                label = label[:28] + "…"
            self.create_text(x, y+145, text=f"{label}   ·   {delay}", font=FONTS["ui"], fill=C["subtext"])
        if note:
            self.create_text(x, y+(175 if active else 115), text=note, width=w-30, justify="center",
                             font=FONTS["ui"], fill=C["accent"] if note.endswith("›") else C["muted"],
                             tags="link" if note.endswith("›") else "")


class Dock(tk.Frame):
    """Compact portrait control strip and single-row landscape control strip."""
    def __init__(self, master, shortcuts):
        super().__init__(master, bg=C["bg"], height=108, width=400)
        self.base = tk.Canvas(self, bg=C["bg"], highlightthickness=0, bd=0)
        self.base.place(x=0, y=0, relwidth=1, relheight=1)
        self.tools = [Tool(self, icon, text, cmd, bg=C["card"]) for icon, text, cmd in shortcuts]
        self.actions = tk.Frame(self, bg=C["card"])
        self.bind("<Configure>", self._layout)

    def fit(self, width):
        narrow = width < 684
        self.configure(height=184 if narrow else 108, width=min(690, width-10))

    def _surface(self, x1, y1, x2, y2):
        for i in range(8, 0, -1):
            rounded_rect(self.base, x1-i, y1-i+3, x2+i, y2+i+3, 24+i,
                         fill=_mix("#DAE1EE", C["bg"], i/8), outline="")
        rounded_rect(self.base, x1, y1, x2, y2, 24, fill=C["card"], outline="#DFE6F0")

    def _layout(self, e):
        w, h = e.width, e.height
        narrow = h > 140
        self.base.delete("all")
        self._surface(10, 8, w-10, 81 if narrow else h-15)
        if narrow:
            self._surface(10, 90, w-10, h-15)
        split = w-18 if narrow else w-320
        step = (split-22)/len(self.tools)
        for i, tool in enumerate(self.tools):
            tool.place(x=round(22+i*step), y=15 if narrow else 20, width=int(step)-3, height=59)
        if not narrow:
            self.base.create_line(split+3, 27, split+3, 72, fill=C["border"])
        x = 19 if narrow else split+12
        self.actions.place(x=x, y=98 if narrow else 16, width=w-19-x, height=63 if narrow else 69)


class ActionButton(RoundButton):
    """Two-line action, with a distinct icon and keyboard focus."""
    def __init__(self, parent, command, *, stop=False):
        self.stop = stop
        super().__init__(parent, command=command, kind="danger" if stop else "accent",
                         width=290, height=68, font=FONTS["h3"])

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        self.delete("all")
        bg = _mix("#FCE9EC", "#FFD4DC", .8 if self._press else .35 if self._hover else 0) if self.stop else self._fill
        color = C["err"] if self.stop else "#FFFFFF"
        rounded_rect(self, 0, 0, w, h, 19, fill=bg, outline="")
        if self.focus_get() is self:
            rounded_rect(self, 4, 4, w-4, h-4, 15, outline=color, fill="", dash=(3, 2))
        mid = h/2
        if w < 180:
            self.create_text(w/2, mid, text=self._text, font=FONTS["ui_b"], fill=color)
            return
        if self.stop:
            rounded_rect(self, 26, mid-8, 42, mid+8, 4, fill=color, outline="")
        else:
            self.create_polygon(26, mid-10, 26, mid+10, 43, mid, fill=color, outline="")
        self.create_text(63, mid-11 if self._subtitle else mid, text=self._text, anchor="w", font=FONTS["h3"], fill=color)
        self.create_text(63, mid+13, text=self._subtitle or "", anchor="w", font=FONTS["small"],
                         fill=color if self.stop else "#DFECFF")
        self.create_line(w-31, mid-6, w-25, mid, w-31, mid+6, width=2, fill=color,
                         capstyle="round", joinstyle="round")
