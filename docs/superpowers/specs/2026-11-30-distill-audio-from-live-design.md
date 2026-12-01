# Distill audio recorded straight from the live site

Date: 2026-11-30. Status: approved by the owner (2026-11-30).

## Intent

Recording Distill audio on the Mac should not depend on keeping a local copy of the
live library in sync. Today `make_audio --app distill --deploy` first pulls every live
book (text and images) into the Mac's staging DB, records from that copy, then
`deploy_db` sends audio back only for chapters whose local text still matches live.
On 2026-11-30 that pull broke on image downloads, which blocked three books' audio.
Recording needs none of the images and none of the staging bookkeeping.

The owner's reason: the Mac's local DB is to be a test DB, and should no longer need to
catch up with the live site. The owner chose: ask the VM over SSH what to record
(approach A below).

## Goals

- `make_audio --app distill --deploy` (`--book SLUG` or `--all`) asks the VM which
  live chapters need audio, records them on the Mac and installs the audio on the VM.
  The Mac's `data/distill.db` is neither read nor written.
- About three SSH calls per book (one to list work, one upload, one apply), and no
  per-chapter queries.
- The VM decides whether audio is stale, from its own rows, with the same rule as today
  (`stale_or_missing_audio`: missing, text checksum differs, or a cut-off voice).
- Safety stays the same as `deploy_db`: a backup before the first write, one transaction
  per apply, media installed and verified before any row refers to it, and a check
  afterwards (integrity, rows present, media present, app returns 401).
- A chapter edited live while its audio was being recorded is skipped, never given the
  wrong audio.
- `--dry-run --deploy` reports the live plan (chapters and estimated hours) without
  recording anything.

## Non-goals

- Plainly. It has no deploy yet (`app.deploy is None`) and keeps the local flow.
- Removing `pull_db` or `deploy_db`. `pull_db` is still how the Mac gets a live book for
  previews and tests; `deploy_db` stays for now (see "Left to the builder").
- Changing voices, the voice-reference check, `render_chapter` or the Opus format.
- Copying the new audio into the Mac's local DB. The owner confirmed that local previews of
  books recorded this way may lack the Listen button: the local DB is a test DB.

## Anti-goals

- No book text sent from the Mac to the VM. Only audio rows and audio files go up.
- No new way to SSH in: use `_ssh`, `_upload`, `_gcloud` and `media_transfer` from
  `distill/scripts/deploy_db.py`.
- No deleting live audio.

## Constraints

- The VM runs the same repo code, so the stale rule and `spoken_units` are shared. The
  VM must get this code (`deploy_code`) before the Mac uses the new path.
- The live DB is written as the service user (`sudo -u <SERVICE_USER>`), as
  `db_patch apply` is, so SQLite's WAL files stay writable by the app.
- Voice reference clips stay on the Mac (`data/distill-voice-refs/`).
- `_download` and `_upload` already check SHA256. Anything a VM command prints must be
  parsed from a known line (see the `pull_db` bug fixed in `93b0cf6`).

## Approaches considered

- **A. The VM works out what to record (chosen).** A VM-side command lists the chapters
  that need audio, with what each one says. The Mac records into a temporary folder,
  uploads the files and rows, and the VM applies them after checking the text has not
  changed. No local DB is involved.
- **B. Ask the VM, then record locally.** The VM returns only the chapters to record,
  the Mac inserts them into its staging DB, and `deploy_db` sends the audio. Smaller,
  but it keeps the local copy and its clash and drift rules, which this change is
  meant to remove.
- **C. The current pull without images.** Smallest fix, but it keeps the whole
  local-sync dependency.

## Design

### On the VM: `distill/scripts/live_audio.py` (new)

Two subcommands, both run through `sudo -u <SERVICE_USER> env PYTHONPATH=... venv/bin/python -m distill.scripts.live_audio`:

- `todo --db DB [--book SLUG]` prints one JSON document:
  `{"books": [{"slug", "lang", "chapters": [{"chapter_id", "mode", "checksum", "chars",
  "units": [[paragraph_id, [parts...]], ...]}]}]}`. It covers every live book, or the
  one named, and only chapters that `stale_or_missing_audio` returns, for each of
  Distill's `MODES`. `checksum` is `spoken_checksum(units)`. A slug that is not live
  is an error. The command only reads (opened `mode=ro`).
- `apply --db DB --media-dir DIR < rows.json` takes `{"rows": [{chapter_id, mode,
  storage_key, text_checksum, duration_ms, voice, engine, rate, timings}]}`. In one
  `BEGIN IMMEDIATE` transaction it does the following for each row:
  - Recomputes the chapter's current checksum. If the chapter is gone or the checksum
    differs, it skips the row and names it.
  - Requires `storage_key`'s file to be in the media dir; otherwise it fails the whole
    apply before writing.
  - Upserts `chapter_audio`, with `deploy_key = storage_key` (Opus only, as today).

  It prints one JSON line: `{"applied": n, "skipped": [[chapter_id, mode], ...]}`.

### On the Mac: `make_audio` with `--app distill --deploy`

The audio app gains a "live" hook (for example `distill/audio_app.live`), which makes
`make_audio` take this path instead of `prepare` → local render → `deploy`.

1. Run `todo` over SSH, parse the JSON from its last line, and print the plan. With
   `--dry-run`, stop here (hours from `chars` with `CHARS_PER_SECOND`).
2. Check the voices once for the languages in the plan (the same `check_reference`;
   the ref dir is `DEFAULT_DB`'s parent, as now).
3. For each book, record its chapters with `--jobs` workers. Each worker gets the units
   directly (no DB), calls `render_chapter`, and writes the Opus file into a temporary
   `MediaStore`. A failed chapter stops that book, as now. Chapters that finished are
   still sent.
4. Send the book's audio:
   - Back up the live DB (`media_transfer backup`) before this run's first apply.
   - Pack the new Opus files (`pack_keys`, skipping keys the VM already lists), upload
     them, and install them (`media_transfer install`).
   - Upload the rows JSON and run `apply`.
   - Report the applied count and any skipped chapters.
5. After the last book, check the VM: `db_patch check`, every applied row present with
   its checksum, every storage key present, and the app returns 401. Remove the
   temporary files on the VM.

Sending after each book means an interrupted run keeps the books already done. The
next run's `todo` then lists only what is still missing.

### Docs

- `deploy/distill/RUNBOOK.md`: audio catch-up no longer pulls; `pull_db` is for
  previews only.
- `docs/distill/ERD.md`: the live-audio flow and `live_audio` commands.
- `docs/distill/PRD.md`: one line, if the Listen-availability story mentions the pull.
- `WORK_LOG.md` entry.

### Tests (written first)

- `tests/distill/test_live_audio.py`, against a real temporary DB:
  - `todo` lists missing, stale and cut-off-voice chapters and leaves out current and
    empty ones.
  - `--book` with an unknown slug fails.
  - `apply` upserts rows and sets `deploy_key`.
  - `apply` skips a chapter whose text changed after `todo`.
  - `apply` fails and writes nothing when a media file is missing.
  - `apply` is all-or-nothing.
- `make_audio` live path, with a fake VM in the style of `FakeVM` in `test_pull_db.py`
  and a fake voice engine:
  - Records only what `todo` returns and never opens the local DB (a missing `--db`
    path stays missing).
  - Applies after each book and reports skipped chapters.
  - `--dry-run --deploy` records nothing.
  - A failed chapter still sends the book's finished chapters.
  - A SHA256 mismatch on upload stops before `apply`.

## Left to the builder (marked as my calls)

- The exact module and hook names, and whether the Mac-side orchestration lives in
  `distill/scripts/` (my lean) or `shared/audio/`.
- Keep `deploy_db` unchanged; the runbook stops recommending it for new audio. Removing
  it is a later, separate change.
- One backup per run, not per book. Owner (2026-11-30): clean up the backup once done. The run writes its own `backups/distill-live-audio.tar.gz` (new `--name` on `media_transfer backup`) and deletes it after the final check passes; on failure it is kept for a restore. The shared `distill-latest.tar.gz` is left alone. The backup replaces the single archive, so per-book
  backups would only cost time.
- Output format of the plan and progress lines: match today's `make_audio` lines.
