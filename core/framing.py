"""预览、检查和导出使用同一套左闭右开像素坐标。"""
from __future__ import annotations

from contextlib import closing

from PIL import Image

Box = tuple[int, int, int, int]


def crop_boxes(width: int, height: int, left: int, right: int) -> tuple[Box, Box]:
    if (any(type(x) is not int for x in (width, height, left, right))
            or height <= 0 or not 1 <= left < right < width):
        raise ValueError("裁切线越界或顺序错误")
    return (0, 0, left, height), (right, 0, width, height)


def preview_pair(img: Image.Image, left: int, right: int, width: int, height: int):
    """先按导出边界分开再生成等比例预览，避免缩略图混入黑带像素。"""
    boxes = crop_boxes(*img.size, left, right)
    zoom = min(1.0, max(1, width) / (left + img.width - right), max(1, height) / img.height)
    total = max(2, round((left + img.width - right) * zoom))
    first = max(1, min(total - 1, round(left * zoom)))
    for box, w in zip(boxes, (first, total - first)):
        with closing(img.crop(box)) as part:
            size = (w, max(1, round(part.height * zoom)))
            im = part.resize(size, Image.Resampling.LANCZOS, reducing_gap=2.0)
        yield im, box[2] - box[0], zoom


def edge_rows(img: Image.Image, left: int, right: int, width: int, height: int):
    """逐像素返回 A 最右段与 B 最左段，各自严格贴齐内侧边界。"""
    a, b = crop_boxes(*img.size, left, right)
    width = max(1, width)
    h = max(1, min(height, img.height))
    for top in (0, (img.height - h) // 2, img.height - h):
        yield (top, img.crop((max(0, a[2] - width), top, a[2], top + h)),
               img.crop((b[0], top, min(img.width, b[0] + width), top + h)))
