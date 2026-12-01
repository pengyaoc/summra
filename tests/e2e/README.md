# Frontend smoke harness

Headless Chromium loop for verifying the Flask-rendered frontend.

## One-time install

```sh
cd tests/e2e
npm install
npx playwright install chromium
```

## Run

Start the Flask dev server in another shell:

```sh
source venv/bin/activate
python plainly/app.py
```

Then from `tests/e2e/`:

```sh
npm run smoke                         # hits /
PATHS=/,/book/104 npm run smoke       # multiple paths
HEADED=1 npm run smoke                # watch the browser
BASE_URL=http://localhost:5000 npm run smoke
```

Exit code is non-zero if any page returned a non-OK status, logged a console
error, or had a failed network request. Screenshots land in `screenshots/`.

## Distill and the shared reader

Distill is the second app on the shared reader platform. Start its dev server
(auth is `off` locally, bound to loopback) with a scratch user DB:

```sh
DISTILL_USER_DB=$TMPDIR/distill_user_e2e.db PORT=5003 venv/bin/python -m distill.app
```

Then from `tests/e2e/`:

```sh
node distill.mjs                      # defaults to http://localhost:5003
BASE_URL=http://localhost:5003 HEADED=1 node distill.mjs
```

`distill.mjs` runs three passes: desktop, mobile (375x667) and Kindle (758x950).
It exits 1 on any FAIL or console error; screenshots are `screenshots/distill_*.png`.

`reader_style_snapshot.mjs` records and compares computed styles of Plainly's
reader chrome. It defaults to `http://localhost:5001`, so pass `BASE_URL` for any
other server:

```sh
MODE=record  BASE_URL=http://localhost:5002 node reader_style_snapshot.mjs
MODE=compare BASE_URL=http://localhost:5002 node reader_style_snapshot.mjs
```

### Shared Kindle browser-adapter contract

No Flask server, database, login or physical Kindle is needed. All fixture URLs
are intercepted locally; the test loads the actual shared reader JS/CSS and
startup head script. Install Playwright Chromium **and WebKit**, then run from
the repository root:

```sh
(cd tests/e2e && npx playwright install chromium webkit)
KINDLE_ADAPTERS_ONLY=1 node tests/e2e/kindle_mode.mjs
# Before committing a behavior-preserving refactor, compare with current HEAD:
KINDLE_ADAPTERS_ONLY=1 KINDLE_ADAPTER_COMPARE_HEAD=1 node tests/e2e/kindle_mode.mjs
```

Both engines run the same contract for the Mesquite 1072×1448 legacy profile
and Chromium/Oasis 1264×1680 profile, including image readiness/painting, one
reveal at the configured font size, page turns, font controls, cookie reload,
paragraph retention, resize,
native-window fullscreen transitions, end anchors and reader exit. Compare mode
also requires exact before/after layout and paging snapshots. Screenshots are
`screenshots/kindle_adapter_*.png`. This exercises browser profiles in modern
test engines, not actual WebKit 531, native compositor scaling or e-ink painting.
It never installs or changes anything on a Kindle.

### Plainly e2e set

Run these (each `node <name>.mjs` with `BASE_URL` set to your Plainly server)
after any change under `shared/` or `plainly/`: `smoke`, `kindle_mode`,
`reader_progress`, `reader_themes`, `reader_last_line_visible`,
`reader_opens_at_chapter`, `reader_segments_fast_open`, `reader_illustrations`,
`reader_font_figtree`, `reader_nav_mouse`, `sxs_row_split`, `text_size_adjust`,
`redesign_home`, `redesign_reader`.

### Reader exit and iOS scroll lock

With Plainly on :5016 and Distill on :5015 (use a scratch Distill user DB):

```sh
BASE_URL=http://localhost:5016 DISTILL_BASE_URL=http://localhost:5015 node reader_back_unlocks_scroll.mjs
ENGINE=webkit BASE_URL=http://localhost:5016 DISTILL_BASE_URL=http://localhost:5015 node reader_back_unlocks_scroll.mjs
```

Checks Plainly browser back, edge swipe and late segment loads, then Distill's
reader back button, browser Back and Back/Forward restoration. The book page
must have no reader scroll locks and must scroll after every exit. WebKit uses
an iPhone context; this is engine-level coverage, not a physical iOS Chrome run.
