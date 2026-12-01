# Distill Audio From Live Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `make_audio --app distill --deploy` asks the VM which live chapters need audio, records them on the Mac, and installs the audio on the VM, without reading or writing the Mac's `data/distill.db`.

**Architecture:** A new VM-side command `distill.scripts.live_audio` (`todo`, `apply`) reads and writes only the live DB. A new Mac-side module `distill.scripts.live_record` runs it over SSH with the existing `_ssh`, `_upload`, `_gcloud` helpers and `media_transfer` subcommands. `shared.audio.make_audio` takes the live path when the app module has a `live` attribute and `--deploy` is given.

**Tech Stack:** Python 3.14, sqlite3, pytest; gcloud over SSH (faked in tests).

**Spec:** `docs/superpowers/specs/2026-11-30-distill-audio-from-live-design.md`

## Global Constraints

- The Mac's local DB is a test DB. The live path never opens `--db` / `config.DATABASE_PATH`.
- No book text goes from the Mac to the VM; only audio rows and Opus files go up.
- No live audio is deleted.
- The run's own VM backup (`backups/distill-live-audio.tar.gz`) is deleted once the final check passes and kept if anything fails (owner, 2026-11-30). The shared `distill-latest.tar.gz` that `push_book`/`deploy_db` keep is never touched.
- VM writes run as the service user: `sudo -u <SERVICE_USER> env PYTHONPATH=<repo> <repo>/venv/bin/python -m distill.scripts.live_audio ...`. The repo root is `DISTILL_VM_REPO_ROOT`, or else `Path(DISTILL_VM_REMOTE_DB).parent.parent`, the same as in `deploy_db._remote_media`.
- Any JSON a VM command prints is parsed from the **last non-empty line** of the SSH output (lesson of `93b0cf6`).
- Stale rule: exactly `AudioStoreMixin.stale_or_missing_audio` (missing, checksum differs, or voice in `CUT_OFF_VOICES`; chapters with no spoken units are left out).
- Rows upserted live have `deploy_key = storage_key` (Opus only).
- Plainly's behaviour is unchanged.
- Tests in this worktree run with the editable-finder override: `PYTHONPATH=<scratch>/wtpath venv/bin/python -m pytest ...` (see WORK_LOG 2026-11-30 audio entry). Plain `pytest` is fine on the main checkout.

## Review Focus

1. **A chapter edited live between `todo` and `apply`** is skipped and named, not given the old text's audio. Task 2 pins it (`test_apply_skips_a_chapter_whose_text_changed`).
2. **A run interrupted mid-library** keeps the books already sent, and a re-run records only the rest. Task 4 pins it (`test_live_run_sends_each_book_before_the_next`).
3. **A chapter whose render fails** still sends that book's finished chapters, and the run exits 1. Task 4 (`test_live_failed_chapter_still_sends_finished_ones`).
4. **The VM prints extra lines before the JSON**, as `media_transfer` does. Task 3's FakeVM prints a noise line before every JSON reply (`test_plan_reads_json_after_noise`).
5. **An unknown `--book` slug on the live path** fails cleanly with exit 1 and records nothing. Task 1 (`test_todo_unknown_slug_fails`) and Task 4 (`test_live_unknown_book_exits_1`).

---

### Task 1: VM `live_audio todo`

**Files:**
- Create: `distill/scripts/live_audio.py`
- Test: `tests/distill/test_live_audio.py`

**Interfaces:**
- Produces: `todo(db_path: Path, slug: str | None) -> dict`, returning `{"books": [{"slug": str, "lang": str, "chapters": [{"chapter_id": int, "mode": str, "checksum": str, "chars": int, "units": [[paragraph_id, [parts...]], ...]}]}]}`. Books with no chapters to record are left out. Raises `ValueError(f'not live: {slug}')` for an unknown slug.
- Produces: CLI `python -m distill.scripts.live_audio todo --db DB [--book SLUG]`, which prints `json.dumps(todo(...), ensure_ascii=False)` on one line and exits 0, or prints the error to stderr and exits 1.

- [ ] **Step 1: Write the failing tests** (use `sample_book`, `write_book` from `tests/distill/conftest.py`; the DB is a real `DistillDatabase(tmp_path/'live.db')`)

```python
def test_todo_lists_missing_chapters_with_units_and_checksum(live):
    db, book_id = live
    plan = live_audio.todo(db.db_path, None)
    [book] = plan['books']
    assert book['slug'] == 'my-book' and book['lang'] == 'en'
    first = db.get_chapters(book_id)[0]
    entry = next(c for c in book['chapters'] if c['chapter_id'] == first['id'])
    units = spoken_units(first)
    assert entry['mode'] == 'summary'
    assert entry['units'] == [[u.paragraph_id, u.parts] for u in units]
    assert entry['checksum'] == spoken_checksum(units)
    assert entry['chars'] == sum(len(p) for u in units for p in u.parts)

def test_todo_leaves_out_current_chapters_and_includes_stale_and_cut_off(live):
    # save current audio for chapter A, audio with a wrong checksum for B,
    # current audio with voice 'siri:zh-CN-D@1.0' for C
    ...
    ids = {c['chapter_id'] for b in live_audio.todo(db.db_path, None)['books'] for c in b['chapters']}
    assert A not in ids and B in ids and C in ids

def test_todo_book_with_everything_current_is_left_out(live): ...
def test_todo_book_filter(live): ...          # a second book is not listed with slug='my-book'
def test_todo_unknown_slug_fails(live):
    with pytest.raises(ValueError, match='not live: nope'):
        live_audio.todo(db.db_path, 'nope')
def test_todo_cli_prints_one_json_line_and_does_not_write(live, capsys):
    # mtime and sha256 of the DB file are unchanged after main(['todo', '--db', ...])
```

- [ ] **Step 2: Run and confirm they fail** with `ModuleNotFoundError: distill.scripts.live_audio`.

- [ ] **Step 3: Implement `todo`** with `DistillDatabase(db_path)` for reading. Reuse `stale_or_missing_audio(book_id, mode)` for each mode in `distill.audio_app.MODES` (`('summary',)`), and `audio_spoken_units` / `spoken_checksum`. The language is `book.get('lang') or 'en'`. Add `main(argv) -> int` with argparse subcommands, plus `if __name__ == '__main__'`.

- [ ] **Step 4: Run** `tests/distill/test_live_audio.py -v`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(distill): live_audio todo lists live chapters that need audio`

### Task 2: VM `live_audio apply`

**Files:**
- Modify: `distill/scripts/live_audio.py`
- Test: `tests/distill/test_live_audio.py`

**Interfaces:**
- Consumes: Task 1's module.
- Produces: `apply(db_path: Path, media_dir: Path, rows: list[dict]) -> dict`, returning `{"applied": int, "skipped": [[chapter_id, mode], ...]}`. Each row has the keys `chapter_id, mode, storage_key, text_checksum, duration_ms, voice, engine, rate, timings` (`timings` is a list; it is stored as `json.dumps`). Raises `ValueError(f'media missing: {key}')` before writing anything if `MediaStore(media_dir).verify(key)` fails for any row.
- Produces: CLI `live_audio apply --db DB --media-dir DIR < rows.json`, where stdin is `{"rows": [...]}`. It prints `json.dumps(result)` on one line.

- [ ] **Step 1: Write the failing tests**

```python
def test_apply_upserts_rows_with_deploy_key(live, tmp_path): # media put first; book_audio(book_id) shows it, deploy_key == storage_key
def test_apply_skips_a_chapter_whose_text_changed(live): # row text_checksum = old checksum, chapter blocks edited → skipped == [[id, 'summary']], no row
def test_apply_skips_a_deleted_chapter(live): # chapter_id 999999 → skipped
def test_apply_missing_media_writes_nothing(live): # one good row + one with absent key → ValueError('media missing'), no rows written
def test_apply_replaces_existing_audio_never_deletes_others(live): # other chapter's audio row is untouched
def test_apply_cli_reads_stdin_prints_json(live, monkeypatch, capsys)
```

- [ ] **Step 2: Run and confirm they fail** with `AttributeError: ... 'apply'`.

- [ ] **Step 3: Implement `apply`.**
  1. Verify all media first.
  2. Open one connection with `timeout=30, isolation_level=None` and run `BEGIN IMMEDIATE`.
  3. For each row, recompute the chapter's checksum. Use `DistillDatabase.get_chapters` for the row's book, found with `SELECT book_id FROM chapters WHERE id = ?`. If the chapter is gone or the checksum differs, skip the row.
  4. Otherwise `INSERT OR REPLACE INTO chapter_audio (chapter_id, mode, storage_key, text_checksum, duration_ms, voice, engine, rate, timings, deploy_key)`.
  5. `COMMIT`, or `ROLLBACK` and re-raise on any error.

- [ ] **Step 4: Run** the whole test file. Expected: all pass.

- [ ] **Step 5: Commit** `feat(distill): live_audio apply installs audio rows if the text is unchanged`

### Task 3: Mac-side SSH client `live_record`

**Files:**
- Create: `distill/scripts/live_record.py`
- Modify: `distill/scripts/media_transfer.py` (`backup_metadata(db_path, owner=None, name=None)`: destination `backups/{name or stem + '-latest'}.tar.gz`; `backup` subcommand gains `--name`)
- Test: `tests/distill/test_live_record.py`

**Interfaces:**
- Consumes: `deploy_db._ssh`, `_upload`, `_gcloud`, `_gcloud_flags`, `_vm_target`, `_remote_media`, `_remote_media_keys`, `DeployError`, `REQUIRED_KEYS`; `media_transfer.pack_keys`; Task 1/2 CLIs on the VM.
- Produces:
  - `plan(settings: dict, slug: str | None, run=subprocess.run) -> dict`: Task 1's JSON, from the last non-empty line of the output. Raises `DeployError` (missing settings, SSH failure, or `not live: <slug>`).
  - `class LiveSender(settings: dict, run=subprocess.run)` with:
    - `send(store: MediaStore, rows: list[dict]) -> dict`. On its first call only, it backs up with `{helper} backup --db <remote_db> --owner <svc> --name distill-live-audio`, which writes `<remote_db dir>/backups/distill-live-audio.tar.gz` and leaves the shared `distill-latest.tar.gz` alone. It packs the keys in `rows` that are missing from `_remote_media_keys` into a temporary tar and uploads it with `_upload` as `distill-media.new.tar`. It then runs `{helper} install ~/distill-media.new.tar --media-dir <remote_media> --owner <svc>`, uploads `{"rows": rows}` as `distill.live-audio.json`, runs `live_audio apply ... < ~/distill.live-audio.json`, and removes both remote files. It returns apply's JSON (last line).
    - `cleanup() -> None`: `sudo rm -f <remote_db dir>/backups/distill-live-audio.tar.gz`. It is called only after `verify()` passes. When it fails, the run warns but doesn't fail, since the audio is already live.
    - `verify() -> None`. It runs `db_patch check --db <remote_db>` and re-runs `todo`. Every applied `(chapter_id, mode)` must be absent from the result and every applied storage key present in `_remote_media_keys`. The curl on `127.0.0.1:<port>/` must return `401`. Any failure raises `DeployError`.

- [ ] **Step 1: Write the failing tests.** Use a `FakeVM` modelled on `tests/distill/test_pull_db.py::FakeVM`. It runs `live_audio.main`, `media_transfer.main` and `db_patch.main` for real against a temporary live DB and media dir. For ssh `--command`s that call those modules it captures stdout, **prefixes `"noise line\n"`**, and returns `sha256sum` lines like the existing fake. It also answers the curl with `401`.

```python
def test_plan_reads_json_after_noise(vm): assert live_record.plan(SETTINGS, None, run=vm)['books'][0]['slug'] == 'my-book'
def test_plan_unknown_slug_raises(vm): with pytest.raises(DeployError, match='not live'): ...
def test_send_backs_up_once_uploads_only_new_media_and_applies(vm, tmp_path):
    # two send() calls → exactly one 'media_transfer backup' call; the second call's tar holds only its own keys;
    # live book_audio shows both chapters
def test_send_skipped_rows_are_reported(vm): # edit a live chapter after plan → result['skipped'] names it
def test_upload_hash_mismatch_stops_before_apply(vm): # vm.corrupt_uploads=True → DeployError, no 'live_audio apply' call
def test_verify_passes_after_send_and_fails_on_non_401(vm)
def test_cleanup_removes_only_the_run_backup(vm)  # after send+verify+cleanup: backups/distill-live-audio.tar.gz gone, a pre-existing distill-latest.tar.gz untouched
def test_backup_name_writes_its_own_archive(tmp_path)  # media_transfer.backup_metadata(db, name='distill-live-audio') → backups/distill-live-audio.tar.gz; distill-latest.tar.gz not created
def test_live_record_never_touches_local_db(vm, tmp_path, monkeypatch): # monkeypatch distill.config.DATABASE_PATH to a missing path; it stays missing
```

- [ ] **Step 2: Run and confirm they fail** with `ModuleNotFoundError`.

- [ ] **Step 3: Implement** `plan`, `LiveSender.send` and `LiveSender.verify` with the helpers listed under Consumes. Build the `live_audio` command the same way `pull_db` builds `patcher`, with `sudo -u <svc>` as in `deploy_db`.

- [ ] **Step 4: Run** `tests/distill/test_live_record.py tests/distill/test_pull_db.py -v`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(distill): live_record runs live_audio over SSH and sends audio per book`

### Task 4: `make_audio --deploy` takes the live path for Distill

**Files:**
- Modify: `shared/audio/make_audio.py` (`main`, plus new `_render_units_one` and `_record_live`)
- Modify: `distill/audio_app.py`: add `live = live_record`; remove `prepare` and `deploy`, and the imports this makes unused
- Test: `tests/distill/test_make_audio.py`

**Interfaces:**
- Consumes: `live_record.plan`, `LiveSender`, `load_settings`.
- Produces: `_render_units_one(units: list[list], lang: str, settings: dict, media_root: str, chapter_id: int, mode: str) -> dict`. It returns one apply row: it renders with `render_chapter([SpokenUnit(p, parts) ...])`, puts the Opus into `MediaStore(media_root)`, and sets `voice=engine.voice_id()`, `engine=engine.name`, `rate=getattr(engine, 'rate', None)`. It is a top-level function, so `ProcessPoolExecutor` can pickle it.

Behaviour of `main` when `args.deploy` and `getattr(app, 'live', None)`:
1. Load the settings and call `plan(settings, None if args.all else args.book)`. On `DeployError`, print `Live plan failed, nothing recorded: …` and return 1.
2. With `--dry-run`, print one line per book in today's format, `{slug} [{lang}, {mode}]: {n} to render (~{h:.1f} h of audio)`, or `Nothing to record.` when the plan has no books, and return 0.
3. Run the voice check (ref dir `Path(app.DEFAULT_DB).parent / 'distill-voice-refs'`).
4. For each book, render its chapters (jobs as today; a `RenderFailed` stops that book), call `sender.send(store, finished_rows)` if any rows are finished, and print `{slug}: sent {applied}, skipped {skipped}`.
5. Call `sender.verify()`, then `sender.cleanup()` (the run's backup is deleted only after a passing check; on any failure it is kept and its path printed), print `Deployed audio.`, and return 0 if every book finished, otherwise 1.

The `--dry-run --deploy` rejection stays only for apps without `live`. Plainly is unchanged.

- [ ] **Step 1: Replace the old `--deploy` tests.** These describe the pull-then-deploy behaviour the approved spec removes: `test_deploy_with_dry_run_rejected`, `test_deploy_pulls_live_text_before_recording_then_deploys`, the failed-pull test after it, `test_without_deploy_there_is_no_pull`, `test_book_deploy_pulls_only_that_book`, and the `--all --deploy` staging test. Name each one in the commit message. Write the new tests; they monkeypatch `live_record.plan` and `LiveSender` with fakes that record calls, and use `--jobs 1`.

```python
def test_live_records_only_planned_chapters_and_never_opens_local_db(live_env):  # --db points to a missing file; still missing after; rendered == planned ids
def test_live_dry_run_prints_plan_and_records_nothing(live_env, capsys)
def test_live_dry_run_with_nothing_to_record_says_so(live_env, capsys)  # plan {'books': []} → 'Nothing to record.'
def test_live_run_sends_each_book_before_the_next(live_env)   # events == [render b1…, send b1, render b2…, send b2, verify]
def test_live_failed_chapter_still_sends_finished_ones(live_env)  # exit 1; send called with the finished rows only
def test_live_unknown_book_exits_1(live_env)  # plan raises DeployError('not live: x') → 1, nothing rendered
def test_live_send_failure_exits_1_without_verify(live_env)  # and cleanup is not called: the backup is kept
def test_live_success_cleans_up_after_verify(live_env)  # events end with verify, cleanup
def test_without_deploy_records_locally_as_before(env)   # existing local tests stay green
```

- [ ] **Step 2: Run and confirm the new tests fail** (`--deploy` still calls `prepare`).
- [ ] **Step 3: Implement** the branch in `main`, plus `_render_units_one` and `_record_live`, and update `distill/audio_app.py`.
- [ ] **Step 4: Run** `tests/distill tests/plainly/test_plainly_make_audio.py tests/plainly/test_record_summaries.py -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(audio): make_audio --deploy records Distill from the live site` (list the replaced tests in the body).

### Task 5: Docs, deploy, live check

**Files:**
- Modify: `deploy/distill/RUNBOOK.md` (the "Audio catches up on the Mac" and "Chapter audio" bullets), `docs/distill/ERD.md` (audio section), `docs/distill/PRD.md` (only if it mentions the pull), `WORK_LOG.md`.

- [ ] **Step 1: Update the docs.**
  - The runbook says `make_audio --app distill (--book SLUG | --all) --jobs 4 --deploy` asks the live site and doesn't touch the local DB, and that `--dry-run --deploy` shows the live plan.
  - `pull_db` is for previews and tests, and the local DB is a test DB.
  - `deploy_db` is no longer needed for new audio.
  - ERD: the `live_audio` commands and the flow.
- [ ] **Step 2: Run the full suite:** `pytest tests/ -q`. Expected: 0 failed.
- [ ] **Step 3: Commit**, then **ask the owner** before pushing to `main` and running `deploy_code`. The VM must have `live_audio` before the Mac uses it.
- [ ] **Step 4: After deploy_code, run** `make_audio --app distill --all --dry-run --deploy`. Expected: `Nothing to record.`, matching today's caught-up state, and the local `data/distill.db` mtime is unchanged.
- [ ] **Step 5: Record** the result in `WORK_LOG.md` and commit.
