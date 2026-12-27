"""在合成图上逐像素核对裁切、双图预览及边缘检查，无需窗口或真实照片。"""

from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from core.exporter import export_one
from core.framing import crop_boxes, edge_rows, preview_pair


def coordinate_image(width, height):
    """红、绿通道分别记录原图横纵坐标，便于发现错行或错列。"""
    y, x = np.indices((height, width), dtype=np.uint16)
    return Image.fromarray(np.stack((x, y, 17 * x + 13 * y), axis=-1).astype(np.uint8))


class FramingTests(unittest.TestCase):
    def test_integer_half_open_rectangles(self):
        for width, height, left, right in (
            (3, 1, 1, 2), (6, 5, 1, 5), (19, 9, 10, 11), (7956, 5300, 3768, 4223)
        ):
            with self.subTest(size=(width, height), cuts=(left, right)):
                a, b = crop_boxes(width, height, left, right)
                self.assertEqual(a, (0, 0, left, height))
                self.assertEqual(b, (right, 0, width, height))
                self.assertEqual((a[2] - a[0]) + (b[2] - b[0]) + (right - left), width)
        for args in ((2, 1, 1, 2), (5, 0, 1, 2), (5, -1, 1, 2)):
            with self.assertRaises(ValueError):
                crop_boxes(*args)

    def test_invalid_cuts_rejected_across_views(self):
        img = coordinate_image(11, 7)
        for left, right in (
            (0, 2), (-1, 2), (5, 11), (5, 12), (5, 5), (6, 5), (1.0, 3),
            (1, 3.5), (True, 4), (2, "4"), (None, 4)
        ):
            with self.subTest(cuts=(left, right)):
                with self.assertRaises(ValueError):
                    crop_boxes(*img.size, left, right)
                for view in (preview_pair, edge_rows):
                    with self.assertRaises(ValueError):
                        list(view(img, left, right, 20, 20))

    def test_full_size_preview_matches_independent_slices(self):
        img = coordinate_image(53, 29)
        original = np.asarray(img)
        for left, right in ((1, 52), (1, 2), (14, 19), (51, 52)):
            with self.subTest(cuts=(left, right)):
                a, b = preview_pair(img, left, right, 999, 999)
                self.assertEqual(a[1:], (left, 1.0))
                self.assertEqual(b[1:], (53 - right, 1.0))
                np.testing.assert_array_equal(np.asarray(a[0]), original[:, :left])
                np.testing.assert_array_equal(np.asarray(b[0]), original[:, right:])
        np.testing.assert_array_equal(np.asarray(img), original)

    def test_scaled_preview_never_blends_discarded_pixels(self):
        # 源图依次为红、绿、蓝三段。缩小前必须先裁掉绿色区域，含仅一列的情形。
        width, height = 239, 107
        for left, right in ((83, 84), (83, 144), (1, 238)):
            img = Image.new("RGB", (width, height), "lime")
            img.paste("red", (0, 0, left, height))
            img.paste("blue", (right, 0, width, height))
            for w, h in ((89, 90), (130, 25), (5, 3), (1, 1), (0, -2)):
                with self.subTest(cuts=(left, right), viewport=(w, h)):
                    a, b = preview_pair(img, left, right, w, h)
                    zoom = min(1, max(1, w) / (left + width - right), max(1, h) / height)
                    for (preview, full_width, scale), expected_width, color in (
                        (a, left, (255, 0, 0)), (b, width - right, (0, 0, 255))
                    ):
                        self.assertEqual(full_width, expected_width)
                        self.assertAlmostEqual(scale, zoom)
                        self.assertGreaterEqual(preview.width, 1)
                        self.assertLessEqual(abs(preview.width - expected_width * zoom), 1)
                        self.assertEqual(preview.height, max(1, round(zoom * height)))
                        self.assertEqual(preview.getcolors(), [(preview.width * preview.height, color)])

    def test_top_middle_bottom_are_exact_png_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "边界.png"
            out = Path(tmp) / "裁切"
            for width, height, left, right in (
                (3, 1, 1, 2), (87, 53, 29, 41), (97, 54, 95, 96), (80, 30, 1, 2)
            ):
                img = coordinate_image(width, height)
                img.save(src)
                result = export_one(str(src), left, right, str(out), fmt="PNG")
                self.assertFalse(result.error, result.error)
                first, second = result.parts
                with Image.open(first.path) as a, Image.open(second.path) as b:
                    pixels_a, pixels_b = np.asarray(a), np.asarray(b)
                np.testing.assert_array_equal(pixels_a, np.asarray(img)[:, :left])
                np.testing.assert_array_equal(pixels_b, np.asarray(img)[:, right:])
                for w, h in ((7, 12), (1, 1), (130, 89), (0, -2)):
                    with self.subTest(size=img.size, cuts=(left, right), window=(w, h)):
                        rows = list(edge_rows(img, left, right, w, h))
                        span, rows_h = max(1, w), max(1, min(h, height))
                        last = height - rows_h
                        self.assertEqual([top for top, _, _ in rows], [0, last // 2, last])
                        for top, edge_a, edge_b in rows:
                            region = slice(top, top + rows_h)
                            np.testing.assert_array_equal(np.asarray(edge_a), pixels_a[region, -span:])
                            np.testing.assert_array_equal(np.asarray(edge_b), pixels_b[region, :span])


if __name__ == "__main__":
    unittest.main()
