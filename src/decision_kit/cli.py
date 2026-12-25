"""decide – show a human a round of things to look at or decide, and read back what they picked.

A round is a folder $DECIDE_HOME/rounds/<project>/<date>-<slug>/ with round.json (spec: `decide skill`),
the files it references, picks.json / notes.json (autosaved by the page while the human reviews it) and
done.json (written when the human taps Send; a new version of the round waits for a new Send).

  decide new <project> <slug> [--title T] [--commit C] [--repo PATH]   scaffold a round, print its folder
  decide check <round-dir>                                            validate spec + files, print the URL
  decide picks <round-dir>                                            print the human's picks and notes
  decide wait <round-dir> [--timeout S]                               block until the human taps Send, then picks
  decide ls [project]                                                 list recent rounds with URLs
  decide demo                                                         make a demo round with every renderer
  decide skill                                                        print the agent guide (SKILL.md)
  decide shoot <round-dir> --pr N --repo PATH --workflow W --artifact A --baseline-dir D
                                                                      before/after blocks from a PR's CI shots
  decide serve [--host H] [--port P]                                  the HTTP server

Environment: DECIDE_HOME (default ~/.decision-kit), DECIDE_PORT (default 8799),
DECIDE_URL (the URL the human opens, default http://localhost:$DECIDE_PORT/).
Stdlib only, except `shoot`, which runs Pillow through uv.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from mimetypes import guess_type
from pathlib import Path
from typing import Any, Literal, NamedTuple, NotRequired, TypedDict
from urllib.parse import parse_qs, unquote, urlsplit

PKG = Path(__file__).resolve().parent
WEB = PKG / "web"
HOME = Path(os.environ.get("DECIDE_HOME", "~/.decision-kit")).expanduser()
ROUNDS = HOME / "rounds"
PORT = int(os.environ.get("DECIDE_PORT", "8799"))
BASE_URL = os.environ.get("DECIDE_URL", f"http://localhost:{PORT}/").rstrip("/") + "/"
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
TAGS = ("changed", "look", "critique")
SAVED = ("picks.json", "notes.json", "done.json")  # what the page writes into a round folder


# SPEC – round.json. Blocks are numbered by position (1, 2, …), options lettered (A, B, …), marks numbered (1, 2, …).
class Mark(TypedDict):
    text: str
    x: NotRequired[float]  # on an image or HTML mock: arrow tip, % of width
    y: NotRequired[float]  # … and % of height
    line: NotRequired[int]  # on a text file: 1-based line (code, Markdown) or data row (CSV/JSON table)
    tag: NotRequired[Literal["changed", "look", "critique"]]  # default "changed"
    auto: NotRequired[bool]  # placed by `decide shoot` from the pixel diff; the agent writes `text`


class Visual(TypedDict, total=False):
    img: str  # an image in the round folder (PNG, JPEG, WebP, SVG)
    src: str  # or an HTML page in the round folder (mock, Plotly chart), rendered at device size
    file: str  # or a text file: .md renders as Markdown, .csv/.tsv/.json as a table, anything else as code.
    # In a compare block with two text files, the page shows one diff: unified for code, redline for
    # Markdown, cell diff for tables.
    label: str
    commit: str  # overrides the round commit stamp for this visual
    marks: list[Mark]


class Option(Visual, total=False):
    name: str
    desc: str


class Block(TypedDict):
    kind: Literal["pick", "question", "compare", "info"]
    title: str
    pr: NotRequired[str]
    risk: NotRequired[Literal["risk", "none", "unknown"]]
    commit: NotRequired[str]  # head for this block in a round with several PRs
    question: NotRequired[str]
    device: NotRequired[Literal["phone", "tablet", "desktop"]]  # size HTML mocks render at; default phone
    recommend: NotRequired[str]  # option letter
    why: NotRequired[str]
    options: NotRequired[list[Option]]  # pick: each has img/src/file; question/compare/info: plain choices
    before: NotRequired[Visual]  # compare
    after: NotRequired[Visual]  # compare
    body: NotRequired[str]  # info: trusted HTML
    visual: NotRequired[Visual]  # info / question: optional visual with marks
    visuals: NotRequired[list[Visual]]  # info / question: 2-4 images or mocks, one screen each, behind a View switch


class Round(TypedDict):
    title: str
    project: str
    commit: str
    repo: NotRequired[str]  # git checkout of the commit; enables the stale-file check
    blocks: list[Block]


def write_atomic(path: Path, text: str) -> None:
    """Replace a file in one step, so a reader on another server thread never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    Path(tmp).replace(path)


def read_json(path: Path | None) -> dict[str, Any]:
    """Read a saved state object. Only a missing file means there is no state yet."""
    state = json.loads(path.read_text()) if path and path.exists() else {}
    if not isinstance(state, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return state


def inside(base: Path, rel: str) -> Path | None:
    """base/rel if it is a file that resolves inside base (no symlink or .. escapes), else None."""
    target = (base / rel).resolve()
    return target if target.is_relative_to(base.resolve()) and target.is_file() else None


def round_rev(rdir: Path, spec: bytes | None = None) -> str:
    """The version of a round: a hash of round.json (pass the bytes you serve or use) and of .rev, which `decide check`
    renews when any file changed, so a new screenshot counts too. The page sends it with every write, and done.json
    records it, so neither an older tab nor an older Send can answer a newer version."""
    rev = inside(rdir, ".rev")
    spec = rdir.joinpath("round.json").read_bytes() if spec is None else spec
    return hashlib.sha1(spec + (rev.read_bytes() if rev else b"")).hexdigest()[:12]


def files_token(rdir: Path) -> str:
    """Changes when the agent changes any file of the round. What the page saves there does not count."""
    seen = hashlib.sha1()
    for path in sorted(rdir.rglob("*")):
        rel = path.relative_to(rdir)
        if path.is_file() and not rel.name.startswith(".") and rel.parts[0] not in (*SAVED, "data"):
            stat = path.stat()
            seen.update(f"{rel}\0{stat.st_size}\0{stat.st_mtime_ns}\0".encode())
    return seen.hexdigest()[:16]


def round_at(project: str, name: str) -> Path | None:
    """The resolved folder of round <project>/<name>, or None if it is not a round inside the rounds folder."""
    if not (NAME.match(project) and NAME.match(name)):
        return None
    rdir = (ROUNDS / project / name).resolve()
    return rdir if rdir.is_relative_to(ROUNDS.resolve()) and inside(rdir, "round.json") else None


def url_for(rdir: Path) -> str:
    rel = rdir.resolve().relative_to(ROUNDS.resolve())
    return f"{BASE_URL}r/{rel.as_posix()}/"


def image_size(path: Path) -> tuple[int, int] | None:
    """Width/height from a PNG or JPEG header, (1, 1) if not parsed (WebP, SVG, a photo that EXIF may rotate),
    None if the file is not a readable image."""
    with path.open("rb") as f:
        data = f.read(64 * 1024)
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return w, h
    if data[:2] == b"\xff\xd8":
        if b"Exif\0" in data:
            return 1, 1
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker, seg = data[i + 1], struct.unpack(">H", data[i + 2 : i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                return w, h
            i += 2 + seg
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" or b"<svg" in data[:2048]:
        return 1, 1  # accepted, size not parsed
    return None


def image_sizes(rdir: Path, spec: Round) -> dict[str, tuple[int, int]]:
    """The size of every PNG and JPEG a round shows. The page reserves their space before they load."""
    sizes = {}
    for b in spec["blocks"]:
        for v in (b.get("before"), b.get("after"), b.get("visual"), *b.get("visuals", []), *b.get("options", [])):
            path = inside(rdir, v["img"]) if v and v.get("img") else None
            size = image_size(path) if v and path else None
            if v and size and size != (1, 1):
                sizes[v["img"]] = size
    return sizes


def plain(text: object) -> str:
    """The text a reader sees: without tags, their attributes and entities."""
    return html.unescape(re.sub(r"<[^>]*>", "", str(text or ""))).strip()


def check_round(rdir: Path) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a round folder."""
    errors: list[str] = []
    warns: list[str] = []
    try:
        spec: Round = json.loads((rdir / "round.json").read_text())
    except (OSError, ValueError) as e:
        return [f"round.json: {e}"], []
    for key in ("title", "project", "commit", "blocks"):
        if key not in spec:
            errors.append(f"round.json: missing '{key}'")
    commit_time: float | None = None
    if spec.get("repo"):
        r = subprocess.run(
            ["git", "-C", spec["repo"], "log", "-1", "--format=%ct", spec.get("commit", "")],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0 and r.stdout.strip():
            commit_time = float(r.stdout.strip())
        else:
            warns.append(f"repo: commit {spec.get('commit')} not found in {spec['repo']}")

    def visual(where: str, v: Visual, need: bool) -> None:
        keys = [k for k in ("img", "src", "file") if k in v]
        if len(keys) > 1:
            errors.append(f"{where}: use one of img/src/file, not {'+'.join(keys)}")
        if not keys:
            if need:
                errors.append(f"{where}: needs 'img', 'src' or 'file'")
            return
        name = v[keys[0]]
        p = (rdir / name).resolve()
        if not p.is_relative_to(rdir.resolve()) or not p.is_file():
            errors.append(f"{where}: file not found in the round folder: {name}")
            return
        if keys[0] == "img":
            size = image_size(p)
            if not size:
                errors.append(f"{where}: not a readable PNG/JPEG/WebP/SVG: {name}")
            elif size[0] > 2000 and size[0] > 2 * size[1]:
                warns.append(
                    f"{where}: {name} is {size[0]}×{size[1]}, unreadable on a phone – "
                    "crop it, or give each screen its own image in 'visuals'"
                )
        if commit_time and p.stat().st_mtime < commit_time:
            warns.append(f"{where}: {name} is older than commit {spec['commit']} – stale?")
        for i, m in enumerate(v.get("marks", []), 1):
            if keys[0] == "file":
                if not (isinstance(m.get("line"), int) and m["line"] >= 1):
                    errors.append(f"{where} mark {i}: a mark on a text file needs 'line' (1-based)")
            elif not (0 <= m.get("x", -1) <= 100 and 0 <= m.get("y", -1) <= 100):
                errors.append(f"{where} mark {i}: x/y must be 0–100 (% of the image)")
            if not m.get("text"):
                errors.append(
                    f"{where} mark {i}: "
                    + ("describe this auto-placed arrow, or delete it" if m.get("auto") else "needs 'text'")
                )
            elif len(m["text"].split()) == 1:
                warns.append(f"{where} mark {i}: «{m['text']}» is one word – say what changed")
            if m.get("tag", "changed") not in TAGS:
                errors.append(f"{where} mark {i}: tag must be changed/look/critique")

    titles = [b.get("title") for b in spec.get("blocks", [])]
    for title in sorted({t for t in titles if t and titles.count(t) > 1}):
        errors.append(f"several blocks are named «{title}»: answers belong to a title, so give each its own")

    for n, b in enumerate(spec.get("blocks", []), 1):
        where = f"block {n}"
        kind = b.get("kind")
        if kind not in ("pick", "question", "compare", "info"):
            errors.append(f"{where}: kind must be pick/question/compare/info, got {kind!r}")
            continue
        if not b.get("title"):
            errors.append(f"{where}: needs 'title'")
        if "risk" in b and b["risk"] not in ("risk", "none", "unknown"):
            errors.append(f"{where}: risk must be risk/none/unknown")
        opts = b.get("options", [])
        if kind in ("pick", "question") and len(opts) < 2:
            errors.append(f"{where}: {kind} needs at least 2 options")
        if len(opts) > 5:
            errors.append(f"{where}: at most 5 options (keys A–E); split the block")
        for i, o in enumerate(opts):
            if not o.get("name"):
                errors.append(f"{where} option {chr(65 + i)}: needs 'name'")
            visual(f"{where} option {chr(65 + i)}", o, need=kind == "pick")
        rec = b.get("recommend")
        if rec and not (len(rec) == 1 and 0 <= ord(rec.upper()) - 65 < len(opts)):
            errors.append(f"{where}: recommend {rec!r} is not one of the option letters")
        if kind == "compare":
            for side in ("before", "after"):
                if side not in b:
                    errors.append(f"{where}: compare needs '{side}'")
                else:
                    visual(f"{where} {side}", b[side], need=True)
            if ("file" in b.get("before", {})) != ("file" in b.get("after", {})):
                errors.append(f"{where}: before and after must both be text files ('file'), or both visuals")
        if kind in ("info", "question") and "visual" in b:
            visual(f"{where} visual", b["visual"], need=True)
        if "visuals" in b:
            if kind not in ("info", "question") or "visual" in b or not 2 <= len(b["visuals"]) <= 4:
                errors.append(f"{where}: 'visuals' holds 2-4 images of a question or info block, without 'visual'")
            for i, v in enumerate(b["visuals"], 1):
                visual(f"{where} visual {i}", v, need=True)
                if "file" in v:
                    errors.append(f"{where} visual {i}: 'visuals' takes 'img' or 'src', not a text file")
        length = len(plain(b.get("question")))
        if length > 400:
            warns.append(
                f"{where}: the question has {length} characters – cut it to 400, or move details to an info block"
            )
        texts = [b.get(k) for k in ("question", "why", "body")] + [o.get("desc") for o in opts]
        if any(re.search(r"(?i)\b[0-9a-f]{40}\b", plain(t)) for t in texts):
            warns.append(
                f"{where}: a full commit ID in the text – write 7 characters, the full one belongs in 'commit'"
            )
        # A section header («Proposals:», «Part 2») is a page with nothing to see or decide.
        if kind == "info" and not opts and not b.keys() & {"visual", "visuals"} and len(plain(b.get("body"))) < 120:
            warns.append(f"{where}: info block with almost no content – drop it; say it in the next question")
    return errors, warns


TOKEN = re.compile(r"\n|[^\S\n]+|\w+|[^\w\s]")


def text_diff(a: str, b: str, by: Literal["lines", "words"]) -> list[dict[str, Any]]:
    """Diff two texts for the page: a list of {op: equal|delete|insert, a0, b0, items}.

    `a0`/`b0` are 0-based start indices of the run in the before/after item lists. A replace becomes
    a delete followed by an insert, so the page needs only three cases.
    """
    xs, ys = (a.splitlines(), b.splitlines()) if by == "lines" else (TOKEN.findall(a), TOKEN.findall(b))
    codes = difflib.SequenceMatcher(None, xs, ys, autojunk=False).get_opcodes()
    if by == "words":
        codes = merge_small_equals(codes, xs)
    out: list[dict[str, Any]] = []
    for op, i1, i2, j1, j2 in codes:
        if op in ("equal", "delete", "replace"):
            out.append({"op": "equal" if op == "equal" else "delete", "a0": i1, "b0": j1, "items": xs[i1:i2]})
        if op in ("insert", "replace"):
            out.append({"op": "insert", "a0": i2, "b0": j1, "items": ys[j1:j2]})
    return out


Opcode = tuple[str, int, int, int, int]


def merge_small_equals(codes: list[Opcode], xs: list[str]) -> list[Opcode]:
    """Fold a short unchanged run (a space, a dash) between two changes into one change.

    Without this, «pip install -e .» → «uv add weather-client» reads as five tiny edits instead of one.
    """
    out: list[Opcode] = []
    i = 0
    while i < len(codes):
        tag, i1, i2, _, _ = codes[i]
        nxt = codes[i + 1] if i + 1 < len(codes) else None
        run = "".join(xs[i1:i2])
        # never fold a newline or a Markdown marker: each side of a change must keep its `code` and **bold** pairs
        small = tag == "equal" and len(run.strip()) <= 2 and not set(run) & set("\n`*_[]()")
        if small and out and out[-1][0] != "equal" and nxt and nxt[0] != "equal":
            prev = out.pop()
            out.append(("replace", prev[1], nxt[2], prev[3], nxt[4]))
            i += 2
        else:
            out.append(codes[i])
            i += 1
    return out


def cmd_new(a: argparse.Namespace) -> int:
    if not NAME.match(a.project) or not NAME.match(a.slug):
        print("project and slug: lowercase letters, digits, . _ -", file=sys.stderr)
        return 2
    rdir = ROUNDS / a.project / f"{dt.date.today().isoformat()}-{a.slug}"
    rdir.mkdir(parents=True, exist_ok=True)
    spec_path = rdir / "round.json"
    if not spec_path.exists():
        spec: Round = {"title": a.title or a.slug, "project": a.project, "commit": a.commit or "", "blocks": []}
        if a.repo:
            spec["repo"] = str(Path(a.repo).resolve())
        spec_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
    print(rdir)
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    rdir = Path(a.dir).resolve()
    errors, warns = check_round(rdir)
    for w in warns:
        print(f"warn: {w}")
    for e in errors:
        print(f"error: {e}")
    if errors:
        return 1
    sent = sent_answer(rdir)
    if sent and not read_at(rdir, sent):
        print("error: the human sent this answer and no agent has read it. Act on it, then check again:")
        print(sent["answer"], end="")
        mark_read(rdir, sent)
        return 1
    token = files_token(rdir)
    if not (rdir / ".rev").exists() or (rdir / ".rev").read_text() != token:
        (rdir / "done.json").unlink(missing_ok=True)  # this version of the round waits for a new Send …
        write_atomic(rdir / ".rev", token)  # … and open tabs of the old version can no longer answer
    print(f"ok – {url_for(rdir)}")
    return 0


def cmd_picks(a: argparse.Namespace) -> int:
    rdir = Path(a.dir).resolve()
    spec: Round = json.loads((rdir / "round.json").read_text())
    given = answers(rdir, spec)
    for k in changed_picks(spec, given):
        del given.picks[k]
    print(answer_text(spec, given), end="")
    return 0


class Answers(NamedTuple):
    """The saved answers of a round by block number, and the notes whose block the agent removed, by its title."""

    picks: dict[str, str]
    notes: dict[str, str]
    heads: dict[str, str]  # the commit the human saw when they picked
    lost: dict[str, str]


def answers(rdir: Path, spec: Round) -> Answers:
    """The saved picks and notes, each on the block and the option the human gave it to.

    The page saves by number and letter. An agent may later add, move or rename blocks and options, so .answered.json
    keeps the title and the option name of each answer. A pick whose block or option is gone counts as open.
    """
    picks, notes = (read_json(inside(rdir, name)) for name in ("picks.json", "notes.json"))
    given = read_json(inside(rdir, ".answered.json"))
    old_heads = {} if given else read_json(inside(rdir, ".picked-commits.json"))  # written by versions before 0.2
    titles = [b["title"] for b in spec["blocks"]]
    out = Answers({}, {}, {}, dict(given.get("lost", {})))
    for k in sorted({*picks, *notes}, key=int):
        was, n = given.get(k, {}), int(k)
        if n > len(titles) or was.get("title", titles[n - 1]) != titles[n - 1]:
            n = titles.index(was["title"]) + 1 if titles.count(was.get("title")) == 1 else 0
        if not n:
            if notes.get(k):
                out.lost[was.get("title", f"block {k}")] = notes[k]
            continue
        if notes.get(k):
            out.notes[str(n)] = notes[k]
        names = [o["name"] for o in spec["blocks"][n - 1].get("options", [])]
        letter = picks.get(k)
        at = ord(letter) - 65 if letter else -1
        if letter and "option" in was and names[at : at + 1] != [was["option"]]:
            at = names.index(was["option"]) if names.count(was["option"]) == 1 else -1
        if 0 <= at < len(names):
            out.picks[str(n)] = chr(65 + at)
            if head := was.get("commit") or old_heads.get(k):
                out.heads[str(n)] = head
    return out


def save_answers(rdir: Path, spec: Round, given: Answers) -> None:
    """Write picks.json, notes.json and what each answer belongs to."""
    by_number = {k: spec["blocks"][int(k) - 1] for k in sorted({*given.picks, *given.notes}, key=int)}
    record: dict[str, Any] = {k: {"title": b["title"]} for k, b in by_number.items()}
    for k, letter in given.picks.items():
        record[k] |= {"option": by_number[k]["options"][ord(letter) - 65]["name"], "commit": given.heads.get(k)}
    if given.lost:
        record["lost"] = given.lost
    for name, state in (("picks.json", given.picks), ("notes.json", given.notes), (".answered.json", record)):
        ordered = dict(sorted(state.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 1000))
        write_atomic(rdir / name, json.dumps(ordered, indent=1, ensure_ascii=False) + "\n")


def sent_answer(rdir: Path) -> dict[str, Any] | None:
    """What the human sent last, or None. A marker from a very old kit holds no answer."""
    sent = read_json(inside(rdir, "done.json"))
    return sent if "answer" in sent else None


def read_at(rdir: Path, sent: dict[str, Any]) -> str | None:
    """When an agent read this Send, or None."""
    seen = read_json(inside(rdir, ".read.json"))
    return seen["at"] if seen.get("sent") == sent["at"] else None


def mark_read(rdir: Path, sent: dict[str, Any]) -> None:
    if not read_at(rdir, sent):
        write_atomic(rdir / ".read.json", json.dumps({"sent": sent["at"], "at": now()}))


def now() -> str:
    return dt.datetime.now().isoformat(timespec="milliseconds")


def answer_text(spec: Round, given: Answers) -> str:
    """One line per block (pick, or – when open), and its note indented below."""
    picks, notes = given.picks, given.notes
    out = ""
    for n, b in enumerate(spec["blocks"], 1):
        letter, opts = picks.get(str(n)), b.get("options", [])
        if letter and 0 <= ord(letter) - 65 < len(opts):
            star = " (★ recommended)" if (b.get("recommend") or "").upper() == letter else ""
            out += f"{n} {b['title']}: {letter} – {opts[ord(letter) - 65]['name']}{star}\n"
        elif opts or notes.get(str(n)):
            out += f"{n} {b['title']}: –\n"
        if notes.get(str(n)):
            out += "  note: " + notes[str(n)].strip().replace("\n", "\n        ") + "\n"
    for title, note in given.lost.items():
        out += f"(removed block) {title}: –\n  note: " + note.strip().replace("\n", "\n        ") + "\n"
    return out


def cmd_wait(a: argparse.Namespace) -> int:
    """Block until the human taps Send on the page, then print the answer as it was sent (done.json's `answer`)."""
    rdir = Path(a.dir).resolve()
    if not (rdir / "round.json").is_file():
        print(f"not a round folder: {rdir}", file=sys.stderr)
        return 2
    end = time.monotonic() + a.timeout if a.timeout else None
    # Only a Send of this version counts: not a marker from an older kit (no answer), not one for an older version.
    while not (sent := sent_answer(rdir)) or sent.get("rev") != round_rev(rdir):
        left = end - time.monotonic() if end else 1
        if left <= 0:
            print(f"no Send after {a.timeout:g} s – run decide wait again", file=sys.stderr)
            return 3
        time.sleep(min(1, left))
    mark_read(rdir, sent)
    print(sent["answer"], end="")
    return 0


def cmd_ls(a: argparse.Namespace) -> int:
    base = ROUNDS / a.project if a.project else ROUNDS
    dirs = sorted((p.parent for p in base.glob("**/round.json")), key=lambda p: p.stat().st_mtime, reverse=True)
    for d in dirs[: a.n]:
        print(f"{dt.datetime.fromtimestamp((d / 'round.json').stat().st_mtime):%Y-%m-%d %H:%M}  {url_for(d)}")
    return 0


def cmd_demo(_: argparse.Namespace) -> int:
    """Copy the bundled demo round (one block per renderer) into the rounds folder and check it."""
    rdir = ROUNDS / "demo" / f"{dt.date.today().isoformat()}-tour"
    shutil.copytree(PKG / "demo", rdir, dirs_exist_ok=True)
    print(rdir)
    return cmd_check(argparse.Namespace(dir=rdir))


def cmd_skill(_: argparse.Namespace) -> int:
    print((PKG / "SKILL.md").read_text(), end="")
    return 0


def changed_regions(before: Path, after: Path, max_regions: int = 6) -> list[tuple[float, float]]:
    """Centres (x %, y %) of the regions where two screenshots differ, biggest first.

    Pixels are compared on a 16 px grid; touching changed cells form one region, and regions closer
    than two cells are merged, so one moved button gives one arrow, not twenty.
    """
    from PIL import Image, ImageChops  # lazy: only `shoot` needs Pillow (cmd_shoot re-runs under uv)

    a, b = Image.open(before).convert("RGB"), Image.open(after).convert("RGB")
    if a.size != b.size:
        return [(50.0, 50.0)]
    w, h = a.size
    cell = 16
    diff = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 24 else 0)
    cols, rows = (w + cell - 1) // cell, (h + cell - 1) // cell
    small = diff.resize((cols, rows), Image.Resampling.BOX)
    hot = {(x, y) for y in range(rows) for x in range(cols) if small.getpixel((x, y)) > 0}
    boxes: list[list[int]] = []  # [x0, y0, x1, y1, cells] per connected component
    while hot:
        stack = [hot.pop()]
        box = [stack[0][0], stack[0][1], stack[0][0], stack[0][1], 0]
        while stack:
            x, y = stack.pop()
            box = [min(box[0], x), min(box[1], y), max(box[2], x), max(box[3], y), box[4] + 1]
            for n in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                if n in hot:
                    hot.remove(n)
                    stack.append(n)
        boxes.append(box)
    merged = True
    while merged:  # join boxes that are at most 2 cells apart
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                p, q = boxes[i], boxes[j]
                if p[0] - 2 <= q[2] and q[0] - 2 <= p[2] and p[1] - 2 <= q[3] and q[1] - 2 <= p[3]:
                    boxes[i] = [min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3]), p[4] + q[4]]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    boxes.sort(key=lambda bx: bx[4], reverse=True)
    return [
        (round(100 * (bx[0] + bx[2] + 1) / 2 * cell / w, 1), round(100 * (bx[1] + bx[3] + 1) / 2 * cell / h, 1))
        for bx in boxes[:max_regions]
    ]


def cmd_shoot(a: argparse.Namespace) -> int:
    """Add one compare block per changed CI screenshot state of a PR (before = baseline on the base branch).

    Expects a GitHub Actions workflow that uploads an artifact with <anything>/actual/<state>.png for
    every state whose screenshot changed, and baselines committed at <baseline-dir>/<state>.png.
    """
    try:
        import PIL  # noqa: F401
    except ImportError:  # re-run under uv with Pillow; the kit itself stays stdlib-only
        py = f"{sys.version_info.major}.{sys.version_info.minor}"
        cmd = [
            "uv",
            "run",
            "-q",
            "--no-project",
            "--python",
            py,
            "--with",
            "pillow",
            "python",
            "-m",
            "decision_kit.cli",
        ]
        cmd += sys.argv[1:]
        return subprocess.run(cmd, env={**os.environ, "PYTHONPATH": str(PKG.parent)}).returncode
    rdir, repo = Path(a.dir).resolve(), Path(a.repo).resolve()

    def gh(*args: str) -> str:
        return subprocess.run(["gh", *args], cwd=repo, capture_output=True, text=True, check=True).stdout

    pr = json.loads(gh("pr", "view", str(a.pr), "--json", "headRefOid,baseRefName"))
    head, base = pr["headRefOid"], pr["baseRefName"]
    runs = json.loads(
        gh("run", "list", "--commit", head, "--workflow", a.workflow, "--json", "databaseId,status,conclusion")
    )
    if not runs:
        print(f"no {a.workflow} run for head {head[:7]} yet – wait for the PR checks, then run again", file=sys.stderr)
        return 4
    run = runs[0]
    if run["status"] != "completed":
        print(f"CI run {run['databaseId']} is still {run['status']} – wait for the PR checks", file=sys.stderr)
        return 4
    shots = rdir / "_ci"
    got = subprocess.run(
        ["gh", "run", "download", str(run["databaseId"]), "-n", a.artifact, "-D", str(shots)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if got.returncode != 0:
        print(
            f"run {run['databaseId']} has no '{a.artifact}' artifact: no screenshot state changed. If the change is "
            "visible, add a state to the visual tests (or attach your own shots with 'img')."
        )
        return 0
    subprocess.run(["git", "fetch", "-q", "origin", base], cwd=repo, check=True)
    spec: Round = json.loads((rdir / "round.json").read_text())
    wanted = set(a.states.split(",")) if a.states else None
    added = marks = 0
    found = sorted(shots.glob("**/actual/*.png"))
    stems = [p.stem for p in found]
    if dups := sorted({s for s in stems if stems.count(s) > 1}):
        shutil.rmtree(shots)
        print(f"several screenshots are named {', '.join(dups)}: name each PNG after its state", file=sys.stderr)
        return 2
    for actual in found:
        state = actual.stem
        if wanted and state not in wanted:
            continue
        after = rdir / f"{state}-after.png"
        after.write_bytes(actual.read_bytes())
        old = subprocess.run(
            ["git", "show", f"origin/{base}:{a.baseline_dir}/{state}.png"], cwd=repo, capture_output=True
        )
        device: Literal["phone", "tablet"] = "phone" if "phone" in state else "tablet"
        if old.returncode != 0:  # a new state: nothing to compare against
            spec["blocks"].append(
                {
                    "kind": "info",
                    "title": f"{state} (new state, no baseline)",
                    "device": device,
                    "body": "<p></p>",
                    "visual": {"img": after.name, "commit": head[:7]},
                }
            )
            added += 1
            continue
        before = rdir / f"{state}-before.png"
        before.write_bytes(old.stdout)
        regions = changed_regions(before, after)
        spec["blocks"].append(
            {
                "kind": "compare",
                "title": state,
                "device": device,
                "before": {"img": before.name, "commit": base},
                "after": {
                    "img": after.name,
                    "commit": head[:7],
                    "marks": [{"x": x, "y": y, "tag": "changed", "text": "", "auto": True} for x, y in regions],
                },
            }
        )
        added += 1
        marks += len(regions)
    (rdir / "round.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
    shutil.rmtree(shots)
    print(
        f"added {added} block(s) with {marks} auto arrow(s) – write each arrow's text in round.json, then decide check"
    )
    return 0


def block_commits(spec: Round) -> dict[str, str]:
    """Map each block to the head the reviewer sees, including rounds with several PRs."""
    return {
        str(n): b.get("commit")
        or b.get("after", {}).get("commit")
        or b.get("visual", {}).get("commit")
        or spec["commit"]
        for n, b in enumerate(spec["blocks"], 1)
        if b.get("options")
    }


def changed_picks(spec: Round, given: Answers) -> list[str]:
    """The picks on blocks whose commit is no longer the one the human saw."""
    return [k for k, head in block_commits(spec).items() if k in given.picks and given.heads.get(k, head) != head]


SAVE_LOCK = threading.Lock()  # one read-merge-write of picks.json / notes.json at a time


def valid_patch(kind: str, patch: object, spec: Round) -> bool:
    """A patch is {"<block number>": <option letter, or note text>}; null clears."""
    if not isinstance(patch, dict):
        return False
    for k, v in patch.items():
        if not (re.fullmatch(r"[1-9]\d{0,2}", k) and int(k) <= len(spec["blocks"]) and isinstance(v, str | None)):
            return False
        options = len(spec["blocks"][int(k) - 1].get("options", []))
        if kind == "picks" and v is not None and not (len(v) == 1 and 0 <= ord(v) - 65 < options):
            return False
    return True


def page_state(rdir: Path) -> dict[str, Any]:
    """Everything the page shows that can change while it is open, read as one consistent set."""
    with SAVE_LOCK:
        spec_bytes = (rdir / "round.json").read_bytes()
        spec, rev, sent = json.loads(spec_bytes), round_rev(rdir, spec_bytes), sent_answer(rdir)
        given = answers(rdir, spec)
        return {
            "rev": rev,
            "picks": given.picks,
            "notes": given.notes,
            "lost": given.lost,
            "changed": changed_picks(spec, given),
            "sent": {"at": sent["at"], "read": read_at(rdir, sent)} if sent and sent.get("rev") == rev else None,
        }


class Handler(BaseHTTPRequestHandler):
    """GET / (round index), /r/<project>/<round>/ (the page), /r/…/<file>, /r/…/diff?a=&b=&by=,
    /r/…/state (answers and Send), /r/…/sizes (of its pictures); POST /r/…/picks and /r/…/notes (per-block patches),
    /r/…/done (the Send button), /r/…/data/<name>.json (what an interactive mock saves).
    Every path resolves inside the round folder."""

    def round_dir(self) -> tuple[Path, str] | None:
        """The resolved round folder and the decoded rest of the path, or None if it is not a round."""
        parts = urlsplit(self.path).path.split("/")
        rdir = len(parts) >= 5 and parts[1] == "r" and round_at(parts[2], parts[3])
        return (rdir, unquote("/".join(parts[4:]))) if rdir else None

    def send(self, code: int, body: bytes, ctype: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")  # never show a stale shot
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            return self.send(200, index_html().encode(), "text/html; charset=utf-8")
        if path == "/rounds.json":
            return self.send(200, json.dumps(round_summaries()).encode(), "application/json")
        if path.startswith("/assets/"):  # icons + web-app manifest for the phone home screen
            name = path.removeprefix("/assets/")
            asset = WEB / "assets" / name
            if "/" in name or not asset.is_file():
                return self.send(404, b"not found", "text/plain")
            ctype = "application/manifest+json" if name.endswith(".webmanifest") else ctype_of(asset)
            return self.send(200, asset.read_bytes(), ctype)
        found = self.round_dir()
        if not found:
            return self.send(404, b"not found", "text/plain")
        rdir, rest = found
        if rest in ("", "index.html"):
            return self.send(200, (WEB / "app.html").read_bytes(), "text/html; charset=utf-8")
        if rest == "round.json":  # round_dir() made sure it resolves inside the round
            body = (rdir / "round.json").read_bytes()
            return self.send(200, body, "application/json", {"X-Round-Rev": round_rev(rdir, body)})
        if rest == "state":
            return self.send(200, json.dumps(page_state(rdir)).encode(), "application/json")
        if rest == "sizes":
            sizes = image_sizes(rdir, json.loads((rdir / "round.json").read_bytes()))
            return self.send(200, json.dumps(sizes).encode(), "application/json")
        if rest == "diff":
            q = parse_qs(urlsplit(self.path).query)
            fa, fb = (inside(rdir, q.get(k, [""])[0]) for k in ("a", "b"))
            by = q.get("by", ["lines"])[0]
            if not (fa and fb) or by not in ("lines", "words"):
                return self.send(404, b"diff needs a, b (files in the round) and by=lines|words", "text/plain")
            ops = text_diff(fa.read_text(errors="replace"), fb.read_text(errors="replace"), by)  # type: ignore[arg-type]
            return self.send(200, json.dumps(ops).encode(), "application/json")
        target = inside(rdir, rest)
        if not target:
            return self.send(404, b"not found", "text/plain")
        ctype = ctype_of(target)
        data = target.read_bytes()
        # Safari plays a <video> only when the server answers byte ranges (206)
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if rng and (rng[1] or rng[2]):
            start = int(rng[1]) if rng[1] else max(0, len(data) - int(rng[2]))
            end = min(int(rng[2]), len(data) - 1) if rng[1] and rng[2] else len(data) - 1
            if start > end:
                return self.send(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", "text/plain")
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data[start : end + 1])
            return
        self.send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))

    def read_body(self, limit: int) -> Any:
        n = int(self.headers.get("Content-Length", 0))
        if n > limit:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n))

    def do_POST(self) -> None:
        found = self.round_dir()
        if not found:
            return self.send(404, b"not found", "text/plain")
        # Browsers mark every request with Sec-Fetch-Site; only the round page and its own mocks may write.
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return self.send(HTTPStatus.FORBIDDEN, b"cross-site write refused", "text/plain")
        rdir, rest = found
        data = re.fullmatch(r"data/([a-z0-9-]{1,40})\.json", rest)
        try:
            if data:  # any JSON up to 512 KB, read back by the agent from the round folder
                body = self.read_body(512_000)
                ddir = rdir / "data"
                ddir.mkdir(exist_ok=True)
                if not ddir.resolve().is_relative_to(rdir):
                    return self.send(HTTPStatus.FORBIDDEN, b"data/ points outside the round", "text/plain")
                write_atomic(ddir / f"{data[1]}.json", json.dumps(body, indent=1, ensure_ascii=False) + "\n")
                return self.send(200, b"saved", "text/plain")
            if rest not in ("picks", "notes", "done"):
                return self.send(404, b"not found", "text/plain")
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise ValueError("send Content-Type: application/json")
            patch = self.read_body(256_000)
            if not isinstance(patch, dict):
                raise ValueError("send a JSON object")
        except ValueError as e:
            return self.send(HTTPStatus.BAD_REQUEST, str(e).encode(), "text/plain")
        with SAVE_LOCK:
            spec_bytes = (
                rdir / "round.json"
            ).read_bytes()  # one read: the revision and the Send answer use the same spec
            rev = round_rev(rdir, spec_bytes)
            if self.headers.get("X-Round-Rev") not in (None, "", rev):
                return self.send(HTTPStatus.CONFLICT, b"the round changed - reload the page", "text/plain")
            spec = json.loads(spec_bytes)
            given, heads = answers(rdir, spec), block_commits(spec)
            if rest == "done":  # the Send button: `decide wait` prints this snapshot; later autosaves do not count
                # The page sends what it shows. An answer from another device that it does not show stops the Send,
                # and a suggestion never replaces a pick. A page from an older kit sends nothing and must reload.
                if patch.get("picks") != given.picks or patch.get("notes") != given.notes:
                    return self.send(HTTPStatus.PRECONDITION_FAILED, b"the answers changed elsewhere", "text/plain")
                suggested = patch.get("suggested", {})
                lost = patch.get("lost", {})  # notes typed before the agent removed their block, not saved until now
                if not (valid_patch("picks", suggested, spec) and isinstance(lost, dict)):
                    return self.send(HTTPStatus.BAD_REQUEST, b"suggested: {block number: letter}", "text/plain")
                for k, letter in suggested.items():
                    given.picks[k], given.heads[k] = letter, heads.get(k, "")
                given.lost.update({title: str(note) for title, note in lost.items()})
                if changed_picks(spec, given):
                    return self.send(HTTPStatus.CONFLICT, b"review changed commits before sending", "text/plain")
                save_answers(rdir, spec, given)
                sent = {"at": now(), "rev": rev, "answer": answer_text(spec, given)}
                write_atomic(rdir / "done.json", json.dumps(sent, indent=1, ensure_ascii=False) + "\n")
                return self.send(200, b"sent", "text/plain")
            if not valid_patch(rest, patch, spec):
                message = f'{rest} must be {{"<block number>": <value or null>}}'
                return self.send(HTTPStatus.BAD_REQUEST, message.encode(), "text/plain")
            # A patch touches only its blocks, so two open tabs overwrite each other only on the same block.
            kept = given.picks if rest == "picks" else given.notes
            for k, v in patch.items():
                kept.pop(k, None)
                if v and v.strip():
                    kept[k] = v
                if rest == "picks":  # a fresh pick is about the head the page shows now
                    given.heads[k] = heads.get(k, "")
            save_answers(rdir, spec, given)
        self.send(200, b"saved", "text/plain")

    def log_message(self, format: str, *args: Any) -> None:
        pass


def ctype_of(path: Path) -> str:
    return guess_type(path.name)[0] or "application/octet-stream"


def round_summaries(limit: int | None = None) -> list[dict[str, str]]:
    """Share titles and progress between the recent index and the full round picker."""
    found = []
    for path in ROUNDS.glob("*/*/round.json"):
        try:
            if d := round_at(path.parent.parent.name, path.parent.name):
                found.append((path.stat().st_mtime, d))
        except OSError:
            continue  # A round can disappear during the scan.

    rows = []
    for timestamp, d in sorted(found, reverse=True)[:limit]:
        try:
            spec: Round = json.loads((d / "round.json").read_text())
            given = answers(d, spec)
            picked = len(given.picks) - len(changed_picks(spec, given))
            decidable = sum(1 for b in spec["blocks"] if b.get("options"))
            when = dt.datetime.fromtimestamp(timestamp)
            done = sent_answer(d)
            sent = " · sent" if done and done.get("rev") == round_rev(d) else ""
            title = str(spec.get("title", d.name))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            continue  # An unreadable spec or answer file must not hide the rest of the archive.
        detail = f"{d.parent.name} · {when:%Y-%m-%d %H:%M} · {picked}/{decidable} picked{sent}"
        rows.append({"path": f"r/{d.parent.name}/{d.name}/", "title": title, "detail": detail})
    return rows


def index_html() -> str:
    from html import escape

    rows = [
        f'<a href="{escape(row["path"])}"><b>{escape(row["title"])}</b><span>{escape(row["detail"])}</span></a>'
        for row in round_summaries(60)
    ]
    empty = "<p>No rounds yet. Run <code>decide demo</code> for a tour.</p>"
    return (WEB / "index.html").read_text().replace("<!--ROUNDS-->", "\n".join(rows) or empty)


def cmd_serve(a: argparse.Namespace) -> int:
    ROUNDS.mkdir(parents=True, exist_ok=True)
    print(f"decide serving {ROUNDS} on http://{a.host}:{a.port}/ (open {BASE_URL})", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="decide", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new")
    p.add_argument("project")
    p.add_argument("slug")
    p.add_argument("--title")
    p.add_argument("--commit")
    p.add_argument("--repo")
    p.set_defaults(f=cmd_new)
    p = sub.add_parser("check")
    p.add_argument("dir")
    p.set_defaults(f=cmd_check)
    p = sub.add_parser("picks")
    p.add_argument("dir")
    p.set_defaults(f=cmd_picks)
    p = sub.add_parser("wait")
    p.add_argument("dir")
    p.add_argument("--timeout", type=float, default=0, help="seconds; 0 waits for ever (exit 3 on timeout)")
    p.set_defaults(f=cmd_wait)
    p = sub.add_parser("ls")
    p.add_argument("project", nargs="?")
    p.add_argument("-n", type=int, default=15)
    p.set_defaults(f=cmd_ls)
    p = sub.add_parser("demo")
    p.set_defaults(f=cmd_demo)
    p = sub.add_parser("skill")
    p.set_defaults(f=cmd_skill)
    p = sub.add_parser("shoot")
    p.add_argument("dir")
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--workflow", required=True, help="workflow file that shoots the screenshots, e.g. ci.yml")
    p.add_argument("--artifact", required=True, help="artifact with <state>/actual/*.png for changed states")
    p.add_argument("--baseline-dir", required=True, help="repo folder with the committed <state>.png baselines")
    p.add_argument("--states", help="comma-separated states to include (default: all changed)")
    p.set_defaults(f=cmd_shoot)
    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=PORT)
    p.set_defaults(f=cmd_serve)
    a = ap.parse_args()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
