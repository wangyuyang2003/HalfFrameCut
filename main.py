"""半格裁切工具（HalfFrame Cut）—— Windows 98 风格界面。

把半格相机（如 Pentax 17）的一格底片扫描图拆成左右两张：
    左图 = src[0 : L]，右图 = src[R : W]，高度全保留
只做整数像素矩形裁剪，不缩放、不重采样；JPEG 一律 quality=100 + 4:4:4。

自绘标题栏、模态菜单、27px 工具条按钮、50px 列表行、底部导航按钮。
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog
from typing import Optional

from PIL import Image, ImageDraw, ImageTk

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, APP_DIR)

from core import exporter, gutter, session
from core.session import Item, Stamp, natural_key as _natural_key
from core.state import StateStore, InstanceLock
from core.workers import ImageWorkers, detect_roll
from ui import w98, winfw
from ui.layout import (APP_TITLE, APP_VERSION, WINDOW_TITLE, FORMATS, FORMAT_DESC,
                       ROW_H, THUMB_W, THUMB_H, Layout)
from ui.w98 import (FACE, FIELD, NAVY, SHADOW, SMALL_FONT, TEXT, UI_FONT, WHITE,
                    Bevel, Button98, Label98, TitleBar98, px)

STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or APP_DIR, "HalfFrameCut")
STATE_PATH = os.path.join(STATE_DIR, "state.json")


def _resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


def make_icon(size: int) -> Optional[ImageTk.PhotoImage]:
    """程序图标：两个画幅 + 中间黑边 + 红/青裁切线。"""
    try:
        s = max(8, int(size))
        k = s / 256.0
        img = Image.new("RGBA", (s, s), (192, 192, 192, 255))
        d = ImageDraw.Draw(img)

        def r(x0, y0, x1, y1, fill):
            a, b = int(x0 * k), int(y0 * k)
            c, e = max(a, int(x1 * k) - 1), max(b, int(y1 * k) - 1)
            d.rectangle([a, b, c, e], fill=fill)

        r(0, 0, 256, 6, (255, 255, 255, 255))
        r(0, 0, 6, 256, (255, 255, 255, 255))
        r(0, 250, 256, 256, (10, 10, 10, 255))
        r(250, 0, 256, 256, (10, 10, 10, 255))
        r(20, 44, 236, 212, (8, 8, 10, 255))
        lw, rw = 24, 148
        r(lw, 50, rw, 206, (176, 200, 224, 255))
        r(lw, 150, rw, 206, (150, 170, 120, 255))
        d.polygon([(lw * k, 152 * k), (70 * k, 96 * k), (112 * k, 152 * k)],
                  fill=(120, 140, 160, 255))
        d.polygon([(86 * k, 152 * k), (128 * k, 108 * k), (148 * k, 152 * k)],
                  fill=(96, 116, 140, 255))
        r(rw, 50, rw + 40, 206, (8, 8, 10, 255))
        r(rw + 40, 50, 232, 206, (24, 28, 48, 255))
        d.ellipse([176 * k, 92 * k, 212 * k, 128 * k], fill=(236, 168, 92, 255))
        r(rw + 40, 150, 232, 206, (60, 52, 70, 255))
        if s >= 24:
            r(rw - 1, 14, rw + 2, 236, (220, 40, 40, 255))
            r(rw + 39, 14, rw + 42, 236, (40, 200, 240, 255))
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


class App(Layout):
    def __init__(self, state_path=None):
        self.store = StateStore(state_path or STATE_PATH,
                                None if state_path else os.path.join(APP_DIR, "state.json"))
        self._cancel = threading.Event()
        self._save_after = None
        self.by_path = {}
        self._rows = []
        self._thumb_dirty = False
        self._single_job = 0
        self._batch_revision = {}
        self._dialog_open = False
        self.explicit_files = False
        self.items: list[Item] = []
        self.folder = ""
        self.out_dir = ""
        self.fmt = "JPEG"
        self.verify = True
        self.overwrite = True
        self.current = -1
        self.filter = "all"
        self.ui_queue: queue.Queue = queue.Queue()
        self._detecting = False
        self._exporting = False
        self._loading = False
        self._thumb_wanted: set[str] = set()
        self._thumb_images: dict[str, ImageTk.PhotoImage] = {}
        self._maximized = False
        self._restore_geo = ""
        self._closing = False
        self._state: dict = {}

        self._setup_window()
        self._row_h = px(ROW_H)
        self.images = ImageWorkers(self.ui_queue, (px(THUMB_W), px(THUMB_H)))
        self._load_state()
        self._build()
        self.root.deiconify()
        self.root.after(60, lambda: winfw.add_taskbar_tab(winfw.hwnd_appwindow(self.root)))
        self.root.after(60, self._poll_queue)
        self.viewer.clear()
        self._refresh_all()
        self.root.after(120, self._reopen_last_folder)

    # ============================================================ 窗口
    def _setup_window(self) -> None:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        work, dpi = winfw.monitor_work_area()
        self._work_area = work
        work_w = work.right - work.left
        work_h = work.bottom - work.top
        base_w, base_h = 1500, 950
        scale = min(dpi / 96.0, (work_w - 24) / base_w, max(0.9, (work_h - 64) / base_h))
        scale = max(0.65, min(2.2, scale))
        self.ui_scale = scale
        w98.set_scale(scale)

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HalfFrameCut")
        except Exception:
            pass
        self.root = tk.Tk()
        self.root.withdraw()
        try:
            self.root.tk.call("tk", "scaling", 1.333333 * scale)
        except Exception:
            pass
        self.root.title(WINDOW_TITLE)
        self._app_icon_large = make_icon(64)
        self._app_icon_small = make_icon(16)
        if self._app_icon_large is not None:
            try:
                self.root.iconphoto(True, self._app_icon_large)
            except Exception:
                pass
        try:
            ico = _resource("app.ico")
            if os.path.exists(ico):
                self.root.iconbitmap(default=ico)
        except Exception:
            pass
        self.root.overrideredirect(True)
        self.root.configure(bg=FACE)
        self.root.report_callback_exception = self._on_callback_error
        w, h = min(px(base_w), work_w - 12), min(px(base_h), work_h - 24)
        x = work.left + max(0, (work_w - w) // 2)
        y = work.top + max(0, (work_h - h) // 2)
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self._restore_geo = "%dx%d+%d+%d" % (w, h, x, y)

    # ============================================================ 导入与列表
    def _set_items(self, paths: list[str], keep: bool = False) -> None:
        self._cancel.set()
        self._cancel = threading.Event()
        self._detecting = False
        self._loading = False
        self.images.reset()
        old = {it.path: it for it in self.items} if keep else {}
        self._thumb_images = {k: v for k, v in self._thumb_images.items() if k in old}
        self._thumb_wanted.clear()
        self.items = []
        records = self._state.get("crops", {})
        for path in paths:
            it = old.get(path)
            if it is None:
                it = Item(path)
                it.restore(records.get(path))
            self.items.append(it)
        self.by_path = {it.path: it for it in self.items}
        self.current = -1
        self.viewer.clear("正在准备照片…", "")
        if self.items:
            self._empty_hint.place_forget()
        else:
            self._empty_hint.place(relx=0.5, rely=0.34, anchor="center")
        self.filter = "all"
        for key, button in self.filter_btns.items():
            button.set_down(key == self.filter)
        self._refresh_all()

    def _open_paths(self, paths, selected=""):
        self._set_items(paths)
        self.select_item(self.by_path.get(selected) or self.items[0])
        needed = [it.path for it in self.items if not it.ready]
        if needed:
            self._detect_paths(needed)
        else:
            self._set_msg("已恢复 %d 张的裁切线和审核进度" % len(paths))

    def _reopen_last_folder(self):
        if self._closing or self.items:
            return
        if self.store.warning:
            self._dialog("审核进度", self.store.warning, kind="warn")
        folder = self._state.get("folder", "")
        if not folder:
            return
        try:
            files = self._state.get("files")
            self.explicit_files = isinstance(files, list)
            paths = ([p for p in files if isinstance(p, str) and os.path.isfile(p)]
                     if self.explicit_files else session.scan(folder))
        except OSError as exc:
            self._set_msg("上次的文件夹无法访问：%s" % exc)
            return
        if paths:
            self.folder = folder
            self.out_dir = self.out_dir or self._default_outdir(folder)
            self._open_paths(paths, self._state.get("current", ""))

    def open_folder(self):
        if self._exporting or self._dialog_open:
            return
        folder = filedialog.askdirectory(title="选择底片扫描图所在文件夹",
                                          initialdir=self.folder or os.path.expanduser("~"))
        if not folder:
            return
        folder = os.path.normpath(folder)
        try:
            files = session.scan(folder)
        except OSError as exc:
            self._dialog("导入", "打不开这个文件夹：%s" % exc, kind="error")
            return
        if not files:
            self._dialog("导入", "这个文件夹里没有图片文件。", kind="warn")
            return
        if self.items and not self._save_state():
            return
        self.folder, self.explicit_files = folder, False
        self.out_dir = self._default_outdir(folder)
        self._open_paths(files)
        self._save_state()

    def add_files(self):
        if self._exporting or self._dialog_open:
            return
        files = filedialog.askopenfilenames(
            title="添加图片", initialdir=self.folder or os.path.expanduser("~"),
            filetypes=[("图片", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp")])
        seen = {os.path.normcase(p) for p in self.by_path}
        new = []
        for path in sorted(files, key=_natural_key):
            path = os.path.normpath(path)
            if os.path.normcase(path) not in seen:
                new.append(path)
                seen.add(os.path.normcase(path))
        if not new:
            return
        if not self.items:
            self.folder = os.path.dirname(new[0])
            self.out_dir = self._default_outdir(self.folder)
        self.explicit_files = True
        self._set_items([it.path for it in self.items] + new, keep=True)
        self.select_item(self.by_path[new[0]])
        self._detect_paths([it.path for it in self.items if not it.ready])
        self._save_state()

    @staticmethod
    def _default_outdir(folder: str) -> str:
        return os.path.join(folder, "裁切")

    def _filtered(self):
        return session.filtered(self.items, self.filter)

    def set_filter(self, key: str):
        self.filter = key
        for k, btn in self.filter_btns.items():
            btn.set_down(k == key)
        rows = self._filtered()
        if rows and self._cur() not in rows:
            self.select_item(rows[0])
        else:
            if not rows and self.items:
                self._single_job += 1
                self.images.token += 1
                self._loading = False
                self.current = -1
                self.viewer.clear("没有符合条件的照片", "切换到「全部」查看当前列表")
            self._refresh_all()
            if rows:
                self._scroll_to(self._cur())
            else:
                self._set_msg("没有符合筛选条件的照片")

    def _on_list_scroll(self, first, last):
        self.list_vsb.set(first, last)
        self._paint_rows()

    def _draw_rows(self):
        rows = self._filtered()
        self._rows = rows
        self.count_lbl.configure(text="共 %d 张" % len(self.items))
        self.need_lbl.configure(text="待审 %d" % sum(not it.reviewed for it in self.items))
        self.filter_btns["low"].set_text("需复核 %d" % len(session.filtered(self.items, "low")))
        cv = self.list_canvas
        cv.configure(scrollregion=(0, 0, max(cv.winfo_width(), 1), max(1, len(rows)*self._row_h)))
        self._paint_rows()

    def _paint_rows(self):
        cv = self.list_canvas
        cv.delete("all")
        start = max(0, self._row_at(0) - 1)
        end = min(len(self._rows), self._row_at(cv.winfo_height()) + 2)
        for i in range(start, end):
            it = self._rows[i]
            self._draw_row(i, it, max(cv.winfo_width(), px(220)), it is self._cur())
            if it.path not in self._thumb_images and it.path not in self._thumb_wanted:
                self._thumb_wanted.add(it.path)
                self.images.thumbs.put((self.images.session, it.path))
        if self.items and not self._rows:
            cv.create_text(cv.winfo_width()//2, px(30), text="没有符合条件的照片",
                           fill=SHADOW, font=UI_FONT)

    def _draw_row(self, i: int, it: Item, w: int, selected: bool) -> None:
        cv = self.list_canvas
        y0 = i * self._row_h
        y1 = y0 + self._row_h - 1
        bg = NAVY if selected else FIELD
        cv.create_rectangle(0, y0, w, y1, fill=bg, outline="")
        if not selected:
            cv.create_line(0, y1, w, y1, fill="#e8e8e8")
        fg = WHITE if selected else TEXT
        sub_fg = "#c8d8ff" if selected else SHADOW

        tx = px(70)
        ty = y0 + px(8)
        # 缩略图
        th = self._thumb_images.get(it.path)
        if th is not None:
            cv.create_image(px(6), y0 + (self._row_h - th.height()) // 2,
                            image=th, anchor="nw")
        else:
            th_w, th_h = px(THUMB_W), px(THUMB_H)
            cv.create_rectangle(px(6), y0 + (self._row_h - th_h) // 2,
                                px(6) + th_w, y0 + (self._row_h + th_h) // 2,
                                fill="#d8d8d8" if not selected else "#3a3a8a",
                                outline=SHADOW)
        name = it.name
        cv.create_text(tx, ty, text=name, anchor="nw", fill=fg, font=UI_FONT)
        if it.ready:
            state = "已审" if it.reviewed else ("需复核" if it.confidence == "low" else "待审")
            sub = "L %d · R %d · %s" % (it.left, it.right, state)
        else:
            sub = it.note
        cv.create_text(tx, ty + px(18), text=sub, anchor="nw", fill=sub_fg, font=SMALL_FONT)
        # 右侧状态点
        bx = w - px(12)
        by = y0 + self._row_h // 2
        if it.failed:
            cv.create_text(bx, by, text="×", fill="#c00000", font=SMALL_FONT, anchor="e")
        elif it.reviewed:
            cv.create_line(bx - px(9), by, bx - px(5), by + px(4), bx, by - px(5),
                           fill="#00a000" if not selected else "#80ff80", width=2)
        elif it.confidence == "low":
            cv.create_text(bx, by, text="!", fill="#c00000" if not selected else "#ff8080",
                           font=("宋体", 9, "bold"), anchor="e")

    def _row_at(self, y: int) -> int:
        return int(self.list_canvas.canvasy(y) // self._row_h)

    def _on_list_click(self, e) -> None:
        self.list_canvas.focus_set()
        idx = self._row_at(e.y)
        rows = self._filtered()
        if 0 <= idx < len(rows):
            self.select_item(rows[idx])

    def _on_list_double(self, e) -> None:
        idx = self._row_at(e.y)
        rows = self._filtered()
        if 0 <= idx < len(rows):
            if rows[idx] is self._cur() and self.viewer.has_image():
                self.confirm_current()
            else:
                self.select_item(rows[idx])

    def _on_list_wheel(self, e) -> None:
        self.list_canvas.yview_scroll(-int(e.delta / 120) * 3, "units")

    def _scroll_to(self, it: Item) -> None:
        rows = self._filtered()
        try:
            i = rows.index(it)
        except ValueError:
            return
        total = max(1, len(rows))
        self.list_canvas.yview_moveto(max(0.0, (i - 3) / total))

    def select_item(self, it: Item, load: bool = True):
        if it not in self.items:
            return
        if self._cur() is it and (self._loading or self.viewer.has_image()):
            return
        self._single_job += 1
        self.images.token += 1
        self._loading = False
        self.current = self.items.index(it)
        self.viewer.clear(it.name, it.note if it.failed else "正在准备照片…")
        self._draw_rows()
        self._scroll_to(it)
        if load and it.ready:
            self._load_image(it)
        self._refresh_status()
        self._refresh_review()

    def select_index(self, index: int):
        if 0 <= index < len(self.items):
            self.select_item(self.items[index])

    def _load_image(self, it: Item):
        self._loading = True
        self.viewer.clear(it.name, "正在载入原图…")
        self._set_msg("正在载入 %s …" % it.name)
        self.images.request(it)

    def _poll_queue(self):
        if self._closing:
            return
        try:
            for _ in range(64):
                try:
                    msg = self.ui_queue.get_nowait()
                except queue.Empty:
                    break
                self._handle(msg)
                if self._closing:
                    break
            if self._thumb_dirty and not self._closing:
                self._thumb_dirty = False
                self._paint_rows()
        finally:
            if not self._closing:
                self.root.after(45, self._poll_queue)

    def _handle(self, msg):
        kind, *args = msg
        if kind == "thumb":
            generation, path, rgb = args
            if generation == self.images.session and path in self.by_path:
                self._thumb_images[path] = ImageTk.PhotoImage(rgb)
                self._thumb_dirty = True
        elif kind in ("image", "load_error"):
            token, path, data, detail = args
            it = self._cur()
            if token != self.images.token or not it or it.path != path:
                return
            self._loading = False
            if kind == "load_error" or data.size != (it.width, it.height):
                reason = data if kind == "load_error" else "照片尺寸有变，请重新检测"
                if kind == "load_error":
                    self._log(detail)
                it.fail(reason)
                self.viewer.clear("打开失败", reason)
                self._refresh_all()
                return
            self.viewer.attach(data, detail, data.size, it.left, it.right)
            self.viewer.canvas.focus_set()
            self._refresh_status()
            self._set_msg("%s · %s" % (it.name, it.note))
        elif kind in ("detect_progress", "export_progress"):
            if len(args) == 4 and args.pop().is_set():
                return
            i, n, name = args
            word = "检测" if kind == "detect_progress" else "导出"
            self.progress.set((i-1) / max(1, n))
            self._set_msg("正在%s %d/%d  %s" % (word, i, n, os.path.basename(name)))
            if word == "导出":
                self.export_lbl.configure(text="正在导出 %d / %d" % (i, n))
        elif kind == "detect_done":
            if len(args) == 4 and args.pop().is_set():
                return
            self._finish_detection(*args)
        elif kind == "single_done":
            job, path, revision, result = args
            it = self._cur()
            if not it or job != self._single_job or path != it.path or it.revision != revision:
                return
            if result[0] == "automatic":
                _, det, stamp = result
                fresh = stamp != it.stamp or not it.ready
                it.apply_detection(det, stamp, reset=True)
                if fresh:
                    self._load_image(it)
                else:
                    self.viewer.set_lines(it.left, it.right, notify=False)
                self._refresh_all()
                self._save_state()
                self._set_msg(it.note)
            else:
                _, left, right = result
                if (left, right) != self.viewer.lines():
                    self.viewer.set_lines(left, right)
                    self._set_msg("已调整到 L %d / R %d，可用 Ctrl+Z 撤销" % (left, right))
                else:
                    self._set_msg("没有检出需要内缩的黑边")
        elif kind == "export_done":
            self._export_summary(*args)
        elif kind == "error":
            origin, message, trace, cancel = args
            if cancel and cancel.is_set():
                return
            self._log(trace)
            if origin == "导出":
                self._set_exporting(False)
            elif origin == "整卷检测":
                self._detecting = False
            self._refresh_all()
            self._dialog(origin + "失败", message, kind="error")

    def _start(self, label, work, cancel=None):
        def guarded():
            try:
                work()
            except Exception as exc:
                if cancel is None or not cancel.is_set():
                    self.ui_queue.put(("error", label, str(exc), traceback.format_exc(), cancel))
        threading.Thread(target=guarded, daemon=True).start()

    def detect_all(self):
        self._detect_paths([it.path for it in self.items])

    def _detect_paths(self, paths: list[str]):
        if not paths or self._detecting or self._exporting:
            return
        self._detecting = True
        self._refresh_status()
        self._single_job += 1
        self._batch_revision = {it.path: it.revision for it in self.items}
        self._set_msg("正在检测中间黑边…")
        self.progress.set(0)
        cancel = self._cancel
        self._start("整卷检测", lambda: detect_roll(paths, self.ui_queue, cancel), cancel)

    def _finish_detection(self, results, errors=None, stamps=None):
        self._detecting = False
        errors = errors or {}
        cur = self._cur()
        changed = False
        for path, det in results.items():
            it = self.by_path.get(path)
            if not it or self._batch_revision.get(path, it.revision) != it.revision:
                continue
            stamp = stamps[path] if stamps else it.stamp
            if it is cur and stamp != it.stamp:
                changed = True
            it.apply_detection(det, stamp)
        for path, reason in errors.items():
            if path in self.by_path:
                self.by_path[path].fail(reason)
        self._batch_revision.clear()
        self._refresh_all()
        if cur is None and self._rows:
            self.select_item(next((it for it in self._rows if it.ready), self._rows[0]))
        elif cur and not cur.ready:
            self.images.token += 1
            self._loading = False
            self.viewer.clear(cur.name, cur.note)
        elif cur and (changed or (not self.viewer.has_image() and not self._loading)):
            self._load_image(cur)
        elif cur:
            self.viewer.set_lines(cur.left, cur.right, notify=False)
        self._refresh_status()
        self._save_state()
        self._set_msg("检测完成 %d 张，待复核 %d 张，失败 %d 张" %
                      (len(results), len(session.filtered(self.items, "low")), len(errors)))
        if errors:
            summary = "\n".join(f"{os.path.basename(p)}  {e}" for p, e in list(errors.items())[:3])
            self._dialog("部分照片无法检测", f"已跳过 {len(errors)} 张，其他照片可以继续审核。\n\n{summary}", kind="warn")

    def _single(self, inset=False):
        it = self._cur()
        if not it or self._detecting or self._exporting or (inset and not self._can_edit()):
            return
        self._single_job += 1
        job, path, revision = self._single_job, it.path, it.revision
        left, right, stamp = it.left, it.right, it.stamp
        label = "自动内缩" if inset else "自动检测"

        def work():
            if inset:
                stamp.check(path)
                result = ("inset", *gutter.auto_inset(gutter.load_probe(path), left, right))
                stamp.check(path)
            else:
                current = Stamp.read(path)
                result = ("automatic", gutter.detect(path), current)
                current.check(path)
            self.ui_queue.put(("single_done", job, path, revision, result))

        self.viewer.canvas.focus_set()
        self._set_msg("正在%s…" % label)
        self._start(label, work, self._cancel)

    def detect_current(self):
        self._single()

    def auto_inset(self):
        self._single(inset=True)

    # ============================================================ 裁切与复核
    def _cur(self) -> Optional[Item]:
        return self.items[self.current] if 0 <= self.current < len(self.items) else None

    def _can_edit(self):
        it = self._cur()
        return bool(it and it.ready and self.viewer.has_image() and not self._loading
                    and not self._dialog_open and not self._exporting)

    def copy_prev(self):
        if not self._can_edit() or self.current <= 0:
            return
        prev, it = self.items[self.current - 1], self._cur()
        if not prev.ready or it.width != prev.width:
            self._set_msg("上一张尚未就绪或原图宽度不同，未沿用裁切线")
            return
        self.viewer.set_lines(prev.left, prev.right)

    def refine_current(self, both=False):
        if not self._can_edit():
            return
        it = self._cur()
        which = "both" if both else self.viewer.active()
        left, right, note = gutter.refine_edges(self.viewer.source, it.left, it.right, which)
        self.viewer.set_lines(left, right)
        self._set_msg(note)
        self.viewer.canvas.focus_set()

    def _on_lines_changed(self, left, right):
        it = self._cur()
        if not self._can_edit():
            if it and it.ready:
                self.viewer.set_lines(it.left, it.right, notify=False)
            return
        if it.move(left, right, continuing=self.viewer.continuing_drag):
            self._after_edit()

    def _after_edit(self):
        self._single_job += 1
        self._refresh_all()
        if self._save_after is not None:
            self.root.after_cancel(self._save_after)
        self._save_after = self.root.after(350, self._save_state)

    def _history(self, forward):
        if self._can_edit() and self._cur().step_history(forward):
            it = self._cur()
            self.viewer.set_lines(it.left, it.right, notify=False)
            self._after_edit()
            self.viewer.canvas.focus_set()
            self._set_msg(("已重做" if forward else "已撤销") + "调线，请确认新的裁切位置")

    def undo(self):
        self._history(False)

    def redo(self):
        self._history(True)

    def _sync_entries(self):
        it = self._cur()
        for entry, value in ((self.ent_l, it.left if it else 0), (self.ent_r, it.right if it else 0)):
            text = str(value) if it and it.ready else ""
            if entry.get() != text:
                entry.set(text)

    def _cancel_entry(self, event):
        self._sync_entries()
        self.viewer.canvas.focus_set()
        return "break"

    def _commit_entry(self, which, done=False):
        if self._can_edit():
            it = self._cur()
            text = (self.ent_l if which == "L" else self.ent_r).get().strip()
            n = int(text) if text.isdecimal() and len(text) <= 9 else -1
            left, right = (n, it.right) if which == "L" else (it.left, n)
            if 0 < left < right < it.width:
                if (left, right) != self.viewer.lines():
                    self.viewer.set_active(which)
                    self.viewer.set_lines(left, right)
            else:
                self._set_msg("位置无效，请输入 0 < L < R < %d 的整数" % it.width)
        self._sync_entries()
        if done:
            self.viewer.canvas.focus_set()
        return "break"

    def _toggle_discard(self):
        if self.viewer.mode != "edge":
            return
        self.viewer.show_discard = not self.viewer.show_discard
        self.viewer.set_mode("edge")

    def _sync_mode(self, mode):
        for w in (self.btn_discard, self.zoom_bar, self.pair_info):
            w.pack_forget()
        self.btn_discard.set_down(self.viewer.show_discard)
        widgets = {"original": self.zoom_bar, "pair": self.pair_info, "edge": self.btn_discard}
        widgets[mode].pack(side="right")
        for k, b in self.mode_btns.items():
            b.set_down(k == mode)
        self._update_zoom_label()
        self.viewer.canvas.focus_set()

    def _toggle_mode(self, mode):
        self.viewer.set_mode("original" if self.viewer.mode == mode else mode)

    def _focus_line(self):
        it = self._cur()
        if it and self.viewer.has_image():
            x = it.left if self.viewer.active() == "L" else it.right
            self.viewer.show_at(1.0, x, it.height//2)

    def _sync_active(self, which):
        self.loupe.refresh()
        for k, b in self.line_btns.items():
            b.set_down(k == which)

    def set_active_line(self, which):
        self.viewer.set_active(which)
        self.viewer.canvas.focus_set()

    def _shift_pair(self, delta):
        if self._can_edit():
            it = self._cur()
            if 0 < it.left + delta and it.right + delta < it.width:
                self.viewer.set_lines(it.left + delta, it.right + delta)

    def _nudge(self, which, delta):
        if self._can_edit():
            self.set_active_line(which)
            self.viewer.nudge(delta)

    def _key_nudge(self, delta, shift):
        if not self._typing():
            self._nudge("R" if shift else self.viewer.active(), delta)
            return "break"

    def _shortcut(self, func):
        if not self._typing() and not self._dialog_open:
            func()
            return "break"

    def _on_tab(self, e=None):
        return self._shortcut(lambda: self.set_active_line("R" if self.viewer.active() == "L" else "L"))

    def _typing(self) -> bool:
        return isinstance(self.root.focus_get(), (tk.Entry, tk.Text))

    def _on_enter(self, e=None):
        return self._shortcut(self.confirm_current)

    def do_fit(self):
        self.viewer.fit()

    def confirm_current(self):
        if not self._can_edit():
            self._set_msg("请等待当前照片载入后再确认")
            return
        it = self._cur()
        try:
            it.stamp.check(it.path)
        except (OSError, ValueError) as exc:
            it.fail(str(exc))
            self.viewer.clear("照片已变更", "请使用 F6 重新检测")
            self._refresh_all()
            self._set_msg(str(exc))
            return
        if it.reviewed:
            self.next_pending()
            return
        self._single_job += 1
        it.reviewed = True
        self._refresh_all()
        if self._save_state():
            self.next_pending()

    def unreview_current(self):
        it = self._cur()
        if it and not self._exporting:
            it.reviewed = False
            self._refresh_all()
            self._save_state()
            self._set_msg("已取消 %s 的「已审」" % it.name)
            self.viewer.canvas.focus_set()

    def mark_all(self):
        pending = [it for it in self.items if it.ready and not it.reviewed]
        if not pending or self._exporting or self._detecting:
            return
        low = sum(it.confidence == "low" for it in pending)
        if self._dialog("批量确认", f"将 {len(pending)} 张标为已审，其中 {low} 张需复核。"
                        "\n请先确认这些照片的裁切位置。",
                        [("全部标记", True, False), ("取消", False, True)], "ask"):
            self._single_job += 1
            for it in pending:
                it.reviewed = True
            self._refresh_all()
            self._save_state()

    def clear_all(self):
        if self._exporting or self._detecting or not any(it.reviewed for it in self.items):
            return
        if self._dialog("清除已审标记", "仅清除本次列表的已审标记，保留所有裁切位置。",
                        [("清除标记", True, False), ("取消", False, True)], "ask"):
            for it in self.items:
                it.reviewed = False
            self._refresh_all()
            self._save_state()

    def next_pending(self):
        index = session.next_pending(self.items, self.current, self.filter == "low")
        if index is None and self.filter == "low":
            self._set_msg("需复核的照片已看完，可切到「待审」继续")
        elif index is not None:
            if self.filter == "reviewed":
                self.set_filter("all")
            self.select_index(index)
        elif any(not it.ready for it in self.items):
            self._set_msg("可用照片已审完，还有检测中或无法读取的照片")
        else:
            self._set_msg("全部审核完了，可以导出了")

    def _navigate(self, delta):
        rows = self._filtered()
        if rows:
            cur = self._cur()
            idx = rows.index(cur) + delta if cur in rows else 0
            self.select_item(rows[max(0, min(len(rows)-1, idx))])

    def prev_image(self):
        self._navigate(-1)

    def next_image(self):
        self._navigate(1)

    # ============================================================ 输出设置
    def set_format(self, fmt: str, save: bool = True) -> None:
        self.fmt = fmt
        for k, b in self.fmt_btns.items():
            b.set_down(k == fmt)
        self.fmt_desc.configure(text=FORMAT_DESC.get(fmt, ""))
        if save:
            self._save_state()

    def _on_verify(self, v: bool) -> None:
        self.verify = v
        self._save_state()

    def _on_overwrite(self, v: bool) -> None:
        self.overwrite = v
        self._save_state()

    def diag_outdir(self) -> None:
        """自检：默认输出目录能不能建、能不能写。"""
        target = self.out_dir or self._default_outdir(self.folder or APP_DIR)
        err = self._probe_dir(target)
        lines = ["默认输出目录：", target, ""]
        if err:
            lines += ["结果：写不进去", "    " + err, "",
                      "请检查剩余空间和文件夹权限，或用「选择输出目录…」换一个位置。"]
        else:
            lines += ["结果：可以建、可以写 ✔", "",
                      "导出的文件会放在这个目录里，原名_A / 原名_B。"]
        self._dialog("输出目录自检", "\n".join(lines),
                     [("确定", True, True)], "warn" if err else "info")

    def pick_outdir(self) -> None:
        d = filedialog.askdirectory(title="选择导出目录",
                                    initialdir=self.out_dir or self.folder or os.path.expanduser("~"))
        if not d:
            return
        self.out_dir = os.path.normpath(d)
        self._refresh_outdir()
        self._save_state()

    def open_outdir(self) -> None:
        if not self.out_dir:
            return
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            os.startfile(self.out_dir)  # noqa: S606
        except Exception as exc:
            self._dialog("打开目录", "打不开：%s" % exc, [("确定", True, True)], "error")

    # ============================================================ 导出
    @staticmethod
    def _probe_dir(path):
        try:
            os.makedirs(path, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path, prefix=".hfc-probe-") as f:
                f.write(b"ok")
        except OSError as exc:
            return str(exc)
        return ""

    def _ensure_outdir(self):
        if not self.out_dir:
            self.out_dir = self._default_outdir(self.folder or APP_DIR)
        out = os.path.normcase(os.path.realpath(self.out_dir))
        if any(os.path.normcase(os.path.realpath(os.path.dirname(it.path))) == out for it in self.items):
            self._dialog("输出目录", "请选择单独的输出目录，避免成片和原图混放。", kind="warn")
            return False
        error = self._probe_dir(self.out_dir)
        if error:
            self._dialog("输出目录", f"{self.out_dir}\n无法写入，请选择其他位置。\n{error}", kind="error")
            return False
        return True

    def export_current(self):
        if self._exporting or self._dialog_open:
            return
        if not self._can_edit():
            self._dialog("导出本张", "请先载入一张检测完成的照片。", kind="warn")
            return
        it = self._cur()
        self._export_jobs([it], confirm=False)

    def export_reviewed(self):
        if self._exporting or self._dialog_open:
            return
        reviewed = [it for it in self.items if it.ready and it.reviewed]
        if not reviewed:
            self._dialog("导出已审", "请先检查裁切线，按回车确认照片。", kind="warn")
            return
        self._export_jobs(reviewed, pending=len(self.items)-len(reviewed))

    def _set_exporting(self, active):
        self._exporting = active
        for button in (self.btn_import, self.btn_add):
            button.set_state("disabled" if active else "normal")
        self._refresh_status()

    def _export_jobs(self, items, confirm=True, pending=0):
        if self._exporting or self._detecting:
            self._set_msg("请等待当前任务完成")
            return
        if not self._ensure_outdir():
            return
        self._single_job += 1
        fmt, verify, overwrite, out_dir = self.fmt, self.verify, self.overwrite, self.out_dir
        jobs = [(it.path, it.left, it.right) for it in items]
        stamps = {it.path: it.stamp for it in items}
        protected = list(self.by_path)
        ext = {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif"}[fmt]
        existing = sum(os.path.lexists(os.path.join(out_dir, name + ext))
                       for it in items for name in exporter.part_names(it.path))
        size = sum((it.width-it.gap)*it.height*3 for it in items) / 1e6
        est = size * {"JPEG": 0.37, "PNG": 0.8, "TIFF": 1.0}[fmt]
        lines = [f"将导出 {len(items)} 张扫描图，共 {2*len(items)} 个文件",
                 f"{dict(FORMATS)[fmt]}    预计约 {est:.0f} MB", out_dir,
                 "导出后逐像素校验" if verify else "本次不做逐像素校验"]
        if pending:
            lines.append(f"另有 {pending} 张未审或不可用，本次跳过。")
        if existing:
            lines.append(f"发现 {existing} 个同名文件，" + ("将覆盖。" if overwrite else "将另存为新编号。"))
        if confirm or (existing and overwrite):
            if not self._dialog("导出确认", "\n".join(lines),
                                [("开始导出", True, True), ("取消", False, False)], "ask"):
                return
        self._set_exporting(True)
        self.progress.set(0)
        self.export_lbl.configure(text="正在导出 0 / %d" % len(items))

        def work():
            results = exporter.export_many(
                jobs, out_dir, fmt=fmt, quality=100, verify=verify, overwrite=overwrite,
                protected_sources=protected, check_source=lambda path: stamps[path].check(path),
                progress=lambda i, n, name: self.ui_queue.put(("export_progress", i, n, name)))
            self.ui_queue.put(("export_done", results, out_dir, fmt))
        self._start("导出", work)

    def _export_summary(self, results, out_dir, fmt):
        self._set_exporting(False)
        ok = [r for r in results if not r.error and len(r.parts) == 2]
        failed = [r for r in results if r.error or len(r.parts) != 2]
        parts = [p for r in ok for p in r.parts]
        mb = sum(p.bytes for p in parts) / 1e6
        lines = [f"完成 {len(ok)} 张，共 {len(parts)} 个文件（{mb:.1f} MB）", out_dir]
        if parts:
            if all(p.max_diff >= 0 for p in parts):
                lines.append("逐像素回读校验   最大像素差 %d/255" % max(p.max_diff for p in parts))
            else:
                lines.append("未进行逐像素校验")
        try:
            log = exporter.write_log(results, out_dir, fmt)
            lines.append("导出记录  " + os.path.basename(log))
        except OSError as exc:
            lines.append("记录写入失败  " + str(exc))
        if failed:
            lines.append(f"失败 {len(failed)} 张")
            lines.extend(f"{os.path.basename(r.source)}  {r.error}" for r in failed[:2])
        self.export_lbl.configure(text="上次导出 %d 个文件 · %.0f MB" % (len(parts), mb))
        self._set_msg("导出完成，共 %d 个文件" % len(parts))
        self._refresh_review()
        self._dialog("导出完成", "\n".join(lines), kind="warn" if failed else "info")

    # ============================================================ 刷新
    def _refresh_all(self) -> None:
        self._draw_rows()
        self._refresh_status()
        self._refresh_review()
        self._refresh_outdir()

    def _refresh_status(self) -> None:
        self.loupe.refresh()
        it = self._cur()
        n = len(self.items)
        editable = self._can_edit()
        def enable(button, condition):
            state = "normal" if condition else "disabled"
            if state != button._state:
                button.set_state(state)
        enable(self.btn_undo, editable and it.undo)
        enable(self.btn_redo, editable and it.redo)
        enable(self.btn_refine, editable)
        enable(self.btn_detect, it and not self._detecting and not self._exporting)
        enable(self.btn_export_one, editable and not self._detecting)
        enable(self.btn_export, not self._detecting and not self._exporting and
               any(x.reviewed and x.ready for x in self.items))
        enable(self.btn_confirm, editable)
        for key, (minus, field, plus) in self.line_inputs.items():
            enable(minus, editable and (it.left > 1 if key == "L" else it.gap > 1))
            enable(plus, editable and (it.gap > 1 if key == "L" else it.right < it.width - 1))
            field.entry.configure(state="normal" if editable else "disabled")
        rows = self._rows
        enable(self.btn_prev, rows and rows[0] is not it)
        enable(self.btn_next, rows and rows[-1] is not it)
        if it and it.reviewed:
            self.btn_unreview.pack(side="right", padx=(0, px(8)))
            enable(self.btn_unreview, not self._exporting)
            pending = any(x.ready and not x.reviewed for x in self.items)
            if self.filter == "low":
                pending = bool(self._rows)
            finished = "复核已完成" if self.filter == "low" else (
                "本卷已审完" if all(x.reviewed for x in self.items) else "暂无可审照片")
            self.btn_confirm.set_text("下一张待审  ›" if pending else finished)
            enable(self.btn_confirm, editable and pending)
        else:
            self.btn_unreview.pack_forget()
            self.btn_confirm.set_text("确认并下一张  ›")
        self.review_state.configure(text="" if not it else
            "已审" if it.reviewed else "未载入" if not it.ready else "需复核" if it.confidence == "low" else "待审",
            fg="#00582d" if it and it.reviewed else "#733400")
        self._sync_entries()
        if not it:
            self.sb_file.configure(text="—")
            self.sb_lines.configure(text="L —  R —")
            self.size_lbl.configure(text="左图 —    右图 —")
            self.gap_lbl.configure(text="黑边 —")
            self.file_lbl.configure(text="未打开文件夹" if not self.folder else "未选择照片")
            self.pos_lbl.configure(text="")
            self._update_zoom_label()
            return
        idx = self.current + 1
        self.sb_file.configure(text="%d/%d" % (idx, n))
        self.sb_lines.configure(text="L %d  R %d" % (it.left, it.right))
        self.file_lbl.configure(text=it.name)
        self.pos_lbl.configure(text="第 %d / %d 张" % (idx, n))
        if not it.ready:
            self.sb_lines.configure(text="L —  R —")
            self.size_lbl.configure(text="尚未完成检测")
            self.gap_lbl.configure(text="黑边 —")
        else:
            self.size_lbl.configure(text=f"左图 {it.left} × {it.height}    右图 {it.width-it.right} × {it.height}")
            self.gap_lbl.configure(text=f"黑边宽度   {it.gap} px")
        self._update_zoom_label()

    def _update_zoom_label(self) -> None:
        if self.viewer.has_image():
            self.sb_zoom.configure(text="缩放 %d%%" % round(self.viewer.zoom() * 100))
        else:
            self.sb_zoom.configure(text="缩放 —")

    def _refresh_review(self) -> None:
        total = len(self.items)
        done = sum(1 for it in self.items if it.reviewed and it.ready)
        self.review_lbl.configure(text="已审 %d / %d" % (done, total))
        self.btn_export.set_text(f"导出已审（{done} 张）")
        ratio = done / total if total else 0
        self.prog_review.set(ratio)
        if not self._exporting and not self._detecting:
            self.progress.set(ratio)
        it = self._cur()
        if it:
            note = it.note
            if it.edited and it.ready:
                note = "已手动调整" + ("，已确认" if it.reviewed else "，请检查成片边缘")
                if it.confidence == "low":
                    note += "。原图边缘不明显。"
            elif note.startswith("自动检测可信（"):
                note = "已自动定位黑边，可拖动两条线微调。"
            self.note_lbl.configure(text=note, fg="#8c3400" if it.confidence == "low" else "#353535")
        else:
            self.note_lbl.configure(text="请从左侧选择照片。" if self.items else
                                    "导入后自动定位黑边。拖动红线和青线调整保留范围。", fg="#353535")

    def _refresh_outdir(self) -> None:
        path = self.out_dir or "默认保存到原图文件夹下的「裁切」"
        if len(path) > 50:
            path = path[:12] + "…" + path[-33:]
        self.outdir_lbl.configure(text=path)

    def _set_msg(self, text: str) -> None:
        self.sb_msg.configure(text=text)

    def _on_viewer_status(self, text: str) -> None:
        self.sb_msg.configure(text=text)

    # ============================================================ 对话框
    def _dialog(self, title: str, message: str,
                buttons=(("确定", True, True),), kind: str = "info"):
        # 一次只开一个框：避免嵌套模态把界面卡住（曾经的"死机"就是这类）
        if getattr(self, "_dialog_open", False):
            self._set_msg("%s：%s" % (title, message.splitlines()[0] if message else ""))
            return next((b[1] for b in buttons if not b[1]), None)
        self._dialog_open = True
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=FACE)
        outer = Bevel(win, "raised", 2, bg=FACE, pad=3)
        outer.pack(fill="both", expand=True)
        TitleBar98(outer.body, title, on_close=win.destroy,
                   icon=getattr(self, "_app_icon_small", None)).pack(fill="x")
        body = tk.Frame(outer.body, bg=FACE)
        body.pack(fill="both", expand=True, padx=px(14), pady=px(10))
        icon_char = {"info": "i", "warn": "!", "error": "×", "ask": "?"}.get(kind, "i")
        ic = tk.Canvas(body, width=px(34), height=px(34), bg=FACE, bd=0, highlightthickness=0)
        ic.pack(side="left", padx=(0, px(12)), anchor="n")
        ic.create_oval(px(3), px(3), px(31), px(31), fill=NAVY, outline=w98.DARK)
        ic.create_text(px(17), px(17), text=icon_char, fill=WHITE, font=("宋体", 14, "bold"))
        msg = tk.Message(body, text=message, bg=FACE, fg=TEXT, font=UI_FONT,
                         width=px(360), justify="left")
        msg.pack(side="left", fill="both", expand=True)

        foot = tk.Frame(outer.body, bg=FACE)
        foot.pack(fill="x", padx=px(14), pady=(0, px(12)))
        result = {"value": None}

        def close(v):
            result["value"] = v
            try:
                win.destroy()
            except Exception:
                pass

        for text, value, is_default in reversed(list(buttons)):
            Button98(foot, text, lambda v=value: close(v), width=88, height=25,
                     default=is_default).pack(side="right", padx=(px(6), 0))

        # Bevel 内部用 place 布局，窗口不会自动撑开，这里按内容量出尺寸
        win.update_idletasks()
        titlebar_h = outer.body.winfo_children()[0].winfo_reqheight()
        body_h = body.winfo_reqheight()
        foot_h = foot.winfo_reqheight()
        body_w = max(body.winfo_reqwidth(), foot.winfo_reqwidth(),
                     px(300)) + px(28)
        pad = 3
        w = body_w + pad * 2
        h = pad * 2 + titlebar_h + px(10) + body_h + foot_h + px(12)
        win.geometry("%dx%d+%d+%d" % (
            w, h,
            self.root.winfo_x() + max(0, (self.root.winfo_width() - w) // 2),
            self.root.winfo_y() + max(0, (self.root.winfo_height() - h) // 3)))
        win.deiconify()
        win.transient(self.root)
        win.lift()
        win.attributes("-topmost", True)
        win.after(700, lambda: self._drop_topmost(win))
        win.focus_force()
        win.bind("<Escape>", lambda e: close(None))
        win.bind("<Return>", lambda e: close(next((b[1] for b in buttons if b[2]), None)))
        # 仅在本应用内约束交互，防止确认框打开时主窗口再改动裁切位置。
        try:
            win.grab_set()
            self.root.wait_window(win)
        finally:
            self._dialog_open = False
            if self.root.winfo_exists():
                self._refresh_status()
        return result["value"]

    def _on_callback_error(self, exc_type, exc, tb):
        self._log("".join(traceback.format_exception(exc_type, exc, tb)))
        self._dialog("出错了", f"{exc_type.__name__}  {exc}", kind="error")

    def _drop_topmost(self, win) -> None:
        try:
            win.attributes("-topmost", False)
        except Exception:
            pass

    def show_help(self):
        self._dialog("使用说明",
            "1. 导入一卷，用「需复核」集中查看黑边不明确的照片。\n\n"
            "2. 拖动红线 L 或青线 R。左图保留到 L 前一列，右图从 R 开始。"
            "Tab 换线，← → 微调，Ctrl 加方向键一起移动两条线。单击右侧 100% 局部图可定位当前线。\n\n"
            "3. F 放大当前线，F7 吸附到附近清晰边缘，Shift+F7 精修两条线。"
            "Ctrl+Z 撤销，Ctrl+Y 重做。\n\n"
            "4. P 预览两张成片。E 对照左右边缘的上、中、下三处原始像素。"
            "按 D 对照裁掉区域，按 Esc 返回原图。\n\n"
            "5. 按回车确认并继续，已审照片改线后需重新确认。"
            "「导出已审」只导出已确认照片。默认保存在原文件夹的「裁切」子目录。")

    def show_about(self):
        self._dialog("关于", WINDOW_TITLE + "\n\n半格胶片扫描图裁切工具\n"
                     "只按整数像素裁剪，保留原高。\n"
                     "JPEG 质量 100、4:4:4，另支持 PNG 和 TIFF。\n"
                     "审核进度保存在 " + str(self.store.path))

    # ============================================================ 存档
    def _load_state(self):
        self._state = self.store.load()
        fmt = self._state.get("fmt")
        self.fmt = fmt if isinstance(fmt, str) and fmt in FORMAT_DESC else "JPEG"
        self.verify = self._state.get("verify", True) is not False
        self.overwrite = self._state.get("overwrite", True) is True
        self.out_dir = self._state.get("out_dir", "")

    def _save_state(self):
        if self._save_after is not None:
            self.root.after_cancel(self._save_after)
            self._save_after = None
        data = dict(self._state)
        data.update(fmt=self.fmt, verify=self.verify, overwrite=self.overwrite, out_dir=self.out_dir)
        if self.items:
            data.update(folder=self.folder, current=self._cur().path if self._cur() else "",
                        crops=session.update_crops(data.get("crops", {}), self.items))
            if self.explicit_files:
                data["files"] = list(self.by_path)
            else:
                data.pop("files", None)
        elif not data.get("crops") and self.store.warning:
            return True
        data.setdefault("crops", {})
        try:
            self.store.save(data)
        except (OSError, ValueError) as exc:
            self._log(traceback.format_exc())
            self._dialog("保存进度失败", f"进度保留在当前窗口中，请检查磁盘空间和权限后重试。\n{exc}",
                         kind="error")
            return False
        self._state = data
        return True

    def _log(self, text):
        try:
            self.store.path.parent.mkdir(parents=True, exist_ok=True)
            with (self.store.path.parent / "crash.log").open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + text + "\n")
        except OSError:
            pass

    # ============================================================ 窗口控制
    def _minimize(self) -> None:
        try:
            hwnd = winfw.hwnd_of(self.root)
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                self.root.after(250, self._show_restore_bar)
                return
        except Exception:
            pass
        try:
            self.root.iconify()
        except Exception:
            pass

    def _show_restore_bar(self) -> None:
        if getattr(self, "_restore_bar", None) is not None:
            return
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.title("还原 - " + APP_TITLE)
        win.configure(bg=FACE)
        work, _ = winfw.monitor_work_area(winfw.hwnd_of(self.root))
        w, h = px(280), px(46)
        win.geometry("%dx%d+%d+%d" % (w, h, work.right - w - px(16),
                                      work.bottom - h - px(16)))
        b = Bevel(win, "raised", 2, bg=FACE, pad=3)
        b.pack(fill="both", expand=True)
        row = tk.Frame(b.body, bg=FACE)
        row.pack(fill="both", expand=True, padx=px(6), pady=px(4))
        Label98(row, "已最小化", font=("宋体", 8), fg=SHADOW).pack(side="left")
        Button98(row, "还原", self._restore_from_bar, width=62, height=24,
                 default=True).pack(side="right")
        win.attributes("-topmost", True)
        self._restore_bar = win

    def _restore_from_bar(self) -> None:
        try:
            hwnd = winfw.hwnd_of(self.root)
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        w = getattr(self, "_restore_bar", None)
        self._restore_bar = None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    def _toggle_max(self) -> None:
        if not self._maximized:
            self._restore_geo = self.root.geometry()
            work, _ = winfw.monitor_work_area(winfw.hwnd_of(self.root))
            self.root.geometry("%dx%d+%d+%d" % (work.right - work.left,
                                                work.bottom - work.top,
                                                work.left, work.top))
            self._maximized = True
        else:
            if self._restore_geo:
                self.root.geometry(self._restore_geo)
            self._maximized = False
        self.root.update_idletasks()
        self._draw_rows()

    def _on_close(self):
        if self._closing or self._dialog_open:
            return
        if self._exporting:
            self._set_msg("正在导出，请等导出完成后再关闭")
            return
        if not self._save_state() and not self._dialog(
                "尚未保存", "此次改动还没有保存。要放弃未保存的进度并退出吗？",
                [("放弃并退出", True, False), ("返回", False, True)], "warn"):
            return
        self._closing = True
        self._cancel.set()
        self.images.stop()
        self.viewer.clear()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_check(folder: str) -> int:
    """只读扫描图，测试输出使用独立临时目录。"""
    lines = [WINDOW_TITLE + " 自检", "源文件夹  " + folder, "解释器  " + sys.executable]
    try:
        files = session.scan(folder)
        if not files:
            raise ValueError("文件夹里没有图片")
        path = files[0]
        det = gutter.detect(path)
        lines.append(f"{os.path.basename(path)}  L={det.left}  R={det.right}  {det.note}")
        with tempfile.TemporaryDirectory(prefix="half-frame-check-") as target:
            result = exporter.export_one(path, det.left, det.right, target)
            if result.error or len(result.parts) != 2:
                raise RuntimeError(result.error or "成片不完整")
            for p in result.parts:
                lines.append(f"{os.path.basename(p.path)}  {p.width}×{p.height}  最大像素差={p.max_diff}  PSNR={p.psnr:.2f} dB")
        lines.append("检测、临时导出与逐像素回读成功。未试写照片目录。")
        code = 0
    except Exception as exc:
        lines.append("自检失败  " + str(exc))
        code = 1
    text = "\n".join(lines)
    try:
        with open(os.path.join(APP_DIR, "_check_log.txt"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass
    if sys.stdout:
        print(text)
    return code


def main() -> int:
    try:
        with InstanceLock(STATE_PATH):
            App().run()
        return 0
    except Exception as exc:
        if not isinstance(exc, BlockingIOError):
            try:
                with open(os.path.join(STATE_DIR, "crash.log"), "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc())
            except OSError:
                pass
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(0, str(exc), WINDOW_TITLE, 0x30)
        elif sys.stderr:
            print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--check":
        raise SystemExit(run_check(sys.argv[2]))
    raise SystemExit(main())
