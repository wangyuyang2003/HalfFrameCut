"""审核数据与状态文件回归测试。图像、锁、备份和异常注入均位于独立临时目录。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import session, state
from core.gutter import Detection
from core.session import Item, Stamp


def detection(left=215, right=245, confidence="high"):
    return Detection(left, right, confidence, "检测结果", width=460, height=300)


class TempCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "进度" / "state.json"

    def make_item(self, name="卷一/扫描 1.png", confidence="high"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        with Image.new("RGB", (460, 300), (190, 170, 130)) as image:
            image.paste((3, 3, 3), (215, 0, 245, 300))
            image.save(path)
        item = Item(str(path))
        item.apply_detection(detection(confidence=confidence), Stamp.read(item.path))
        return item


class SessionTests(TempCase):
    def test_coordinates_and_review_round_trip_across_rolls(self):
        first = self.make_item()
        first.move(217, 243)
        first.reviewed = True
        second = self.make_item("卷二/扫描 1.png", "low")
        original = session.update_crops({}, [first])
        both = session.update_crops(original, [second, Item(first.path)])
        self.assertEqual(set(original), {first.path})
        self.assertEqual(set(both), {first.path, second.path})
        store = state.StateStore(str(self.path))
        store.save({"folder": str(Path(second.path).parent), "crops": both})
        saved = store.load()["crops"]
        for image in (first, second):
            restored = Item(image.path)
            restored.restore(saved[image.path])
            self.assertEqual(restored.record(), image.record())
        self.assertEqual((saved[first.path]["left"], saved[first.path]["right"]), (217, 243))
        self.assertTrue(saved[first.path]["reviewed"])
        self.assertFalse(saved[second.path]["reviewed"])

    def test_legacy_bom_and_seconds_resolution(self):
        item = self.make_item()
        old = item.record()
        old.pop("mtime_ns")
        old["reviewed"] = True
        legacy = self.root / "旧版.json"
        data = {"fmt": "JPEG", "crops": {item.path: old}}
        legacy.write_text(json.dumps(data), encoding="utf-8-sig")
        before = legacy.read_bytes()
        store = state.StateStore(str(self.path), legacy=str(legacy))
        restored = Item(item.path)
        restored.restore(store.load()["crops"][item.path])
        self.assertTrue(restored.ready and restored.reviewed)
        self.assertIn("mtime_ns", restored.record())
        self.assertIn(legacy.name, store.warning)
        self.assertFalse(self.path.exists())
        store.save(data)
        self.assertEqual(legacy.read_bytes(), before)
        self.assertEqual(store.load(), data)
        self.assertFalse(store.warning)
        for key in ("mtime", "size"):
            stale = Item(item.path)
            stale.restore({**old, key: old[key] + 1})
            self.assertFalse(stale.ready or stale.reviewed)

    def test_timestamp_change_within_one_second_invalidates_review(self):
        item = self.make_item()
        instant = 1_750_000_000_010_000_000
        os.utime(item.path, ns=(instant, instant))
        item.apply_detection(detection(), Stamp.read(item.path))
        item.reviewed = True
        record = item.record()
        os.utime(item.path, ns=(instant, instant + 50_000_000))
        changed = Stamp.read(item.path)
        self.assertEqual(changed.size, record["size"])
        self.assertEqual(changed.mtime_ns // 1_000_000_000, record["mtime"])
        self.assertFalse(changed.matches(record))
        with self.assertRaises(ValueError):
            item.stamp.check(item.path)
        self.assertEqual(item.record(), record)
        restored = Item(item.path)
        restored.restore(record)
        self.assertFalse(restored.ready or restored.reviewed)
        self.assertEqual(restored.stamp, changed)

    def test_reused_item_cannot_rebind_old_edits_to_a_replacement(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                item = self.make_item()
                instant = 1_750_000_000_010_000_000
                os.utime(item.path, ns=(instant, instant))
                item.apply_detection(detection(), Stamp.read(item.path))
                item.move(216, 245)
                item.move(217, 244)
                item.step_history()
                item.reviewed = True
                record, revision = item.record(), item.revision
                if legacy:
                    record.pop("mtime_ns")
                os.utime(item.path, ns=(instant, instant + 50_000_000))
                item.restore(record)
                self.assertEqual(item.stamp, Stamp.read(item.path))
                self.assertGreater(item.revision, revision)
                self.assertEqual((item.left, item.right, item.width, item.height), (0, 0, 0, 0))
                self.assertFalse(item.ready or item.reviewed or item.edited or item.failed)
                self.assertFalse(item.undo or item.redo)
                with self.assertRaises(ValueError):
                    item.record()
                item.apply_detection(detection(211, 240), item.stamp)
                self.assertTrue(item.ready)
                self.assertFalse(item.reviewed or item.step_history())

    def test_unchanged_file_keeps_unsaved_lines_if_no_record_is_provided(self):
        item = self.make_item()
        item.move(216, 244)
        item.reviewed = True
        before = item.record()
        item.restore(None)
        self.assertEqual(item.record(), before)
        self.assertTrue(item.step_history())

    def test_restore_rejects_bad_coordinates_and_non_boolean_flags(self):
        item = self.make_item()
        record = item.record()
        for invalid in (None, [], {}, {"left": 0}, {"right": 215}, {"right": 460},
                        {"w": "460"}, {"h": 0}, {"left": True}, {"right": 244.5}):
            with self.subTest(invalid=invalid):
                restored = Item(item.path)
                restored.restore({**record, **invalid} if invalid and isinstance(invalid, dict)
                                 else invalid)
                self.assertFalse(restored.ready)
                with self.assertRaises(ValueError):
                    restored.record()
        restored = Item(item.path)
        restored.restore({**record, "reviewed": "false", "edited": 1, "confidence": None})
        self.assertTrue(restored.ready)
        self.assertFalse(restored.reviewed or restored.edited)
        self.assertEqual(restored.confidence, "low")

    def test_missing_file_is_failed_and_cannot_be_exported(self):
        item = Item(str(self.root / "缺图.jpg"))
        item.restore(None)
        self.assertTrue(item.failed)
        self.assertFalse(item.ready or item.reviewed)
        self.assertIsNone(session.next_pending([item], -1))
        self.assertEqual(session.update_crops({}, [item]), {})

    def test_drag_undo_redo_and_new_edit(self):
        item = self.make_item()
        item.reviewed = True
        revision = item.revision
        for left, right in [(0, 245), (215, 215), (245, 215), (215, 460), (215, 245)]:
            self.assertFalse(item.move(left, right))
        self.assertTrue(item.reviewed)
        self.assertEqual(item.revision, revision)
        self.assertTrue(item.move(216, 245))
        self.assertTrue(item.move(219, 245, continuing=True))
        self.assertFalse(item.reviewed)
        self.assertEqual(len(item.undo), 1)
        item.reviewed = True
        self.assertTrue(item.step_history())
        self.assertEqual((item.left, item.right, item.edited, item.reviewed), (215, 245, False, False))
        self.assertFalse(item.step_history())
        self.assertTrue(item.step_history(forward=True))
        self.assertEqual((item.left, item.right, item.edited), (219, 245, True))
        self.assertTrue(item.step_history())
        item.move(218, 245)
        self.assertFalse(item.step_history(forward=True))

    def test_redetection_preserves_manual_lines_until_reset_or_replacement(self):
        item = self.make_item()
        item.move(217, 242)
        item.reviewed = True
        item.apply_detection(detection(220, 244), item.stamp)
        self.assertEqual((item.left, item.right), (217, 242))
        self.assertTrue(item.reviewed and item.edited)
        item.apply_detection(detection(220, 244, "low"), item.stamp, reset=True)
        self.assertEqual((item.left, item.right), (220, 244))
        self.assertFalse(item.reviewed or item.edited)
        self.assertTrue(item.step_history())
        self.assertEqual((item.left, item.right, item.confidence), (217, 242, "high"))
        item.reviewed = True
        replacement = Stamp(item.stamp.size + 1, item.stamp.mtime_ns)
        item.apply_detection(detection(211, 241), replacement)
        self.assertEqual((item.left, item.right), (211, 241))
        self.assertFalse(item.reviewed or item.edited or item.undo or item.redo)

    def test_history_is_bounded_and_failed_items_cannot_change(self):
        item = self.make_item()
        for left in range(1, 130):
            self.assertTrue(item.move(left, 245))
        self.assertEqual(len(item.undo), 100)
        item.fail("无法读取")
        self.assertFalse(item.move(130, 245))
        self.assertFalse(item.step_history())

    def test_redetection_preserves_reviewed_scans_even_if_not_manually_adjusted(self):
        it = self.make_item()
        it.reviewed = True
        before = it.record()
        it.apply_detection(detection(220, 244, "low"), it.stamp)
        self.assertEqual(it.record(), before)
        it.apply_detection(detection(220, 244, "low"), it.stamp, reset=True)
        self.assertFalse(it.reviewed)
        self.assertTrue(it.step_history())
        self.assertEqual((it.left, it.right), (before["left"], before["right"]))

    def test_filters_and_pending_navigation(self):
        low = self.make_item("卷一/1.png", "low")
        high = self.make_item("卷一/2.png")
        done = self.make_item("卷一/3.png", "low")
        done.reviewed = True
        waiting = Item("正在检测")
        failed = Item("读取失败")
        failed.fail("无法读取")
        items = [low, waiting, done, failed, high]
        self.assertEqual(session.filtered(items, "all"), items)
        self.assertEqual(session.filtered(items, "pending"), [low, waiting, failed, high])
        self.assertEqual(session.filtered(items, "low"), [low])
        self.assertEqual(session.filtered(items, "reviewed"), [done])
        self.assertEqual(session.next_pending(items, 0), 4)
        self.assertEqual(session.next_pending(items, 4), 0)
        self.assertEqual(session.next_pending(items, 1, low_only=True), 0)
        low.reviewed = True
        self.assertIsNone(session.next_pending(items, -1, low_only=True))
        high.reviewed = True
        self.assertIsNone(session.next_pending(items, 0))
        self.assertIsNone(session.next_pending([], -1))

    def test_scan_is_natural_sorted_and_does_not_reimport_exports(self):
        files = [self.make_item(f"卷一/扫描 ({n}).png").path for n in (1, 2, 10)]
        self.make_item("卷一/裁切/扫描 (1)_A.png")
        folder = self.root / "卷一"
        (folder / "伪装.jpg").mkdir()
        (folder / "记录.txt").touch()
        self.assertEqual(session.scan(str(folder)), files)


class StateTests(TempCase):
    def setUp(self):
        super().setUp()
        self.store = state.StateStore(str(self.path))
        self.old = {"crops": {}, "folder": "卷一"}
        self.new = {"crops": {}, "folder": "卷二"}

    def test_no_side_effect_on_initial_load_and_no_backup_rotation_if_unchanged(self):
        self.assertEqual(self.store.load(), {})
        self.assertFalse(self.path.parent.exists())
        self.store.save(self.old)
        self.assertEqual(self.store.backup.read_bytes(), self.path.read_bytes())
        self.store.save(self.new)
        self.store.save(self.new)
        self.assertEqual(self.store.load(), self.new)
        self.assertEqual(json.loads(self.store.backup.read_bytes()), self.old)

    def test_corrupt_primary_recovers_and_preserves_damaged_bytes(self):
        self.store.save(self.old)
        self.store.save(self.new)
        broken = b'{"crops":\xff'
        self.path.write_bytes(broken)
        self.assertEqual(self.store.load(), self.old)
        self.assertIn(self.store.backup.name, self.store.warning)
        self.assertEqual(self.path.read_bytes(), broken)
        self.store.save(self.old)
        self.assertEqual(self.store.load(), self.old)
        self.assertFalse(self.store.warning)
        copies = [p.read_bytes() for p in self.path.parent.glob("state.damaged.*.json")]
        self.assertIn(broken, copies)
        self.assertEqual(json.loads(self.store.backup.read_bytes()), self.old)

    def test_bad_backup_is_not_used_when_primary_is_valid(self):
        self.store.save(self.old)
        self.store.backup.write_bytes(b"[]")
        self.assertEqual(self.store.load(), self.old)
        self.store.save(self.new)
        self.assertEqual(json.loads(self.store.backup.read_bytes()), self.old)

    def test_both_corrupt_returns_warning_and_preserves_originals_on_load(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"{}")
        self.store.backup.write_bytes(b'{"crops":[]}')
        self.assertEqual(self.store.load(), {})
        for path in (self.path, self.store.backup):
            self.assertIn(path.name, self.store.warning)
        self.assertEqual(self.path.read_bytes(), b"{}")
        self.assertEqual(self.store.backup.read_bytes(), b'{"crops":[]}')

    def test_both_corrupt_files_archived_separately_before_repair(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"\xff\xfe\x00")
        self.store.backup.write_bytes(b'{"crops":[]}')
        self.store.save(self.new)
        archived = list(self.path.parent.glob("state.damaged.*.json"))
        self.assertEqual(len(archived), 2)
        self.assertCountEqual([p.read_bytes() for p in archived], [b"\xff\xfe\x00", b'{"crops":[]}'])
        self.assertEqual(self.store.load(), self.new)
        self.assertEqual(json.loads(self.store.backup.read_bytes()), self.new)
        self.path.write_bytes(b"{")
        self.assertEqual(self.store.load(), self.new)
        self.assertIn("state.bak", self.store.warning)

    def test_unchanged_primary_repairs_bad_backup_without_replacing_primary(self):
        self.store.save(self.old)
        self.store.backup.write_bytes(b"invalid")
        before = self.path.stat()
        self.store.save(self.old)
        self.assertEqual(self.path.stat().st_ino, before.st_ino)
        self.assertEqual(self.store.backup.read_bytes(), self.path.read_bytes())
        archived = list(self.path.parent.glob("state.damaged.backup.*.json"))
        self.assertEqual([p.read_bytes() for p in archived], [b"invalid"])

    def test_archive_failure_preserves_both_original_files(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"bad primary")
        self.store.backup.write_bytes(b"bad backup")
        original = os.replace

        def fail_second_archive(source, target):
            if ".damaged.backup." in Path(target).name:
                raise PermissionError("模拟备份归档失败")
            return original(source, target)

        with patch.object(state.os, "replace", fail_second_archive):
            with self.assertRaises(PermissionError):
                self.store.save(self.new)
        self.assertEqual(self.path.read_bytes(), b"bad primary")
        self.assertEqual(self.store.backup.read_bytes(), b"bad backup")
        self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.assertFalse(list(self.path.parent.glob("state.damaged.backup.*.json")))

    def test_flush_failure_leaves_valid_state_and_no_partial_files(self):
        self.store.save(self.old)
        with patch.object(state.os, "fsync", side_effect=OSError("模拟磁盘空间不足")):
            with self.assertRaises(OSError):
                self.store.save(self.new)
        self.assertEqual(self.store.load(), self.old)
        self.assertEqual(json.loads(self.store.backup.read_bytes()), self.old)
        self.assertFalse(list(self.path.parent.glob("*.tmp")))

    def test_invalid_data_never_overwrites_a_valid_file(self):
        self.store.save(self.old)
        before = self.path.read_bytes()
        for data in ({"crops": []}, {"folder": None, "crops": {}}, {"crops": {"x": object()}}):
            with self.assertRaises((TypeError, ValueError)):
                self.store.save(data)
            self.assertEqual(self.path.read_bytes(), before)

    def test_failed_replace_keeps_last_progress_and_removes_temporary_file(self):
        self.store.save(self.old)
        original = os.replace
        for destination in (self.store.backup, self.path):
            def fail_replace(source, target):
                if Path(target) == destination:
                    raise PermissionError("模拟文件占用")
                return original(source, target)

            with self.subTest(destination=destination), patch.object(state.os, "replace", fail_replace):
                with self.assertRaises(PermissionError):
                    self.store.save(self.new)
                self.assertEqual(self.store.load(), self.old)
                self.assertEqual(json.loads(self.store.backup.read_bytes()), self.old)
                self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.store.save(self.new)
        self.assertEqual(self.store.load(), self.new)

    def test_instance_lock_blocks_another_process_and_releases_on_exit(self):
        script = """
import sys
from core.state import InstanceLock
try:
    with InstanceLock(sys.argv[1]):
        pass
except BlockingIOError:
    sys.exit(17)
"""

        def try_lock():
            return subprocess.run([sys.executable, "-B", "-c", script, str(self.path)],
                                  cwd=Path(__file__).resolve().parents[1], timeout=15).returncode

        with state.InstanceLock(str(self.path)):
            self.assertEqual(try_lock(), 17)
            with state.InstanceLock(str(self.root / "另一个目录" / "state.json")):
                self.assertFalse(self.path.exists())
        self.assertEqual(try_lock(), 0)
