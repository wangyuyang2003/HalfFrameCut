"""半格（half-frame）底片扫描图的中间黑边检测。

一张扫描图 = 左画幅 + 近黑的中间黑边 + 右画幅，横向排列。
两条裁切线放在黑边的左右边缘上：

    |<---- 左画幅 ---->|| 黑边 |<---- 右画幅 ---->|
                       ^L     ^R

做法（两步）：
  1) 先用"每列亮部 p90"找出近黑的窄带（黑边），得到大致范围；
  2) 再用"全高一致的横向阶跃"在这个范围附近精确定位两条竖直边缘
     —— 画幅内部的内容边缘通常只占部分高度，会被中位数压低。

本模块只给出可靠的初始位置，最终位置由用户在界面上确认，绝不落盘。
"""

from __future__ import annotations

import math
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from statistics import median
from threading import Lock
from typing import Callable, Optional

import numpy as np
from PIL import Image

# 探针图最大宽度（像素）。只用于分析，不参与导出。
PROBE_MAX_W = 2048
PROBE_MAX_H = 900

# PNG、TIFF 等需要全尺寸解码。多张同时转换灰度时内存峰值很高。
_FULL_DECODE = Lock()

# 黑边在整幅宽度中的合理占比范围（实测 270~560 px / 7956 px ≈ 3.4%~7.0%）
GAP_MIN_RATIO = 0.012
GAP_MAX_RATIO = 0.115
# 暗带过宽时，可能包括画幅的暗部，必须复核。
BAND_MAX_RATIO = 0.090

# 仅一侧可定位且无同卷参考时的宽度上限。
FALLBACK_GAP_RATIO = 0.054


@dataclass
class Detection:
    left: int            # 左裁切线：左图 = [0, left)
    right: int           # 右裁切线：右图 = [right, width)
    confidence: str      # "high" | "low"
    note: str            # 中文说明，显示在界面上
    gap_prior: Optional[int] = field(default=None, repr=False)
    width: int = 0       # 原图宽（顺便带出来，省得再开一次图）
    height: int = 0      # 原图高

    @property
    def gap(self) -> int:
        return self.right - self.left

    @property
    def is_high(self) -> bool:
        return self.confidence == "high"


@dataclass
class Probe:
    """分析用探针图（降采样后的灰度），只读。"""
    gray: np.ndarray     # [row, col]
    width: int           # 原图宽
    height: int          # 原图高
    scale: float         # 原图 / 探针 的放大比


def load_probe(path: str) -> Probe:
    """解码一张图为分析用探针图（JPEG 走半幅 draft 解码，快约 4 倍）。"""
    with Image.open(path) as im:
        orig_w, orig_h = im.size
        if orig_w < 3:
            raise ValueError("图像过窄，无法拆成两个画幅")
        try:
            im.draft("L", (max(1, orig_w // 2), max(1, orig_h // 2)))
        except (ValueError, OSError, NotImplementedError):
            pass
        with nullcontext() if im.format == "JPEG" and im.mode == "L" else _FULL_DECODE:
            gray = im if im.mode == "L" else im.convert("L")
            pw, ph = gray.size
            if pw > PROBE_MAX_W:
                nh = min(2 * PROBE_MAX_H, max(1, round(ph * PROBE_MAX_W / pw)))
                gray = gray.resize((PROBE_MAX_W, nh), Image.Resampling.BOX)
                pw, ph = gray.size
            if ph > PROBE_MAX_H:
                gray = gray.resize((pw, min(PROBE_MAX_H, ph // 2)), Image.Resampling.BOX)
            arr = np.asarray(gray, dtype=np.float32)
            im.close()
    return Probe(gray=arr, width=orig_w, height=orig_h, scale=orig_w / arr.shape[1])


def _features(probe: Probe) -> tuple[np.ndarray, np.ndarray]:
    """仅分析中间区域，数组下标仍是探针的绝对横坐标。"""
    w = probe.gray.shape[1]
    lo, hi = int(w * 0.30), w - int(w * 0.30)
    # 每列连续存放，分位数计算可复用副本，不能修改探针本身。
    a = np.array(probe.gray[:, lo:hi].T, dtype=np.float32, order="C", copy=True)
    sgn = np.zeros(w - 1, dtype=np.float32)
    p90 = np.full(w, np.inf)
    sgn[lo:hi - 1] = np.median(np.diff(a, axis=0), axis=1, overwrite_input=True)
    p90[lo:hi] = np.percentile(a, 90, axis=1, overwrite_input=True)
    return sgn, p90


def _dark_band(p90: np.ndarray) -> Optional[tuple[int, int]]:
    """找最靠近画面中心的连续暗带，避免远处更黑的景物抢走候选。"""
    w = len(p90)
    lo, hi = int(w * 0.42), int(w * 0.58)
    base = float(p90[lo:hi].min())
    thr = min(60.0, base + 22.0)
    candidates = np.flatnonzero(p90[lo:hi] <= thr) + lo
    if not candidates.size:
        return None
    l = r = int(candidates[np.argmin(np.abs(candidates - w // 2))])
    while l > 0 and p90[l - 1] <= thr:
        l -= 1
    while r < w - 1 and p90[r + 1] <= thr:
        r += 1
    return l, r


def _step_near(sgn: np.ndarray, center: int, win: int, sign: int) -> tuple[int, float]:
    """优先匹配与黑边相连的同向阶跃，避免选择画幅内部的另一条竖边。"""
    w = len(sgn)
    lo = max(1, center - win)
    hi = min(w - 2, center + win)
    if hi <= lo:
        return max(0, min(w - 1, center)), 0.0
    seg = sgn[lo:hi]
    idx = lo + (int(np.argmin(seg)) if sign < 0 else int(np.argmax(seg)))
    if abs(center - idx) >= 2 and sign * sgn[center] >= 3.0:
        between = sgn[min(center, idx) + 1:max(center, idx)]
        if np.any(between * sign < 1.0):
            idx = center
    return idx, float(sign * sgn[idx])


def _subpixel(profile: np.ndarray, idx: int) -> float:
    """对 |profile| 在 idx 处做抛物线插值，返回亚像素位置。"""
    if 0 < idx < len(profile) - 1:
        y0, y1, y2 = abs(float(profile[idx - 1])), abs(float(profile[idx])), abs(float(profile[idx + 1]))
        den = y0 - 2.0 * y1 + y2
        if abs(den) > 1e-6:
            off = 0.5 * (y0 - y2) / den
            if -1.0 < off < 1.0:
                return idx + off
    return float(idx)


def edge_brightness(probe: Probe, left: int, right: int, band: int = 6) -> tuple[float, float]:
    """量两条切线内侧几像素的平均亮度，用于判断切线是否还压着黑边。"""
    a = probe.gray
    h, w = a.shape
    lc = int(round(left / probe.scale))
    rc = int(round(right / probe.scale))
    l0, l1 = max(0, lc - band), max(1, min(w, lc))
    r0, r1 = max(0, min(w - 1, rc)), min(w, rc + band)
    lb = float(a[:, l0:l1].mean()) if l1 > l0 else 0.0
    rb = float(a[:, r0:r1].mean()) if r1 > r0 else 0.0
    return lb, rb


@dataclass
class _Estimate:
    """每张只保存两条候选边及待估侧，整卷计算先验时无须重解码。"""
    result: Detection
    missing: str = ""

    def resolve(self, prior: Optional[int]) -> Detection:
        d = replace(self.result, gap_prior=prior)
        if not self.missing:
            return d
        # 已经观察到的暗带是上限。先验只能缩小丢弃区域，不能侵入亮部。
        limit = prior or round(d.width * FALLBACK_GAP_RATIO)
        gap = max(1, min(limit, d.gap))
        if self.missing == "左":
            d.left = d.right - gap
        else:
            d.right = d.left + gap
        d.note += "，%s线为估计值（间隔 %d px）" % (self.missing, gap)
        return d


def _faint_gap(probe: Probe, left: int, right: int, missing: str) -> Optional[int]:
    """夜景仅小部分行有内容，沿已知边向外寻找持续抬升的列亮度高分位数。"""
    w = probe.gray.shape[1]
    start, stop = round(left / probe.scale), round(right / probe.scale)
    strip = probe.gray[:, start:stop]
    if missing == "左":
        strip = strip[:, ::-1]
    strip = strip[:, :int(w * BAND_MAX_RATIO)]
    margin = max(8, round(w * GAP_MIN_RATIO))
    if strip.shape[1] < margin + 5 or strip.shape[0] < 100:
        return None
    # 用已知边内侧的黑带估算颗粒底噪，跳过紧邻切线的明暗过渡。
    bright = np.percentile(strip, 99, axis=0)
    sample = bright[margin // 2:margin]
    base = np.median(sample)
    threshold = base + max(6.0, 5 * np.median(np.abs(sample - base)))
    # 避免将灰尘、划痕或偶发噪点认成边界。
    runs = np.convolve((bright[margin:] > threshold).astype(int), np.ones(5), mode="valid")
    hits = np.flatnonzero(runs >= 4)
    if not hits.size:
        return None
    return round((margin + int(hits[0]) - 1) * probe.scale)


def _faint_pair(probe: Probe, gl: int, gr: int) -> Optional[tuple[int, int]]:
    """两边的全高阶跃都太弱时，尝试用黑带两侧少量连续的亮点定位。"""
    h, w = probe.gray.shape
    mid = w // 2
    span = int(w * BAND_MAX_RATIO)
    if h < 100 or span < 12 or not gl <= mid <= gr:
        return None
    # 中央暗带提供本张底噪。高分位数兼顾只出现在少数行的灯光和反光。
    strip = probe.gray[:, mid - span:mid + span]
    bright = np.percentile(strip, [99, 99.8], axis=0)
    sample = bright[:, span - 5:span + 5]
    base = np.median(sample, axis=1)
    if base[0] > 45:
        return None
    noise = np.median(np.abs(sample - base[:, None]), axis=1)
    threshold = base + np.maximum([5.0, 8.0], 5 * noise)
    lit = np.any(bright > threshold[:, None], axis=0)
    distances = []
    for side in (lit[:span][::-1], lit[span:]):
        # 两边都必须观察到持续变化，不能因单侧亮点而推定另一侧的位置。
        hits = np.flatnonzero(np.convolve(side.astype(int), np.ones(5), mode="valid") >= 4)
        if not hits.size or hits[0] < 3:
            return None
        distances.append(int(hits[0]))
    start = max(gl, mid - distances[0])
    stop = min(gr + 1, mid + distances[1])
    if not w * GAP_MIN_RATIO <= stop - start <= w * BAND_MAX_RATIO:
        return None
    return math.ceil(start * probe.scale), math.floor(stop * probe.scale)


def _measure(probe: Probe) -> _Estimate:
    width, height = probe.width, probe.height
    if width < 3:
        raise ValueError("图像过窄，无法拆成两个画幅")

    def uncertain(reason: str) -> _Estimate:
        # 没有任何可靠锚点时只留最小间隔，不能将画面左边界当作黑边。
        mid = width // 2
        return _Estimate(Detection(mid, mid + 1, "low", "需复核：" + reason + "，请手动定位",
                                   width=width, height=height))

    w = probe.gray.shape[1]
    if w < 16:
        return uncertain("图像过窄")
    sgn, p90 = _features(probe)
    band = _dark_band(p90)
    if band is None:
        return uncertain("中央未见黑边")
    gl, gr = band
    scale = probe.scale

    # 阶跃若离暗带较远，常常来自画幅内的建筑或窗框。左右分别判断，
    # 避免左画幅全黑时仍按“左沿可信”计算整组切线。
    win = max(3, round(w * 0.005))
    li, step_l = _step_near(sgn, gl - 1, win, -1)
    ri, step_r = _step_near(sgn, gr, win, +1)
    weak_l = step_l < 3.0 or not (w * 0.40 <= gl <= w * 0.52)
    weak_r = step_r < 3.0 or not (w * 0.48 <= gr <= w * 0.60)
    if weak_l and weak_r:
        pair = _faint_pair(probe, gl, gr)
        if pair:
            note = "需复核：两侧都偏暗，按局部亮点估计边界"
            return _Estimate(Detection(*pair, "low", note, width=width, height=height))
        return uncertain("两侧边缘都不明显")

    left = round((gl if weak_l else _subpixel(sgn, li) + 1.0) * scale)
    right = round((gr + 1 if weak_r else _subpixel(sgn, ri) + 1.0) * scale)
    gap_min = max(8, int(width * GAP_MIN_RATIO))
    if (gr + 1 - gl) * scale < gap_min:
        # 极窄缝上两侧阶跃会相互干扰。仅选暗列内部，不能为迁就间距扩大裁切。
        left, right = math.ceil(gl * scale), math.floor((gr + 1) * scale)
        if 0 < left < right < width:
            return _Estimate(Detection(left, right, "low", "需复核：黑边很窄，请放大查看",
                                       width=width, height=height))
    if not 0 < left < right < width:
        return uncertain("两条边无法分开")

    missing = "左" if weak_l else "右" if weak_r else ""
    gap = right - left
    if missing:
        faint = _faint_gap(probe, left, right, missing)
        if faint is not None:
            if weak_l:
                left = right - faint
            else:
                right = left + faint
            note = "需复核：%s侧暗部仅有少量亮点，按亮点位置估计" % missing
            return _Estimate(Detection(left, right, "low", note, width=width, height=height))
        note = "需复核：%s侧暗部与黑边难以区分" % missing
    elif gap > width * GAP_MAX_RATIO:
        return uncertain("中央暗区过宽")
    elif gap < gap_min or gap > width * BAND_MAX_RATIO:
        note = "需复核：黑边宽度异常（%d px）" % gap
    else:
        note = "自动检测可信（黑边 %d px）" % gap
        if min(edge_brightness(probe, left, right)) < 45.0:
            note = "自动检测可信，画幅边缘偏暗，建议看一眼"
        return _Estimate(Detection(left, right, "high", note, width=width, height=height))
    return _Estimate(Detection(left, right, "low", note, width=width, height=height), missing)


def detect_probe(probe: Probe, gap_prior: Optional[int] = None) -> Detection:
    """检测探针图。gap_prior 为同尺寸扫描图的参考黑边宽度，单位为原图像素。"""
    return _measure(probe).resolve(gap_prior)


def detect(path: str, gap_prior: Optional[int] = None) -> Detection:
    return detect_probe(load_probe(path), gap_prior=gap_prior)


def _scan(path: str) -> _Estimate:
    return _measure(load_probe(path))


def detect_folder(paths: list[str],
                  progress: Optional[Callable[[int, int, str], None]] = None,
                  should_stop: Optional[Callable[[], bool]] = None, *,
                  on_error: Optional[Callable[[str, Exception], None]] = None) -> dict[str, Detection]:
    """有界并行检测，返回顺序与输入一致。

    progress 与 on_error 都由调用线程按输入顺序触发。提供 on_error 时，
    单张坏图会跳过并上报，否则延续原有的抛错行为。
    """
    total = len(paths)
    if not total:
        return {}
    workers = min(4, total, max(1, (os.cpu_count() or 2) // 2))
    estimates: dict[str, _Estimate] = {}
    pending = deque()
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gutter") as pool:
        for i, path in enumerate(paths):
            if should_stop and should_stop():
                for future in pending:
                    future.cancel()
                break
            # 滑动补位，最多同时持有 workers 张图的任务。
            while len(pending) < workers and i + len(pending) < total:
                pending.append(pool.submit(_scan, paths[i + len(pending)]))
            try:
                estimates[path] = pending.popleft().result()
            except Exception as exc:
                if on_error is None:
                    raise
                on_error(path, exc)
            if progress:
                progress(i + 1, total, path)

    # 混合尺寸的文件夹要按相对宽度换算，不能把大图的像素数套给小图。
    ratios = [e.result.gap / e.result.width for e in estimates.values() if e.result.is_high]
    ratio = median(ratios) if ratios else None
    return {p: e.resolve(round(e.result.width * ratio) if ratio is not None else None)
            for p, e in estimates.items()}


def _refined_boundary(strip: np.ndarray) -> Optional[int]:
    """输入从画面指向黑带的全高窄条，返回第一个稳定的暗列。"""
    if strip.shape[0] < 16 or strip.shape[1] < 18:
        return None
    # 用靠近黑带中央的列建立底噪参考。窗口没有深入黑带时，不猜边缘。
    q90, q99 = np.percentile(strip, [90, 99], axis=0)
    base = float(np.median(q90[-6:]))
    if base > 45.0 or np.ptp(q90[-6:]) > 12.0:
        return None
    # 以候选边附近固定距离处的暗列重新估计底噪，重复点击不会逐次偏移。
    cut = -1
    for _ in range(4):
        light = q90 > base + 12.0
        lit = np.flatnonzero(light)
        if not lit.size:
            return None
        pos = int(lit[-1]) + 1
        if pos < 12 or pos + 12 > strip.shape[1]:
            return None
        if cut == pos:
            break
        cut = pos
        base = float(np.median(q90[cut + 6:cut + 12]))
    else:
        return None
    # 只接受一条清楚的边。多个黑条、只有局部亮点、底片划痕都需要人工选择。
    if np.any(np.convolve((~light[:cut]).astype(int), np.ones(3), mode="valid") == 3):
        return None
    before = strip[:, max(0, cut - 18):cut - 6].mean(axis=1)
    after = strip[:, cut:cut + 6].mean(axis=1)
    if np.mean(before - after >= 10.0) < 0.55:
        return None
    # 允许扫描边缘有几列渐变，但黑带内部如果仍有连续亮部则不移动。
    if q99[cut + 6:].max() > np.median(q99[-6:]) + 24.0:
        return None
    return cut


def refine_edges(image: Image.Image, left: int, right: int, which: str = "both",
                 radius: int = 24) -> tuple[int, int, str]:
    """按用户请求用原图精修选中的边缘，仅分析竖条，不修改原图或自动检测结果。

    which 可为 L、R 或 both。两边各自验证；证据不足、超出搜索半径或两线
    过近时保持原位。返回原图整数坐标和便于界面显示的说明。
    """
    if not 0 < left < right < image.width:
        raise ValueError("裁切线超出画面或相交")
    if which not in ("L", "R", "both") or not 1 <= radius <= 128:
        raise ValueError("请选择 L、R 或 both，搜索范围为 1 至 128 像素")
    mid = (left + right) // 2
    notes = []

    def refine(pos: int, side: str) -> int:
        if which not in (side, "both"):
            return pos
        name = "左线" if side == "L" else "右线"
        # 左右不跨越同一中点，右侧条带翻转后套用相同的判据。
        begin = max(pos - radius - 12, 0 if side == "L" else mid)
        end = min(pos + radius + 12, mid if side == "L" else image.width)
        with image.crop((begin, 0, end, image.height)) as band:
            gray = np.asarray(band.convert("L"))
        cut = _refined_boundary(gray if side == "L" else gray[:, ::-1])
        if cut is not None:
            new = begin + cut if side == "L" else end - cut
            if abs(new - pos) <= radius:
                notes.append(name + ("%+d px" % (new - pos) if new != pos else "已贴边"))
                return new
        notes.append(name + "边缘不明，未移动")
        return pos

    new_l, new_r = refine(left, "L"), refine(right, "R")
    return new_l, new_r, "；".join(notes)


def auto_inset(probe: Probe, left: int, right: int, limit: int = 40,
               target: float = 45.0) -> tuple[int, int]:
    """只去除画幅内残留的连续黑边。暗部难以辨认或超出移动上限则保持原位。"""
    if not 0 < left < right < probe.width:
        raise ValueError("裁切线超出画面或相交")
    if limit <= 0:
        return left, right
    scale = probe.scale
    w = probe.gray.shape[1]
    middle = round((left + right) / (2 * scale))
    radius = math.ceil(limit / scale) + 12

    def adjust(pos: int, is_left: bool) -> int:
        center = round(pos / scale)
        begin = max(center - radius, 0 if is_left else middle)
        end = min(center + radius, middle if is_left else w)
        strip = probe.gray[:, begin:end]
        if not is_left:
            strip = strip[:, ::-1]
        cut = _refined_boundary(strip)
        if cut is None or strip[:, cut - 5:cut].mean() < target:
            return pos
        # 向黑带内取整，以免因为探针降采样多舍弃源图的一列。
        edge = math.ceil((begin + cut) * scale) if is_left else math.floor((end - cut) * scale)
        shift = pos - edge if is_left else edge - pos
        return edge if 0 < shift <= limit else pos

    return adjust(left, True), adjust(right, False)
