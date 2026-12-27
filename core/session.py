"""审核数据、文件身份和筛选逻辑。此模块不依赖 Tk。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterable

IMG_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp")


def natural_key(path: str):
    import re
    return tuple(int(s) if i % 2 else s
                 for i, s in enumerate(re.split(r"(\d+)", os.path.basename(path).casefold())))


def scan(folder: str) -> list[str]:
    with os.scandir(folder) as entries:
        return sorted((entry.path for entry in entries
                       if entry.name.lower().endswith(IMG_EXTS) and entry.is_file()), key=natural_key)


@dataclass(frozen=True)
class Stamp:
    size: int
    mtime_ns: int

    @classmethod
    def read(cls, path: str) -> Stamp:
        stat = os.stat(path)
        return cls(stat.st_size, stat.st_mtime_ns)

    def check(self, path: str) -> None:
        if self != Stamp.read(path):
            raise ValueError("原图已更改，请重新检测并审核")

    def matches(self, rec: dict) -> bool:
        if self.size != rec.get("size"):
            return False
        if "mtime_ns" in rec:
            return self.mtime_ns == rec["mtime_ns"]
        return self.mtime_ns // 1_000_000_000 == rec.get("mtime")


@dataclass(eq=False)
class Item:
    path: str
    width: int = 0
    height: int = 0
    left: int = 0
    right: int = 0
    confidence: str = ""
    note: str = "未检测"
    reviewed: bool = False
    edited: bool = False
    failed: bool = False
    stamp: Stamp | None = None
    revision: int = 0
    undo: list[tuple] = field(default_factory=list, repr=False)
    redo: list[tuple] = field(default_factory=list, repr=False)

    def _snapshot(self):
        return self.left, self.right, self.edited, self.confidence, self.note

    def _checkpoint(self):
        self.undo.append(self._snapshot())
        del self.undo[:-100]
        self.redo.clear()

    def step_history(self, forward: bool = False) -> bool:
        src, dest = (self.redo, self.undo) if forward else (self.undo, self.redo)
        if not self.ready or not src:
            return False
        dest.append(self._snapshot())
        self.left, self.right, self.edited, self.confidence, self.note = src.pop()
        self.reviewed = False
        self.revision += 1
        return True

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def gap(self) -> int:
        return self.right - self.left

    @property
    def ready(self) -> bool:
        return (not self.failed and self.stamp is not None and self.height > 0
                and 0 < self.left < self.right < self.width)

    def restore(self, rec: dict | None) -> None:
        try:
            stamp = Stamp.read(self.path)
        except OSError as exc:
            self.fail(str(exc))
            return
        changed = self.stamp is not None and self.stamp != stamp
        if changed:
            # 同一路径换了底片，不能把旧裁切线和撤销历史绑定到新文件上。
            self.width = self.height = self.left = self.right = 0
            self.edited = self.reviewed = self.failed = False
            self.confidence, self.note = "", "原图已更改，请重新检测"
            self.undo.clear()
            self.redo.clear()
            self.revision += 1
        self.stamp = stamp
        if not isinstance(rec, dict) or not stamp.matches(rec):
            return
        if changed and "mtime_ns" not in rec:
            # 已经知道文件发生过变化，旧版秒级时间戳不足以证明记录属于新图。
            return
        values = [rec.get(k) for k in ("left", "right", "w", "h")]
        if not all(type(x) is int for x in values):
            return
        left, right, width, height = values
        if not (0 < left < right < width and height > 0):
            return
        self.left, self.right, self.width, self.height = values
        self.failed = False
        self.reviewed = rec.get("reviewed") is True
        self.edited = rec.get("edited") is True
        self.confidence = "high" if rec.get("confidence") == "high" else "low"
        self.note = str(rec.get("note") or "已恢复上次进度")

    def record(self) -> dict:
        # 只保存实际审核过的那个文件的身份，不能在保存时给旧裁切线换上新时间戳。
        if not self.ready:
            raise ValueError("照片尚未就绪")
        return dict(left=self.left, right=self.right, w=self.width, h=self.height,
                    reviewed=self.reviewed, edited=self.edited, confidence=self.confidence,
                    note=self.note, size=self.stamp.size, mtime_ns=self.stamp.mtime_ns,
                    mtime=self.stamp.mtime_ns // 1_000_000_000)

    def fail(self, message: str) -> None:
        self.failed = True
        self.reviewed = False
        self.note = message
        self.revision += 1

    def move(self, left: int, right: int, *, continuing=False) -> bool:
        if not self.ready or not 0 < left < right < self.width:
            return False
        if (left, right) == (self.left, self.right):
            return False
        if not continuing:
            self._checkpoint()
        self.left, self.right = left, right
        self.edited, self.reviewed = True, False
        self.revision += 1
        return True

    def apply_detection(self, detection, stamp: Stamp, *, reset: bool = False) -> None:
        """整卷重检保留同一底片的手调值。单张重置可明确替换手调值。"""
        same = (self.stamp == stamp and (self.width, self.height)
                == (detection.width, detection.height))
        if same and self.ready and self.reviewed and not reset:
            return
        if not same:
            self.undo.clear()
            self.redo.clear()
        elif self.ready and (reset or not self.edited) and (
                self.left != detection.left or self.right != detection.right):
            self._checkpoint()
        if not same or not self.edited or reset:
            if not same or (self.left, self.right) != (detection.left, detection.right):
                self.reviewed = False
            self.left, self.right = detection.left, detection.right
            self.edited = False
        self.width, self.height = detection.width, detection.height
        self.confidence, self.note = detection.confidence, detection.note
        self.failed, self.stamp = False, stamp
        self.revision += 1
        if not self.ready:
            self.fail("裁切位置无效，请重新检测")


def update_crops(previous: dict, items: Iterable[Item]) -> dict:
    # 切换卷、添加文件和检测尚未完成时都保留其他照片的记录。
    crops = dict(previous)
    for it in items:
        if it.ready:
            crops[it.path] = it.record()
    return crops


def filtered(items: list[Item], key: str) -> list[Item]:
    if key == "pending":
        return [it for it in items if not it.reviewed]
    if key == "low":
        return [it for it in items if it.ready and not it.reviewed and it.confidence == "low"]
    if key == "reviewed":
        return [it for it in items if it.ready and it.reviewed]
    return list(items)


def next_pending(items: list[Item], current: int, low_only: bool = False) -> int | None:
    for step in range(1, len(items) + 1):
        index = (current + step) % len(items)
        it = items[index]
        if it.ready and not it.reviewed and (not low_only or it.confidence == "low"):
            return index
    return None
