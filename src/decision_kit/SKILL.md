---
name: decide
description: Show the human a round of things to look at or decide – UI mocks, before/after screenshots, code diffs, data tables, plots, doc changes, multi-part questions – as one page they can review on a phone or desktop, then read back their picks and notes. Use whenever a decision needs a picture, a diff or a table, or has more than two parts.
---

# decide – rounds for the human

A **round** is one page with numbered **blocks**. Each block shows one thing to look at or one decision. The human picks an option per block (A–E) and can write a note per block. You read both back with `decide picks`.

Use a round when the human must see something to decide: a UI change, a refactor, eval results, a plot, a README rewrite. For a quick text-only question, ask in chat instead.

## Steps

1. **Create the round.** `decide new <project> <slug> [--commit <sha> --repo <checkout>]`. It prints the round folder. `project` and `slug` use lowercase letters, digits, `.`, `_`, `-`.
2. **Put the files into the folder.** Everything a block shows must be in the round folder:
   - `img`: a screenshot or plot (PNG, JPEG, WebP, SVG).
   - `src`: an HTML page – a UI mock or an interactive chart (Plotly, Vega). It renders at device size (`device`: phone 390×844, tablet 1180×820, desktop 1440×900).
   - `file`: a text file. `.md` renders as Markdown, `.csv`/`.tsv`/`.json` as a table, anything else as code.
   Take screenshots after the last code change. Copy text files as they are (for a diff: `git show <base>:path > before.py`).
3. **Write `round.json`** (spec below).
4. **Mark what matters.** Every visible change gets a `changed` mark. Use `look` for a spot the human must check and `critique` for a spot you are unsure about. Keep it to 6 marks per visual or fewer. On an image or mock, a mark is `x`/`y` in % of the picture. On a text file, a mark is `line` (1-based; a data row for tables).
5. **Run `decide check <folder>`.** Fix every `error` and every `warn` (a stale file warning means: take the shot again).
6. **Send the URL** that `decide check` prints, with one line on what the round holds. Then stop and wait for the human.
7. **Read the answer.** When the human says they are done, run `decide picks <folder>`. It prints each block's pick and note. If the human also replied in chat and the two disagree, the chat reply wins. Start your answer with one line that repeats what you understood.

`decide serve` must be running for the URL to work. If it is not, start it in the background (`decide serve`), or tell the human to.

## Rules

- One block is one decision or one thing to see. Put the most important block first.
- Every `pick` and `question` block has `recommend` (an option letter) and `why` (one sentence).
- At most 5 options per block (keys A–E). Give options plain names («Dropdown», not «A – Dropdown»): the page adds the letter.
- Refer to blocks and options by position in chat: «2» is block 2, «2B» is its option B.
- `compare` shows before/after. Two images or mocks show side by side. Two text files show as one diff: unified for code, redline for Markdown, cell diff for tables (rows matched by their first column).
- In a `compare` block, and in every block of a round whose title or folder contains «sign-off», the page shows `recommend` as a dashed suggestion. The human confirms all suggestions with one button. Set `recommend` there only when you would ship it.
- `info` bodies are trusted HTML. Keep them short; the page scrolls only vertically, so never put a sideways scroller in them.
- A mock can save data for you: a `POST` of JSON to `data/<name>.json` (relative to the page) lands in the round folder.

## Spec (`round.json`)

```json
{
  "title": "Checkout – retry logic", "project": "shop", "commit": "5e42e89", "repo": "/path/to/checkout",
  "blocks": [
    { "kind": "compare", "title": "fetch() retries", "question": "Ok to ship?",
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

- Round: `title`, `project`, `commit` (shown on every visual; may be empty), optional `repo` (a git checkout: `decide check` then warns about files older than `commit`).
- Block: `kind` (`pick` | `question` | `compare` | `info`), `title`, optional `question`, `device`, `recommend`, `why`.
  - `pick`: `options`, each with `name`, optional `desc`, and one of `img`/`src`/`file`.
  - `question`: `options` (`name`, `desc`), optional `visual`.
  - `compare`: `before` and `after` visuals (both text files, or both images/mocks), optional `options`.
  - `info`: `body` (HTML), optional `visual` and `options`.
- Visual: one of `img`/`src`/`file`, optional `label` (caption), `commit`, `marks`.
- Mark: `text`, `x`+`y` (images, mocks) or `line` (text files), optional `tag` (`changed` | `look` | `critique`), `tail` (`e`/`w`: force the badge to the right/left gutter).

## Commands

```
decide new <project> <slug> [--title T] [--commit C] [--repo PATH]
decide check <folder>       validate, print the URL
decide picks <folder>       the human's picks and notes
decide ls [project]         recent rounds with URLs
decide demo                 a tour round with every block type
decide serve                the page server (DECIDE_HOME, DECIDE_PORT, DECIDE_URL)
decide shoot <folder> --pr N --repo PATH --workflow W --artifact A --baseline-dir D
                            compare blocks from a PR's CI screenshot artifact, arrows auto-placed
```
