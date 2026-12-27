"""审阅窗口：可缩放/平移的画布 + 两条可拖动的竖直裁切线（Win98 风格）。"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from PIL import Image, ImageTk

from core.framing import edge_rows, preview_pair
from . import w98

ZOOMS = (0.04, 0.06, 0.08, 0.12, 0.17, 0.25, 0.33, 0.5, 0.67, 1.0, 1.5, 2.0, 3.0)
LINE_RED = "#ff2020"
LINE_CYAN = "#00d0ff"
DISCARD_STIPPLE = "gray12"
DISCARD_FILL = "#b03030"


class Viewer(tk.Frame):
    """中间审阅区。图片只用降采样预览，绝不参与导出。"""

    def __init__(self, master, on_change: Optional[Callable[[int, int], None]] = None,
                 on_status: Optional[Callable[[str], None]] = None,
                 on_zoom: Optional[Callable[[float], None]] = None,
                 on_active=None, on_mode=None):
        super().__init__(master, bg=w98.DARK, bd=0, highlightthickness=0)
        self.canvas = tk.Canvas(self, bg=w98.VIEWBG, bd=0, highlightthickness=0,
                                takefocus=1, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self._on_change = on_change
        self._on_status = on_status
        self._on_zoom = on_zoom
        self._on_active, self._on_mode = on_active, on_mode
        self.mode = "original"
        self.show_discard = True
        self._slices = []
        self._empty = ("尚未导入照片", "点击左上方「导入文件夹」，或按 Ctrl+O")
        self._preview_after = None
        self._preview_zoom = 1.0
        self._drag_started = False
        self._img: Optional[Image.Image] = None
        self._levels: dict[float, Image.Image] = {}
        self._size = (0, 0)
        self._zoom = 0.1
        self._ox = 0.0
        self._oy = 0.0
        self._left = 0
        self._right = 0
        self._active = "L"
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._drag_line: Optional[str] = None
        self._pan: Optional[tuple[float, float, float, float]] = None
        self._last_fit = 0.1

        self.canvas.bind("<Configure>", lambda e: self._on_resize())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-Button-1>", self._on_double)
        self.canvas.bind("<ButtonPress-2>", self._on_pan_start)
        self.canvas.bind("<B2-Motion>", self._on_pan_move)
        self.canvas.bind("<ButtonRelease-2>", lambda e: setattr(self, "_pan", None))
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_hover)

    # ------------------------------------------------------------ 数据
    def attach(self, img: Image.Image, levels: dict, size: tuple[int, int],
               left: int, right: int) -> None:
        self._img = img
        self._levels = levels
        self._size = size
        self._left = max(1, min(size[0] - 2, int(left)))
        self._right = max(self._left + 1, min(size[0] - 1, int(right)))
        self._last_fit = self._fit_zoom()
        self._zoom = self._last_fit
        self._center_on(self._size[0] // 2, self._size[1] // 2)
        self._render()
        self._draw_overlays()
        if self._on_zoom:
            self._on_zoom(self._zoom)

    def clear(self, title="尚未导入照片", detail="点击左上方「导入文件夹」，或按 Ctrl+O") -> None:
        self._cancel_preview()
        self._img = self._photo = None
        self._levels = {}
        self._slices.clear()
        self._drag_line = self._pan = None
        self._size = (0, 0)
        self._empty = (title, detail)
        self.canvas.delete("all")
        self._draw_empty()

    @property
    def source(self):
        return self._img

    @property
    def continuing_drag(self):
        return self._drag_line is not None and self._drag_started

    def _cancel_preview(self):
        if self._preview_after is not None:
            self.after_cancel(self._preview_after)
            self._preview_after = None

    def set_mode(self, mode: str):
        if mode not in ("original", "pair", "edge"):
            raise ValueError(mode)
        self._cancel_preview()
        self._drag_line = self._pan = None
        self.mode = mode
        self.canvas.configure(cursor="crosshair" if mode == "original" else "hand2")
        self._render()
        self._draw_overlays()
        if self._on_mode:
            self._on_mode(mode)

    def _inspect(self):
        """成片在同一比例下展示。边缘检查始终为 1:1，所有标注均在照片外。"""
        self._preview_after = None
        if not self._img or self.mode == "original":
            return
        cv, px = self.canvas, w98.px
        cv.delete("all")
        self._slices.clear()
        self._photo = None
        w, h = cv.winfo_width(), cv.winfo_height()
        gap, margin = px(20), px(8)
        mid = w // 2
        left, right = self.lines()
        def place(im, x, y):
            photo = ImageTk.PhotoImage(im)
            self._slices.append(photo)
            cv.create_image(x, y, image=photo, anchor="nw", tags="inspect")

        def caption(x, y, text, color="#eeeeee", anchor="center"):
            cv.create_text(x, y, text=text, fill=color, font=w98.UI_FONT, anchor=anchor)

        if self.mode == "pair":
            a, b = preview_pair(self._img, left, right, w - gap - 2*margin, h - px(76))
            self._preview_zoom = a[2]
            x = (w - a[0].width - b[0].width - gap) // 2
            y = (h - a[0].height) // 2
            for (im, width, _), label, color in ((a, "A  左图", "#ff8a80"), (b, "B  右图", LINE_CYAN)):
                place(im, x, y)
                caption(x + im.width // 2, y - px(18), f"{label}    {width} × {self._img.height}", color)
                x += im.width + gap
                if label.startswith("A"):
                    self._divider = x - gap // 2
            caption(mid, h - px(14), "仅显示保留区域   ·   单击选线，双击检查边缘，P 返回原图")
        else:
            self._divider = mid
            self._preview_zoom = 1.0
            # 各显示最多 80 列实际丢弃像素。标线占独立间隙，不遮挡检查区域。
            sample = min(80, w//10) if self.show_discard else 0
            ax, bx = mid - gap // 2 - sample, mid + gap // 2 + sample
            if sample:
                caption(mid, px(18), "裁掉区", "#ffce81")
            caption(ax, px(18), f"A  右边缘   ·   最后一列 x = {left-1}", "#ff8a80", "e")
            caption(bx, px(18), f"B  左边缘   ·   第一列 x = {right}", LINE_CYAN, "w")
            row_h = max(1, (h - px(66)) // 3)
            rows = edge_rows(self._img, left, right, max(1, ax-px(50)), row_h - px(6))
            for i, (top, a, b) in enumerate(rows):
                y = px(34) + i*row_h + (row_h-a.height)//2
                place(a, ax - a.width, y)
                place(b, bx, y)
                if sample:
                    split = (left + right + 1)//2
                    lside, rside = min(sample, split-left), min(sample, right-split)
                    if lside:
                        place(self._img.crop((left, top, left+lside, top+a.height)), ax+5, y)
                    if rside:
                        place(self._img.crop((right-rside, top, right, top+b.height)), bx-5-rside, y)
                    cv.create_line(mid, y, mid, y+a.height, fill="#736251", dash=(2, 4))
                caption(px(24), y + a.height//2, ("上部", "中部", "下部")[i])
                for x, color in ((ax + 2, LINE_RED), (bx - 3, LINE_CYAN)):
                    cv.create_line(x, y, x, y+a.height, fill=color, width=2)
            caption(mid, h - px(15), "100% 原始像素   ·   单击选线，← → 微调，D 对照裁掉区，E 返回原图")
        if self._on_zoom:
            self._on_zoom(self.zoom())

    def _draw_empty(self) -> None:
        cv = self.canvas
        cv.delete("empty")
        w = max(1, cv.winfo_width())
        h = max(1, cv.winfo_height())
        cv.create_text(w // 2, h // 2 - w98.px(10),
                       text=self._empty[0],
                       fill="#a0a0a0", font=("宋体", 11), tags="empty")
        cv.create_text(w // 2, h // 2 + w98.px(12),
                       text=self._empty[1],
                       fill="#707070", font=("宋体", 9), tags="empty")

    def has_image(self) -> bool:
        return self._img is not None

    def size(self) -> tuple[int, int]:
        return self._size

    def lines(self) -> tuple[int, int]:
        return self._left, self._right

    def set_lines(self, left: int, right: int, notify: bool = True) -> None:
        if self._img is None:
            return
        w = self._size[0]
        self._left = max(1, min(w - 2, int(left)))
        self._right = max(self._left + 1, min(w - 1, int(right)))
        if self.mode == "edge":
            self._inspect()
        elif self.mode == "pair":
            self._cancel_preview()
            self._preview_after = self.after(75, self._inspect)
        else:
            self._draw_overlays()
        if notify and self._on_change:
            self._on_change(self._left, self._right)

    def nudge(self, delta: int) -> None:
        if self._img is None:
            return
        if self._active == "L":
            self.set_lines(min(self._right - 1, self._left + delta), self._right)
        else:
            self.set_lines(self._left, self._right + delta)

    def set_active(self, which: str) -> None:
        self._active = "L" if which == "L" else "R"
        if self._on_active:
            self._on_active(self._active)
        self._draw_overlays()

    def active(self) -> str:
        return self._active

    # ------------------------------------------------------------ 视图
    def zoom(self) -> float:
        return self._zoom if self.mode == "original" else self._preview_zoom

    def _fit_zoom(self) -> float:
        if not self._img:
            return 0.1
        cw = max(50, self.canvas.winfo_width() - w98.px(8))
        ch = max(50, self.canvas.winfo_height() - w98.px(8))
        return min(cw / self._size[0], ch / self._size[1])

    def fit(self) -> None:
        if not self._img:
            return
        if self.mode != "original":
            self.set_mode("original")
        self._last_fit = self._fit_zoom()
        self._zoom = self._last_fit
        self._center_on(self._size[0] // 2, self._size[1] // 2)
        self._render()
        self._draw_overlays()
        if self._on_zoom:
            self._on_zoom(self._zoom)

    def zoom_to(self, z: float, cx: Optional[float] = None, cy: Optional[float] = None) -> None:
        if not self._img:
            return
        if self.mode != "original":
            self.set_mode("original")
            cx = cy = None
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cx is None:
            cx, cy = cw / 2, ch / 2
        sx = (cx - self._ox) / self._zoom
        sy = (cy - self._oy) / self._zoom
        self._zoom = max(ZOOMS[0], min(ZOOMS[-1], z))
        self._ox = cx - sx * self._zoom
        self._oy = cy - sy * self._zoom
        self._render()
        self._draw_overlays()
        if self._on_zoom:
            self._on_zoom(self._zoom)

    def zoom_step(self, direction: int, cx: Optional[float] = None,
                  cy: Optional[float] = None) -> None:
        z = self._zoom
        if direction > 0:
            nxt = next((v for v in ZOOMS if v > z * 1.02), ZOOMS[-1])
        else:
            nxt = next((v for v in reversed(ZOOMS) if v < z * 0.98), ZOOMS[0])
        self.zoom_to(nxt, cx, cy)

    def show_at(self, zoom: float, sx: float, sy: float) -> None:
        if not self._img:
            return
        if self.mode != "original":
            self.set_mode("original")
        self._zoom = max(ZOOMS[0], min(ZOOMS[-1], zoom))
        self._center_on(sx, sy)
        self._render()
        self._draw_overlays()
        if self._on_zoom:
            self._on_zoom(self._zoom)

    def center_on_line(self, which: str = "L") -> None:
        if not self._img:
            return
        x = self._left if which == "L" else self._right
        self._center_on(x, self._size[1] // 2)
        self._render()
        self._draw_overlays()

    def _center_on(self, sx: float, sy: float) -> None:
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        self._ox = cw / 2 - sx * self._zoom
        self._oy = ch / 2 - sy * self._zoom
        self._clamp()

    def _clamp(self) -> None:
        if not self._img:
            return
        if self._zoom >= 1.0:
            self._ox = float(round(self._ox))
            self._oy = float(round(self._oy))
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        iw = self._size[0] * self._zoom
        ih = self._size[1] * self._zoom
        margin = w98.px(40)
        if iw <= cw:
            self._ox = (cw - iw) / 2
        else:
            self._ox = min(margin, max(cw - iw - margin, self._ox))
        if ih <= ch:
            self._oy = (ch - ih) / 2
        else:
            self._oy = min(margin, max(ch - ih - margin, self._oy))

    # ------------------------------------------------------------ 渲染
    def _level_for(self, zoom: float) -> tuple[Image.Image, float]:
        best = 1.0
        for f in self._levels:
            if f >= zoom * 0.999:
                best = min(best, f)
        return self._levels.get(best, self._img), best

    def _render(self) -> None:
        if not self._img:
            return
        self._cancel_preview()
        if self.mode != "original":
            self._inspect()
            return
        if self._slices:
            self.canvas.delete("all")
            self._slices.clear()
        cv = self.canvas
        cv.delete("img")
        cv.delete("empty")
        cw = max(1, cv.winfo_width())
        ch = max(1, cv.winfo_height())
        W, H = self._size
        z = self._zoom
        self._clamp()
        level, f = self._level_for(z)
        lw, lh = level.size
        sx0 = max(0, int((0 - self._ox) / z) - 1)
        sx1 = min(W, int((cw - self._ox) / z) + 2)
        sy0 = max(0, int((0 - self._oy) / z) - 1)
        sy1 = min(H, int((ch - self._oy) / z) + 2)
        if sx1 <= sx0 or sy1 <= sy0:
            self._photo = None
            return
        bx0 = max(0, int(sx0 * f))
        bx1 = min(lw, max(bx0 + 1, int(round(sx1 * f))))
        by0 = max(0, int(sy0 * f))
        by1 = min(lh, max(by0 + 1, int(round(sy1 * f))))
        region = level.crop((bx0, by0, bx1, by1))
        tw = max(1, int(round(region.width / f * z)))
        th = max(1, int(round(region.height / f * z)))
        if (tw, th) != region.size:
            region = region.resize((tw, th), Image.LANCZOS)
        self._photo = ImageTk.PhotoImage(region)
        px = self._ox + (bx0 / f) * z
        py = self._oy + (by0 / f) * z
        cv.create_image(px, py, image=self._photo, anchor="nw", tags="img")
        cv.tag_lower("img")

    def _draw_overlays(self) -> None:
        if not self._img or self.mode != "original":
            return
        cv = self.canvas
        cv.delete("ov")
        W, H = self._size
        z = self._zoom
        x_l = self._ox + self._left * z
        x_r = self._ox + self._right * z
        y0 = self._oy
        y1 = self._oy + H * z
        top = max(0, y0)
        bot = min(cv.winfo_height(), y1)

        if x_r > x_l:
            cv.create_rectangle(x_l + 1, top, x_r - 1, bot, fill=DISCARD_FILL,
                                outline="", stipple=DISCARD_STIPPLE, tags="ov")
            if x_r - x_l > w98.px(12):
                cv.create_text((x_l + x_r) / 2, (top + bot) / 2, text="裁掉",
                               fill="#ffd0d0", font=("宋体", 8), angle=90, tags="ov")

        thumb = w98.px(7)
        for x, color, name in ((x_l, LINE_RED, "L"), (x_r, LINE_CYAN, "R")):
            is_active = (name == self._active)
            if is_active:
                cv.create_line(x - 1, top, x - 1, bot, fill="#ffffff", tags="ov")
                cv.create_line(x + 1, top, x + 1, bot, fill="#ffffff", tags="ov")
            cv.create_line(x, top, x, bot, fill=color, width=1, tags="ov")
            hy = max(2, top + 1)
            cv.create_polygon(x - thumb, hy, x + thumb, hy, x, hy + thumb,
                              fill=color, outline="#ffffff", tags="ov")
            cv.create_text(x, hy + thumb + w98.px(9), text=name, fill="#ffffff",
                           font=("宋体", 8, "bold"), tags="ov")

        cv.create_rectangle(self._ox, self._oy, self._ox + W * z, self._oy + H * z,
                            outline=w98.SHADOW, tags="ov")
        cv.tag_raise("ov")

    # ------------------------------------------------------------ 交互
    def _on_resize(self) -> None:
        if not self._img:
            self._draw_empty()
            return
        if abs(self._zoom - self._last_fit) < 1e-8 and self.mode == "original":
            self.fit()
            return
        self._clamp()
        self._render()
        self._draw_overlays()

    def _hit_line(self, x: int) -> Optional[str]:
        z = self._zoom
        xl = self._ox + self._left * z
        xr = self._ox + self._right * z
        tol = max(5, w98.px(8))
        dl, dr = abs(x - xl), abs(x - xr)
        if min(dl, dr) <= tol:
            if abs(dl - dr) < 0.5:
                return self._active
            return "L" if dl < dr else "R"
        return None

    def _on_hover(self, e) -> None:
        if not self._img:
            return
        if self.mode != "original":
            return
        near = self._hit_line(e.x)
        self.canvas.configure(cursor="sb_h_double_arrow" if near else "crosshair")
        if self._on_status:
            sx = int((e.x - self._ox) / self._zoom)
            sy = int((e.y - self._oy) / self._zoom)
            if 0 <= sx < self._size[0] and 0 <= sy < self._size[1]:
                self._on_status("x=%d  y=%d   ·   拖动红线/青线可调整，滚轮缩放" % (sx, sy))

    def _on_press(self, e) -> None:
        if not self._img:
            return
        self.canvas.focus_set()
        if self.mode != "original":
            self.set_active("L" if e.x < self._divider else "R")
            return
        hit = self._hit_line(e.x)
        if hit:
            self._drag_line = hit
            self._drag_started = False
            self.set_active(hit)
            if self._on_status:
                self._on_status("正在拖动 %s 线：%d px" % ("左" if hit == "L" else "右",
                                                          self._left if hit == "L" else self._right))
        else:
            self._pan = (e.x, e.y, self._ox, self._oy)

    def _on_drag(self, e) -> None:
        if not self._img:
            return
        if self._drag_line:
            sx = int(round((e.x - self._ox) / self._zoom))
            before = self.lines()
            if self._drag_line == "L":
                self.set_lines(min(sx, self._right - 1), self._right)
            else:
                self.set_lines(self._left, max(sx, self._left + 1))
            if before != self.lines():
                self._drag_started = True
        elif self._pan:
            x0, y0, ox, oy = self._pan
            self._ox = ox + (e.x - x0)
            self._oy = oy + (e.y - y0)
            self._render()
            self._draw_overlays()

    def _on_release(self, _e) -> None:
        self._drag_line = None
        self._pan = None

    def _on_double(self, e) -> None:
        if not self._img:
            return
        if self.mode != "original":
            self.set_mode("edge" if self.mode == "pair" else "original")
            return
        if abs(self._zoom - 1.0) < 1e-6:
            self.fit()
        else:
            self.zoom_to(1.0, e.x, e.y)

    def _on_pan_start(self, e) -> None:
        if self.mode != "original":
            return
        self._pan = (e.x, e.y, self._ox, self._oy)

    def _on_pan_move(self, e) -> None:
        if self._pan:
            x0, y0, ox, oy = self._pan
            self._ox = ox + (e.x - x0)
            self._oy = oy + (e.y - y0)
            self._render()
            self._draw_overlays()

    def _on_wheel(self, e) -> None:
        if not self._img:
            return
        if self.mode == "original":
            self.zoom_step(1 if e.delta > 0 else -1, e.x, e.y)
