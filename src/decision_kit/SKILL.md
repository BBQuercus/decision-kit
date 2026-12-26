---
name: decide
description: Show the human a round of things to look at or decide – UI mocks, before/after screenshots, code diffs, data tables, plots, doc changes, multi-part questions – as one page they can review on a phone or desktop, then wait for them to tap Send and read back their picks and notes. Use whenever a decision needs a picture, a diff or a table, or has more than two parts.
---

# decide – rounds for the human

A **round** is one page with numbered **blocks**. Each block shows one thing to look at or one decision. The human picks an option per block (A–E), can write a note per block, and taps **Send** when done. `decide wait` returns at that moment with the picks and notes.

The home page of the kit is **«For you»**: one list of everything that waits for the human, from all agents. A round is on it from `decide check` (or `decide wait`) until Send. Each line has a number that never changes, so you can say «7» in chat.

Use a round when the human must see something to decide: a UI change, a refactor, eval results, a plot, a README rewrite. For a small text-only question or a task by hand, use `decide add` (below) or ask in chat.

## Steps

1. **Create the round.** `decide new <project> <slug> [--commit <sha> --repo <checkout>]`. It prints the round folder. `project` and `slug` use lowercase letters, digits, `.`, `_`, `-`.
2. **Put the files into the folder.** Everything a block shows must be in the round folder:
   - `img`: a screenshot or plot (PNG, JPEG, WebP, SVG).
   - `src`: an HTML page – a UI mock or an interactive chart (Plotly, Vega). It renders at device size (`device`: phone 390×844, tablet 1180×820, desktop 1440×900).
   - `file`: a text file. `.md` renders as Markdown, `.csv`/`.tsv`/`.json` as a table, anything else as code.
   One image shows one screen. For several screens of one finding use `visuals`; never join them into one wide image.
   Take before and after with the same data and in a working state (no missing map tiles or API-key errors), so only the change differs. `check` refuses two identical pictures with a `changed` mark. If less than 0.5 % of the picture changed, crop both to that spot.
   Take screenshots after the last code change. Copy text files as they are (for a diff: `git show <base>:path > before.py`).
3. **Write `round.json`** (spec below).
4. **Mark what matters.** Every visible change gets a `changed` mark. Use `look` for a spot the human must check and `critique` for a spot you are unsure about. Keep it to 6 marks per visual or fewer, and say what changed («Sorted by last name», not «Order»). On an image or mock, a mark is `x`/`y` in % of the picture. On a text file, a mark is `line` (1-based; a data row for tables).
5. **Run `decide check <folder>`.** Fix every `error` and every `warn` (a stale file warning means: take the shot again). After a change to a round you already sent, run it again: the new version waits for a new Send. If the human sent an answer that no agent has read, `check` prints it and stops, so act on it first.
6. **Send the URL** that `decide check` prints, with one line on what the round holds. The round is now also on «For you», with a link to your chat if `DECIDE_THREAD` holds its URL.
7. **Wait for Send.** Run `decide wait <folder>`. It blocks until the human taps Send, then prints each block's pick and note. If your harness can run a command in the background and wake you when it exits, do that and end your turn; otherwise run it in the foreground. Never ask the human to tell you they are done. The page tells the human whether somebody listens, so keep it running: on a timeout (exit 3; your harness may also stop it), run it again. If the human answers in chat first, stop the wait and use their reply.
8. **Act on the answer.** Start with one line that repeats what you understood. If a chat reply and the page disagree, the chat reply wins. `decide wait` prints the answer as it was when the human tapped Send; `decide picks <folder>` prints the latest picks and notes at any time.
9. **Say how it goes on.** `decide progress <folder> "Going live now"` adds a step under «Sent ✓»; the last one ends with `--done` (`decide progress <folder> "Live and checked" --done`). If the answer came in chat, take the round off the list: `decide close <folder> --why "answered in chat"`.

## One sign-off page for several updates

Several agents often finish updates of one app on the same day. Do not make a round for each one. Write the block of your update as a JSON file, with its pictures beside it, and run `decide put <project> <block.json> --name "<app>"`. It joins the open sign-off page of the project, or starts one. The block needs `title`, `commit` (the full head that ships), `question` and `why`; `Ship it` / `Needs changes` and `"recommend": "A"` are filled in. A second `put` with the same title replaces the block. The human ships all updates with one tap, or holds one back. Then run `decide wait` on the folder of that page: every agent that waits gets the full answer, and acts on its own block. After Send, the next `put` starts a new page.

Do not add a last «Sign-off» block when each update has its own «Ship it»: the two answers can contradict each other.

## Small questions and tasks

```
decide add ask "Update the packages?" --detail "Three are a year old." --recommend Yes     → 14
decide add todo "Charge the iPad" --where "At the station" --minutes 5 --by 2026-12-31     → 15
decide add others "Apple reviews the app"                                                  → 16
decide wait 14                 prints the answer and the note, when the human taps one
decide close 16 --why "approved"
decide ls --open               everything that waits, with numbers
```

`ask` takes other answers with `--option A --option B`. `--urgent` puts a line first: only for something that is broken or loses data.

`decide serve` must be running for the URL to work. If it is not, start it in the background (`decide serve`), or tell the human to.

## Rules

- One block is one decision or one thing to see. Put the most important block first.
- Keep the feed short. Put section context in the next block’s `question`. `decide check` warns about an `info` block with no visual, no options and almost no text.
- Write titles, questions and options for a reader who saw no code and no report: say what a user of the product notices. `decide check` warns about a file with a line number or a finding id there; show code in a `file` visual.
- Every `pick` and `question` block has `recommend` (an option letter) and `why` (one sentence).
- **Answers first.** Title, question, reason and options together have at most 120 words. Proof, cases and background go into `details`: they stand below the answers and open with a tap.
- At most 5 options per block (keys A–E). Give options plain names («Dropdown», not «A – Dropdown»): the page adds the letter.
- Refer to blocks and options by position in chat: «2» is block 2, «2B» is its option B.
- If every `pick` option has an `img` or `src`, **View** switches variants in one frame. Press F to enlarge and cycle through them. A–E still pick an answer. Use each option’s `desc` and marks to explain the difference.
- On a phone, `compare` starts with After. Desktop shows both images side by side, and two thin strips (more than 4:1, such as a toolbar) one above the other. If the images would get too small, the page zooms both to the first mark, so put the most important mark first. The answers of every block stand at the left, under its text. `tablet` and `desktop` pictures take the rest of the window, so set `device`. Tap an image to fit it above the controls. A swipe on the picture, or F, shows the other side. N goes to the next open decision, G finds another round. Hover or hold to hide the marks. The picture carries only numbered pins; the mark texts are in the list below.
- Two text files show one diff. Code uses a unified diff, Markdown uses a redline, and tables match rows by their first column.
- In a `compare` block, and in every block of a round whose title or folder contains «sign-off», the page shows `recommend` as a dashed suggestion, and Send makes it the answer. A sign-off round with three or more decisions starts with a card per update, zoomed to its first mark, and a «Ship all» button. Send goes out at once, without a second check. Set `recommend` there only when you would ship it.
- `question`, `why` and option `desc` are plain text with a few inline tags allowed: `<b>`, `<i>`, `<em>`, `<strong>`, `<code>`, `<br>`. Other tags show as text. Write a commit as 7 characters; the full ID belongs in the block’s `commit`.
- `info` bodies are trusted HTML. Keep them short; the page scrolls only vertically, so never put a sideways scroller in them.
- A mock can save data for you: a `POST` of JSON to `data/<name>.json` (relative to the page) lands in the round folder. Only the round's own pages may write.

## Spec (`round.json`)

```json
{
  "title": "Checkout – retry logic", "project": "shop", "commit": "5e42e89", "repo": "/path/to/checkout",
  "blocks": [
    { "kind": "compare", "title": "fetch() retries", "pr": "shop #12", "risk": "none", "question": "Ok to ship?",
      "recommend": "A", "why": "A hanging API now costs 15 s, not 5 min.",
      "before": { "file": "client_before.py", "label": "main" },
      "after": { "file": "client_after.py", "label": "PR head",
                 "marks": [{ "line": 14, "text": "Retries are a parameter now" }] },
      "options": [{ "name": "Ship it" }, { "name": "Needs changes" }] },
    { "kind": "pick", "title": "Add-task button", "question": "Which variant?", "device": "phone",
      "recommend": "B", "why": "The list stays visible.",
      "options": [
        { "name": "Floating button", "src": "a.html" },
        { "name": "Inline field", "src": "b.html", "marks": [{ "x": 40, "y": 8, "text": "Always visible" }] } ] },
    { "kind": "question", "title": "LR schedule", "question": "Which one for the next run?", "device": "desktop",
      "recommend": "A", "why": "Lower loss after epoch 20.",
      "visual": { "img": "loss.svg", "marks": [{ "x": 45, "y": 58, "tag": "look", "text": "Plateau" }] },
      "options": [{ "name": "Cosine" }, { "name": "Step decay" }] },
    { "kind": "info", "title": "Done since last round", "body": "<p>…</p>" }
  ]
}
```

- Round: `title`, `project`, `commit` (default head, can be empty), optional `repo` (a git checkout where `decide check` checks file dates against `commit`).
- On a PR block, set `pr` to a label such as `"shop #12"`. Set `risk` to `"risk"`, `"none"` or `"unknown"`. Describe any risk in the question or body. The page shows only `"risk"`.
- For several PRs, set each block’s `commit` to its head SHA. Otherwise the page uses `after.commit`, then `visual.commit`, then the round commit. Answers belong to the block title and the option name, so you may add or move blocks. Keep both texts while the question is the same, and change the title when it is a new question. Two blocks cannot share a title. When the head changes, «Changed since review» asks the human to pick again. Older picks without a recorded head stay valid.
- Optional on the round: `minutes` (how long the human needs, if the guess from the number of words is wrong) and `urgent`.
- Block: `kind` (`pick` | `question` | `compare` | `info`), `title`, optional `question`, `device`, `recommend`, `why`, `details`.
  - `details`: a list of `{"label": "Proof", "body": "<p>…</p>"}` (trusted HTML), or `file` in place of `body`. On a block with options, `body` opens with a tap too.
  - `pick`: `options`, each with `name`, optional `desc`, and one of `img`/`src`/`file`.
  - `question`: `options` (`name`, `desc`), optional `visual`, or `visuals`: 2–4 images or mocks, each with a short `label`, which names it in the switch.
  - `compare`: `before` and `after` visuals (both text files, or both images/mocks), optional `options`.
  - `info`: `body` (HTML), optional `visual` or `visuals`, and `options`.
- Visual: one of `img`/`src`/`file`, optional `label` (caption), `commit`, `marks`.
- Mark: `text`, `x`+`y` (images, mocks) or `line` (text files), optional `tag` (`changed` | `look` | `critique`).

## Commands

```
decide new <project> <slug> [--title T] [--commit C] [--repo PATH]
decide check <folder>       validate, print the URL
decide wait <folder>        block until the human taps Send, then print picks and notes
decide picks <folder>       the human's picks and notes, now
decide progress <folder> "text" [--done]    a step under «Sent ✓»
decide put <project> <block.json> [--name N]    add an update to the sign-off page of the project
decide add ask|todo|others "text" [...]     a line on «For you»
decide close <folder|number> [--why W]      take it off the list
decide ls [project] [--open]    recent rounds with URLs, or everything that waits
decide demo                 a tour round with every block type
decide serve                the page server (DECIDE_HOME, DECIDE_PORT, DECIDE_URL, DECIDE_THREAD)
decide shoot <folder> --pr N --repo PATH --workflow W --artifact A --baseline-dir D
                            compare blocks from a PR's CI screenshot artifact, arrows auto-placed
```
