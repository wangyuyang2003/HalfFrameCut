"""无需真实照片或 GUI 的黑边定位测试。"""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from core import gutter


def scan(width=1600, height=220, left=740, right=860):
    a = np.full((height, width), 160, np.uint8)
    a[:, left:right] = 6
    a[:, right:] = 114
    return a


def probe(a):
    return gutter.Probe(a, a.shape[1], a.shape[0], 1.0)


class GutterTests(unittest.TestCase):
    def test_texture_and_nearby_darker_object(self):
        a = scan()
        a[:, 680:690] = 0
        a[:70, 710:738] = 30
        a = (a.astype(int) + np.random.default_rng(23).integers(-5, 6, a.shape))
        a = a.clip(0, 255).astype(np.uint8)
        saved = a.copy()
        d = gutter.detect_probe(probe(a))
        self.assertTrue(d.is_high)
        self.assertLessEqual(max(abs(d.left - 740), abs(d.right - 860)), 2)
        np.testing.assert_array_equal(saved, a)

    def test_nearby_full_height_lines_do_not_steal_the_edge(self):
        a = scan()
        a[:, 734:740] = 46
        a[:, 860:866] = 43
        d = gutter.detect_probe(probe(a))
        self.assertEqual((d.left, d.right), (740, 860))

    def test_one_pixel_and_narrow_seams_are_not_enlarged(self):
        for gap in (1, 2, 4, 12):
            with self.subTest(gap=gap):
                d = gutter.detect_probe(probe(scan(left=795, right=795 + gap)), gap_prior=75)
                self.assertEqual((d.left, d.right), (795, 795 + gap))
                self.assertFalse(d.is_high)

    def test_no_visible_seam(self):
        for value in (0, 20, 127, 255):
            d = gutter.detect_probe(probe(np.full((180, 1600), value, np.uint8)))
            self.assertFalse(d.is_high)
            self.assertIn("需复核", d.note)
            self.assertEqual((d.left, d.right), (800, 801))

    def test_one_invisible_edge_uses_prior_symmetrically(self):
        for side in ("左", "右"):
            a = scan()
            if side == "左":
                a[:, :740] = 6
            else:
                a[:, 860:] = 6
            d = gutter.detect_probe(probe(a), gap_prior=100)
            self.assertFalse(d.is_high)
            self.assertIn(side, d.note)
            self.assertEqual(d.gap, 100)
            self.assertGreaterEqual(d.left, 740)
            self.assertLessEqual(d.right, 860)

    def test_sparse_night_highlights_take_precedence_over_prior(self):
        for side in ("左", "右"):
            a = scan()
            region = slice(None, 740) if side == "左" else slice(860, None)
            a[:, region] = 6
            a[:10, region] = 95
            d = gutter.detect_probe(probe(a), gap_prior=140)
            self.assertFalse(d.is_high)
            self.assertIn(side, d.note)
            self.assertTrue(740 <= d.left <= 743)
            self.assertTrue(857 <= d.right <= 860)

    def test_faint_edges_with_distinct_offsets_and_widths(self):
        # 两侧大部分行与黑带等亮，仅少数行有路灯等内容。
        for left, right in ((729, 811), (766, 872), (775, 841)):
            with self.subTest(left=left, right=right):
                a = np.random.default_rng(8).integers(2, 10, size=(680, 1600), dtype=np.uint8)
                a[30:75, :left] = 28
                a[310:314, right:] = 24
                d = gutter.detect_probe(probe(a), gap_prior=88)
                self.assertFalse(d.is_high)
                self.assertTrue(left <= d.left <= left + 2)
                self.assertTrue(right - 2 <= d.right <= right)

    def test_isolated_specks_and_one_sided_glow_are_not_a_pair(self):
        a = np.full((600, 1600), 6, dtype=np.uint8)
        a[44:50, :750] = 36
        a[15:25, 842:844] = 190
        d = gutter.detect_probe(probe(a), gap_prior=96)
        self.assertFalse(d.is_high)
        self.assertEqual(d.gap, 1)

    def test_inset_limited_to_black_columns(self):
        p = probe(scan())
        self.assertEqual(gutter.auto_inset(p, 755, 840), (740, 860))
        self.assertEqual(gutter.auto_inset(p, 755, 840, limit=5), (755, 840))
        self.assertEqual(gutter.auto_inset(p, 735, 865), (735, 865))
        self.assertEqual(gutter.auto_inset(probe(np.zeros_like(p.gray)), 755, 840), (755, 840))


class RefineTests(unittest.TestCase):
    def test_choice_radius_and_repeatability(self):
        image = Image.fromarray(scan()).convert("RGB")
        original = image.tobytes()
        for which, expected in (("both", (740, 860)), ("L", (740, 851)), ("R", (727, 860))):
            out = gutter.refine_edges(image, 727, 851, which)
            self.assertEqual(out[:2], expected)
            self.assertEqual(gutter.refine_edges(image, *expected, which)[:2], expected)
        self.assertEqual(gutter.refine_edges(image, 727, 851, radius=4)[:2], (727, 851))
        self.assertEqual(image.tobytes(), original)

    def test_conservative_around_dark_and_multiple_edges(self):
        for a in (np.zeros_like(scan()), np.full_like(scan(), 175), scan()):
            a[:, 720:726] = 6
            a[:, 878:884] = 6
            result = gutter.refine_edges(Image.fromarray(a), 745, 852)
            self.assertEqual(result[:2], (745, 852))
            self.assertIn("未移动", result[2])

    def test_faint_edge_and_other_sharp_edge(self):
        a = scan()
        a[:, 860:] = 6
        a[:8, 860:] = 180
        self.assertEqual(gutter.refine_edges(Image.fromarray(a), 746, 853)[:2], (740, 853))

    def test_blurred_transition_does_not_trim_bright_content(self):
        a = scan()
        a[:, 740:748] = np.linspace(150, 8, 8).astype(np.uint8)
        a[:, 852:860] = np.linspace(8, 100, 8).astype(np.uint8)
        image = Image.fromarray(a)
        left, right, _ = gutter.refine_edges(image, 735, 865)
        self.assertTrue(740 <= left <= 748)
        self.assertTrue(852 <= right <= 860)
        self.assertEqual(gutter.refine_edges(image, left, right)[:2], (left, right))

    def test_tiny_seam_and_invalid_lines(self):
        image = Image.fromarray(scan(left=800, right=801))
        self.assertEqual(gutter.refine_edges(image, 800, 801)[:2], (800, 801))
        for lr in ((0, 801), (800, 800), (800, 1600)):
            with self.assertRaises(ValueError):
                gutter.refine_edges(image, *lr)


class FolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, name, a):
        path = self.root / name
        Image.fromarray(a).save(path)
        return str(path)

    def test_mixed_sizes_and_decode_once(self):
        a = scan(width=800, left=370, right=430)
        a[:, 430:] = 6
        paths = [self.save("清楚.png", scan()), self.save("暗部.png", a)]
        with patch.object(gutter, "load_probe", wraps=gutter.load_probe) as load:
            batch = gutter.detect_folder(paths)
        self.assertEqual(load.call_count, len(paths))
        self.assertEqual(list(batch), paths)
        self.assertEqual(batch[paths[0]].gap_prior, 120)
        self.assertEqual(batch[paths[1]].gap, 60)
        self.assertFalse(batch[paths[1]].is_high)

    def test_bad_file_isolated_and_callbacks_in_input_order(self):
        bad = str(self.root / "bad.jpg")
        Path(bad).write_bytes(b"broken")
        good = self.save("正常.jpg", scan())
        events = []
        results = gutter.detect_folder(
            [bad, good], progress=lambda i, n, p: events.append((i, n, p, threading.get_ident())),
            on_error=lambda p, exc: events.append((p, isinstance(exc, OSError), threading.get_ident())))
        self.assertEqual(list(results), [good])
        tid = threading.get_ident()
        self.assertEqual(events, [(bad, True, tid), (1, 2, bad, tid), (2, 2, good, tid)])
        with self.assertRaises(OSError):
            gutter.detect_folder([bad])

    def test_empty_and_cancel(self):
        self.assertEqual(gutter.detect_folder([]), {})
        paths = [self.save(f"{i}.png", scan()) for i in range(5)]
        seen = []
        batch = gutter.detect_folder(paths, lambda i, n, p: seen.append(p), lambda: bool(seen))
        self.assertEqual(list(batch), paths[:1])
        self.assertEqual(seen, paths[:1])

    def test_large_and_unusual_aspect_ratios(self):
        path = self.save("wide.jpg", scan(width=4096, left=1900, right=2190))
        d = gutter.detect(path)
        self.assertTrue(d.is_high)
        self.assertLessEqual(max(abs(d.left - 1900), abs(d.right - 2190)), 2)
        path = self.save("tall.png", np.zeros((9000, 30), np.uint8))
        p = gutter.load_probe(path)
        self.assertLessEqual(p.gray.shape[0], gutter.PROBE_MAX_H)
        self.assertEqual(p.height, 9000)
        self.assertFalse(gutter.detect_probe(p).is_high)
        path = self.save("tiny.png", np.zeros((8, 2), np.uint8))
        with self.assertRaises(ValueError):
            gutter.detect(path)
