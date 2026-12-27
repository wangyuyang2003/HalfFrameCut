"""用当前 Windows x64 Python 3.12 及固定的依赖构建单文件版。"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
VERSION = "1.1"
DEFAULT_NAME = f"HalfFrameCut-{VERSION}-win-x64.exe"
APP = (
    "main.py", "app.ico",
    "core/__init__.py", "core/exporter.py", "core/framing.py", "core/gutter.py",
    "core/session.py", "core/state.py", "core/workers.py",
    "ui/__init__.py", "ui/layout.py", "ui/loupe.py", "ui/viewer.py",
    "ui/w98.py", "ui/winfw.py",
)


def files_in(directory: Path, prefix: str):
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    for src in sorted(directory.rglob("*")):
        rel = src.relative_to(directory)
        if {"__pycache__", "tests", "test", "_examples", ".git"} & set(rel.parts):
            continue
        if src.is_symlink() or not src.is_file() or src.suffix.lower() in {".pyc", ".pyo", ".pdb"}:
            continue
        yield src, prefix + "/" + rel.as_posix()


def payload():
    import numpy
    import PIL
    from importlib.metadata import distribution

    base = Path(sys.base_prefix)
    for name in APP:
        yield ROOT / name, "app/" + name
    yield ROOT / "LICENSE", "LICENSE"
    for src in sorted((ROOT / "third_party").glob("*.txt")):
        yield src, "third_party/" + src.name
    for name in ("pythonw.exe", "python.exe", "python3.dll", "python312.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        yield base / name, "runtime/" + name
    for src in sorted((base / "DLLs").iterdir()):
        if src.suffix in {".dll", ".pyd"} and not src.name.startswith(("_test", "_ctypes_test")):
            yield src, "runtime/DLLs/" + src.name
    for name in ("tcl8", "tcl8.6", "tk8.6"):
        yield from files_in(base / "tcl" / name, "runtime/tcl/" + name)
    for src in sorted((base / "Lib").iterdir()):
        if src.is_file() and src.suffix == ".py" and src.stem not in {"sitecustomize", "usercustomize"}:
            yield src, "runtime/Lib/" + src.name
        if src.is_dir() and (src / "__init__.py").is_file() and src.name not in {
                "test", "idlelib", "turtledemo", "ensurepip", "lib2to3", "venv"}:
            yield from files_in(src, "runtime/Lib/" + src.name)

    packages = "runtime/Lib/site-packages/"
    for pkg, module, folders in (("numpy", numpy, ("numpy", "numpy.libs")),
                                 ("Pillow", PIL, ("PIL",))):
        directory = Path(module.__file__).resolve().parent.parent
        dist = distribution(pkg)
        meta = f"{pkg.lower()}-{dist.version}.dist-info"
        for name in (*folders, meta):
            for src, arc in files_in(directory / name, packages + name):
                if name == meta and src.name in {"direct_url.json", "RECORD", "INSTALLER", "REQUESTED"}:
                    continue
                yield src, arc


def make_archive(archive: Path, entries) -> bytes:
    records = []
    names = set()
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for src, name in entries:
            if (any(part in {"", ".", ".."} for part in name.split("/"))
                    or any(c in name for c in "\\:\n\r\t") or name.casefold() in names):
                raise ValueError(f"无效或重复的包内路径 {name}")
            names.add(name.casefold())
            data = src.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            records.append(f"{digest}\t{len(data)}\t{name}\n")
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return "".join(records).encode("utf-8")


def build(target: Path):
    target = target.expanduser().absolute()
    if target.suffix.lower() != ".exe" or os.path.lexists(target):
        raise ValueError("请用 --out 指定尚不存在的 EXE 文件，已有文件会保留。")
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise RuntimeError("请使用包含 Tk 的 Windows x64 Python 3.12。")
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".hfc-") as temp:
        stage = Path(temp)
        manifest = make_archive(stage / "bundle.zip", payload())
        (stage / "files.tsv").write_bytes(manifest)
        key = hashlib.sha256(manifest).hexdigest()[:16]
        template = (ROOT / "SingleLauncher.cs").read_text(encoding="utf-8-sig")
        code = template.replace("@VERSION@", VERSION).replace("@BUILD@", key)
        (stage / "launcher.cs").write_text(code, encoding="utf-8-sig")
        cmd = [str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
               "/utf8output", "/out:" + DEFAULT_NAME, "/win32icon:" + str(ROOT / "app.ico"),
               "/resource:bundle.zip,bundle", "/resource:files.tsv,manifest",
               "/r:System.IO.Compression.dll", "/r:System.Drawing.dll",
               "/r:System.Windows.Forms.dll", "launcher.cs"]
        subprocess.run(cmd, cwd=stage, check=True)
        # Windows 同卷重命名，发布时若目标已被另一进程占用，不覆盖。
        (stage / DEFAULT_NAME).rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(DEFAULT_NAME))
    print(build(parser.parse_args().out))
