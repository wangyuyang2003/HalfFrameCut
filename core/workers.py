"""后台解码只读照片，所有 Tk 控件在主线程中操作。"""
from __future__ import annotations

import queue
import threading
import traceback
from PIL import Image

from . import gutter
from .session import Stamp


class ImageWorkers:
    """连续切图时只保留最新请求，每次最多解码一张大图。"""

    def __init__(self, results, thumb_size):
        self.results = results
        self.thumb_size = thumb_size
        self.session = 0
        self.token = 0
        self.thumbs = queue.Queue()
        self.full = queue.Queue()
        self.closed = False
        for work in (self._thumbnail, self._preview):
            threading.Thread(target=work, daemon=True).start()

    def reset(self):
        self.session += 1
        self.token += 1

    def stop(self):
        self.reset()
        self.closed = True
        self.thumbs.put(None)
        self.full.put(None)

    def request(self, it):
        self.token += 1
        self.full.put((self.token, it.path, it.stamp))
        return self.token

    def _thumbnail(self):
        while not self.closed:
            job = self.thumbs.get()
            if job is None:
                return
            session, path = job
            if session != self.session:
                continue
            try:
                with Image.open(path) as im:
                    im.thumbnail(self.thumb_size, Image.Resampling.LANCZOS)
                    rgb = im.convert("RGB")
                self.results.put(("thumb", session, path, rgb))
            except Exception:
                # 图像解码失败在检测和载入时单独报告。
                continue

    def _preview(self):
        while not self.closed:
            job = self.full.get()
            if job is None:
                return
            token, path, stamp = job
            if token != self.token:
                continue
            try:
                self._decode(token, path, stamp)
            except Exception as exc:
                self.results.put(("load_error", token, path, str(exc), traceback.format_exc()))

    def _decode(self, token, path, stamp):
        stamp.check(path)
        with Image.open(path) as im:
            # 与检测和导出共用文件中的像素坐标。不能仅在预览时按 EXIF 旋转。
            im.load()
            if token != self.token:
                return
            rgb = im if im.mode == "RGB" else im.convert("RGB")
        stamp.check(path)
        levels = {1.0: rgb}
        layer = rgb
        for i in range(1, 5):
            if token != self.token:
                return
            layer = layer.reduce(2)
            levels[2.0 ** -i] = layer
        if token == self.token:
            self.results.put(("image", token, path, rgb, levels))


def detect_roll(paths, messages, cancel):
    """按文件收集错误，跳过损坏的扫描图，避免一张坏图阻塞整卷。"""
    errors, stamps = {}, {}
    for path in paths:
        if cancel.is_set():
            return
        try:
            stamps[path] = Stamp.read(path)
        except OSError as exc:
            errors[path] = str(exc)
    results = gutter.detect_folder(
        list(stamps), should_stop=cancel.is_set,
        progress=lambda i, n, p: messages.put(("detect_progress", i, n, p, cancel)),
        on_error=lambda p, exc: errors.update({p: str(exc)}))
    for path in list(results):
        try:
            stamps[path].check(path)
        except (OSError, ValueError) as exc:
            errors[path] = str(exc)
            del results[path]
    if not cancel.is_set():
        messages.put(("detect_done", results, errors, stamps, cancel))
