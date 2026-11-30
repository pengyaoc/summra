# Distill

Distill is a private reader for chapter-by-chapter summaries of books the owner reads. It is the second app on the Summra platform ([root README](../README.md)). It uses the same reader, saved place, progress sync, Kindle e-ink mode and chapter audio as Plainly, all from [`shared/`](../shared/README.md).

- **Owner only.** Every page sits behind Google sign-in plus an email allow-list, and that includes images and static files. Production refuses to start unless `DISTILL_AUTH_MODE=required`.
- **No LLM on the server.** Summaries are written on the owner's computer, by the `book-summary` Claude Code skill or `skills/distill-publish`, as a Distill book folder. The app only imports and serves them.
- **Pages:** a library with the books in progress at the top, a book page with the table of contents, the reader, and a Kindle version of each.

## Layout

```
distill/
├── app_base.py        App factory: shared reader platform, allow-listed sign-in, private caching
├── app.py / app_prod.py   Dev (:5003) and prod (gunicorn distill.app_prod:app) entry points
├── config.py          DISTILL_DB, DISTILL_USER_DB, auth mode, port
├── models.py          Content DB (data/distill.db): books, chapters, images, audio
├── book_format.py     Book folder format v1: load, validate, read block text
├── reader_config.py   Distill's ReaderConfig
├── audio_app.py       Distill's description for shared/audio's recorder
├── routes.py          Library, book, reader, private image and cover routes
├── kindle_routes.py   Server-rendered Kindle pages
├── templates/, static/   static/shared → ../../shared/static (symlink)
└── scripts/
    ├── push_book.py   Validate a book folder and import it (--deploy: into the live DB on the VM, via push_remote.py)
    ├── deploy_code.py Fast-forward the VM checkout and restart Distill
    ├── pull_db.py     Copy the live book text and images into the local DB
    ├── deploy_db.py   Send only the changed audio rows and files to the VM, then verify
    └── …              db_patch, media_transfer, migrate_media, convert_html_summaries (one-time)
```

## Run

```bash
DISTILL_USER_DB=$TMPDIR/distill_user_e2e.db PORT=5003 venv/bin/python -m distill.app
```

Locally, auth is `off` and the server binds to loopback only.

## Add a book

```bash
venv/bin/python -m distill.scripts.push_book <book-folder> --db $TMPDIR/d.db   # local preview only
```

```bash
venv/bin/python -m distill.scripts.push_book <book-folder> --deploy    # publish: import into the live DB
```

The live DB is the source of truth for book text, so publishing works the same from any machine. `--replace` updates a book that is already live. `data/distill.db` is staging for tests and previews and may drift from live. `venv/bin/python -m distill.scripts.pull_db [--book SLUG]` makes its copy of live books match live (live wins on any clash). A book pushed from a cloud agent gets its audio when the Mac runs `make_audio --app distill --book <slug> --deploy`, or `--all --deploy` to catch up the whole live library.

Book folders, `data/distill.db` and `data/distill_user.db` must never be committed: this repository is public. Never push `distill_user.db` to the VM either, since it holds reading progress.

## Audio

Chapter audio is recorded on the owner's Mac (macOS `say` for English, Siri for Chinese):

```bash
venv/bin/python -m shared.audio.make_audio --app distill --book <slug> --dry-run
```

## Tests

```bash
venv/bin/python -m pytest tests/distill tests/shared -v
```

```bash
cd tests/e2e && node distill.mjs      # desktop, mobile and Kindle passes against :5003
```

## Deploy

Run code before content, so the VM's schema and scripts are current:

```bash
venv/bin/python -m distill.scripts.deploy_code
```

Books publish with `push_book --deploy` (above). Audio deploys with `make_audio --deploy`, which pulls the live text, records, then runs `deploy_db` (audio rows and files only):

```bash
venv/bin/python -m distill.scripts.deploy_db    # send local audio; every run also checks the VM
```

Settings come from `deploy/distill/deploy.local.env` (gitignored). The service, Apache and env templates are in [`deploy/distill/`](../deploy/distill/). The full runbook is [`deploy/distill/RUNBOOK.md`](../deploy/distill/RUNBOOK.md).

Docs: [`docs/distill/PRD.md`](../docs/distill/PRD.md) (product), [`docs/distill/ERD.md`](../docs/distill/ERD.md) (engineering), and the original design in [`docs/superpowers/specs/2026-10-24-distill-design.md`](../docs/superpowers/specs/2026-10-24-distill-design.md).
