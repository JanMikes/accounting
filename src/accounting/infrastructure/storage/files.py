"""Low-level file helpers: atomic writes, an exclusive lock, rolling backups.

The data dir sits in iCloud Drive; a crash mid-write must never leave a truncated JSON file.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_BACKUPS_PER_FILE = 30


def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def write_json(path: Path, data: dict[str, Any], backups_dir: Path | None = None) -> None:
    if backups_dir is not None and path.exists():
        _backup(path, backups_dir)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_bytes(path, text.encode("utf-8"))


def _backup(path: Path, backups_dir: Path) -> None:
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    shutil.copy2(path, backups_dir / f"{path.stem}.{stamp}{path.suffix}")
    existing = sorted(backups_dir.glob(f"{path.stem}.*{path.suffix}"))
    for old in existing[:-MAX_BACKUPS_PER_FILE]:
        old.unlink()


@contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Serialise writers (CLI and web server may run at the same time). POSIX only."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
