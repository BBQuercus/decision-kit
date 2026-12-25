"""Tests for the spec check, the text diff, the autosave endpoints and the Send → `decide wait` handoff."""

import json
import shutil
import struct
import threading
import urllib.error
import urllib.request
import zlib
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from decision_kit import cli

DEMO = Path(cli.__file__).parent / "demo"


@pytest.fixture
def rounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A rounds folder with a copy of the demo round at demo/tour."""
    monkeypatch.setattr(cli, "ROUNDS", tmp_path)
    shutil.copytree(DEMO, tmp_path / "demo" / "tour")
    return tmp_path


def edit_spec(rdir: Path, change) -> None:
    spec = json.loads((rdir / "round.json").read_text())
    change(spec)
    (rdir / "round.json").write_text(json.dumps(spec))


def test_demo_round_is_valid(rounds: Path) -> None:
    assert cli.check_round(rounds / "demo" / "tour") == ([], [])


def test_risk_label_must_be_explicit(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    edit_spec(rdir, lambda s: s["blocks"][0].update(pr="demo #12", risk="low"))
    errors, _ = cli.check_round(rdir)
    assert errors == ["block 1: risk must be risk/none/unknown"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda s: s["blocks"][0]["after"]["marks"].append({"x": 5, "y": 5, "text": "t"}), "needs 'line'"),
        (lambda s: s["blocks"][0].update(before={"img": "loss.svg"}), "both be text files"),
        (lambda s: s["blocks"][0].update(before={"file": "../../x.py"}), "not found in the round folder"),
        (lambda s: s["blocks"][2]["visual"].update(file="slow_query.sql"), "one of img/src/file"),
        (lambda s: s["blocks"][0]["options"][0].pop("name"), "option A: needs 'name'"),
    ],
)
def test_check_catches_bad_text_visuals(rounds: Path, change, error: str) -> None:
    rdir = rounds / "demo" / "tour"
    edit_spec(rdir, change)
    errors, _ = cli.check_round(rdir)
    assert any(error in e for e in errors), errors


def test_check_warns_about_a_section_header_block(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    header = {"kind": "info", "title": "Proposals", "body": "<p>One block each.</p>"}
    edit_spec(rdir, lambda s: s["blocks"].insert(1, header))
    _, warns = cli.check_round(rdir)
    assert any("block 2: info block with almost no content" in w for w in warns), warns


def test_check_covers_several_pictures_wide_images_and_one_word_marks(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    header = b"\x89PNG\r\n\x1a\n" + b"\0" * 8
    (rdir / "glued.png").write_bytes(header + (4223).to_bytes(4) + (1100).to_bytes(4))
    (rdir / "retina.png").write_bytes(header + (2880).to_bytes(4) + (1800).to_bytes(4))
    shot = {"img": "retina.png", "marks": [{"x": 5, "y": 5, "text": "Order"}]}
    block = {"kind": "info", "title": "Shots", "visuals": [shot, {"img": "glued.png"}]}
    edit_spec(rdir, lambda s: s["blocks"].insert(0, block))
    errors, warns = cli.check_round(rdir)
    assert not errors
    assert len(warns) == 2 and "«Order» is one word" in warns[0] and "4223×1100" in warns[1]

    edit_spec(rdir, lambda s: s["blocks"][0].update(visuals=[{"file": "slow_query.sql"}]))
    errors, _ = cli.check_round(rdir)
    assert any("2-4 images" in e for e in errors) and any("not a text file" in e for e in errors), errors


def test_check_warns_about_long_texts_and_full_commit_ids(rounds: Path) -> None:
    rdir, sha = rounds / "demo" / "tour", "0123456789" * 4
    link = f'<a href="https://example.org/{sha}">{sha[:7]}</a>'
    texts = [
        {"question": "<b>word</b> " * 100, "details": [{"label": "Proof", "body": "word " * 500}]},
        {"question": "word " * 60, "why": "word " * 60},
        {"why": f"See {sha}."},
        {"body": link + "x" * 120},
    ]
    blocks = [{"kind": "info", "title": f"Text {i}", "body": "y" * 120} | t for i, t in enumerate(texts)]
    edit_spec(rdir, lambda s: s.update(blocks=blocks))
    errors, warns = cli.check_round(rdir)
    assert not errors
    assert len(warns) == 2 and "block 2: 123 words in view" in warns[0] and "block 3: a full commit" in warns[1]


def png(path: Path, square: int) -> None:
    """A 200×200 black picture with a white square in the corner."""
    rows = b"".join(b"\0" + bytes(255 if max(x, y) < square else 0 for x in range(200)) for y in range(200))
    parts = (
        (b"IHDR", struct.pack(">IIBBBBB", 200, 200, 8, 0, 0, 0, 0)),
        (b"IDAT", zlib.compress(rows)),
        (b"IEND", b""),
    )
    chunks = (
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data)) for kind, data in parts
    )
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(chunks))


def test_check_compares_the_two_pictures_of_a_pair(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    for name, square in (("old", 0), ("same", 0), ("spot", 6), ("half", 140)):
        png(rdir / f"{name}.png", square)
    with (rdir / "same.png").open("ab") as f:
        f.write(b"other bytes, same picture")
    mark = [{"x": 1, "y": 1, "text": "White square"}]
    blocks = [
        {"kind": "compare", "title": name, "before": {"img": "old.png"}, "after": {"img": f"{name}.png", "marks": mark}}
        for name in ("same", "spot", "half")
    ]
    edit_spec(rdir, lambda s: s.update(blocks=blocks))
    errors, warns = cli.check_round(rdir)
    assert errors == ["block 1: before and after are the same picture, but a mark says «changed»"]
    assert len(warns) == 1 and "block 2: only 0.09 % of the picture changed" in warns[0]


def test_check_warns_about_a_last_sign_off_that_can_contradict_the_others(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    ship = [{"name": "Ship it"}, {"name": "Needs changes"}]
    ask = {"kind": "question", "question": "Ok?", "recommend": "A", "why": "Tested.", "options": ship}
    edit_spec(rdir, lambda s: s.update(blocks=[ask | {"title": "Login"}, ask | {"title": "Sign-off"}]))
    errors, warns = cli.check_round(rdir)
    assert not errors and len(warns) == 1 and "block 2: other blocks ask to ship already" in warns[0]


def test_check_warns_about_codes_in_the_text_the_human_reads(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    texts = [
        {"question": "Fix ui/map.tsx:210?"},
        {"question": "Fix the map at 14:30?", "body": "map.tsx:210 " * 20},
        {"title": "shop-1234"},
        {"question": "Fix data/results.csv:42?"},
        {"question": "Open https://example.sh:443/r at 14:30?"},
    ]
    blocks = [{"kind": "info", "title": f"Map {i}", "body": "y" * 120} | t for i, t in enumerate(texts)]
    edit_spec(rdir, lambda s: s.update(blocks=blocks, project="shop", title="Round for shop-7"))
    _, warns = cli.check_round(rdir)
    found = ["round: shop-7 ", "block 1: ui/map.tsx:210 ", "block 3: shop-1234 ", "block 4: data/results.csv:42 "]
    assert len(warns) == 4 and all(f in w for f, w in zip(found, warns, strict=True)), warns


def test_text_diff_lines_turns_replace_into_delete_then_insert() -> None:
    ops = cli.text_diff("a\nb\nc\n", "a\nB\nc\nd\n", "lines")
    assert [(o["op"], o["a0"], o["b0"], o["items"]) for o in ops] == [
        ("equal", 0, 0, ["a"]),
        ("delete", 1, 1, ["b"]),
        ("insert", 2, 1, ["B"]),
        ("equal", 2, 2, ["c"]),
        ("insert", 3, 3, ["d"]),
    ]


def test_text_diff_words_keeps_whitespace_so_the_text_rebuilds() -> None:
    a, b = "Run `pip install`, then\nstart.", "Run `uv add`, then\nstart now."
    ops = cli.text_diff(a, b, "words")
    assert "".join("".join(o["items"]) for o in ops if o["op"] != "insert") == a
    assert "".join("".join(o["items"]) for o in ops if o["op"] != "delete") == b


def test_text_diff_words_merges_short_unchanged_runs_into_one_change() -> None:
    ops = cli.text_diff("run pip install -e . now", "run uv add weather-client now", "words")
    assert [(o["op"], "".join(o["items"])) for o in ops] == [
        ("equal", "run "),
        ("delete", "pip install -e ."),
        ("insert", "uv add weather-client"),
        ("equal", " now"),
    ]


def test_text_diff_words_keeps_markdown_markers_out_of_merged_changes() -> None:
    ops = cli.text_diff("Clone and run `pip install`.", "Run `uv add`.", "words")
    for o in ops:
        if o["op"] != "equal":
            assert "".join(o["items"]).count("`") % 2 == 0, ops


@pytest.fixture
def server(rounds: Path) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), cli.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/r/demo/tour/"
    httpd.shutdown()


def post(url: str, body: object, **headers: str) -> int:
    kit = {"Content-Type": "application/json", "X-Decide": "2"}
    req = urllib.request.Request(url, json.dumps(body).encode(), kit | headers)
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code


def state(url: str) -> dict:
    return json.load(urllib.request.urlopen(url + "state"))


def save(url: str, kind: str, new: dict, was: dict | None = None, **headers: str) -> int:
    """Autosave as a page that is up to date, or as one that last saw `was`."""
    seen = state(url)
    return post(
        url + kind, {"set": new, "was": seen[kind] if was is None else was}, **{"X-Round-Rev": seen["rev"]} | headers
    )


def send(url: str, seen: dict | None = None) -> int:
    """Tap Send on a page that is up to date, or on one that still shows `seen`."""
    seen = seen or state(url)
    return post(url + "done", {"picks": seen["picks"], "notes": seen["notes"]}, **{"X-Round-Rev": seen["rev"]})


def test_round_search_shares_progress_with_index_without_exposing_answers(rounds: Path, server: str) -> None:
    assert save(server, "picks", {"1": "A"}) == 200
    assert save(server, "notes", {"1": "My private note"}) == 200
    assert send(server) == 200
    url = server.split("/r/")[0] + "/rounds.json"
    (row,) = json.loads(urllib.request.urlopen(url).read())
    assert set(row) == {"path", "title", "detail"}
    assert row["path"] == "r/demo/tour/"
    assert row["title"] == "Decision kit tour"
    assert row["detail"].endswith("3/6 picked · sent")  # Send confirms the two other comparisons
    assert row["detail"] in cli.index_html()
    edit_spec(rounds / "demo" / "tour", lambda spec: spec.update(commit="updated"))
    (updated,) = json.loads(urllib.request.urlopen(url).read())
    assert updated["detail"].endswith("0/6 picked")


def test_round_search_skips_broken_and_disappearing_rounds(rounds: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, content in [("picks", "{"), ("notes", "{"), ("done", "[]")]:
        broken = shutil.copytree(DEMO, rounds / "demo" / name)
        (broken / f"{name}.json").write_text(content)
    gone = shutil.copytree(DEMO, rounds / "demo" / "gone")
    lookup = cli.round_at

    def remove_after_lookup(project: str, name: str) -> Path | None:
        path = lookup(project, name)
        if path == gone:
            (gone / "round.json").unlink()
        return path

    monkeypatch.setattr(cli, "round_at", remove_after_lookup)
    assert [row["path"] for row in cli.round_summaries()] == ["r/demo/tour/"]


def test_notes_autosave_and_picks_print_them(rounds: Path, server: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert save(server, "picks", {"1": "B"}) == 200
    assert save(server, "notes", {"1": "Cap the back-off at 4 s.", "2": "  "}) == 200
    assert save(server, "notes", {"1": 3}) == 400
    assert json.loads((rounds / "demo" / "tour" / "notes.json").read_text()) == {"1": "Cap the back-off at 4 s."}
    cli.cmd_picks(type("A", (), {"dir": rounds / "demo" / "tour"}))
    out = capsys.readouterr().out
    assert "1 Backend: retries in fetch(): B – Needs changes\n  note: Cap the back-off at 4 s.\n" in out


def test_diff_endpoint_serves_only_files_in_the_round(server: str) -> None:
    ops = json.loads(urllib.request.urlopen(server + "diff?by=lines&a=client_before.py&b=client_after.py").read())
    assert {o["op"] for o in ops} == {"equal", "delete", "insert"}
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(server + "diff?by=lines&a=../../../etc/passwd&b=client_after.py")
    assert e.value.code == 404


def test_a_picture_is_sent_again_only_after_a_change(rounds: Path, server: str) -> None:
    first = urllib.request.urlopen(server + "loss.svg")
    seen = {"If-None-Match": first.headers["ETag"]}
    assert first.headers["Cache-Control"] == "no-cache"  # the browser asks each time
    with pytest.raises(urllib.error.HTTPError, match="304"):
        urllib.request.urlopen(urllib.request.Request(server + "loss.svg", headers=seen))
    (rounds / "demo/tour/loss.svg").write_text("<svg/>")
    assert urllib.request.urlopen(urllib.request.Request(server + "loss.svg", headers=seen)).read() == b"<svg/>"


def test_sizes_lists_the_pictures_of_a_round(rounds: Path, server: str) -> None:
    rdir = rounds / "demo" / "tour"
    (rdir / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + (640).to_bytes(4) + (480).to_bytes(4))
    (rdir / "cut.png").write_bytes((rdir / "a.png").read_bytes()[:12])
    jpeg = b"\xff\xc0\0\x11\x08" + (300).to_bytes(2) + (400).to_bytes(2) + b"\0" * 9
    (rdir / "b.jpg").write_bytes(b"\xff\xd8" + jpeg)
    (rdir / "phone.jpg").write_bytes(b"\xff\xd8\xff\xe1\0\x08Exif\0\0" + jpeg)
    (rounds / "secret.png").write_bytes((rdir / "a.png").read_bytes())
    visuals = [{"img": n} for n in ("a.png", "cut.png", "b.jpg", "phone.jpg", "../../secret.png", "gone.png")]
    edit_spec(rdir, lambda s: s["blocks"].append({"kind": "info", "title": "Shots", "visuals": visuals}))
    assert json.load(urllib.request.urlopen(server + "sizes")) == {"a.png": [640, 480], "b.jpg": [400, 300]}


def test_saves_are_per_block_patches_and_only_same_origin(rounds: Path, server: str) -> None:
    assert save(server, "picks", {"1": "A", "2": "B"}) == 200
    assert save(server, "picks", {"2": None, "3": "A"}) == 200  # another tab: clears 2, sets 3, keeps 1
    assert json.loads((rounds / "demo" / "tour" / "picks.json").read_text()) == {"1": "A", "3": "A"}
    assert save(server, "picks", {"1": "C"}, **{"Sec-Fetch-Site": "cross-site"}) == 403
    assert post(server + "data/x.json", {}, **{"Sec-Fetch-Site": "same-site"}) == 403


def test_changed_commits_follow_individual_picks(rounds: Path, server: str, capsys) -> None:
    rdir = rounds / "demo" / "tour"
    edit_spec(rdir, lambda s: s["blocks"][0]["after"].update(commit="first"))
    edit_spec(rdir, lambda s: s["blocks"][1].update(commit="other"))
    assert save(server, "picks", {"1": "A", "2": "B", "3": "A"}) == 200
    assert save(server, "notes", {"1": "Review the timeout."}) == 200
    edit_spec(rdir, lambda s: s.update(commit="next"))
    edit_spec(rdir, lambda s: s["blocks"][0]["after"].update(commit="second"))
    rev = urllib.request.urlopen(server + "round.json").headers["X-Round-Rev"]
    assert send(server) == 409
    assert not (rdir / "done.json").exists()
    assert "1/6 picked" in cli.index_html()
    cli.cmd_picks(type("A", (), {"dir": rdir}))
    assert "1 Backend: retries in fetch(): –\n  note: Review the timeout.\n" in capsys.readouterr().out
    seen = state(server)
    assert (seen["rev"], seen["changed"], seen["picks"]) == (rev, ["1", "3"], {"1": "A", "2": "B", "3": "A"})
    assert save(server, "picks", {"1": "A", "3": None}) == 200
    assert not state(server)["changed"]
    assert send(server) == 200


def test_send_ends_decide_wait_with_what_was_sent(rounds: Path, server: str, capsys) -> None:
    rdir = rounds / "demo" / "tour"
    args = type("A", (), {"dir": rdir, "timeout": 0.5})
    assert save(server, "picks", {"1": "A"}) == 200
    assert cli.cmd_wait(args) == 3  # nothing sent yet
    assert send(server) == 200
    assert save(server, "picks", {"1": "B"}) == 200  # changed after Send, not sent again
    assert state(server)["sent"]["read"] is None
    assert cli.cmd_wait(args) == 0
    assert "1 Backend: retries in fetch(): A – Ship it" in capsys.readouterr().out
    assert state(server)["sent"]["read"]
    assert post(server + "done", {}, **{"X-Round-Rev": "0ld"}) == 409  # a tab of an older version of the round


def test_check_keeps_the_send_of_an_unchanged_round_and_resets_it_after_a_change(rounds: Path, server: str) -> None:
    rdir = rounds / "demo" / "tour"
    args = type("A", (), {"dir": rdir, "timeout": 0.1})
    assert cli.cmd_check(args) == 0
    assert send(server) == 200
    rev, late = state(server)["rev"], (rdir / "done.json").read_text()
    assert cli.cmd_wait(args) == 0
    assert cli.cmd_check(args) == 0 and cli.cmd_wait(args) == 0  # nothing changed: the answer still counts
    (rdir / "loss.svg").write_text((rdir / "loss.svg").read_text() + "\n")
    assert cli.cmd_check(args) == 0  # a new version of the round waits for a new Send …
    assert cli.cmd_wait(args) == 3
    (rdir / "done.json").write_text(late)  # a Send of the old version that lands after the check
    assert cli.cmd_wait(args) == 3
    assert save(server, "picks", {}, **{"X-Round-Rev": rev}) == 409  # … even if only a screenshot changed


def test_check_never_drops_an_answer_that_no_agent_has_read(rounds: Path, server: str, capsys) -> None:
    rdir = rounds / "demo" / "tour"
    args = type("A", (), {"dir": rdir, "timeout": 0.1})
    assert save(server, "picks", {"1": "B"}) == 200
    assert send(server) == 200
    edit_spec(rdir, lambda s: s.update(title="New title"))
    assert cli.cmd_check(args) == 1
    assert "no agent has read it" in (out := capsys.readouterr().out) and "B – Needs changes" in out
    assert cli.cmd_check(args) == 0  # read now, so the new version may go out


def test_send_counts_only_for_the_answers_the_page_shows(rounds: Path, server: str) -> None:
    """A phone that was open before must not turn «Needs changes» from the desktop into «Ship it»."""
    old_phone = state(server)
    assert old_phone["suggested"]["1"] == "A"
    assert save(server, "picks", {"1": "B"}) == 200  # the desktop
    assert send(server, old_phone) == 412
    assert save(server, "picks", {"1": "A"}, was={}) == 200  # an autosave of the phone, or a repeated one
    assert state(server)["picks"] == {"1": "B"} and state(server)["sent"] is None
    assert post(server + "picks", {"1": "A"}, **{"X-Decide": "1"}) == 409  # a page of an older kit must reload
    assert send(server) == 200
    assert state(server)["picks"]["1"] == "B"  # Send confirms suggestions only where no pick is


def test_check_cannot_drop_a_send_that_arrives_meanwhile(rounds: Path, server: str, monkeypatch) -> None:
    rdir = rounds / "demo" / "tour"
    seen, replies, files_token = state(server), [], cli.files_token
    tap = threading.Thread(target=lambda: replies.append(send(server, seen)))

    def token_while_he_taps_send(folder: Path) -> str:
        tap.start()  # check has seen no Send, and is about to start a new version
        tap.join(0.3)
        return files_token(folder)

    monkeypatch.setattr(cli, "files_token", token_while_he_taps_send)
    assert cli.cmd_check(type("A", (), {"dir": rdir})) == 0
    tap.join()
    assert replies == [409] and not cli.sent_answer(rdir)  # refused, so the page says «not sent»; never «sent» and gone


def test_answers_from_before_titles_were_saved_stay_on_their_block(rounds: Path, server: str) -> None:
    rdir = rounds / "demo" / "tour"
    (rdir / "picks.json").write_text('{"1": "B"}')
    (rdir / "notes.json").write_text('{"1": "Login still loops."}')
    (rdir / ".picked-commits.json").write_text('{"1": "abc1234"}')
    cli.adopt_old_answers()  # runs when the server starts
    question = {"kind": "question", "title": "New one", "options": [{"name": "Yes"}, {"name": "No"}]}
    edit_spec(rdir, lambda s: s["blocks"].insert(0, question))
    seen = state(server)
    assert (seen["picks"], seen["notes"]) == ({"2": "B"}, {"2": "Login still loops."})


def test_answers_follow_their_block_and_option(rounds: Path, server: str, capsys) -> None:
    rdir = rounds / "demo" / "tour"
    args = type("A", (), {"dir": rdir})
    assert save(server, "picks", {"1": "B", "2": "A"}) == 200
    assert save(server, "notes", {"1": "Login still loops.", "2": "Keep the button."}) == 200
    question = {"kind": "question", "title": "New one", "options": [{"name": "Yes"}, {"name": "No"}]}
    edit_spec(rdir, lambda s: s["blocks"].insert(0, question))
    edit_spec(rdir, lambda s: s["blocks"][1]["options"].reverse())
    assert (state(server)["picks"], state(server)["notes"]["2"]) == ({"2": "A", "3": "A"}, "Login still loops.")
    cli.cmd_picks(args)
    assert "1 New one: –\n2 Backend: retries in fetch(): A – Needs changes" in capsys.readouterr().out

    assert save(server, "picks", {"1": "B"}) == 200  # a save after the move keeps every answer on its block
    edit_spec(rdir, lambda s: s["blocks"].pop(1))
    seen = state(server)
    assert seen["picks"] == {"1": "B", "2": "A"}
    assert seen["lost"] == {"Backend: retries in fetch()": "Login still loops."}
    assert save(server, "notes", {"1": "ok"}) == 200
    cli.cmd_picks(args)
    assert "(removed block) Backend: retries in fetch(): –\n  note: Login still loops." in capsys.readouterr().out
    assert save(server, "picks", {"99": "A"}) == 400


def test_check_refuses_two_blocks_with_one_title(rounds: Path) -> None:
    rdir = rounds / "demo" / "tour"
    edit_spec(rdir, lambda s: s["blocks"][1].update(title=s["blocks"][0]["title"]))
    errors, _ = cli.check_round(rdir)
    assert len(errors) == 1 and "several blocks are named" in errors[0]


def test_a_round_that_links_outside_the_rounds_folder_is_not_served(
    rounds: Path, server: str, tmp_path_factory
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    shutil.copytree(rounds / "demo" / "tour", outside / "tour")
    (rounds / "demo" / "link").symlink_to(outside / "tour")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(server.replace("/tour/", "/link/") + "round.json")
    assert e.value.code == 404
