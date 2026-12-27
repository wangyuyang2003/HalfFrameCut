"""所有读写都在本测试独占的临时目录中，使用合成照片。"""

import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, JpegImagePlugin

from core import exporter


class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.src = self.root / "合成 (1).png"
        self.out = self.root / "裁切"
        self.out.mkdir()
        self.a = self.out / "合成 (1)_A.png"
        self.b = self.out / "合成 (1)_B.png"
        self.arr = np.random.default_rng(42).integers(0, 256, (91, 217, 3), dtype=np.uint8)
        exif = Image.Exif()
        exif[0x0100], exif[0x0101] = 217, 91
        exif[0x0110] = "Test camera"
        exif[0x8769] = {0xA002: 217, 0xA003: 91, 0x9003: "2026:12:26 10:11:12"}
        Image.fromarray(self.arr).save(self.src, dpi=(300, 240), exif=exif,
                                       icc_profile=b"test-profile")
        self.original = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.original)
        self.assertEqual(list(self.out.glob(".hfc-*")), [])

    def export(self, fmt="PNG", left=96, right=117, **kwargs):
        return exporter.export_one(str(self.src), left, right, str(self.out), fmt, **kwargs)

    def test_crop_exact_pixel_regions_and_metadata(self):
        for fmt in ("PNG", "TIFF", "JPEG"):
            with self.subTest(fmt=fmt):
                res = self.export(fmt)
                self.assertFalse(res.error, res.error)
                self.assertEqual(len(res.parts), 2)
                for part, expected in zip(res.parts, (self.arr[:, :96], self.arr[:, 117:])):
                    with Image.open(part.path) as actual:
                        self.assertEqual(actual.size, (expected.shape[1], 91))
                        self.assertEqual(part.bytes, Path(part.path).stat().st_size)
                        self.assertEqual(actual.info["icc_profile"], b"test-profile")
                        for got, target in zip(actual.info["dpi"], (300, 240)):
                            self.assertAlmostEqual(got, target, delta=.02)
                        exif = actual.getexif()
                        self.assertEqual(exif[0x0110], "Test camera")
                        if fmt != "TIFF":
                            self.assertNotIn(0x0100, exif)
                            self.assertNotIn(0x0101, exif)
                            self.assertEqual(exif.get_ifd(0x8769), {0x9003: "2026:12:26 10:11:12"})
                        if fmt == "JPEG":
                            self.assertEqual(JpegImagePlugin.get_sampling(actual), 0)
                            self.assertFalse(actual.info.get("progressive"))
                            self.assertTrue(all(set(t) == {1} for t in actual.quantization.values()))
                            delta = np.abs(np.asarray(actual, dtype=np.float64) - expected)
                            self.assertEqual(part.max_diff, delta.max())
                            self.assertLessEqual(part.max_diff, 8)
                            self.assertAlmostEqual(part.psnr, 10 * math.log10(255**2 / (delta**2).mean()))
                        else:
                            np.testing.assert_array_equal(np.asarray(actual), expected)
                            self.assertEqual(part.max_diff, 0)
                            self.assertEqual(part.psnr, 99.0)

    def test_compare_extreme_differences_and_last_row(self):
        src = Image.new("RGB", (19, 37), "black")
        part = Image.new("RGB", (11, 34), "white")
        part.putpixel((10, 33), (0, 1, 254))
        part.save(self.a)
        diff, psnr = exporter._compare(src, (6, 3, 17, 37), str(self.a))
        expected_mse = (np.asarray(part, dtype=np.float64)**2).mean()
        self.assertEqual(diff, 255)
        self.assertAlmostEqual(psnr, 10 * math.log10(255**2 / expected_mse))
        with self.assertRaises(ValueError):
            exporter._compare(src, (6, 3, 16, 37), str(self.a))

    def test_16bit_lossless(self):
        src = self.root / "灰度.png"
        data = np.arange(217 * 91, dtype=np.uint16).reshape(91, 217) * 3
        Image.fromarray(data).save(src)
        res = exporter.export_one(str(src), 96, 117, str(self.out), fmt="PNG")
        self.assertFalse(res.error, res.error)
        with Image.open(res.parts[0].path) as image:
            np.testing.assert_array_equal(np.asarray(image), data[:, :96])

    def test_minimum_gap_and_invalid_coordinates(self):
        for left, right in ((-1, 10), (0, 15), (1, 217), (5, 5), (8, 4), (4.5, 5), (True, 9)):
            res = self.export(left=left, right=right)
            self.assertTrue(res.error)
            self.assertFalse(res.parts)
        self.assertTrue(self.export(fmt="JPEG", quality=98).error)
        self.assertTrue(self.export(fmt="BMP").error)
        self.assertEqual(list(self.out.iterdir()), [])
        res = self.export(left=215, right=216)
        self.assertFalse(res.error, res.error)
        self.assertEqual([p.width for p in res.parts], [215, 1])

    def test_non_overwrite_numbers_both_halves(self):
        self.a.write_bytes(b"old A")
        res = self.export(overwrite=False, verify=False)
        self.assertFalse(res.error, res.error)
        self.assertEqual(self.a.read_bytes(), b"old A")
        self.assertFalse(self.b.exists())
        self.assertEqual([Path(p.path).name for p in res.parts],
                         ["合成 (1)_A (2).png", "合成 (1)_B (2).png"])
        self.assertEqual([p.max_diff for p in res.parts], [-1, -1])
        log = Path(exporter.write_log([res], str(self.out), "PNG")).read_text(encoding="utf-8")
        self.assertIn("未校验", log)

    def test_validation_or_source_change_prevents_publication(self):
        self.a.write_bytes(b"old A")
        self.b.write_bytes(b"old B")
        for failure in (OSError("校验异常"), (1, 80.0)):
            with patch.object(exporter, "_compare", side_effect=[(0, 99.0), failure]):
                res = self.export()
            self.assertIn("校验失败", res.error)
            self.assertFalse(res.parts)
        check = Mock(side_effect=[None, ValueError("源文件已改变")])
        res = self.export(check_source=check)
        self.assertIn("源文件已改变", res.error)
        self.assertFalse(res.parts)
        self.assertEqual(self.a.read_bytes(), b"old A")
        self.assertEqual(self.b.read_bytes(), b"old B")

    def test_second_publish_error_rolls_back_first(self):
        replace = os.replace

        def locked_second(source, dest):
            if Path(dest) == self.b:
                raise PermissionError("B 被占用")
            replace(source, dest)

        for previous in (False, True):
            if previous:
                self.a.write_bytes(b"old A")
                self.b.write_bytes(b"old B")
            with patch.object(exporter.os, "replace", side_effect=locked_second):
                res = self.export()
            self.assertIn("B 被占用", res.error)
            self.assertFalse(res.parts)
            self.assertEqual(self.a.exists(), previous)
            self.assertEqual(self.b.exists(), previous)
            if previous:
                self.assertEqual(self.a.read_bytes(), b"old A")
                self.assertEqual(self.b.read_bytes(), b"old B")

    def test_no_hard_links_and_full_disk(self):
        self.a.write_bytes(b"old A")
        self.b.write_bytes(b"old B")
        with patch.object(exporter.os, "link", side_effect=OSError("不支持硬链接")):
            with patch.object(exporter.shutil, "copyfileobj", side_effect=OSError("空间不足")):
                failed = self.export()
            self.assertIn("空间不足", failed.error)
            self.assertFalse(failed.parts)
            self.assertEqual(self.a.read_bytes(), b"old A")
            self.assertEqual(self.b.read_bytes(), b"old B")
            result = self.export()
            self.assertFalse(result.error, result.error)
            with Image.open(self.b) as actual:
                np.testing.assert_array_equal(np.asarray(actual), self.arr[:, 117:])

    def test_failed_rollback_keeps_backup_and_reports_path(self):
        self.a.write_bytes(b"original A")
        self.b.write_bytes(b"original B")
        replace = os.replace

        def locked(source, dest):
            if Path(dest) == self.b or str(source).endswith(".bak"):
                raise PermissionError("替换被阻止")
            replace(source, dest)

        with patch.object(exporter.os, "replace", side_effect=locked):
            res = self.export()
        self.assertFalse(res.parts)
        backup, = self.out.glob(".hfc-*.bak")
        self.assertIn(str(backup), res.error)
        self.assertEqual(backup.read_bytes(), b"original A")
        self.assertEqual(self.b.read_bytes(), b"original B")
        os.replace(backup, self.a)
        self.assertEqual(self.a.read_bytes(), b"original A")

    def test_concurrent_file_survives_non_overwrite(self):
        def new_file(_):
            if not self.b.exists():
                self.b.write_bytes(b"created after name selection")

        res = self.export(overwrite=False, progress=new_file)
        self.assertTrue(res.error)
        self.assertFalse(res.parts)
        self.assertFalse(self.a.exists())
        self.assertEqual(self.b.read_bytes(), b"created after name selection")

    def test_existing_log_survives_failed_replace(self):
        old = self.out / "_导出记录.txt"
        old.write_bytes(b"old log")
        with patch.object(exporter.os, "replace", side_effect=PermissionError("文件被占用")):
            with self.assertRaises(PermissionError):
                exporter.write_log([], str(self.out), "PNG")
        self.assertEqual(old.read_bytes(), b"old log")

    def test_batch_name_collisions_sources_callbacks_and_log(self):
        other = self.root / "另一目录" / self.src.name
        other.parent.mkdir()
        other.write_bytes(self.original)
        jobs = [(str(self.src), 96, 117), (str(other), 99, 110), (str(self.src), 0, 55)]
        events = []
        results = exporter.export_many(jobs, str(self.out), fmt="PNG",
                                       progress=lambda i, n, name: events.append((i, n, name)),
                                       on_result=lambda r: events.append(bool(r.error)))
        self.assertEqual(events, [(1, 3, self.src.name), False, (2, 3, self.src.name), False,
                                  (3, 3, self.src.name), True])
        self.assertEqual(len(set(p.path for r in results for p in r.parts)), 4)
        with Image.open(self.a) as first:
            self.assertEqual(first.width, 96)
        log = Path(exporter.write_log(results, str(self.out), "PNG"))
        text = log.read_text(encoding="utf-8")
        self.assertIn("成功 2 / 3 张，共 4 个文件", text)
        self.assertIn("完全一致", text)
        self.assertIn("裁切线越界", text)
        self.a.write_bytes(b"protected")
        result, = exporter.export_many(jobs[:1], str(self.out), fmt="PNG",
                                       protected_sources=[str(self.a)])
        self.assertFalse(result.error, result.error)
        self.assertEqual(self.a.read_bytes(), b"protected")
        self.assertEqual(exporter.export_many(jobs, str(self.out), should_stop=lambda: True), [])


if __name__ == "__main__":
    unittest.main()
