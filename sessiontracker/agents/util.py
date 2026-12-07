from __future__ import annotations

import sqlite3
from typing import List


def read_head(path: str, nbytes: int) -> List[str]:
    try:
        with open(path, "rb") as f:
            data = f.read(nbytes)
    except OSError:
        return []
    lines = data.decode(errors="replace").split("\n")
    return lines[:-1] if len(data) == nbytes else lines  # last line may be cut off


def read_tail(path: str, nbytes: int) -> List[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            data = f.read()
    except OSError:
        return []
    lines = data.decode(errors="replace").split("\n")
    return lines[1:] if size > nbytes else lines  # first line may be cut off


def sqlite_ro(path: str) -> sqlite3.Connection:
    """Open a SQLite DB read-only without taking locks that could disturb the owning app."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return con
