"""The «For you» list: one numbered entry per thing that waits for the human.

Each entry is a file <rounds>/.inbox/<number>.json, and it keeps its number for ever. A `round` entry only points at a
round; whether it still waits follows from the round itself. The other kinds live here completely:

  ask     a small question that is answered in the list
  todo    something to do by hand, with a box to tick
  others  something that waits for somebody else
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from .store import write_json

Kind = Literal["round", "ask", "todo", "others"]


class Entry(TypedDict):
    n: int
    kind: Kind
    at: str  # when it was added
    title: NotRequired[str]  # every kind but `round`, which shows the title of the round
    path: NotRequired[str]  # `round`: <project>/<name>
    detail: NotRequired[str]  # plain text, opens with a tap
    link: NotRequired[str]
    where: NotRequired[str]  # «At the Mac»
    minutes: NotRequired[int]
    by: NotRequired[str]  # last day, YYYY-MM-DD
    urgent: NotRequired[bool]
    options: NotRequired[list[str]]  # `ask`
    recommend: NotRequired[str]  # `ask`: one of the options
    thread: NotRequired[str]  # link to the chat of the agent that added it
    closed: NotRequired[str]  # when the human answered or ticked it, or an agent closed it
    answer: NotRequired[str]  # the option, «done», or the reason an agent gave
    note: NotRequired[str]  # what the human wrote
    read: NotRequired[str]  # when `decide wait` handed the answer to an agent


def entries(folder: Path) -> list[Entry]:
    """All entries, oldest first."""
    return sorted((json.loads(p.read_text()) for p in folder.glob("*.json")), key=lambda e: e["n"])


def add(folder: Path, kind: Kind, at: str, **fields: object) -> Entry:
    """Add an entry with the next free number. The caller holds the lock of the folder, as for `save`."""
    n = max((int(p.stem) for p in folder.glob("*.json") if p.stem.isdigit()), default=0) + 1
    entry: Entry = {"n": n, "kind": kind, "at": at} | {k: v for k, v in fields.items() if v}  # type: ignore[assignment]
    save(folder, entry)
    return entry


def save(folder: Path, entry: Entry) -> None:
    write_json(folder / f"{entry['n']}.json", entry)


def find(folder: Path, n: int) -> Entry | None:
    path = folder / f"{n}.json"
    return json.loads(path.read_text()) if path.is_file() else None


def find_round(folder: Path, path: str) -> Entry | None:
    return next((e for e in entries(folder) if e.get("path") == path), None)
