"""单文件版的文件清单、路径和发布保护。"""
import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build_single as builder


class SingleBuildTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.base / "source.py"
        self.src.write_bytes(b"source")

    def test_existing_exe_is_preserved(self):
        dest = self.base / "release.exe"
        dest.write_bytes(b"old")
        with self.assertRaises(ValueError):
            builder.build(dest)
        self.assertEqual(dest.read_bytes(), b"old")

    def test_package_file_list(self):
        files = {p.relative_to(builder.ROOT).as_posix()
                 for name in ("core", "ui") for p in (builder.ROOT / name).glob("*.py")}
        self.assertEqual(set(builder.APP), files | {"main.py", "app.ico"})

    def test_cache_and_tests_excluded(self):
        for name in ["__pycache__/a.pyc", "a.pyc", "a.pyo", "tests/p.py", "x/test/b.txt"]:
            p = self.base / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.touch()
        self.assertEqual(list(builder.files_in(self.base, "app")), [(self.src, "app/source.py")])

    def test_manifest_matches_content(self):
        dest = self.base / "test.zip"
        result = builder.make_archive(dest, [(self.src, "app/中文.py")])
        self.assertEqual(result.decode(), hashlib.sha256(b"source").hexdigest() + "\t6\tapp/中文.py\n")
        with ZipFile(dest) as archive:
            self.assertEqual(archive.read("app/中文.py"), b"source")

    def test_unsafe_names_and_windows_collisions(self):
        for i, name in enumerate(["../escape", "a/../../bad", "/root", "C:/absolute", "a:b",
                                  "a\\b", "a\tb", "a\nb", "app/MAIN.py"]):
            with self.subTest(name=name), self.assertRaises(ValueError):
                builder.make_archive(self.base / f"{i}.zip",
                                     [(self.src, "app/main.py"), (self.src, name)])
