"""What's kept on the box: settings, a running time limit, recent events and other houses' last readings."""

from __future__ import annotations

import json
import os
from pathlib import Path


def data_dir() -> Path:
    return Path(os.environ.get("STATE_DIRECTORY", "/var/lib/diesel-heater").split(":")[0])


def read(name: str, default):
    try:
        got = json.loads((data_dir() / name).read_text())
        return got if isinstance(got, type(default)) else default
    except (OSError, ValueError):
        return default


def write(name: str, data) -> None:
    """All or nothing, and on the disk before this returns, so a power cut can't lose a time limit."""
    path = data_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    with open(new, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, path)
    where = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(where)
    finally:
        os.close(where)
