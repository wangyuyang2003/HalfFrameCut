"""裁切线附近的原图像素。跟随主图中的指针高度，不参与文件导出。"""
import tkinter as tk

from PIL import ImageTk

from .viewer import LINE_CYAN, LINE_RED
from .w98 import FACE, FIELD, SHADOW, SMALL_FONT, TEXT, px


class Loupe(tk.Canvas):
    def __init__(self, master, viewer, editable):
        super().__init__(master, width=1, height=1, bd=0, highlightthickness=0, bg=FACE)
        self.viewer = viewer
        self.editable = editable
        self._frame = self._photo = self._request = None
        self._row = self._target = None
        self.bind("<Configure>", self.refresh)
        self.bind("<Button-1>", self._place_line)
        for event in ("<Motion>", "<B1-Motion>", "<ButtonPress-1>"):
            viewer.canvas.bind(event, self._follow, add="+")

    def _follow(self, event):
        v = self.viewer
        if v.mode != "original" or not v.has_image():
            return
        y = int((event.y - v._oy) / v.zoom())
        if 0 <= y < v.size()[1]:
            self._row = y
            self.refresh()

    def refresh(self, event=None):
        if self._request is None:
            self._request = self.after_idle(self._draw)

    def _draw(self):
        self._request = None
        v = self.viewer
        image = v.source
        w, h = self.winfo_width(), self.winfo_height()
        top = px(25)
        if image is None or h < top + px(30) or w < px(160):
            self.delete("all")
            self.configure(cursor="")
            self._frame = self._photo = self._target = self._row = None
            return
        if not self._frame or self._frame[0] != id(image):
            self._row = image.height // 2
        left, right = v.lines()
        active = v.active()
        x = left if active == "L" else right
        height = min(image.height, h - top - 4)
        start = max(0, min(image.height-height, self._row-height//2))
        key = (id(image), w, h, start, active, left, right)
        if self._frame == key:
            return
        self._frame = key
        self.delete("all")
        self.configure(cursor="crosshair")
        mid = w//2
        origin = x - mid
        label = "左线 L" if active == "L" else "右线 R"
        self.create_text(1, top//2, anchor="w", fill=TEXT, font=SMALL_FONT, text=f"{label}   100%")
        self.create_text(w-1, top//2, anchor="e", fill="#404040", font=SMALL_FONT, text="单击微调位置")
        region = image.crop((origin+2, start, origin+w-2, start+height))
        self._photo = ImageTk.PhotoImage(region)
        self.create_rectangle(0, top-1, w-1, top+height+1, outline=SHADOW, fill=FIELD)
        self.create_image(2, top, image=self._photo, anchor="nw")
        for pos, color in ((left, LINE_RED), (right, LINE_CYAN)):
            col = pos - origin
            if 2 <= col < w-2:
                self.create_line(col, top, col, top+height, fill=color, width=1)
                if pos == x:
                    self.create_polygon(col-5, top, col+5, top, col, top+6, fill=color, outline=FIELD)
        self._target = (image, active, origin, top, height)

    def _place_line(self, event):
        if not self._target or not self.editable():
            return
        image, active, origin, top, height = self._target
        v = self.viewer
        if image is not v.source or active != v.active() or not top <= event.y < top+height:
            return
        left, right = v.lines()
        x = origin + event.x
        if active == "L":
            left = x
        else:
            right = x
        if 0 < left < right < image.width:
            v.set_lines(left, right)
            v.canvas.focus_set()
