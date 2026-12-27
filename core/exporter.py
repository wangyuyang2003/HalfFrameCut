"""原尺寸整数裁切。两张都写完并通过可选的逐像素校验后，才替换正式文件。"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from contextlib import closing, suppress
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

import numpy as np
from PIL import Image

from core.framing import crop_boxes

_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif"}
_EXIF_DROP = (0xA002, 0xA003, 0x0100, 0x0101)  # 旧的 PixelX/YDimension、ImageWidth/Length
# TIFF 的主 IFD 还包含条带偏移、编码等结构信息，不能原样搬到裁切图。
_TIFF_METADATA = (0x10E, 0x10F, 0x110, 0x131, 0x132, 0x13B, 0x8298)


@dataclass
class Part:
    path: str
    width: int
    height: int
    bytes: int
    max_diff: int = -1     # -1 = 未校验
    psnr: float = -1.0


@dataclass
class ExportResult:
    source: str
    parts: list[Part] = field(default_factory=list)
    error: str = ""


def part_names(source: str) -> tuple[str, str]:
    """1 (10).jpg → ("1 (10)_A", "1 (10)_B")"""
    stem = os.path.splitext(os.path.basename(source))[0]
    return stem + "_A", stem + "_B"


def _save_opts(im: Image.Image, fmt: str, quality: int) -> dict:
    dpi = im.info.get("dpi") or (300, 300)
    opts = {"dpi": (float(dpi[0]), float(dpi[1]))}
    if icc := im.info.get("icc_profile"):
        opts["icc_profile"] = icc
    exif = im.getexif()
    if fmt == "TIFF":
        opts.update(compression="tiff_lzw",
                    tiffinfo={tag: exif[tag] for tag in _TIFF_METADATA if tag in exif})
        return opts

    if im.format == "TIFF":
        safe = Image.Exif()
        for tag in _TIFF_METADATA:
            if tag in exif:
                safe[tag] = exif[tag]
        exif = safe
    else:
        for tag in _EXIF_DROP:
            exif.pop(tag, None)
        if 0x8769 in exif:  # 相机通常把像素尺寸写在 Exif 子 IFD 中
            camera = exif.get_ifd(0x8769)
            for tag in _EXIF_DROP:
                camera.pop(tag, None)
    # 明确传入空字节，避免 PNG 保存器从 crop.info 取回未清理的 EXIF。
    opts["exif"] = exif.tobytes() if exif else b""
    if fmt == "JPEG":
        if quality != 100:
            raise ValueError("JPEG 仅支持质量 100")
        opts.update(quality=100, subsampling=0, optimize=False, progressive=False)
    else:
        opts.update(compress_level=6)
    return opts


def _compare(src: Image.Image, src_box: tuple[int, int, int, int], path: str,
             chunk_rows: int = 32) -> tuple[int, float]:
    """按行块回读所有像素。8 位差值的平方最大为 65025，可在原缓冲区内计算。"""
    x0, y0, x1, y1 = src_box
    if chunk_rows <= 0:
        raise ValueError("分块行数必须为正")
    squared_sum = n = max_diff = 0
    with Image.open(path) as out:
        if out.size != (x1 - x0, y1 - y0):
            raise ValueError("导出尺寸不符：%s，应为 %s" % (out.size, (x1 - x0, y1 - y0)))
        if src.mode != out.mode:
            raise ValueError("导出通道不符：%s，应为 %s" % (out.mode, src.mode))
        for top in range(y0, y1, chunk_rows):
            bot = min(y1, top + chunk_rows)
            a = src.crop((x0, top, x1, bot))
            b = out.crop((0, top - y0, x1 - x0, bot - y0))
            if src.mode == "P":
                a, b = a.convert("RGBA"), b.convert("RGBA")
            u, v = np.asarray(a), np.asarray(b)
            if u.dtype != np.uint8:
                # 高位深及浮点源只允许无损写回，避免比较时量化到 8 位。
                if not np.array_equal(u, v):
                    raise ValueError("无损导出像素不一致")
                continue
            delta = np.subtract(u, v, dtype=np.int16)
            np.abs(delta, out=delta)
            max_diff = max(max_diff, int(delta.max()))
            squares = delta.view(np.uint16)
            np.square(squares, out=squares)
            squared_sum += int(squares.sum(dtype=np.uint64))
            n += delta.size
    return max_diff, (10 * math.log10(255**2 * n / squared_sum) if squared_sum else 99.0)


def _paths(source: str, out_dir: str, ext: str, overwrite: bool) -> tuple[str, str]:
    """避免覆盖原图。同名时 A、B 使用相同的序号，即使只有一侧重名。"""
    name_a, name_b = part_names(source)
    index = 1
    while True:
        tail = ext if index == 1 else " (%d)%s" % (index, ext)
        a, b = os.path.join(out_dir, name_a + tail), os.path.join(out_dir, name_b + tail)
        if not any(os.path.lexists(p) for p in (a, b)):
            return a, b
        if overwrite:
            for path in (a, b):
                if os.path.lexists(path) and (
                    os.path.islink(path) or not os.path.isfile(path) or os.path.samefile(source, path)
                ):
                    raise ValueError("拒绝覆盖原图、链接或目录：%s" % path)
            return a, b
        index += 1


def _publish(tmp: str, dst: str, overwrite: bool) -> None:
    if overwrite:
        os.replace(tmp, dst)
    elif os.name == "nt":
        os.rename(tmp, dst)  # Windows 目标已存在时失败，可防止写入期间发生重名。
    else:
        os.link(tmp, dst)  # POSIX rename 会覆盖同名文件，临时硬链接由调用方清理。


def _backup_existing(path: str, backup: str) -> None:
    try:
        os.link(path, backup)
        return
    except FileExistsError:
        raise
    except OSError:  # exFAT 等文件系统不支持硬链接
        pass
    # 复制时磁盘可能已满。只移除本次新建的备份，不能触碰旧文件。
    with open(path, "rb") as old:
        dest = open(backup, "xb")
        try:
            with dest:
                shutil.copyfileobj(old, dest)
            shutil.copystat(path, backup)
        except Exception:
            with suppress(OSError):
                os.unlink(backup)
            raise


def _commit_pair(staged: list[str], paths: tuple[str, str], overwrite: bool) -> None:
    """每个文件单独原子替换。第二次替换失败时还原第一张，保留无法恢复的备份。"""
    a, b = paths
    backup = None
    if overwrite and os.path.isfile(a):
        backup = staged[0] + ".bak"
        _backup_existing(a, backup)
    try:
        _publish(staged[0], a, overwrite)
        try:
            _publish(staged[1], b, overwrite)
        except Exception:
            if backup:
                try:
                    os.replace(backup, a)
                except OSError as exc:
                    preserved, backup = backup, None
                    raise OSError("恢复旧文件失败，原文件备份位于 %s" % preserved) from exc
            else:
                os.unlink(a)
            raise
    finally:
        if backup:
            with suppress(OSError):
                os.unlink(backup)


def export_one(source: str, left: int, right: int, out_dir: str,
               fmt: str = "JPEG", quality: int = 100, verify: bool = True,
               overwrite: bool = True,
               progress: Optional[Callable[[str], None]] = None, *,
               check_source: Optional[Callable[[str], None]] = None) -> ExportResult:
    """裁切一张扫描图。校验、保存或发布失败均返回错误，绝不把半对文件计为成功。"""
    res = ExportResult(source=source)
    staged: list[str] = []
    try:
        if check_source:
            check_source(source)
        fmt = {"JPG": "JPEG", "TIF": "TIFF"}.get(fmt.upper(), fmt.upper())
        if fmt not in _EXTENSIONS:
            raise ValueError("不支持的格式：%s" % fmt)
        with Image.open(source) as im:
            boxes = crop_boxes(*im.size, left, right)
            im.load()
            opts = _save_opts(im, fmt, quality)
            os.makedirs(out_dir, exist_ok=True)
            if os.path.samefile(os.path.dirname(os.path.abspath(source)), out_dir):
                overwrite = False
            paths = _paths(source, out_dir, _EXTENSIONS[fmt], overwrite)
            parts = []
            for dst, box in zip(paths, boxes):
                if progress:
                    progress("导出 %s" % os.path.basename(dst))
                with tempfile.NamedTemporaryFile(dir=out_dir, prefix=".hfc-", delete=False) as tmp:
                    staged.append(tmp.name)
                    with closing(im.crop(box)) as crop:
                        crop.save(tmp, fmt, **opts)
                part = Part(dst, box[2] - box[0], box[3] - box[1], os.path.getsize(tmp.name))
                if verify:
                    try:
                        part.max_diff, part.psnr = _compare(im, box, tmp.name)
                        if fmt != "JPEG" and part.max_diff:
                            raise ValueError("无损图最大像素差为 %d" % part.max_diff)
                    except Exception as exc:
                        raise ValueError("回读校验失败：%s" % exc) from exc
                parts.append(part)
        if check_source:
            check_source(source)
        _commit_pair(staged, paths, overwrite)
        res.parts = parts
    except Exception as exc:
        res.error = "%s: %s" % (type(exc).__name__, exc)
    finally:
        for tmp in staged:
            with suppress(OSError):
                os.unlink(tmp)
    return res


def export_many(jobs: list[tuple[str, int, int]], out_dir: str, fmt: str = "JPEG",
                quality: int = 100, verify: bool = True, overwrite: bool = True,
                should_stop: Optional[Callable[[], bool]] = None,
                on_result: Optional[Callable[[ExportResult], None]] = None,
                progress: Optional[Callable[[int, int, str], None]] = None, *,
                protected_sources: Iterable[str] = (),
                check_source: Optional[Callable[[str], None]] = None) -> list[ExportResult]:
    """串行限制大图内存峰值。progress 在每张开始前触发，on_result 在完成后触发。"""
    results: list[ExportResult] = []
    stems: set[str] = set()
    if overwrite:
        # 即使输出目录是另一个已导入文件所在的目录，也只能新增，不得覆盖。
        out = os.path.normcase(os.path.realpath(out_dir))
        sources = [path for path, _, _ in jobs]
        sources.extend(protected_sources)
        overwrite = all(os.path.dirname(os.path.normcase(os.path.realpath(p))) != out
                        for p in sources)
    for i, (path, left, right) in enumerate(jobs, 1):
        if should_stop and should_stop():
            break
        if progress:
            progress(i, len(jobs), os.path.basename(path))
        stem = os.path.splitext(os.path.basename(path))[0].casefold()
        r = export_one(path, left, right, out_dir, fmt=fmt, quality=quality, verify=verify,
                       overwrite=overwrite and stem not in stems, check_source=check_source)
        if not r.error:
            stems.add(stem)
        results.append(r)
        if on_result:
            on_result(r)
    return results


def write_log(results: list[ExportResult], out_dir: str, fmt: str) -> str:
    """原子更新导出记录，失败条目不计入成功张数。"""
    lines = ["半格裁切导出记录", "格式: %s" % fmt, ""]
    ok = 0
    for r in results:
        name = os.path.basename(r.source)
        if r.error or len(r.parts) != 2:
            lines.append("%s  ×  %s" % (name, r.error or "导出文件不完整"))
        else:
            ok += 1
        for p in r.parts:
            diff = "未校验" if p.max_diff < 0 else (
                "完全一致" if p.max_diff == 0 else "最大差 %d/255，PSNR %.1f dB" % (p.max_diff, p.psnr))
            lines.append("%s  →  %s  %d×%d  %.1f MB  (%s)" % (
                name, os.path.basename(p.path), p.width, p.height, p.bytes / 1e6, diff))
    lines.append("")
    lines.append("成功 %d / %d 张，共 %d 个文件" % (ok, len(results), sum(len(r.parts) for r in results)))
    path = os.path.join(out_dir, "_导出记录.txt")
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=".hfc-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        os.replace(tmp, path)
    finally:
        with suppress(OSError):
            os.unlink(tmp)
    return path
