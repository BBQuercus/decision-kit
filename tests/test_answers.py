"""Browser checks for saving and sending, against the real server: no answer may get lost or change its meaning."""

import json
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from decision_kit import cli

SHIP = [{"name": "Ship it"}, {"name": "Needs changes"}]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        with pw.chromium.launch() as chromium:
            yield chromium


@pytest.fixture
def rdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A checked sign-off round with three blocks, served at cli.url_for(rdir)."""
    monkeypatch.setattr(cli, "ROUNDS", tmp_path)
    folder = tmp_path / "shop" / "sign-off"
    folder.mkdir(parents=True)
    write(folder, ["Login", "Export", "Search"])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), cli.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(cli, "BASE_URL", f"http://127.0.0.1:{httpd.server_address[1]}/")
    yield folder
    httpd.shutdown()


def write(folder: Path, titles: list[str]) -> None:
    """What an agent does: write round.json, then run `decide check`."""
    blocks = [{"kind": "question", "title": t, "question": "Ok?", "recommend": "A", "options": SHIP} for t in titles]
    spec = {"title": "Sign-off", "project": "shop", "commit": "abc1234", "blocks": blocks}
    (folder / "round.json").write_text(json.dumps(spec))
    assert cli.cmd_check(SimpleNamespace(dir=folder)) == 0


def open_page(browser, folder: Path):
    page = browser.new_context().new_page()
    page.set_default_timeout(15000)
    page.goto(cli.url_for(folder))
    page.wait_for_selector("article")
    return page


def saved(folder: Path, name: str) -> dict:
    return cli.read_json(folder / f"{name}.json")


def test_an_old_open_page_cannot_overrule_an_answer_from_another_device(browser, rdir: Path) -> None:
    phone, desktop = open_page(browser, rdir), open_page(browser, rdir)
    desktop.keyboard.press("b")
    desktop.locator("summary").first.click()
    desktop.locator("textarea").first.fill("login still loops")
    desktop.evaluate("flushNote(); saving")

    phone.locator("#ship").click()
    phone.get_by_text("new answers from another device").wait_for()
    assert phone.locator("#ship").inner_text() == "Ship 2, hold 1 back"
    assert not (rdir / "done.json").exists()

    phone.locator("#ship").click()
    phone.locator("#review", has_text="Sent ✓").wait_for()
    assert saved(rdir, "picks") == {"1": "B", "2": "A", "3": "A"}
    assert "1 Login: B – Needs changes\n  note: login still loops\n2 Export: A" in saved(rdir, "done")["answer"]
    assert cli.cmd_wait(SimpleNamespace(dir=rdir, timeout=1)) == 0
    phone.evaluate("sync()")
    phone.get_by_text("The agent has read it").wait_for()


def test_a_note_survives_a_change_of_the_round_and_a_reload(browser, rdir: Path) -> None:
    page = open_page(browser, rdir)
    write(rdir, ["New first", "Login", "Export"])  # the agent adds a block above and drops «Search»
    page.keyboard.press("b")
    for n, text in [(0, "a long dictated note"), (2, "note on a removed block")]:
        page.locator("summary").nth(n).click()
        page.locator("textarea").nth(n).fill(text)
    page.evaluate("flushNote(); saving")
    assert saved(rdir, "notes") == {}  # the old page may not answer the new version

    page.get_by_role("button", name="Reload").click()
    page.wait_for_selector("text=New first")
    page.evaluate("saving")
    assert (saved(rdir, "picks"), saved(rdir, "notes")) == ({"2": "B"}, {"2": "a long dictated note"})
    page.keyboard.press("Control+Enter")
    page.get_by_text("Your note still goes with your answer").wait_for()
    page.keyboard.press("Control+Enter")
    page.locator("#review", has_text="Sent ✓").wait_for()
    answer = saved(rdir, "done")["answer"]
    assert "1 New first: A" in answer and "2 Login: B – Needs changes\n  note: a long dictated note" in answer
    assert "(removed block) Search: –\n  note: note on a removed block" in answer


def test_an_answer_given_offline_is_saved_when_the_network_returns(browser, rdir: Path) -> None:
    page = open_page(browser, rdir)
    page.context.set_offline(True)
    page.keyboard.press("b")
    page.get_by_text("not saved yet").wait_for()
    page.context.set_offline(False)
    page.get_by_text("saved ✓").wait_for()
    assert saved(rdir, "picks") == {"1": "B"}


def test_the_keyboard_answers_and_sends_and_never_deletes_by_accident(browser, rdir: Path) -> None:
    page = open_page(browser, rdir)
    page.keyboard.press("b")
    page.keyboard.press("b")  # the same letter twice keeps the answer
    page.keyboard.press("ArrowDown")
    page.keyboard.press("b")
    page.keyboard.press("Backspace")
    page.keyboard.press("t")
    page.keyboard.type("bigger")  # letters in the note are not answers
    page.keyboard.press("Control+Enter")
    page.get_by_text("Before you send").wait_for()
    assert not (rdir / "done.json").exists()  # the first time shows what goes out
    page.keyboard.press("Control+Enter")
    page.get_by_text("Sent ✓").first.wait_for()
    assert saved(rdir, "done")["answer"].splitlines() == [
        "1 Login: B – Needs changes",
        "2 Export: A – Ship it (★ recommended)",
        "  note: bigger",
        "3 Search: A – Ship it (★ recommended)",
    ]
    page.close()


@pytest.mark.parametrize("before_the_tap", [True, False])
def test_send_waits_for_a_second_tap_if_the_last_save_found_another_answer(browser, rdir, before_the_tap) -> None:
    phone, mac = open_page(browser, rdir), open_page(browser, rdir)
    mac.keyboard.press("a")
    mac.evaluate("saving")
    held = []
    phone.route("**/picks", lambda route: held.append(route))
    phone.keyboard.press("b")  # the save of this pick is still on its way
    phone.evaluate("showReview()")
    if before_the_tap:
        held[0].continue_()
        phone.wait_for_function("picks[1] === 'A'")
        phone.locator("#review").get_by_text("B · Needs changes").wait_for()  # what the panel still shows
    phone.locator("#review .foot button").click()
    if not before_the_tap:
        phone.wait_for_timeout(200)
        held[0].continue_()
    phone.get_by_text("new answers from another device").wait_for()
    assert not (rdir / "done.json").exists()
    phone.close(), mac.close()


def test_a_note_typed_here_survives_that_another_device_cleared_it(browser, rdir: Path) -> None:
    phone = open_page(browser, rdir)
    phone.evaluate("noteText[1] = 'First'; save('notes', { 1: 'First' })")
    mac = open_page(browser, rdir)
    phone.evaluate("setNote(1, ''); flushNote(); saving")
    mac.locator("textarea").first.fill("First, and bigger")
    mac.evaluate("flushNote(); saving")
    mac.wait_for_function("saved.textContent.startsWith('saved')")
    assert saved(rdir, "notes") == {"1": "First, and bigger"}
    phone.close(), mac.close()


def test_an_offline_pick_follows_its_option_when_the_agent_changes_the_order(browser, rdir: Path) -> None:
    page = open_page(browser, rdir)
    page.keyboard.press("a")
    page.evaluate("saving")
    page.route("**/picks", lambda route: route.abort())
    page.keyboard.press("b")
    page.evaluate("saving")
    spec = json.loads((rdir / "round.json").read_text())
    for block in spec["blocks"]:
        block["options"].reverse()
    (rdir / "round.json").write_text(json.dumps(spec))
    assert cli.cmd_check(SimpleNamespace(dir=rdir)) == 0
    page.unroute("**/picks")
    page.reload()
    page.wait_for_function("saved.textContent.startsWith('saved')")
    assert saved(rdir, ".answers")["1"]["option"] == "Needs changes"
    page.close()
