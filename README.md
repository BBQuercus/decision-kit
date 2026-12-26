# decision-kit

Your coding agent made three UI variants, a refactor, a new eval run and a README rewrite. Now it needs you to look and decide.

`decide` gives the agent one page format for that. The agent builds a **round** – screenshots, HTML mocks, code diffs, data tables, plots, doc changes – with arrows on what changed and a recommendation per block. You go through it on your phone or desktop, pick A–E, add a note where you want and tap **Send**. The agent was waiting for that and goes on – no «I'm done» in chat.

Everything that waits for you, from all your agents, is on one list: **For you**. It is the home page, with a picture of each round on a wide screen. After Send, the page says whether the agent has read your answer, what it does now, and which round is next.

Works with any agent that can run a shell: Claude Code, Codex, Cursor, Aider, your own. Python standard library only, no build step.

<p>
<img src="docs/for-you-phone.png" width="250" alt="The «For you» list on a phone: a question with Yes and No, a round, a task with a box to tick">
<img src="docs/code-diff-phone.png" width="250" alt="A code diff block on a phone: unified diff with numbered arrows on changed lines">
<img src="docs/markdown-redline-phone.png" width="250" alt="A README change on a phone: rendered Markdown with deleted and inserted words">
</p>
<img src="docs/table-diff-desktop.png" alt="A round on desktop, with its questions at the left: an eval-results table where changed cells show the old value struck through">

## What it shows

| You want to decide on | The agent puts in the round | You see |
| --- | --- | --- |
| UI variants | HTML mocks (`src`) or screenshots (`img`) | one frame with A–E buttons to switch variants |
| A UI change | before/after screenshots (`img`) | both shots with numbered arrows on every change |
| Backend code | two versions of a file (`file`) | a unified diff, arrows on lines, unchanged runs folded |
| Eval results, data | two CSV/TSV/JSON tables (`file`) | one table: changed cells struck through, new rows green, removed rows red |
| Plots | PNG/SVG, or a Plotly/Vega HTML page | the plot with arrows; interactive charts stay interactive |
| Docs, prompts, specs | two Markdown files (`file`) | the rendered page with deleted and inserted words |
| Anything else | text, a question, options | choices A–E, a recommendation, a note field |

On a phone nothing scrolls sideways: wide tables turn into one card per row, and long lines wrap.

## Quick start

```sh
uvx --from git+https://github.com/BBQuercus/decision-kit decide demo    # a tour round with every block type
uvx --from git+https://github.com/BBQuercus/decision-kit decide serve   # then open http://localhost:8799/
```

For daily use, install it once: `uv tool install git+https://github.com/BBQuercus/decision-kit` (or `pipx install …`). Then it is just `decide`.

## Teach your agent

Add this to your `AGENTS.md`, `CLAUDE.md` or equivalent:

```md
## Decisions with pictures
When I must look at something to decide (UI, diffs, tables, plots, doc changes) or a decision has more
than two parts, make a decision round. Run `decide skill` once to read how, then follow it.
Send me the URL from `decide check`, then wait for my answer with `decide wait <round>` (in the background if you can).
```

`decide skill` prints the full guide ([`SKILL.md`](src/decision_kit/SKILL.md)): steps, rules and the `round.json` spec. For Claude Code you can also install it as a skill:

```sh
mkdir -p ~/.claude/skills/decide && decide skill > ~/.claude/skills/decide/SKILL.md
```

## How a round works

```
decide new shop retry-logic --commit $(git rev-parse --short HEAD) --repo .
# → ~/.decision-kit/rounds/shop/2026-12-04-retry-logic/
#   the agent copies screenshots, mocks or files there and writes round.json
decide check ~/.decision-kit/rounds/shop/2026-12-04-retry-logic
# → ok – http://localhost:8799/r/shop/2026-12-04-retry-logic/
#   the agent sends you the URL
decide wait ~/.decision-kit/rounds/shop/2026-12-04-retry-logic
#   you review (picks and notes save as you go) and tap Send – then it prints:
# → 1 fetch() retries: B – Needs changes
#     note: Cap the back-off at 4 s.
```

For a set of visual options, use **View** to switch variants in place. Tap a mock to enlarge it. Its description and numbered marks follow the visible variant. A question can hold 2–4 pictures (`visuals`) with the same switch. Use **Pick an answer** to record your choice.

For a before/after comparison on a phone, swipe on the image or switch below it. On desktop, both images appear side by side, and thin strips one above the other. If the images would get too small, the page zooms both to the first mark; without a mark it shows one at a time. The answers of every block stand at the left, under its text, and tablet and desktop pictures take the rest of the window. A very wide window (from 1800 px) shows all pictures of a block at once, if each stays large enough to read. On a phone, the answers of the block on the screen are always in the bar at the bottom. Open either picture to fit the whole image above the controls. Hover over it or hold a finger on it to hide its marks.

A first answer leads to the next open question after half a second. The page stays where it is if you write a note, change an earlier answer or scroll on. On desktop, press `?` for the available keys.

| Key | Action |
| --- | --- |
| `F` | Open the visible variant, then cycle through the variants. For a before/after pair, open After and flip between the two. |
| `↑` / `↓` | Move between blocks. The viewer stays open between image comparisons. |
| `←` / `→` | Move between the variants of a block, or between Before and After. If both images are side by side, open that one. |
| `N` | Jump to the next open decision. |
| `A`–`E`, `⌫` | Pick an answer, or clear it. |
| `T` | Write a note. |
| `M` / `Shift+M`, `H` | Step through marks forwards or backwards, or toggle their visibility. |
| `G` | Find another round. Type a name, use the arrows and press Enter. |
| `J` / `K`, `L` | Open the next or previous round of «For you», or hide the questions at the left. |
| `Esc` | Close the current panel. |
| `⌘`/`Ctrl` + `Enter` | Send. |

Switching rounds waits for your picks and notes to save. It never sends the round. Your browser remembers your place in each round.

A round with «sign-off» in its title preselects the agent's recommendations. Send sends them too. With three or more decisions it starts with a card per update: «Ship all», or hold one back. Several agents can put their updates on one such page with `decide put`, so you say yes once.

Your answers belong to the title of a question and the name of an option. The agent can add, move or remove questions while you answer, and you can go on with another device: no answer moves to another question, and an old tab never replaces a newer answer.

## Small things without a page

```sh
decide add ask "Update the packages?" --recommend Yes          # answered in the list, `decide wait <number>` returns it
decide add todo "Charge the test phone" --by 2026-12-31        # a box to tick
decide ls --open                                               # what waits, in the terminal
```

## Look at rounds from your phone

`decide serve` listens on `127.0.0.1` only. To reach it from another device, put it behind something you trust and tell `decide` the URL so the links it prints work:

- **Tailscale:** `tailscale serve --bg 8799`, then `DECIDE_URL=https://<machine>.<tailnet>.ts.net/`.
- **SSH tunnel:** `ssh -L 8799:localhost:8799 <host>` and open `http://localhost:8799/`.
- **Local network:** `decide serve --host 0.0.0.0` and `DECIDE_URL=http://<lan-ip>:8799/`.

There is no login. Anyone who reaches the server can see every round and pick for you, and `info` bodies and mocks run as trusted HTML. Other websites cannot write to it (cross-site writes are refused), but do not put it on the open internet.

## Configuration

| Variable | Default | |
| --- | --- | --- |
| `DECIDE_HOME` | `~/.decision-kit` | rounds live in `$DECIDE_HOME/rounds/<project>/<date>-<slug>/` |
| `DECIDE_PORT` | `8799` | port for `decide serve` |
| `DECIDE_URL` | `http://localhost:$DECIDE_PORT/` | the base URL that `check` and `ls` print |
| `DECIDE_THREAD` | – | the URL of the agent's chat; the page links to it when no agent listens |

Rounds live outside your repos on purpose: screenshots and data in them never end up in a commit.

## Screenshots from CI

If your CI shoots visual-regression screenshots, `decide shoot` turns a PR's changed states into compare blocks, with arrows placed on the changed regions:

```sh
decide shoot <round> --pr 42 --repo . --workflow ci.yml --artifact visual-results --baseline-dir e2e/visual/baseline
```

It expects a GitHub Actions artifact with `<anything>/actual/<state>.png` for every changed state (one PNG per state name) and baselines at `<baseline-dir>/<state>.png` on the base branch. It needs `gh` and `uv` (Pillow runs through uv).

## Development

```sh
uv run pytest
uv run ruff check && uv run ruff format --check && uv run vulture
```

The browser tests need Chromium once: `uv run playwright install chromium`.

A round is one file, [`web/app.html`](src/decision_kit/web/app.html), and the list is [`web/assets/foryou.js`](src/decision_kit/web/assets/foryou.js): no framework, no build.

## License

MIT
