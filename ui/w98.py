# -*- coding: utf-8 -*-
"""Windows 98 style Tk widgets, hand drawn with explicit colors."""
import tkinter as tk
from tkinter import font as tkfont

FACE = "#C0C0C0"
LIGHT = "#FFFFFF"
HILIGHT = "#DFDFDF"
SHADOW = "#808080"
DARK = "#000000"
NAVY = "#000080"
BLUE = "#1084D0"
TITLE_ACTIVE = "#000080"
TITLE_INACTIVE = "#808080"
TEXT = "#000000"
DISABLED = "#808080"
WHITE = "#FFFFFF"
FIELD = "#FFFFFF"
VIEWBG = "#000000"
SELECT_BG = "#000080"
SELECT_FG = "#FFFFFF"
SELECT_FILL = "#D6E4FF"

UI_FONT = ("宋体", 9)
UI_FONT_BOLD = ("宋体", 9, "bold")
SMALL_FONT = ("宋体", 8)
TITLE_FONT = ("宋体", 9, "bold")

SCALE = 1.0


def set_scale(s):
    global SCALE
    SCALE = max(0.65, float(s))


def px(v):
    return int(round(v * SCALE))


def font(size=9, bold=False):
    return ("宋体", size, "bold") if bold else ("宋体", size)


class Bevel(tk.Frame):
    """A frame with a hand drawn 1px/2px bevel border and an inner body frame."""

    def __init__(self, master, relief="raised", thickness=2, bg=FACE, pad=None, **kw):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, **kw)
        self._relief = relief
        self._t = thickness
        self._bg = bg
        self._pad = thickness if pad is None else pad
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0, takefocus=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=bg, bd=0, highlightthickness=0)
        self.body.place(x=self._pad, y=self._pad, relwidth=1, relheight=1,
                        width=-2 * self._pad, height=-2 * self._pad)
        self.bind("<Configure>", self._redraw)

    def _colors(self):
        r = self._relief
        if r == "raised":
            return [(LIGHT, 0), (LIGHT, 1), (SHADOW, 0), (SHADOW, 1)]
        if r == "sunken":
            return [(SHADOW, 0), (SHADOW, 1), (LIGHT, 0), (LIGHT, 1)]
        if r == "groove":
            return [(SHADOW, 0), (LIGHT, 1), (SHADOW, 0), (LIGHT, 1)]
        return [(HILIGHT, 0), (HILIGHT, 0), (HILIGHT, 0), (HILIGHT, 0)]

    def _redraw(self, event=None):
        c = self.canvas
        c.delete("b")
        w, h = max(self.winfo_width(), 2), max(self.winfo_height(), 2)
        t = self._t
        r = self._relief
        if r == "groove":
            c.create_rectangle(0, 0, w - 1, h - 1, outline=SHADOW, width=1, tags="b")
            c.create_rectangle(1, 1, w - 2, h - 2, outline=LIGHT, width=1, tags="b")
            return
        top_left = LIGHT if r == "raised" else SHADOW
        bottom_right = SHADOW if r == "raised" else LIGHT
        if r == "raised":
            # outer white, inner highlight
            c.create_line(0, 0, w, 0, fill=top_left, width=1, tags="b")
            c.create_line(0, 0, 0, h, fill=top_left, width=1, tags="b")
            c.create_line(w - 1, 0, w - 1, h, fill=DARK, width=1, tags="b")
            c.create_line(0, h - 1, w, h - 1, fill=DARK, width=1, tags="b")
            c.create_line(1, 1, w - 1, 1, fill=HILIGHT, width=1, tags="b")
            c.create_line(1, 1, 1, h - 1, fill=HILIGHT, width=1, tags="b")
            c.create_line(w - 2, 1, w - 2, h - 1, fill=SHADOW, width=1, tags="b")
            c.create_line(1, h - 2, w - 1, h - 2, fill=SHADOW, width=1, tags="b")
        elif r == "sunken":
            c.create_line(0, 0, w, 0, fill=SHADOW, width=1, tags="b")
            c.create_line(0, 0, 0, h, fill=SHADOW, width=1, tags="b")
            c.create_line(w - 1, 0, w - 1, h, fill=LIGHT, width=1, tags="b")
            c.create_line(0, h - 1, w, h - 1, fill=LIGHT, width=1, tags="b")
            c.create_line(1, 1, w - 1, 1, fill=DARK, width=1, tags="b")
            c.create_line(1, 1, 1, h - 1, fill=DARK, width=1, tags="b")
            c.create_line(w - 2, 1, w - 2, h - 1, fill=HILIGHT, width=1, tags="b")
            c.create_line(1, h - 2, w - 1, h - 2, fill=HILIGHT, width=1, tags="b")


class Button98(tk.Canvas):
    """Owner drawn classic button."""

    def __init__(self, master, text="", command=None, width=None, height=24,
                 default=False, font=UI_FONT, padx=10, bg=FACE, fg=TEXT, **kw):
        self._font = tkfont.Font(font=font)
        w = px(width) if width else self._font.measure(text) + px(padx) * 2 + px(8)
        super().__init__(master, width=w, height=px(height), bg=bg, bd=0,
                         highlightthickness=0, takefocus=1, **kw)
        self._text = text
        self._command = command
        self._default = default
        self._bg = bg
        self._fg = fg
        self._state = "normal"
        self._muted = False
        self._pressed = False
        self._hover = False
        self._down = False
        self.show_check = True
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Key-space>", lambda e: self._invoke())
        # 主窗口统一使用回车确认当前照片。对话框的回车只处理一次。
        if isinstance(self.winfo_toplevel(), tk.Toplevel):
            self.bind("<Return>", self._invoke_return)
        self.bind("<FocusIn>", self._on_focus)
        self.bind("<FocusOut>", self._on_focus)
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _on_focus(self, event=None):
        # Redraw after the focus actually moves; otherwise the dotted focus
        # rectangle stays painted on a button that no longer has focus.
        try:
            self.after_idle(self._redraw_if_alive)
        except Exception:
            pass

    def _redraw_if_alive(self):
        try:
            if self.winfo_exists():
                self._draw()
        except Exception:
            pass

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            w, h = int(self["width"]), int(self["height"])
        bg = self._bg
        if self._default:
            self.create_rectangle(0, 0, w - 1, h - 1, outline=DARK, width=1)
            off = 1
        else:
            off = 0
        x0, y0, x1, y1 = off, off, w - 1, h - 1
        down = self._down and self._state == "normal"
        pressed = (self._pressed or down) and self._state == "normal"
        fill = FACE if self._state != "normal" else SELECT_FILL if down else bg
        self.create_rectangle(x0, y0, x1, y1, fill=fill, outline=fill)
        if pressed:
            self.create_line(x0, y0, x1, y0, fill=SHADOW)
            self.create_line(x0, y0, x0, y1, fill=SHADOW)
            self.create_line(x1, y0, x1, y1, fill=LIGHT)
            self.create_line(x0, y1, x1, y1, fill=LIGHT)
            self.create_line(x0 + 1, y0 + 1, x1 - 1, y0 + 1, fill=DARK)
            self.create_line(x0 + 1, y0 + 1, x0 + 1, y1 - 1, fill=DARK)
            self.create_line(x1 - 1, y0 + 1, x1 - 1, y1 - 1, fill=HILIGHT)
            self.create_line(x0 + 1, y1 - 1, x1 - 1, y1 - 1, fill=HILIGHT)
            tx, ty = w // 2 + 1, h // 2 + 1
        else:
            self.create_line(x0, y0, x1, y0, fill=LIGHT)
            self.create_line(x0, y0, x0, y1, fill=LIGHT)
            self.create_line(x1, y0, x1, y1, fill=DARK)
            self.create_line(x0, y1, x1, y1, fill=DARK)
            self.create_line(x0 + 1, y0 + 1, x1 - 1, y0 + 1, fill=HILIGHT)
            self.create_line(x0 + 1, y0 + 1, x0 + 1, y1 - 1, fill=HILIGHT)
            self.create_line(x1 - 1, y0 + 1, x1 - 1, y1 - 1, fill=SHADOW)
            self.create_line(x0 + 1, y1 - 1, x1 - 1, y1 - 1, fill=SHADOW)
            tx, ty = w // 2, h // 2
        fg = self._fg if (self._state == "normal" and not self._muted) else DISABLED
        if down and not self._muted:
            fg = NAVY
            if self.show_check:
                tx += px(4)
        self.create_text(tx, ty, text=self._text, font=self._font, fill=fg)
        if down and self.show_check:
            cx, cy = x0 + px(4), h // 2
            self.create_line(cx, cy, cx + px(2), cy + px(3),
                             cx + px(6), cy - px(3), fill=NAVY, width=2)
        if self._state == "normal" and self.focus_get() is self:
            self.create_rectangle(3, 3, w - 4, h - 4, outline=WHITE if bg == NAVY else TEXT, dash=(1, 1))
        if self._hover and self._state == "normal" and not pressed:
            pass

    def _on_enter(self, e):
        self._hover = True

    def _on_leave(self, e):
        self._hover = False
        if self._pressed:
            self._pressed = False
            self._draw()

    def _on_press(self, e):
        if self._state != "normal":
            return
        self.focus_set()
        self._pressed = True
        self._draw()
        try:
            self.update_idletasks()
        except Exception:
            pass

    def _on_release(self, e):
        if self._state != "normal":
            return
        was = self._pressed
        self._pressed = False
        self._draw()
        try:
            self.update_idletasks()
        except Exception:
            pass
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self._invoke()

    def _invoke_return(self, event):
        self._invoke()
        return "break"

    def _invoke(self):
        if self._state == "normal" and self._command:
            self._command()

    def set_state(self, state):
        self._state = state
        self._draw()

    def set_muted(self, muted):
        """Grey text while staying clickable (used for 'not ready yet' hints)."""
        self._muted = bool(muted)
        self._draw()

    def set_text(self, text):
        self._text = text
        self._draw()

    def set_down(self, down):
        self._down = bool(down)
        self._draw()


class Entry98(tk.Frame):
    def __init__(self, master, text="", width=12, font=UI_FONT, bg=FIELD, **kw):
        super().__init__(master, bg=FACE, bd=0, highlightthickness=0,
                         width=px(width * 7 + 12), height=px(22))
        self.pack_propagate(False)
        self.bevel = Bevel(self, "sunken", 2, bg=FACE, pad=2)
        self.bevel.pack(fill="both", expand=True)
        self.var = tk.StringVar(value=text)
        self.entry = tk.Entry(self.bevel.body, textvariable=self.var, bd=0,
                              relief="flat", highlightthickness=0, bg=bg, fg=TEXT,
                              insertbackground=TEXT, font=font, width=width, **kw)
        self.entry.pack(fill="both", expand=True, padx=2, pady=1)

    def get(self):
        return self.var.get()

    def set(self, v):
        self.var.set(v)

    def bind_entry(self, seq, fn):
        self.entry.bind(seq, fn)


class Label98(tk.Label):
    def __init__(self, master, text="", bg=FACE, fg=TEXT, font=UI_FONT, **kw):
        super().__init__(master, text=text, bg=bg, fg=fg, font=font,
                         bd=0, highlightthickness=0, **kw)


class Group98(tk.Frame):
    """Classic group box: etched rectangle with a caption sitting on the border."""

    def __init__(self, master, title="", bg=FACE, padding=(8, 10, 8, 8), **kw):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, **kw)
        self._bg = bg
        self._pad = tuple(px(x) for x in padding)
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.title_label = tk.Label(self, text=title, bg=bg, fg=TEXT,
                                    font=UI_FONT, bd=0, padx=px(4))
        self.title_label.place(x=px(8), y=0)
        self.body = tk.Frame(self, bg=bg, bd=0, highlightthickness=0)
        p = self._pad
        self.body.place(x=p[0], y=p[1], relwidth=1, relheight=1,
                        width=-(p[0] + p[2]), height=-(p[1] + p[3]))
        self.bind("<Configure>", self._redraw)

    def _redraw(self, e=None):
        c = self.canvas
        c.delete("g")
        w, h = max(self.winfo_width(), 2), max(self.winfo_height(), 2)
        y = px(8)
        c.create_line(0, y, w, y, fill=SHADOW, tags="g")
        c.create_line(0, y + 1, w, y + 1, fill=LIGHT, tags="g")
        c.create_line(0, y + 2, 0, h - 1, fill=SHADOW, tags="g")
        c.create_line(w - 1, y + 1, w - 1, h - 1, fill=SHADOW, tags="g")
        c.create_line(0, h - 1, w - 1, h - 1, fill=LIGHT, tags="g")
        c.create_line(1, y + 2, 1, h - 2, fill=LIGHT, tags="g")
        c.create_line(w - 2, y + 2, w - 2, h - 2, fill=LIGHT, tags="g")
        # erase caption background
        tw = self.title_label.winfo_reqwidth()
        c.create_rectangle(px(8), 1, px(8) + tw, y + 1, fill=self._bg, outline=self._bg, tags="g")
        self.title_label.lift()


class Progress98(tk.Canvas):
    def __init__(self, master, width=200, height=18, **kw):
        super().__init__(master, width=px(width), height=px(height), bg=FACE, bd=0,
                         highlightthickness=0, **kw)
        self._value = 0
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, value):
        self._value = max(0.0, min(1.0, float(value)))
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            return
        # sunken frame
        self.create_line(0, 0, w, 0, fill=SHADOW)
        self.create_line(0, 0, 0, h, fill=SHADOW)
        self.create_line(w - 1, 0, w - 1, h, fill=LIGHT)
        self.create_line(0, h - 1, w, h - 1, fill=LIGHT)
        self.create_line(1, 1, w - 1, 1, fill=DARK)
        self.create_line(1, 1, 1, h - 1, fill=DARK)
        self.create_line(w - 2, 1, w - 2, h - 1, fill=HILIGHT)
        self.create_line(1, h - 2, w - 1, h - 2, fill=HILIGHT)
        inner_x, inner_y = 2, 2
        inner_w, inner_h = w - 4, h - 4
        if inner_w <= 0 or inner_h <= 0:
            return
        fill_end = inner_x + int(round(inner_w * self._value))
        if fill_end <= inner_x:
            return
        # Even Win98 chunks: derive the chunk size from the inner width so the
        # last chunk ends exactly on the inner edge (no leftover gap at 100%),
        # and only draw whole chunks so no odd 1-2px slivers appear.
        segs = max(1, int(round(inner_w / 9.0)))
        gap = 2 if segs > 1 else 0
        block = (inner_w - gap * (segs - 1)) / float(segs)
        pitch = block + gap
        last_x1 = inner_x + inner_w - 1
        filled = int(round(self._value * segs))
        if filled < 1:
            filled = 1
        for i in range(min(filled, segs)):
            x0 = inner_x + int(round(i * pitch))
            x1 = x0 + int(round(block)) - 1
            if i == segs - 1:
                x1 = last_x1
            x1 = min(x1, last_x1)
            if x1 < x0:
                continue
            self.create_rectangle(x0, inner_y, x1, inner_y + inner_h - 1,
                                  fill=NAVY, outline=NAVY)


class StatusBar(tk.Frame):
    def __init__(self, master, **kw):
        super().__init__(master, bg=FACE, bd=0, highlightthickness=0, **kw)


class MenuPopup(tk.Toplevel):
    def __init__(self, master, items, x, y):
        super().__init__(master)
        self.overrideredirect(True)
        self.configure(bg=FACE)
        self.attributes("-topmost", True)
        outer = tk.Frame(self, bg=FACE, bd=0, highlightthickness=0)
        outer.pack(fill="both", expand=True)
        self.frame = tk.Frame(outer, bg=LIGHT, bd=0, highlightthickness=0)
        self.frame.pack(fill="both", expand=True, padx=2, pady=2)
        body = tk.Frame(self.frame, bg=LIGHT, bd=0, highlightthickness=0)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        self.items = []
        for item in items:
            if item is None:
                sep = tk.Frame(body, height=2, bg=SHADOW, bd=0)
                sep.pack(fill="x", padx=3, pady=2)
                tk.Frame(body, height=1, bg=LIGHT).pack(fill="x", padx=3)
                continue
            label, cmd = item
            lbl = tk.Label(body, text=label, bg=LIGHT, fg=TEXT, font=UI_FONT,
                           anchor="w", padx=24, pady=3, bd=0)
            lbl.pack(fill="x")
            lbl.bind("<Enter>", lambda e, l=lbl: (l.configure(bg=SELECT_BG, fg=SELECT_FG)))
            lbl.bind("<Leave>", lambda e, l=lbl: (l.configure(bg=LIGHT, fg=TEXT)))
            lbl.bind("<ButtonRelease-1>", lambda e, c=cmd: self._choose(c))
            self.items.append(lbl)
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = min(x, sw - w - 4)
        y = min(y, sh - h - 4)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.bind("<FocusOut>", lambda e: self.destroy())
        self.bind("<Escape>", lambda e: self.destroy())
        self.frame.configure(bg=FACE)
        self.after(10, self.focus_force)

    def _choose(self, cmd):
        self.destroy()
        if cmd:
            cmd()


class MenuBar98(tk.Frame):
    def __init__(self, master, bg=FACE):
        super().__init__(master, bg=bg, height=px(22))
        self.pack_propagate(False)
        self._bg = bg
        self._menus = []
        self._active = None

    def add_menu(self, label, items):
        lbl = tk.Label(self, text=label, bg=self._bg, fg=TEXT, font=UI_FONT,
                       padx=px(8), pady=px(2), bd=0)
        lbl.pack(side="left", padx=1)
        lbl.bind("<Button-1>", lambda e, l=lbl, it=items: self._open(l, it))
        lbl.bind("<Enter>", lambda e, l=lbl: l.configure(bg=HILIGHT) if self._active else None)
        lbl.bind("<Leave>", lambda e, l=lbl: l.configure(bg=self._bg))
        self._menus.append((label, lbl, items))

    def _open(self, lbl, items):
        self._active = lbl
        lbl.configure(bg=HILIGHT)
        x = lbl.winfo_rootx()
        y = lbl.winfo_rooty() + lbl.winfo_height()
        pop = MenuPopup(self, items, x, y)
        pop.bind("<Destroy>", lambda e: self._close())
        self.wait_window(pop)

    def _close(self):
        if self._active:
            self._active.configure(bg=self._bg)
            self._active = None


class TitleBar98(tk.Canvas):
    def __init__(self, master, title="", on_min=None, on_max=None, on_close=None, icon=None):
        super().__init__(master, height=px(24), bg=FACE, bd=0, highlightthickness=0)
        self._title = title
        self._on_min = on_min
        self._on_max = on_max
        self._on_close = on_close
        self._icon = icon
        self._drag = None
        self._pressed_btn = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", lambda e: on_max and on_max())

    def set_title(self, t):
        self._title = t
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            return
        # gradient
        steps = 48
        for i in range(steps):
            r = int(0x00 + (0x10 - 0x00) * i / steps)
            g = int(0x00 + (0x84 - 0x00) * i / steps)
            b = int(0x80 + (0xD0 - 0x80) * i / steps)
            col = f"#{r:02x}{g:02x}{b:02x}"
            x0 = int(w * i / steps)
            x1 = int(w * (i + 1) / steps) + 1
            self.create_rectangle(x0, 0, x1, h - 1, fill=col, outline=col)
        # icon
        if self._icon is not None:
            self.create_image(px(11), h // 2, image=self._icon)
        else:
            self.create_rectangle(px(4), px(5), px(18), px(19), fill="#F0F0F0", outline=DARK)
            self.create_rectangle(px(6), px(7), px(14), px(12), fill="#000080", outline="#000080")
            self.create_rectangle(px(6), px(14), px(16), px(17), fill="#008000", outline="#006000")
        self.create_text(px(26), h // 2, text=self._title, anchor="w", font=TITLE_FONT, fill=WHITE)
        # Only draw buttons that actually have an action.
        bw, bh = px(17), px(16)
        bx = w - px(4) - bw
        by = (h - bh) // 2
        self._close_box = self._max_box = self._min_box = None
        if self._on_close:
            self._close_box = (bx, by, bw, bh)
            self._draw_btn(bx, by, "x", self._pressed_btn == "x")
            bx -= bw + px(2)
        if self._on_max:
            self._max_box = (bx, by, bw, bh)
            self._draw_btn(bx, by, "max", self._pressed_btn == "max")
            bx -= bw + px(2)
        if self._on_min:
            self._min_box = (bx, by, bw, bh)
            self._draw_btn(bx, by, "min", self._pressed_btn == "min")

    def _draw_btn(self, x, y, kind, pressed=False):
        w, h = px(17), px(16)
        if pressed:
            self.create_line(x, y, x + w, y, fill=DARK)
            self.create_line(x, y, x, y + h, fill=DARK)
            self.create_line(x + w, y, x + w, y + h, fill=LIGHT)
            self.create_line(x, y + h, x + w, y + h, fill=LIGHT)
            self.create_line(x + 1, y + 1, x + w - 1, y + 1, fill=SHADOW)
            self.create_line(x + 1, y + 1, x + 1, y + h - 1, fill=SHADOW)
            self.create_line(x + w - 1, y + 1, x + w - 1, y + h - 1, fill=HILIGHT)
            self.create_line(x + 1, y + h - 1, x + w - 1, y + h - 1, fill=HILIGHT)
            fill = "#D8D8D8"
        else:
            self.create_line(x, y, x + w, y, fill=LIGHT)
            self.create_line(x, y, x, y + h, fill=LIGHT)
            self.create_line(x + w, y, x + w, y + h, fill=DARK)
            self.create_line(x, y + h, x + w, y + h, fill=DARK)
            self.create_line(x + 1, y + 1, x + w - 1, y + 1, fill=HILIGHT)
            self.create_line(x + 1, y + 1, x + 1, y + h - 1, fill=HILIGHT)
            self.create_line(x + w - 1, y + 1, x + w - 1, y + h - 1, fill=SHADOW)
            self.create_line(x + 1, y + h - 1, x + w - 1, y + h - 1, fill=SHADOW)
            fill = FACE
        self.create_rectangle(x + 2, y + 2, x + w - 2, y + h - 2, fill=fill, outline=fill)
        off = 1 if pressed else 0
        if kind == "x":
            self.create_line(x + 4 + off, y + 4 + off, x + w - 4 + off, y + h - 4 + off, fill=DARK, width=1)
            self.create_line(x + w - 4 + off, y + 4 + off, x + 4 + off, y + h - 4 + off, fill=DARK, width=1)
        elif kind == "max":
            self.create_rectangle(x + 4 + off, y + 4 + off, x + w - 4 + off, y + h - 4 + off, outline=DARK)
            self.create_line(x + 4 + off, y + 5 + off, x + w - 4 + off, y + 5 + off, fill=DARK)
        else:
            self.create_line(x + 4 + off, y + h - 4 + off, x + w - 4 + off, y + h - 4 + off, fill=DARK, width=2)

    def _button_at(self, e):
        for kind, box in (("x", getattr(self, "_close_box", None)),
                          ("max", getattr(self, "_max_box", None)),
                          ("min", getattr(self, "_min_box", None))):
            if box and self._hit(e, box):
                return kind
        return None

    def _press(self, e):
        kind = self._button_at(e)
        if kind:
            self._pressed_btn = kind
            self._draw()
            return
        self._drag = (e.x_root, e.y_root, self.winfo_toplevel().winfo_x(),
                      self.winfo_toplevel().winfo_y())

    def _hit(self, e, box):
        x, y, bw, bh = box
        return x <= e.x < x + bw and y <= e.y < y + bh

    def _motion(self, e):
        if self._pressed_btn:
            if self._button_at(e) != self._pressed_btn:
                self._pressed_btn = None
                self._draw()
            return
        if not self._drag:
            return
        x0, y0, wx, wy = self._drag
        self.winfo_toplevel().geometry(f"+{wx + e.x_root - x0}+{wy + e.y_root - y0}")

    def _release(self, e):
        kind = self._button_at(e)
        pressed = self._pressed_btn
        self._pressed_btn = None
        if pressed:
            self._draw()
        self._drag = None
        if not kind or kind != pressed:
            return
        if kind == "x" and self._on_close:
            self._on_close()
        elif kind == "max" and self._on_max:
            self._on_max()
        elif kind == "min" and self._on_min:
            self._on_min()


class ScrollFrame(tk.Frame):
    """A vertical scrolling viewport with classic scrollbar."""

    def __init__(self, master, bg=FACE, **kw):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, **kw)
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0, width=1, height=1)
        self.vsb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                width=px(16), bd=1, relief="raised")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self.inner = tk.Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._resize_viewport)
        self.canvas.bind("<Configure>", self._resize_viewport)
        self.winfo_toplevel().bind("<MouseWheel>", self._wheel, add="+")

    def _resize_viewport(self, event):
        height = self.canvas.winfo_height()
        content = self.inner.winfo_reqheight()
        if content > height and not self.vsb.winfo_manager():
            self.vsb.pack(side="right", fill="y")
        elif content <= height and self.vsb.winfo_manager():
            self.vsb.pack_forget()
        self.canvas.itemconfigure(self._win, width=self.canvas.winfo_width(),
                                  height=max(height, content))
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _wheel(self, event):
        if self.vsb.winfo_manager() and str(event.widget).startswith(str(self) + "."):
            self.canvas.yview_scroll(int(-event.delta / 120), "units")


def draw_check(canvas, x, y, checked, bg=FACE):
    canvas.create_rectangle(x, y, x + 12, y + 12, fill=WHITE, outline=SHADOW)
    canvas.create_line(x, y, x + 12, y, fill=SHADOW)
    canvas.create_line(x, y, x, y + 12, fill=SHADOW)
    if checked:
        canvas.create_line(x + 3, y + 6, x + 5, y + 9, fill=DARK, width=2)
        canvas.create_line(x + 5, y + 9, x + 10, y + 3, fill=DARK, width=2)


class CheckBox98(tk.Frame):
    """Classic check box: 13px sunken box + label, the whole row is clickable."""

    def __init__(self, master, text="", checked=False, command=None, bg=FACE,
                 font=UI_FONT, **kw):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, **kw)
        self._checked = bool(checked)
        self._command = command
        self._bg = bg
        self._font = tkfont.Font(font=font)
        h = max(px(18), self._font.metrics("linespace") + px(4))
        self._box = tk.Canvas(self, width=px(18), height=h, bg=bg, bd=0,
                              highlightthickness=0, cursor="hand2")
        self._box.pack(side="left")
        self._lbl = tk.Label(self, text=text, bg=bg, fg=TEXT, font=font,
                             bd=0, anchor="w", cursor="hand2")
        self._lbl.pack(side="left", padx=(px(3), 0))
        self._h = h
        for w in (self, self._box, self._lbl):
            w.bind("<Button-1>", self._toggle)
        self._draw()

    def _draw(self):
        c = self._box
        c.delete("all")
        c.configure(height=self._h)
        b = px(13)
        x, y = px(2), (self._h - b) // 2
        c.create_rectangle(x, y, x + b, y + b, fill=WHITE, outline=SHADOW)
        c.create_line(x, y, x + b, y, fill=SHADOW)
        c.create_line(x, y, x, y + b, fill=SHADOW)
        c.create_line(x + 1, y + b, x + b, y + b, fill=LIGHT)
        c.create_line(x + b, y + 1, x + b, y + b, fill=LIGHT)
        if self._checked:
            w = max(2, px(2))
            c.create_line(x + px(3), y + px(6), x + px(5), y + px(9),
                          fill=DARK, width=w)
            c.create_line(x + px(5), y + px(9), x + px(10), y + px(3),
                          fill=DARK, width=w)

    def _toggle(self, _e=None):
        self._checked = not self._checked
        self._draw()
        if self._command:
            self._command(self._checked)

    def checked(self):
        return self._checked

    def set_checked(self, v, notify=False):
        self._checked = bool(v)
        self._draw()
        if notify and self._command:
            self._command(self._checked)
