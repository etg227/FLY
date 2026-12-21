"""应用、网站共用的分流规则开关。"""
from __future__ import annotations

import math
import tkinter as tk

from .ui_theme import C, FONTS, Card, _mix, rounded_rect


# Built-in identifiers come from rules/*.json. Custom rules use their own initial.
_MONOGRAMS = {
    "discord": ("D", "#EAEAFF", "#5054C7"),
    "dmm": ("D", "#FFF2DC", "#A35408"),
    "dmm_full": ("D", "#FFF2DC", "#A35408"),
    "gbf": ("GB", "#E2F4FF", "#1371A2"),
    "google": ("G", "#E9F1FF", "#2766CF"),
    "kancolle": ("艦", "#E9EEF8", "#435D92"),
    "nikke": ("N", "#FDEBE6", "#B5452B"),
    "pixiv": ("P", "#DFF4FF", "#0875B3"),
    "umamusume": ("U", "#FCE7F3", "#B63577"),
}


def _identity(cv, profile_id, name):
    if profile_id == "spotify":
        cv.create_oval(1, 1, 33, 33, fill="#1ED760", outline="")
        for y, width, weight in ((12, 20, 3), (17, 17, 2), (22, 14, 2)):
            x = 17 - width / 2
            cv.create_line(x, y, 17, y - 3, x + width, y + 2, smooth=True,
                           fill="#101B17", width=weight, capstyle="round")
    elif profile_id == "twitter":
        cv.create_oval(1, 1, 33, 33, fill="#172131", outline="")
        cv.create_polygon(9, 9, 14, 9, 25, 25, 20, 25, outline="white", fill="", width=1.6)
        cv.create_line(9, 25, 15.5, 18, fill="white", width=2)
        cv.create_line(18.5, 15, 24, 9, fill="white", width=2)
    elif profile_id == "youtube":
        rounded_rect(cv, 1, 6, 33, 28, 7, fill="#EC2833", outline="")
        cv.create_polygon(14, 12, 23, 17, 14, 22, fill="white", outline="")
    elif profile_id == "telegram":
        cv.create_oval(1, 1, 33, 33, fill="#289EDC", outline="")
        cv.create_polygon(6, 16, 27, 8, 23, 26, 14, 19, 22, 12, 12, 18, fill="white", outline="")
    else:
        glyph, bg, fg = _MONOGRAMS.get(profile_id, (name.strip()[:1].upper(), "#E6F5F1", "#157368"))
        rounded_rect(cv, 1, 1, 33, 33, 10, fill=bg, outline="")
        font = (FONTS["ui"][0], -13 if len(glyph) > 1 else -16, "bold")
        cv.create_text(17, 17, text=glyph, font=font, fill=fg)


def _switch_image(master, selected, surface):
    """Render one pair per hover state per list, retaining native Checkbutton input and state."""
    image = tk.PhotoImage(master=master, width=36, height=20)
    track = C["accent"] if selected else "#A1AFC3"
    center = 26 if selected else 10

    def pixel(x, y):
        edge = math.hypot(max(0, abs(x - 18) - 8), y) - 9.5
        knob = math.hypot(x - center, y) - 7
        if edge > 0:
            return _mix(track, surface, min(1, edge))
        return _mix("#FFFFFF", track, max(0, min(1, knob)))

    image.put(" ".join("{" + " ".join(pixel(x + .5, y - 9.5) for x in range(36)) + "}"
                       for y in range(20)))
    return image


class ProfileTile(Card):
    """Click anywhere, or use Tab and Space to edit one BooleanVar."""

    # Each pair contains the surface beneath the off/on version of the switch.
    _SURFACES = ((C["card"], "#EEF5FF"), ("#F2F7FF", "#E4F0FF"))

    def __init__(self, master, name, tags, variable, profile_id=""):
        super().__init__(master, pad=9, radius=15, height=68)
        self.pack_propagate(False)
        self.var = variable
        self._hover = self._focused = False
        body = self.body
        mark = self._mark = tk.Canvas(body, width=34, height=34, bg=self.fill, bd=0, highlightthickness=0)
        mark.pack(side="left", padx=(5, 11))
        _identity(mark, profile_id or name.casefold(), name)

        if not hasattr(master, "_rule_switches"):
            master._rule_switches = [
                (_switch_image(master, False, off), _switch_image(master, True, on))
                for off, on in self._SURFACES
            ]
        off, on = master._rule_switches[0]
        self.box = tk.Checkbutton(body, text=name, variable=variable, image=off, selectimage=on,
                                  indicatoron=False, takefocus=True, relief="flat", overrelief="flat",
                                  bg=self.fill, activebackground=self.fill, selectcolor=self.fill,
                                  highlightthickness=0, bd=0, cursor="hand2")
        self.box.pack(side="right", padx=(8, 6))
        self.box.bind("<Button-1>", lambda _: self.box.focus_set())
        self.box.bind("<Return>", self._toggle)
        self.box.bind("<FocusIn>", self._focus)
        self.box.bind("<FocusOut>", self._focus)
        self.bind("<Enter>", self._pointer)
        self.bind("<Leave>", self._pointer)

        text = tk.Frame(body, bg=self.fill)
        text.pack(side="left", fill="x", expand=True)
        self.name = tk.Label(text, text=name, font=FONTS["ui_b"], fg=C["text"],
                             bg=self.fill, anchor="w", padx=0, pady=0, bd=0)
        self.name.pack(fill="x")
        description = "  ·  ".join(tags)
        detail = tk.Label(text, text=description, font=FONTS["small"], fg=C["muted"],
                          bg=self.fill, anchor="w", padx=0, pady=0, bd=0)
        detail.pack(fill="x", pady=(2, 0))

        def fit(event):
            short = "DMM（整浏览器）" if profile_id == "dmm_full" else None
            self._fit(self.name, name, event.width, short)
            self._fit(detail, description, event.width)

        text.bind("<Configure>", fit)
        for widget in (self, self._canvas, body, mark, text, self.name, detail):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", self._toggle)

        self._trace = variable.trace_add("write", self._style)
        self.bind("<Destroy>", self._untrace, add="+")
        self._style()

    @staticmethod
    def _fit(label, text, width, short=None):
        font = label.cget("font")

        def fits(value):
            return label.tk.call("font", "measure", font, value) <= width

        if not fits(text):
            if short and fits(short):
                text = short
            else:
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if fits(text[:mid] + "…"):
                        lo = mid
                    else:
                        hi = mid - 1
                text = text[:lo] + "…"
        label.configure(text=text)

    def _untrace(self, event):
        if event.widget is self:
            self.var.trace_remove("write", self._trace)

    def _style(self, *_):
        selected = self.var.get()
        fill = self._SURFACES[self._hover][selected]
        outline = "#BFD6FC" if selected or self._hover else C["border"]
        self.set_colors(fill=fill, outline=C["accent"] if self._focused else outline)
        self._mark.configure(bg=fill)
        off, on = self.master._rule_switches[self._hover]
        self.box.configure(image=off, selectimage=on, activebackground=fill, selectcolor=fill)

    def _pointer(self, event):
        self._hover = event.type == tk.EventType.Enter
        self._style()

    def _toggle(self, _e=None):
        self.box.focus_set()
        self.box.invoke()
        return "break"

    def _focus(self, event):
        self._focused = event.type == tk.EventType.FocusIn
        self._style()
        if not self._focused:
            return
        # Keep tab navigation visible in the scrolling list.
        viewport = self.master.master
        if isinstance(viewport, tk.Canvas):
            top = self.winfo_rooty() - viewport.winfo_rooty()
            bottom = top + self.winfo_height() - viewport.winfo_height()
            delta = top if top < 0 else max(0, bottom)
            if delta:
                step = int(viewport.cget("yscrollincrement")) or 1
                viewport.yview_scroll(math.ceil(delta / step) if delta > 0 else math.floor(delta / step), "units")
