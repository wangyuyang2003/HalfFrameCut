"""无界面检测、导出和逐像素回读自检。

python selftest.py                         使用 4 张合成扫描图
python selftest.py --src <目录>              只读检测整卷，抽查首尾高可信和全部待复核图
python selftest.py --all-export --fmt PNG   全部导出并逐像素比对

测试图、导出文件和记录均存放在本次创建的临时目录，退出时自动清理。
"""

from __future__ import annotations

import argparse
import re
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms

from core import exporter, gutter


def scans(folder: Path) -> list[Path]:
    """只扫描当前目录，按自然序排列，不进入历史导出目录。"""
    formats = {".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"}
    files = [p for p in folder.iterdir() if p.suffix.lower() in formats and p.is_file()]
    return sorted(files, key=lambda p: [int(s) if s.isdecimal() else s
                                        for s in re.split(r"(\d+)", p.name.casefold())])


def make_examples(folder: Path, count: int = 4) -> list[Path]:
    """生成带细节、色彩配置和已知黑边的扫描图。第二张模拟右侧暗部。"""
    folder.mkdir()
    rng = np.random.default_rng(17)
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    y, x = np.ogrid[:1080, :1600]
    paths = []
    for i in range(count):
        data = rng.integers(0, 27, (1080, 1600, 3), dtype=np.uint8)
        data[:, :, 0] += (60 + (x // 5 + 23 * i) % 153).astype(np.uint8)
        data[:, :, 1] += (185 - y // 10).astype(np.uint8)
        data[:, :, 2] += (82 + (x // 7 + y // 11) % 119).astype(np.uint8)
        shift = (i % 4) * 8
        data[:, 744 + shift:856 + shift] = 6
        if i == 1:
            data[:, 856 + shift:] = 6
        path = folder / f"扫描图 ({i + 1}).jpg"
        Image.fromarray(data).save(path, quality=95, icc_profile=profile, dpi=(300, 300))
        paths.append(path)
    return paths


def snapshot(paths: list[Path]) -> dict[Path, tuple[int, int]]:
    result = {}
    for path in paths:
        info = path.stat()
        result[path] = (info.st_size, info.st_mtime_ns)
    return result


def run(files: list[Path], out: Path, fmt: str, all_export: bool) -> int:
    before = snapshot(files)
    paths = [str(f) for f in files]
    started = time.perf_counter()
    dets = gutter.detect_folder(paths)
    elapsed = time.perf_counter() - started
    high, low = [], []
    for path in paths:
        d = dets[path]
        if not (0 < d.left < d.right < d.width and d.height > 0):
            raise ValueError(f"裁切范围无效，文件为 {path}")
        (high if d.is_high else low).append(path)
        print(f"{Path(path).name:<18} L {d.left:5}  R {d.right:5}  "
              f"黑边 {d.gap:4}  A {d.left:5}  B {d.width - d.right:5}  {d.note}")
    print(f"检测 {len(paths)} 张，耗时 {elapsed:.2f} 秒。"
          f"高可信 {len(high)} 张，需复核 {len(low)} 张。")

    targets = paths if all_export else list(dict.fromkeys(high[:1] + high[-1:] + low))
    jobs = [(p, dets[p].left, dets[p].right) for p in targets]
    print(f"\n{fmt} 导出校验共 {len(jobs)} 张")
    started = time.perf_counter()
    results = exporter.export_many(jobs, str(out), fmt=fmt, quality=100, verify=True,
                                   overwrite=False)
    failed = len(results) != len(jobs)
    for result in results:
        if result.error or len(result.parts) != 2:
            print(f"失败  {Path(result.source).name}  {result.error or '导出数量不符'}")
            failed = True
            continue
        d = dets[result.source]
        for part, width in zip(result.parts, (d.left, d.width - d.right)):
            ok = ((part.width, part.height) == (width, d.height)
                  and part.max_diff >= 0 and (fmt == "JPEG" or part.max_diff == 0))
            failed |= not ok
            print(f"{'OK' if ok else '失败'}  {Path(part.path).name}  "
                  f"{part.width}×{part.height}  {part.bytes / 1e6:.1f} MB  "
                  f"最大差 {part.max_diff}/255  PSNR {part.psnr:.2f} dB")
    print(f"导出耗时 {time.perf_counter() - started:.2f} 秒")
    log = exporter.write_log(results, str(out), fmt)
    if not Path(log).is_file():
        raise OSError("未生成导出记录")
    after = snapshot(files)
    changed = [path for path in files if before[path] != after[path]]
    print(f"源文件校验 {len(files)} 张，大小或修改时间发生变化 {len(changed)} 张")
    return int(failed or bool(changed))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src", type=Path, help="只读原图目录，默认生成测试图")
    parser.add_argument("--all-export", action="store_true")
    parser.add_argument("--fmt", type=str.upper, choices=("JPEG", "PNG", "TIFF"), default="JPEG")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="half-frame-check-") as tmp:
            work = Path(tmp)
            files = scans(args.src) if args.src else make_examples(work / "测试图")
            if not files:
                print("源目录中没有图片")
                return 2
            return run(files, work / "裁切", args.fmt, args.all_export)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"自检失败，{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
