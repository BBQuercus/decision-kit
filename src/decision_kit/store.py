"""Files that several processes write at the same time: the server, and the agents that run `decide`."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows has no flock: there, two writes in the same moment are not kept apart
    fcntl = None  # type: ignore[assignment]


def write_atomic(path: Path, text: str) -> None:
    """Replace a file in one step, so a reader never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    Path(tmp).replace(path)


def write_json(path: Path, value: object) -> None:
    write_atomic(path, json.dumps(value, indent=1, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def locked(folder: Path) -> Iterator[None]:
    """One writer at a time in a folder, across threads and processes. The system frees the lock of a process that ends.

    Not reentrant: do not take the lock of a folder twice. Whoever needs two takes the project before the round, and the
    round before «For you».
    """
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_json(path: Path | None) -> dict[str, Any]:
    """Read a saved state object. Only a missing file means there is no state yet."""
    state = json.loads(path.read_text()) if path and path.exists() else {}
    if not isinstance(state, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return state
