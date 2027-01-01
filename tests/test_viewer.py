"""Browser checks for the single-file viewer. All round requests stay in memory."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright

APP = Path(__file__).parents[1] / "src/decision_kit/web/app.html"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        with pw.chromium.launch() as chromium:
            yield chromium


def load(page, blocks, sizes=None, edit=None):
    """Serve synthetic mocks and capture any write without running a server. `edit` changes the page before it loads."""
    writes = []

    def respond(route):
        request = route.request
        path = urlsplit(request.url).path.split("/")[-1]
        if request.method != "GET":
            writes.append((path, request.post_data_json))
        elif not path:
            html = APP.read_text()
            return route.fulfill(body=edit(html) if edit else html, content_type="text/html")
        elif path == "round.json":
            return route.fulfill(json={"title": "Layouts", "blocks": blocks})
        elif path == "sizes":
            return route.fulfill(json=sizes or {})
        elif path == "state":
            answers = {"picks": {}, "notes": {"1": "Draft"}, "lost": {}, "changed": [], "suggested": {}}
            return route.fulfill(json={"rev": "", "sent": None, "signoff": False, **answers})
        elif path.endswith(".svg"):
            width, _, height = path[:-4].rpartition("x")  # «500.svg» is as wide as a phone, «1440x900.svg» is not
            svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{width or 390}" height="{height}"/>'
            return route.fulfill(body=svg, content_type="image/svg+xml")
        elif path.endswith(".html"):
            return route.fulfill(body="<p>Mock body</p><input>", content_type="text/html")
        return route.fulfill(json={})

    page.set_default_timeout(15000)
    page.route("**/*", respond)
    page.goto("https://viewer.invalid/r/test/layouts/")
    page.wait_for_selector("article")
    return writes


@pytest.mark.parametrize("touch", [False, True], ids=["desktop", "phone"])
def test_viewing_variants_keeps_the_frame_and_answer_separate(browser, touch):
    viewport = {"width": 390, "height": 844} if touch else {"width": 1280, "height": 900}
    page = browser.new_page(viewport=viewport, is_mobile=touch, has_touch=touch)
    options = [
        {"name": "Short", "img": "500.svg", "marks": [{"x": 10, "y": 10, "text": "Title"}]},
        {"name": "Input", "src": "input.html"},
        {"name": "Medium", "img": "700.svg"},
        {"name": "List", "src": "list.html"},
        {"name": "Tall", "img": "980.svg", "desc": "Extra rows", "marks": [{"x": 20, "y": 40, "text": "Total"}]},
    ]
    writes = load(page, [{"kind": "pick", "title": "List", "options": options}])
    viewer = page.locator("#viewer")

    def activate(button):
        button.tap() if touch else button.click()

    def frame(root):
        box = root.locator(".vis:visible").bounding_box()
        return box["x"], box["y"], box["width"], root.locator(".tabs").bounding_box()["y"]

    feed = page.locator("article")
    page.wait_for_function("[...document.querySelectorAll('article img')].every(i => i.naturalWidth)")
    feed.locator(".tabs").evaluate("el => el.scrollIntoView({ block: 'center' })")
    initial = frame(feed)
    activate(feed.get_by_role("button", name="View B"))
    assert frame(feed) == pytest.approx(initial, abs=1)
    if touch:
        activate(feed.locator(".shot:visible"))
    else:
        page.keyboard.press("f")
    assert viewer.locator(".tabs [aria-pressed=true]").inner_text() == "B"
    mock = viewer.frame_locator("iframe").first
    page.wait_for_function("[...viewer.querySelectorAll('img')].every(i => i.naturalWidth)")
    page.evaluate("new Promise(requestAnimationFrame)")  # the frame takes its final size when the pictures are there
    enlarged = frame(viewer)
    field = mock.locator("input")
    field.fill("proo")
    field.press("f")
    assert field.input_value() == "proof"
    activate(viewer.get_by_role("button", name="View E"))
    assert frame(viewer) == pytest.approx(enlarged, abs=1)
    if touch:  # the picture has the whole screen until he asks for the text
        assert not viewer.get_by_text("Extra rows").is_visible()
        viewer.get_by_role("button", name="Text").tap()
    assert viewer.get_by_text("Extra rows").is_visible()
    assert viewer.locator(".mark text:visible").text_content() == "2"
    page.keyboard.press("m")
    assert viewer.locator(".mark.on text:visible").text_content() == "2"
    page.keyboard.press("f")
    assert viewer.locator(".tabs [aria-pressed=true]").inner_text() == "A"
    assert not viewer.locator(".vis.dim:visible").count()
    page.keyboard.press("f")
    assert field.input_value() == "proof"
    mock.get_by_text("Mock body").click()
    page.keyboard.press("f")
    assert viewer.locator(".tabs [aria-pressed=true]").inner_text() == "C"
    assert not writes
    page.keyboard.press("b")
    assert viewer.locator(".choice").nth(1).get_attribute("aria-pressed") == "true"
    page.keyboard.press("Escape")
    viewer.wait_for(state="hidden")
    assert feed.locator("textarea").input_value() == "Draft"
    assert feed.locator(".tabs [aria-pressed=true]").inner_text() == "C"
    page.evaluate("saving")
    assert writes == [("picks", {"set": {"1": "B"}, "was": {"1": None}})]
    feed.locator("textarea").fill("")
    page.keyboard.type("feedback")
    activate(feed.locator(".shot:visible"))
    page.keyboard.press("f")
    page.evaluate("flushNote(); saving")
    assert writes[1:] == [("notes", {"set": {"1": "feedback"}, "was": {"1": "Draft"}})]
    page.close()


def test_flip_keeps_before_after_and_skips_mixed_picks(browser):
    page = browser.new_page()
    image = {"name": "Shot", "img": "500.svg"}
    blocks = [
        {"kind": "compare", "title": "Pair", "before": image, "after": {"img": "900.svg"}},
        {"kind": "pick", "title": "Mixed", "options": [image, {"name": "Text", "file": "example.txt"}]},
    ]
    writes = load(page, blocks)
    for side in ("After", "Before"):
        page.keyboard.press("f")
        assert page.locator("#viewer .tabs [aria-pressed=true]").inner_text() == side
    page.keyboard.press("ArrowDown")
    page.wait_for_selector(".cards .txt")
    page.keyboard.press("f")  # the one picture of a mixed block opens too, without a switch
    assert page.locator("#viewer").is_visible() and not page.locator("#viewer .tabs").count()
    assert not writes
    page.close()


def test_arrows_move_between_blocks_and_between_sides(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    marks = [{"x": 10, "y": 10, "text": "Title"}, {"x": 20, "y": 40, "text": "Total"}]
    options = [
        {"name": name, "img": "1800.svg", "marks": marks if name == "One" else []} for name in ("One", "Two", "Three")
    ]
    image = {"img": "1800.svg"}
    blocks = [
        {"kind": "pick", "title": "List", "options": options},
        {"kind": "compare", "title": "Pair", "before": image, "after": image},
        {"kind": "question", "title": "Ship", "question": "Ok?", "options": [{"name": "Yes"}, {"name": "No"}]},
    ]
    writes = load(page, blocks)
    shown = page.locator("article").first.locator(".tabs [aria-pressed=true]")
    opened = page.locator("#viewer .tabs [aria-pressed=true]")

    def press(key, times=1):
        for _ in range(times):
            page.keyboard.press(key)

    # Left and right switch the variant in the feed and stop at both ends. Marks step with M.
    press("ArrowRight")
    assert (shown.inner_text(), page.evaluate("activeBlock()")) == ("B", 0)
    press("ArrowRight", 5)
    assert shown.inner_text() == "C"
    press("ArrowLeft", 5)
    assert shown.inner_text() == "A"
    for key, mark in (("m", "1"), ("m", "2"), ("Shift+M", "1")):
        press(key)
        assert page.locator("article .mark.on").first.get_attribute("data-n") == mark

    # Up and down move one block and put its top on the screen, however tall the block is.
    press("ArrowDown")
    page.wait_for_function("activeBlock() === 1")
    assert 0 <= page.locator("article").nth(1).bounding_box()["y"] < 200

    # Side by side needs no switch, so the arrow opens the image. Then it moves between the two.
    press("ArrowLeft")
    assert opened.inner_text() == "Before"
    press("ArrowRight", 2)
    assert opened.inner_text() == "After"
    press("ArrowUp")
    assert opened.inner_text() == "A"
    press("ArrowDown", 2)
    page.locator("#viewer").wait_for(state="hidden")
    page.wait_for_function("activeBlock() === 2")

    # A block without images has no sides. No arrow ever records an answer.
    press("ArrowRight")
    assert page.evaluate("activeBlock()") == 2
    assert not writes
    page.close()


def test_wide_pairs_use_the_window_and_pins_stay_on_their_picture(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    spots = [(1, 1), *((x, 50) for x in range(50, 56)), (99, 99)]
    crowd = [{"x": x, "y": y, "text": f"Mark {x} {y}"} for x, y in spots]
    pair = {
        "kind": "compare",
        "title": "Pair",
        "before": {"img": "250.svg", "commit": "a" * 40},
        "after": {"img": "250.svg", "label": "After · main", "marks": crowd},
    }
    load(page, [pair | {"device": "desktop"}, pair | {"device": "phone"}])
    page.keyboard.press("l")  # without the list at the left
    page.wait_for_function("document.querySelectorAll('.cmp')[1].querySelectorAll('.mark text').length === 8")
    wide, phone = page.locator("article").all()
    assert wide.locator(".vis").first.bounding_box()["width"] > 500
    assert phone.locator(".vis").first.bounding_box()["width"] < 400
    assert wide.locator(".side .stamp").inner_text() == "a" * 7

    # The picture shows numbers only. A pin head may stand above or below the picture, and none hides another one.
    assert wide.locator(".mark text").all_text_contents() == list("12345678")
    picture = wide.locator(".vis").nth(1).bounding_box()
    heads = [c.bounding_box() for c in wide.locator(".mark circle").all()]
    for i, head in enumerate(heads):
        assert picture["x"] - 2 <= head["x"] and head["x"] + head["width"] <= picture["x"] + picture["width"] + 2
        assert picture["y"] - 25 <= head["y"] and head["y"] + head["height"] <= picture["y"] + picture["height"] + 25
        assert all(abs(head["x"] - o["x"]) + abs(head["y"] - o["y"]) > head["width"] * 0.8 for o in heads[:i])

    # Enlarged, the pins still have their texts next to the picture, for the visible side only.
    page.keyboard.press("f")
    assert page.locator("#viewer").get_by_text("Mark 50 50").is_visible()
    page.keyboard.press("f")
    assert not page.locator("#viewer").get_by_text("Mark 50 50").is_visible()
    page.close()


def test_the_answers_of_every_kind_of_block_stand_at_the_left_under_the_text(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    ask = {"kind": "question", "title": "Ship", "question": "Why? " * 60, "options": [{"name": "Yes"}, {"name": "No"}]}
    picture = {"img": "250.svg"}
    pair = ask | {"kind": "compare", "device": "desktop", "before": picture, "after": picture}
    load(page, [ask, ask | {"device": "desktop", "visual": picture}, pair], {"250.svg": [390, 250]})
    places = set()
    for block in page.locator("article").all():
        text, choices = block.locator(".q").bounding_box(), block.locator(".choices").bounding_box()
        assert choices["y"] >= text["y"] + text["height"]
        places.add((choices["x"], choices["width"]))
    assert len(places) == 1
    assert page.locator(".q").first.bounding_box()["width"] > 550  # text alone takes the free space
    before, after = (v.bounding_box() for v in page.locator("article").nth(2).locator(".vis").all())
    assert before["y"] == after["y"]
    page.close()


def test_screens_that_would_get_too_small_side_by_side_zoom_to_the_change_or_show_one(browser):
    page = browser.new_page(viewport={"width": 1470, "height": 836})
    shot = {"img": "1440x900.svg"}
    pair = {"kind": "compare", "title": "Pair", "device": "desktop", "before": shot, "after": shot}
    marked = pair | {"after": shot | {"marks": [{"x": 90, "y": 80, "text": "New button"}]}}
    load(page, [marked, pair], {"1440x900.svg": [1440, 900]})
    page.wait_for_function("[...document.querySelectorAll('article img')].every(i => i.naturalWidth)")
    zoomed, single = page.locator("article").all()
    assert zoomed.locator(".vis").first.bounding_box()["width"] == 1440  # real size, cut to the change
    for box, spot in zip(zoomed.locator(".zoom").all(), zoomed.locator(".vis").all(), strict=True):
        cut, whole = box.bounding_box(), spot.bounding_box()
        x, y = whole["x"] + 0.9 * whole["width"], whole["y"] + 0.8 * whole["height"]
        assert cut["x"] < x < cut["x"] + cut["width"] and cut["y"] < y < cut["y"] + cut["height"]
    assert single.locator(".vis:visible").count() == 1
    single.get_by_role("button", name="Before", exact=True).click()
    assert single.locator(".cmp").get_attribute("data-side") == "0"
    page.set_viewport_size({"width": 3440, "height": 1310})  # room for both at a readable size
    for block in (zoomed, single):
        before, after = (v.bounding_box() for v in block.locator(".vis").all())
        assert before["y"] == after["y"] and before["width"] > 860
    page.set_viewport_size({"width": 3440, "height": 600})  # wide enough, but too low
    page.wait_for_function("document.querySelector('.cmp').matches('.zoomed')")
    assert zoomed.locator(".vis").first.bounding_box()["width"] == 1440
    page.close()


def test_a_very_wide_window_shows_every_picture_of_a_question_at_once(browser):
    page = browser.new_page(viewport={"width": 3440, "height": 1310})
    visuals = [{"img": "1180x820.svg", "label": name} for name in ("Now", "After the tap")]
    load(page, [{"kind": "question", "title": "Sign", "device": "tablet", "visuals": visuals}])
    assert page.locator("article .vis:visible").count() == 2 and not page.locator("article .tabs").is_visible()
    page.set_viewport_size({"width": 1470, "height": 836})
    assert page.locator("article .vis:visible").count() == 1 and page.locator("article .tabs").is_visible()
    page.close()


def test_a_note_alone_can_be_sent_until_it_is_cleared(browser):
    page = browser.new_page()
    load(page, [{"kind": "info", "title": "News", "body": "<p>Text</p>"}])  # it has a note
    send, note = page.locator(".bar .review"), page.locator("article textarea")
    assert send.is_enabled()
    note.fill("")
    assert send.is_disabled()
    note.fill("Good")
    assert send.is_enabled()
    page.close()


def test_a_phone_answers_from_the_bar_at_the_bottom(browser):
    page = browser.new_page(viewport={"width": 393, "height": 745}, is_mobile=True, has_touch=True)
    ask = {
        "kind": "question",
        "title": "Ship",
        "visual": {"img": "1800.svg"},
        "options": [{"name": "Yes"}, {"name": "No"}],
    }
    writes = load(page, [ask] * 3)
    bar = page.locator("#thumb")
    page.evaluate("go(1)")
    page.wait_for_function("activeBlock() === 1")
    bar.get_by_role("button", name="B · No").tap()
    page.evaluate("saving")
    assert writes == [("picks", {"set": {"2": "B"}, "was": {"2": None}})]
    assert bar.locator("[aria-pressed=true]").inner_text() == "B · No"
    bar.get_by_role("button", name="Next").tap()
    page.wait_for_function("activeBlock() === 2")
    assert bar.locator("[aria-pressed=true]").count() == 0  # the bar has the answers of the next question now
    page.close()


def test_a_wide_picture_grows_beside_its_text_and_thin_strips_stack(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    single = {"kind": "question", "title": "Desk", "device": "desktop", "visual": {"img": "250.svg"}}
    strips = {
        "kind": "compare",
        "title": "Bar",
        "device": "desktop",
        "before": {"img": "40.svg"},
        "after": {"img": "40.svg"},
    }
    load(page, [single, strips], {"250.svg": [390, 250], "40.svg": [390, 40]})
    page.keyboard.press("l")  # without the list at the left
    page.wait_for_function("document.querySelector('main img').complete")
    text, picture = page.locator(".copy").first.bounding_box(), page.locator(".vis").first.bounding_box()
    assert picture["width"] > 1000 and picture["x"] > text["x"] + text["width"]
    before, after = (v.bounding_box() for v in page.locator("article").nth(1).locator(".vis").all())
    assert before["width"] > 1000 and after["x"] == before["x"] and after["y"] > before["y"] + before["height"]
    page.close()


def test_a_question_flips_through_its_pictures_without_an_answer(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    visuals = [
        {"img": "800.svg", "label": "iPad"},
        {"src": "mock.html", "label": "Mock"},
        {"img": "250.svg", "label": "Mac", "marks": [{"x": 9, "y": 9, "text": "Cut off"}]},
    ]
    options = [{"name": "Do"}, {"name": "Skip"}]
    question = {"kind": "question", "title": "Words break", "device": "desktop"}
    writes = load(page, [question | {"visuals": visuals, "options": options}])
    feed = page.locator("article")
    assert feed.locator(".tabs button").all_inner_texts() == ["iPad", "Mock", "Mac"]
    page.keyboard.press("ArrowRight")
    # The upright picture shrinks neither the desktop mock nor the wide picture.
    assert feed.locator(".vis:visible").bounding_box()["width"] > 550
    page.keyboard.press("ArrowRight")
    assert feed.locator("figcaption:visible").inner_text().startswith("3 · Mac")
    assert feed.get_by_text("Cut off").is_visible()
    picture, pin = feed.locator(".vis:visible").bounding_box(), feed.locator(".mark circle:visible").bounding_box()
    assert picture["x"] <= pin["x"] and picture["y"] <= pin["y"]
    assert feed.locator(".vis:visible").bounding_box()["width"] > 550
    page.keyboard.press("f")
    assert page.locator("#viewer .tabs [aria-pressed=true]").inner_text() == "Mac"
    assert not writes
    page.keyboard.press("b")
    page.evaluate("saving")
    assert writes == [("picks", {"set": {"1": "B"}, "was": {"1": None}})]
    page.close()


def test_a_question_with_pictures_names_its_answers_on_a_phone(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    names = ["Do", "Skip", "Mock first", "Later"]
    visuals = [{"img": "1800.svg", "marks": [{"x": 50 + n, "y": 50, "text": f"Mark {n}"} for n in range(6)]}] * 2
    pair = {"kind": "compare", "title": "Pair", "before": visuals[0], "after": visuals[0]}
    question = {"kind": "question", "title": "Shots", "visuals": visuals, "options": [{"name": n} for n in names]}
    load(page, [question, pair])
    page.locator("article .shot, article .side button").first.tap()
    for button, name in zip(page.locator("#viewer .choice").all(), names, strict=True):
        box = button.locator("b span").bounding_box()
        assert name in button.inner_text() and box["width"] > 10
    page.keyboard.press("Escape")

    # Six pins on a long, narrow picture still find a place each.
    heads = [c.bounding_box() for c in page.locator("article").nth(1).locator(".mark circle:visible").all()]
    assert len({(round(h["x"]), round(h["y"])) for h in heads}) == 6
    page.close()


def test_pictures_keep_their_place_and_load_when_they_come_near(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    pair = {"kind": "compare", "title": "Pair", "before": {"img": "700.svg"}, "after": {"img": "800.svg"}}
    far = pair | {"before": {"img": "701.svg"}, "after": {"img": "801.svg"}}
    asked, waiting = [], []
    page.on("request", lambda r: asked.append(r.url.split("/")[-1]))
    load(page, [pair] * 8 + [far], {f"{h}.svg": [390, h] for h in (700, 701, 800, 801)})
    height = page.evaluate("document.documentElement.scrollHeight")
    page.wait_for_function("document.querySelector('main img').naturalWidth")
    assert not {"701.svg", "801.svg"} & set(asked)

    # The hidden Before loads although After is still on its way.
    page.route("**/801.svg", lambda route: waiting.append(route))
    page.evaluate("document.querySelectorAll('article')[8].scrollIntoView()")
    page.wait_for_function("document.querySelectorAll('article')[8].querySelector('img').naturalWidth")
    assert waiting and page.evaluate("document.documentElement.scrollHeight") == height
    waiting[0].abort()

    # The keys act on the block that fills the screen, also while the end of the one above is still visible.
    page.evaluate("scrollTo(0, document.querySelectorAll('article')[3].getBoundingClientRect().top + scrollY - 200)")
    page.wait_for_function("activeBlock() === 3")
    page.close()


def test_keys_act_on_a_short_block_at_the_top_and_not_on_the_next_one(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 1200})
    short = {"kind": "question", "title": "Ship", "options": [{"name": "Yes"}]}
    load(page, [short] * 12)
    assert page.locator("article").nth(4).bounding_box()["height"] < 300
    for y in (4, 10):  # a few pixels before and after the exact place
        page.evaluate(
            "y => scrollTo(0, document.querySelectorAll('article')[4].offsetTop - nav.offsetHeight - 7 + y)", y
        )
        page.wait_for_function("activeBlock() === 4")
    page.close()


def test_a_resize_keeps_the_target_of_a_jump_active(browser):
    page = browser.new_page(viewport={"width": 800, "height": 900})
    load(page, [{"kind": "question", "title": "Ship", "question": "Why? " * 150, "options": [{"name": "Yes"}]}] * 4)
    for n in (2, 3):
        page.keyboard.press("ArrowDown")
        page.wait_for_function(f"activeBlock() === {n - 1}")
    page.set_viewport_size({"width": 1280, "height": 900})
    page.evaluate("new Promise(done => setTimeout(done, 200))")  # a late scroll event must not change it either
    assert page.evaluate("activeBlock()") == 2
    page.close()


def test_the_browser_bar_of_a_phone_does_not_move_the_page(browser):
    """The bar shrinks the window when the reader scrolls up. svh is the height with the bar, so it stays 664 px."""
    page = browser.new_page(viewport={"width": 390, "height": 745}, is_mobile=True, has_touch=True)
    pair = {"kind": "compare", "title": "Pair", "before": {"img": "844.svg"}, "after": {"img": "844.svg"}}
    shot = {"kind": "question", "title": "Shot", "visual": {"img": "844.svg"}, "options": [{"name": "Yes"}]}
    mock = {
        "kind": "pick",
        "title": "Mock",
        "options": [{"name": "One", "img": "844.svg"}, {"name": "Two", "src": "b.html"}],
    }
    # Safari does not hold the page in place when something above it changes its height.
    safari = "<style>* { overflow-anchor: none }</style></head>"

    def edit(html):
        return html.replace("100svh", "664px").replace("</head>", safari, 1)

    load(page, [pair, shot, mock] * 3, {"844.svg": [390, 844]}, edit)
    top = "document.querySelectorAll('article')[7].getBoundingClientRect().top"
    page.evaluate("document.querySelectorAll('article')[7].scrollIntoView()")
    page.wait_for_function("document.querySelectorAll('article')[7].querySelector('img').naturalWidth")
    before = page.evaluate(top)
    page.set_viewport_size({"width": 390, "height": 664})
    page.evaluate("new Promise(done => setTimeout(done, 200))")
    assert abs(page.evaluate(top) - before) < 1
    page.close()


def test_a_swipe_on_a_picture_shows_the_other_side_of_the_same_block(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    pair = {"kind": "compare", "title": "Pair", "before": {"img": "700.svg"}, "after": {"img": "701.svg"}}
    load(page, [pair, pair | {"title": "Next"}])
    client = page.context.new_cdp_session(page)
    pair = page.locator("article").first.locator(".cmp")

    def swipe(start, end):
        for kind, points in (("touchStart", [{"x": start, "y": 400}]), ("touchEnd", [])):
            client.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
            if points:
                client.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": end, "y": 404}]})

    top = page.evaluate("scrollY")
    swipe(300, 120)
    assert pair.get_attribute("data-side") == "0" and page.evaluate("scrollY") == top
    swipe(200, 180)  # too short: a tap that moved a little
    assert pair.get_attribute("data-side") == "0"
    swipe(300, 120)
    assert pair.get_attribute("data-side") == "1"
    page.close()


def test_what_explains_an_answer_opens_below_it(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    options = [{"name": "Ship it"}, {"name": "Needs changes"}]
    details = [{"label": "Proof", "body": "<p>Ran on a phone.</p>"}]
    load(
        page, [{"kind": "question", "title": "Login", "body": "<p>Steps.</p>", "options": options, "details": details}]
    )
    assert not page.get_by_text("Steps.").is_visible() and not page.get_by_text("Ran on a phone.").is_visible()
    page.get_by_text("Proof").tap()
    assert page.get_by_text("Ran on a phone.").is_visible()
    choice, proof = (
        page.locator(s).bounding_box()["y"] for s in ("article .choice >> nth=0", "details.extra >> nth=1")
    )
    assert choice < proof
    page.close()


@pytest.mark.parametrize("width", [820, 1470])
def test_open_details_never_lie_under_the_answers(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 700})
    details = [{"label": "List", "body": "<p>One line</p>" * 60}]
    options = [{"name": "Yes"}, {"name": "No"}]
    load(page, [{"kind": "question", "title": "Complete?", "why": "Because", "options": options, "details": details}])
    page.locator("details.extra summary").click()
    for y in (0, 300, 900):
        gap = page.evaluate(
            """y => { scrollTo(0, y); const box = s => document.querySelector(s).getBoundingClientRect();
            return box('.extras').top - box('.actions').bottom; }""",
            y,
        )
        assert gap >= 0


def test_an_answer_does_not_move_the_page(browser):
    page = browser.new_page(viewport={"width": 393, "height": 745}, is_mobile=True, has_touch=True)
    options = [{"name": "Yes"}, {"name": "No"}]
    writes = load(page, [{"kind": "question", "title": f"Question {n}", "options": options} for n in range(6)])
    page.evaluate("scrollTo(0, 40)")
    page.locator("article").nth(1).locator(".choice").first.tap()
    page.wait_for_timeout(700)  # longer than a delayed jump would take
    assert page.evaluate("scrollY") == 40
    assert writes[0][1]["set"] == {"2": "A"}


def test_the_phone_switch_stays_put_when_the_pictures_differ_in_height(browser):
    page = browser.new_page(viewport={"width": 393, "height": 745}, is_mobile=True, has_touch=True)
    load(page, [{"kind": "compare", "title": "Form", "before": {"img": "120.svg"}, "after": {"img": "844.svg"}}])
    page.wait_for_function("[...document.querySelectorAll('article .vis img')].every(i => i.naturalWidth)")
    tabs = page.locator("article .tabs")
    tops = []
    for side in ("Before", "After"):
        tabs.get_by_role("button", name=side).tap()
        tops.append(tabs.bounding_box()["y"])
    assert tops[0] == tops[1] < page.locator("article .vis:visible").first.bounding_box()["y"]
