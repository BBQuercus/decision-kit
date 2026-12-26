"""The «For you» list, the shared sign-off page, and the pages that show both."""

import json
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect, sync_playwright

from decision_kit import cli


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        with pw.chromium.launch() as chromium:
            yield chromium


@pytest.fixture
def kit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An empty rounds folder with a running server at cli.BASE_URL."""
    monkeypatch.setattr(cli, "ROUNDS", tmp_path / "rounds")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), cli.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(cli, "BASE_URL", f"http://127.0.0.1:{httpd.server_address[1]}/")
    yield tmp_path / "rounds"
    httpd.shutdown()


@pytest.fixture
def decide(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """Run a command as an agent does; returns the exit code and what it printed."""

    def run(*args: object) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["decide", *map(str, args)])
        code = cli.main()
        out = capsys.readouterr()
        return code, out.out + out.err

    return run


def tap(n: int, **body: object) -> int:
    """What the list sends when the human taps an answer, a box or «Undo»."""
    url, headers = f"{cli.BASE_URL}foryou/{n}", {"Content-Type": "application/json"}
    try:
        return urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers)).status
    except urllib.error.HTTPError as e:
        return e.code


def undo(n: int) -> int:
    return tap(n, answer=None, closed=cli.inbox.find(cli.inbox_dir(), n)["closed"])


def make_round(folder: Path, title: str, questions: int = 1) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    options = [{"name": "Ship it"}, {"name": "Needs changes"}]
    ask = {"kind": "question", "question": "Ok?", "recommend": "A", "why": "Tested.", "options": options}
    spec = {"title": title, "project": folder.parent.name, "commit": "abc1234"}
    (folder / "round.json").write_text(
        json.dumps(spec | {"blocks": [ask | {"title": f"Q{i}"} for i in range(questions)]})
    )
    return folder


def send(folder: Path) -> None:
    """Tap Send on a page that shows the saved answers."""
    url = f"{cli.BASE_URL}r/{folder.parent.name}/{folder.name}/"
    state = json.load(urllib.request.urlopen(url + "state"))
    headers = {"Content-Type": "application/json", "X-Decide": "2", "X-Round-Rev": state["rev"]}
    body = json.dumps({"picks": state["picks"], "notes": state["notes"]}).encode()
    urllib.request.urlopen(urllib.request.Request(url + "done", body, headers))


def names(group: str) -> list[str]:
    return [row["title"] for row in cli.for_you()[group]]


def test_an_answer_in_the_list_goes_to_the_agent_that_asked(kit: Path, decide) -> None:
    assert decide("add", "ask", "Update the packages?", "--recommend", "Yes") == (0, "1\n")
    assert decide("add", "todo", "Charge the iPad", "--by", "2026-12-31") == (0, "2\n")
    assert decide("wait", 1, "--timeout", "0.1")[0] == 3
    assert tap(1, answer="Maybe") == 400
    assert tap(1, answer="No", note="After the holidays") == 200
    assert tap(2, answer="done") == 200
    assert names("answer") == names("todo") == [] and names("done") == ["Charge the iPad", "Update the packages?"]

    assert tap(1, answer=None, closed="an older answer") == 409
    assert undo(1) == 200  # the question waits again, with its number and the note
    assert names("answer") == ["Update the packages?"]
    assert tap(1, answer="No") == 200
    assert tap(1, answer="Yes") == 409  # another device, which still shows the question
    assert decide("close", 1) == (1, "error: the human answered this and no agent has read it. Run: decide wait 1\n")
    assert decide("wait", 1) == (0, "1 Update the packages?: No\n  note: After the holidays\n")
    assert undo(1) == 409  # an agent acts on it now
    assert decide("add", "others", "Quote from the shop") == (0, "3\n")  # a number is never used twice


def test_the_list_follows_a_round_from_check_to_send_and_back(kit: Path, decide) -> None:
    login = make_round(kit / "shop" / "login", "Login")
    old = make_round(kit / "shop" / "old", "Old page")
    assert decide("check", login)[0] == decide("check", old)[0] == 0
    assert names("answer") == ["Old page", "Login"]  # the newest first
    assert decide("close", old, "--why", "answered in the chat")[0] == 0
    send(login)
    assert names("answer") == [] and decide("wait", login) == decide("wait", 1) == (0, "1 Q0: –\n")

    decide("progress", login, "Going live")
    assert cli.for_you()["done"][0]["step"]["text"] == "Going live"
    make_round(login, "Login, second version")
    assert decide("check", login)[0] == 0
    assert decide("ls", "--open")[1].splitlines()[1].startswith("   1  Login, second version")  # it kept its number


def test_a_closed_page_takes_no_answer_and_an_unread_answer_stops_the_close(kit: Path, decide) -> None:
    login = make_round(kit / "shop" / "login", "Login")
    decide("check", login)
    assert decide("close", login, "--why", "answered in the chat: no")[0] == 0
    with pytest.raises(urllib.error.HTTPError, match="409"):
        send(login)
    assert decide("wait", login) == (0, "no answer on the page – closed: answered in the chat: no\n")

    decide("check", login)  # asked again
    send(login)
    (login / "new.txt").write_text("a new picture that he has not seen")
    code, said = decide("close", login)
    assert code == 1 and "about the version before your last change" in said and "1 Q0: –" in said
    assert decide("close", login)[0] == 0  # now an agent has read it


def test_agents_that_write_at_the_same_moment_lose_nothing(kit: Path) -> None:
    page = make_round(kit / "shop" / "login", "Login")

    def work(i: int) -> None:
        cli.list_round(page)
        cli.cmd_progress(SimpleNamespace(dir=str(page), text=f"Step {i}", done=True))
        with cli.locked(cli.inbox_dir()):
            cli.inbox.add(cli.inbox_dir(), "todo", cli.now(), title=f"Task {i}")

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(work, range(8)))
    assert names("answer") == ["Login"] and len(names("todo")) == 8
    assert len(cli.read_json(page / ".progress.json")["steps"]) == 8


def test_updates_of_one_app_share_a_page_until_it_is_sent(kit: Path, decide, tmp_path: Path, monkeypatch) -> None:
    def put(title: str, **fields: object) -> tuple[int, str]:
        block = {"title": title, "commit": "a" * 40, "question": "Ok?", "why": "Tested.", **fields}
        (tmp_path / "block.json").write_text(json.dumps(block))
        return decide("put", "shop", tmp_path / "block.json", "--name", "Shop")

    (tmp_path / "after.svg").write_text('<svg width="9" height="9"/>')
    monkeypatch.setattr(cli, "THREAD", "chat-1")
    assert put("Faster search")[0] == 0
    monkeypatch.setattr(cli, "THREAD", "chat-2")
    assert put("New login", visual={"img": "after.svg"})[0] == 0
    (page,) = (p.parent for p in kit.glob("shop/*/round.json"))
    (picture,) = page.glob("*-after.svg")
    spec = json.loads((page / "round.json").read_text())
    assert spec["title"] == "Shop: 2 updates ready"
    assert [b["title"] for b in spec["blocks"]] == ["New login", "Faster search"]  # what he sees comes first

    monkeypatch.setattr(cli, "THREAD", "chat-1")
    assert put("Faster search", question="Ok now?")[0] == 0  # a new version of an update replaces the old one
    before = (page / "round.json").read_text()
    (tmp_path / "after.svg").write_text('<svg width="5" height="5"/>')
    code, said = put("New login", visual={"img": "after.svg"}, recommend="E")
    assert code == 1 and "not one of the option letters" in said
    assert (page / "round.json").read_text() == before and 'width="9"' in picture.read_text()  # nothing changed

    send(page)
    # Two agents wait for this page. It counts as read when both have read it.
    url = cli.url_for(page) + "state"
    for thread, missing in (("chat-1", "chat-2"), ("chat-2", None)):
        monkeypatch.setattr(cli, "THREAD", thread)
        decide("wait", page)
        state = json.load(urllib.request.urlopen(url))
        assert bool(state["sent"]["read"]) is (not missing) and (not missing or state["thread"] == missing)
    assert put("Export")[0] == 0  # the sent page stays as it is
    assert (page / "round.json").read_text() == before and names("answer") == ["Shop: 1 update ready"]


def test_an_open_receipt_links_the_agent_that_has_not_read_yet(
    browser, kit: Path, decide, tmp_path, monkeypatch
) -> None:
    for chat in "123":
        monkeypatch.setattr(cli, "THREAD", f"https://example.org/{chat}")
        block = {"title": f"Update {chat}", "commit": "a" * 40, "question": "Ok?", "why": "Tested."}
        (tmp_path / "block.json").write_text(json.dumps(block))
        assert decide("put", "shop", tmp_path / "block.json")[0] == 0
    (folder,) = (p.parent for p in kit.glob("shop/*/round.json"))
    send(folder)
    page = browser.new_page()
    page.goto(cli.url_for(folder))
    page.locator(".bar .review").click()
    for chat, missing in ("12", "23"):
        monkeypatch.setattr(cli, "THREAD", f"https://example.org/{chat}")
        decide("wait", folder)
        page.evaluate("dispatchEvent(new Event('focus'))")
        link = page.get_by_role("link", name="Open the chat")
        expect(link).to_have_attribute("href", f"https://example.org/{missing}", timeout=15000)
    page.close()


def test_a_send_during_put_stays_and_the_update_gets_a_new_page(kit: Path, decide, tmp_path: Path, monkeypatch) -> None:
    block = tmp_path / "block.json"
    block.write_text(json.dumps({"title": "Login", "commit": "a" * 40, "question": "Ok?", "why": "Tested."}))
    assert decide("put", "shop", block)[0] == 0
    (first,) = (p.parent for p in kit.glob("shop/*/round.json"))
    print_check = cli.print_check

    def check_while_he_sends(copy: Path) -> bool:
        if not cli.sent_answer(first):
            send(first)
        return print_check(copy)

    monkeypatch.setattr(cli, "print_check", check_while_he_sends)
    block.write_text(block.read_text().replace("Login", "Export"))
    assert decide("put", "shop", block)[0] == 0
    assert decide("wait", first) == (0, "1 Login: A – Ship it (★ recommended) @ aaaaaaa\n")
    assert [p.parent.name[-1] for p in sorted(kit.glob("shop/*/round.json"))] == ["f", "2"]


def test_the_list_on_a_phone_answers_after_a_moment_and_takes_a_wrong_tap_back(browser, kit: Path, decide) -> None:
    decide("add", "ask", "Update the packages?", "--recommend", "Yes", "--detail", "Three are old.")
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page.set_default_timeout(15000)
    page.goto(cli.BASE_URL)
    page.get_by_role("button", name="No", exact=True).tap()
    page.get_by_role("button", name="Undo").tap()
    page.get_by_role("button", name="Update the packages?").tap()
    expect(page.get_by_text("Three are old.")).to_be_visible()
    page.get_by_role("button", name="Note").tap()
    page.keyboard.type("Only the small ones")  # the tap put the cursor in the field
    page.get_by_role("button", name="Yes ★").tap()
    expect(page.get_by_text("Nothing waits for you.")).to_be_visible(timeout=15000)
    assert decide("wait", 1)[1] == "1 Update the packages?: Yes\n  note: Only the small ones\n"
    page.close()


def test_a_tap_and_a_note_in_the_list_survive_a_reload(browser, kit: Path, decide, monkeypatch) -> None:
    decide("add", "ask", "Update the packages?")
    page = browser.new_context().new_page()
    page.set_default_timeout(15000)
    page.goto(cli.BASE_URL)
    answer_entry = cli.Handler.answer_entry
    monkeypatch.setattr(cli.Handler, "answer_entry", lambda self, n: self.send(503, b"down", "text/plain"))
    page.get_by_role("button", name="Note").click()
    page.keyboard.type("Only the small ones")
    page.get_by_role("button", name="No", exact=True).click()
    page.get_by_role("button", name="Undo").click()
    assert page.locator("textarea").input_value() == "Only the small ones"
    page.get_by_role("button", name="No", exact=True).click()
    page.reload()
    assert names("answer") == ["Update the packages?"]
    other = page.context.new_page()  # a second tab takes over the open tap, and forgets it with the Undo of the first
    other.goto(cli.BASE_URL)
    other.get_by_role("button", name="Undo").wait_for()
    page.get_by_role("button", name="Undo").click()
    monkeypatch.setattr(cli.Handler, "answer_entry", answer_entry)
    other.get_by_role("button", name="No", exact=True).wait_for()
    assert names("answer") == ["Update the packages?"]
    page.get_by_role("button", name="No", exact=True).click()
    page.get_by_text("Nothing waits for you.").wait_for()
    assert decide("wait", 1)[1] == "1 Update the packages?: No\n  note: Only the small ones\n"
    page.close()


def test_only_the_newest_tap_goes_out_and_an_undo_counts_in_every_tab(browser, kit: Path, decide) -> None:
    decide("add", "ask", "Update the packages?")
    folder = make_round(kit / "shop" / "2026-01-01-search", "Search")
    first = browser.new_context(viewport={"width": 1440, "height": 850}).new_page()
    first.clock.install()  # the test moves the time
    first.goto(cli.BASE_URL)

    def button(page, name: str):
        return page.get_by_role("button", name=name, exact=True)

    button(first, "Yes").click()
    first.clock.fast_forward(2500)
    second = first.context.new_page()
    second.goto(cli.BASE_URL)
    button(second, "Undo").click()
    button(second, "Yes").click()
    first.clock.fast_forward(1500)  # the time of the first tap is over, not the time of the second
    button(first, "Yes").wait_for()
    assert names("answer") == ["Update the packages?"]
    button(second, "Undo").click()

    button(first, "Yes").click()
    second.goto(cli.url_for(folder))
    second.locator("article").first.wait_for()
    button(first, "Undo").click()
    second.goto(cli.BASE_URL)  # the list opens after the Undo
    button(second, "Yes").wait_for()
    first.context.close()
    assert names("answer") == ["Update the packages?"]


def test_a_tap_goes_out_once_when_the_human_goes_on_at_once(browser, kit: Path, decide) -> None:
    decide("add", "ask", "Update the packages?")
    assert decide("check", make_round(kit / "shop" / "2026-01-01-search", "Search"))[0] == 0
    page = browser.new_context(viewport={"width": 1440, "height": 850}).new_page()
    said = []
    page.on("dialog", lambda d: (said.append(d.message), d.accept()))
    page.goto(cli.BASE_URL)
    page.get_by_role("button", name="Note").click()
    page.keyboard.type("Only the small ones")
    page.get_by_role("button", name="Yes", exact=True).click()
    page.get_by_role("link", name="Search").click()
    page.locator("article").first.wait_for()
    assert decide("wait", 1)[1] == "1 Update the packages?: Yes\n  note: Only the small ones\n" and not said
    page.context.close()


@pytest.mark.parametrize(
    ("change", "questions"),
    [
        ({"kind": "info", "body": "x" * 200, "recommend": ""}, 0),  # no suggestion
        ({"options": [{"name": "Needs changes"}, {"name": "Ship it"}]}, 0),
        ({"options": [{"name": "Ship on Monday"}, {"name": "Ship next week"}]}, 1),
        ({"options": [{"name": "Yes"}, {"name": "No"}]}, 1),
    ],
)
def test_ship_all_stands_only_where_a_ships_and_b_does_not(browser, kit, decide, change: dict, questions: int) -> None:
    signoff = make_round(kit / "shop" / "sign-off", "Shop sign-off", 3)
    spec = json.loads((signoff / "round.json").read_text())
    spec["blocks"][1] |= change
    (signoff / "round.json").write_text(json.dumps(spec))
    assert decide("check", signoff)[0] == 0
    page = browser.new_page()
    page.goto(cli.url_for(signoff))
    page.locator("#overview").wait_for()
    assert not page.locator("#ship").count()
    assert page.get_by_text("To answer (1)").count() == questions
    page.close()


def test_a_mac_sends_a_sign_off_and_goes_on_to_the_next_page(browser, kit: Path, decide) -> None:
    decide("check", make_round(kit / "shop" / "colours", "Colours", 1))
    signoff = make_round(kit / "shop" / "sign-off", "Shop sign-off", 3)
    decide("check", signoff)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.set_default_timeout(15000)
    page.goto(cli.BASE_URL)
    page.get_by_role("link", name="Shop sign-off").wait_for()
    page.keyboard.press("Enter")  # opens the first page
    page.locator("#list").get_by_text("1 more").wait_for()
    page.locator("#overview").get_by_role("button", name="Hold back").nth(1).click()
    page.keyboard.type("Too slow")
    assert page.locator("#ship").inner_text() == "Ship 2, hold 1 back"
    page.locator("article textarea").nth(1).fill("Too slow by far")
    assert page.locator("#overview textarea").nth(1).input_value() == "Too slow by far"  # one note, two fields
    page.locator("#overview textarea").nth(1).focus()
    page.evaluate("setLocal('notes', 2, 'From the phone')")  # what a newer note of another device does
    assert page.locator("#overview textarea").nth(1).input_value() == "From the phone"
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("Too slow by far")
    page.locator("#ship").click()
    page.get_by_text("You sent it").wait_for()
    sent = decide("wait", signoff)[1].splitlines()
    assert sent[1:3] == ["2 Q1: B – Needs changes", "  note: Too slow by far"] and "A – Ship it" in sent[0] + sent[3]
    page.locator("#review").get_by_role("link", name="Next: Colours").click()
    page.wait_for_url("**/r/shop/colours/")
    page.close()
