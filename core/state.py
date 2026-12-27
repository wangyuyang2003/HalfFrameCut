"""审核状态存储。只在运行主程序时申请写锁，不在导入模块时创建文件。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from uuid import uuid4


def _atomic_write(path: Path, payload: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _decode(raw: bytes) -> dict:
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict) or not isinstance(value.get("crops"), dict):
        raise ValueError("进度文件格式无效")
    for key in ("folder", "out_dir", "current"):
        if key in value and not isinstance(value[key], str):
            raise ValueError("路径格式无效")
    return value


def _previous(path: Path, role: str) -> bytes | None:
    """只返回可用的旧版本。损坏文件必须先完整归档，写入失败时保留原件。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        _decode(raw)
    except (ValueError, RecursionError):
        damaged = path.with_name(f"{path.stem}.damaged.{role}.{uuid4().hex}.json")
        _atomic_write(damaged, raw)
        return None
    return raw


class StateStore:
    """state.bak 只接受通过解析的版本。坏档保留原始字节以便手动恢复。"""

    def __init__(self, path: str, legacy: str | None = None):
        self.path = Path(path)
        self.backup = self.path.with_suffix(".bak")
        self.legacy = Path(legacy) if legacy else None
        self.warning = ""

    def load(self) -> dict:
        self.warning = ""
        errors = []
        paths = [self.path, self.backup]
        if self.legacy:
            paths.append(self.legacy)
        for path in paths:
            try:
                result = _decode(path.read_bytes())
            except FileNotFoundError:
                continue
            except (ValueError, OSError, RecursionError) as exc:
                errors.append(f"{path.name} 无法读取（{exc}）")
                continue
            if path != self.path:
                self.warning = f"已从 {path.name} 恢复进度，请核对最近的修改。"
            return result
        if errors:
            self.warning = "\n".join(errors) + "\n未能恢复进度。再次保存时会单独保留损坏的文件。"
        return {}

    def save(self, data: dict) -> None:
        raw = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
        _decode(raw)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        old = _previous(self.path, "main")
        backup = _previous(self.backup, "backup")
        if old is not None and old != raw:
            _atomic_write(self.backup, old)
        elif backup is None:
            # 首次保存、两个版本都不可用，或主档没变但备份丢失。
            _atomic_write(self.backup, raw)
        if old != raw:
            _atomic_write(self.path, raw)


class InstanceLock:
    """进程退出时系统自动释放锁，空锁文件可以重复使用。"""

    def __init__(self, path: str):
        self.path = Path(path).with_suffix(".lock")

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            raise BlockingIOError("已有窗口正在使用审核进度。请切回原窗口继续。") from exc
        return self

    def __exit__(self, *args):
        self.stream.close()
