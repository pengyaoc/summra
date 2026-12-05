# KOReader Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Plainly and Distill books download into KOReader as offline EPUBs from OPDS catalogs, Distill is reachable with revocable device passwords, and reading position syncs between KOReader and the web reader at `/summra/kosync`.

**Architecture:** A shared, app-neutral EPUB builder (`shared/epub/`) takes an `EpubBook` from a per-app adapter and returns reproducible bytes plus a position map. Shared OPDS feed rendering and an on-disk build cache serve both apps' `/opds` routes. A shared device-password store (one SQLite file for the VM) authenticates KOReader by HTTP Basic on catalog routes and by `x-auth-user`/`x-auth-key` on sync routes. Shared sync routes translate KOReader XPointers to web reader units and back through the build's position map.

**Tech Stack:** Python 3.11 (VM), Flask, SQLite, stdlib `zipfile`/`hashlib`/`xml.etree`, Jinja templates, pytest, Apache 2.4 fragments.

**Spec:** `docs/superpowers/specs/2026-12-05-koreader-integration-design.md`

## Global Constraints

- VM runs Python 3.11: no 3.12-only syntax (e.g. same-quote nested f-strings). `tests/distill/test_live_record.py::test_vm_code_parses_on_the_vm_python` style check must keep passing.
- No new runtime dependency: EPUB is stdlib `zipfile`; XML via stdlib.
- EPUB bytes are reproducible: fixed zip timestamps `(1980, 1, 1, 0, 0, 0)`, `mimetype` first and `ZIP_STORED`, other entries sorted and `ZIP_DEFLATED`, `dc:identifier` = `urn:<app>:<book id or slug>`.
- Unit element ids: `id="u<chapter_id>-<ordinal>"`; chapter body flat: `h1`, optional illustration, unit elements, then footnote `aside`s.
- XHTML text is XML-escaped (never `&nbsp;`; `shared.reader.blocks.escape_text` is HTML-only). Reuse `shared.reader.blocks._STRONG_RE` / `_EM_RE` for `**bold**` / `*italic*`.
- Device password: 16 chars from `abcdefghjkmnpqrstuvwxyz23456789`, shown as `xxxx-xxxx-xxxx-xxxx`; stored `secret_hash = sha256(md5(exact_password).hexdigest())`; no normalisation; no expiry.
- Shared password DB: env `DEVICE_PASSWORDS_DB`; prod `/opt/summra/data/device_passwords.db`; default beside the app's user DB as `device_passwords.db`.
- Sync: URL `https://pengyaochen.com/summra/kosync`; `POST /users/create` → 403; `GET /users/auth` → `{"authorized": "OK"}`; `PUT /syncs/progress` → `{"document", "timestamp"}`; `GET /syncs/progress/<doc>` → `{document, progress, percentage, device, device_id, timestamp}` or `{}`; bad auth → 401.
- KOReader writes to web progress with `event_cause = "koreader_sync"`, `device_id = "koreader-<device_id>"`; never sets finished.
- Web mode mapped for sync: Plainly `plain` (book with Plain English) else `original`; Distill `summary`.
- Tables never scroll; no `overflow` styles in the EPUB stylesheet.
- Every task updates the docs for the code it changes (`docs/shared|plainly|distill/{PRD,ERD}.md`) and `WORK_LOG.md`.
- Tests: `pytest` with the shared venv. In this worktree, worktree code must be imported (see WORK_LOG 2026-11-30 note: put a `sitecustomize.py` on `PYTHONPATH` that remaps the editable finder to the worktree, or confirm with `python -c "import shared, plainly; print(shared.__file__)"` that the worktree is on the path).

## Review Focus

1. Book or chapter text with `&`, `<`, emoji, CJK, or a lone `*`: the EPUB must still be well-formed XHTML (parses with `xml.etree`). → Task 1 test `test_awkward_text_stays_well_formed`.
2. A Plainly chapter where Plain English has more paragraphs than the original (or vice versa): every paragraph still appears once, no pop-up points to a missing note. → Task 2 test `test_uneven_paragraph_counts`.
3. Basic auth header that is malformed (not base64, no colon, non-UTF-8): 401, never 500. → Task 6 test `test_malformed_basic_header_is_401`.
4. KOReader sends a position for a book republished since the download (old build): maps through the old build's map, never 500. → Task 10 test `test_old_build_position_maps_to_current_units`.
5. Sync GET for a document neither app knows: `{}` with 200 (KOReader treats this as "no progress"), not 404/502, including when the Plainly peer is down. → Task 10 test `test_unknown_document_returns_empty_even_if_peer_down`.

---

## Stage 1: EPUB builder and the Plainly catalog

### Task 1: Shared EPUB builder

**Files:**
- Create: `shared/epub/__init__.py`, `shared/epub/model.py`, `shared/epub/xhtml.py`, `shared/epub/builder.py`
- Test: `tests/shared/test_epub_builder.py`

**Interfaces:**
- Produces (`shared/epub/model.py`, frozen dataclasses):
  - `EpubImage(name: str, media_type: str, data: bytes)` — `name` is the path inside the EPUB under `images/`.
  - `EpubElement(kind: str, unit_id: str | None, block: dict | None = None, text: str | None = None, note_text: str | None = None, verse: bool = False)` — `kind` is a Distill block type (`p h ul ol quote keypoints table image`) or `plain` (a Plainly paragraph whose `text` is shown and `note_text`, if any, becomes its pop-up).
  - `EpubChapter(chapter_id: int, title: str, part_title: str | None, illustration: EpubImage | None, elements: list[EpubElement])`
  - `EpubBook(identifier: str, title: str, author: str, lang: str, cover: EpubImage | None, chapters: list[EpubChapter], images: list[EpubImage])`
  - Position map type: `list[list[dict]]` — index = spine index (0-based chapter file), each dict `{"tag": str, "index": int, "unit": str | None}` for every top-level body child in order (`index` is 1-based among same-tag siblings, as XPointers count).
- Produces (`shared/epub/builder.py`): `build_epub(book: EpubBook) -> tuple[bytes, list[list[dict]]]`

- [ ] **Step 1: Write the failing tests**

```python
def test_same_book_builds_identical_bytes(): assert build_epub(b)[0] == build_epub(b)[0]
def test_mimetype_first_and_stored():  # zipfile.ZipFile(...).infolist()[0]: filename 'mimetype', compress_type ZIP_STORED, read == b'application/epub+zip'
def test_every_block_type_renders():  # p h ul ol quote keypoints table image → chapter XHTML has <p>, <h2>, <ul>, <ol>, <blockquote>, <aside class="keypoints">, <table><thead>, <img src="images/..."/>
def test_table_has_header_row_and_no_overflow_style():  # '<thead>' in xhtml; 'overflow' not in stylesheet
def test_unit_elements_carry_ids():  # each element with unit_id has id="u<chapter>-<ordinal>"
def test_plain_paragraph_gets_popup_note():  # noteref <a epub:type="noteref" href="#o-1">, <aside epub:type="footnote" id="o-1"> holds note_text, aside after all unit elements
def test_verse_note_keeps_line_breaks():  # note_text "a\nb" with verse=True → "a<br/>b" inside the aside
def test_illustration_after_title():  # body children order: h1, img(illustration), first unit
def test_nav_nests_chapters_under_parts():  # nav.xhtml <ol> has part li containing chapter lis
def test_cover_declared_in_opf():  # content.opf manifest item properties="cover-image"
def test_awkward_text_stays_well_formed():  # text 'A & B < C 😀 中文 *lone' → every .xhtml parses with xml.etree.ElementTree.fromstring
def test_position_map_matches_body():  # map[0] == [{'tag':'h1','index':1,'unit':None}, {'tag':'p','index':1,'unit':'u7-0'}, ...], asides excluded
```

- [ ] **Step 2: Run** `pytest tests/shared/test_epub_builder.py -v` — expect FAIL (`ModuleNotFoundError: shared.epub`).
- [ ] **Step 3: Implement** the model, `xhtml.py` (`render_element(el: EpubElement) -> str`, `xml_inline(text: str) -> str` escaping with `xml.sax.saxutils.escape` then applying `_STRONG_RE`/`_EM_RE`), and `build_epub`. Files: `mimetype`, `META-INF/container.xml`, `OEBPS/content.opf`, `OEBPS/nav.xhtml` (not in the spine), `OEBPS/style.css`, `OEBPS/c{NNN}.xhtml` per chapter (spine order = chapter order), `OEBPS/images/*`. Pop-up notes numbered per chapter `o-1..n`. Distill `h` blocks render as `h2` (chapter title is `h1`).
- [ ] **Step 4: Run** the test file — expect all PASS.
- [ ] **Step 5: Validate** one built sample with epubcheck: `brew install epubcheck` (if missing), then `epubcheck /tmp/<scratch>/sample.epub` → `No errors or warnings detected` (warnings about missing `dc:date` acceptable; record any in WORK_LOG).
- [ ] **Step 6: Docs + commit.** Add an "EPUB builder" section to `docs/shared/ERD.md`. `git commit -m "feat(shared): reproducible EPUB builder with pop-up notes and position map"`

### Task 2: Plainly EPUB adapter

**Files:**
- Create: `plainly/epub_export.py`
- Test: `tests/plainly/test_epub_export.py`

**Interfaces:**
- Consumes: `EpubBook`, `EpubChapter`, `EpubElement`, `EpubImage`, `build_epub` (Task 1); `models.Database._reader_load_chapters`, `_reader_plain_coverage`, `_reader_chapter_units`, `ensure_reader_content(book_id)['source_checksum']`, `get_book(book_id)`.
- Produces: `plainly_epub_book(db, book_id: int, static_dir: Path = config.STATIC_DIR) -> EpubBook | None` (None for unknown book); `plainly_sync_mode(db, book_id) -> str` (`'plain'` or `'original'`).

- [ ] **Step 1: Write the failing tests** (use the `db` fixture pattern from `tests/plainly/test_reader_storage.py`; illustration files under `tmp_path` passed as `static_dir`):

```python
def test_plain_book_shows_plain_with_original_popups():  # elements kind 'plain', text = plain[i], note_text = original[i], unit_id = f'u{chapter_id}-{i}'
def test_gap_shows_original_inline_without_popup():  # plain None → text = original, note_text None
def test_book_without_plain_english_is_original_only():  # note_text None everywhere; plainly_sync_mode == 'original'
def test_uneven_paragraph_counts():  # 3 original / 2 plain → 3 elements, last shows original inline; 2 original / 3 plain → 3 elements, last has no note
def test_verse_book_passages_keep_lines():  # is_poetry book → element.verse True, note_text contains '\n'
def test_illustration_embedded_and_downscaled():  # 2000px PNG at static_dir/illustrations/<book>/1.png → chapter.illustration width ≤ 1400
def test_missing_illustration_is_skipped_with_warning(caplog):  # illustration_url set, file absent → illustration None, 'illustration' in caplog.text
def test_part_titles_from_sections():  # section_title → chapter.part_title
def test_identifier_is_stable():  # identifier == f'urn:plainly:{book_id}'
```

- [ ] **Step 2: Run** `pytest tests/plainly/test_epub_export.py -v` — expect FAIL (import error).
- [ ] **Step 3: Implement** `plainly_epub_book` (resolve `illustration_url` `/static/...` and `cover_image_url` against `static_dir`; downscale with Pillow to max 1400 px, keep PNG/JPEG; verse = `book['is_poetry']`). No summary units.
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Docs + commit.** `docs/plainly/ERD.md` (EPUB export section). `git commit -m "feat(plainly): EPUB adapter with Plain English and original pop-ups"`

### Task 3: Build cache and OPDS feed rendering

**Files:**
- Create: `shared/epub/cache.py`, `shared/opds/__init__.py`, `shared/opds/feed.py`, `shared/templates/shared/opds/feed.xml`
- Test: `tests/shared/test_epub_cache.py`, `tests/shared/test_opds_feed.py`

**Interfaces:**
- Produces:
  - `EpubCache(cache_dir: Path)`; `.get(app: str, book_key: str, checksum: str, build: Callable[[], tuple[bytes, list]]) -> tuple[Path, list]` — returns the cached file path and position map (map stored as `<file>.map.json`); builds once per `(app, book_key, checksum)`; writes atomically (temp file + `os.replace`); deletes older files for the same `(app, book_key)`.
  - `OpdsEntry(id: str, title: str, author: str, lang: str, updated: str, epub_href: str, cover_href: str | None, thumb_href: str | None)`
  - `render_feed(feed_id: str, title: str, self_href: str, entries: list[OpdsEntry] | None = None, nav: list[tuple[str, str]] | None = None, next_href: str | None = None) -> str` — acquisition feed when `entries`, navigation feed when `nav` (`(title, href)` pairs).
  - `OPDS_ACQ_TYPE = 'application/atom+xml;profile=opds-catalog;kind=acquisition'`, `OPDS_NAV_TYPE = 'application/atom+xml;profile=opds-catalog;kind=navigation'`.

- [ ] **Step 1: Write the failing tests**

```python
def test_builds_once_per_checksum():  # build called once across two .get with same checksum
def test_new_checksum_rebuilds_and_drops_old_file():
def test_position_map_round_trips():
def test_acquisition_entry_links():  # parses as Atom; entry link rel='http://opds-spec.org/acquisition' type='application/epub+zip'; rel '.../image' and '.../image/thumbnail'
def test_navigation_feed_and_next_link():  # nav entries link type OPDS_ACQ_TYPE; link rel='next' present when next_href
def test_titles_are_escaped():  # title 'A & B <C>' parses
```

- [ ] **Step 2: Run** both test files — expect FAIL.
- [ ] **Step 3: Implement** cache and feed (Jinja template with autoescape on for `.xml`).
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(shared): EPUB build cache and OPDS feed rendering"`

### Task 4: Plainly OPDS routes

**Files:**
- Create: `plainly/routes/opds.py`
- Modify: `plainly/app_base.py` (register blueprint; add `/opds` paths to the public-cache-free list), `plainly/config.py` (`EPUB_CACHE_DIR = BASE_DIR / 'data' / 'epub-cache'`, env override `PLAINLY_EPUB_CACHE_DIR`)
- Test: `tests/plainly/test_opds_routes.py` (client fixture pattern from `tests/plainly/test_api_routes_characterization.py`)

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces: endpoints `opds.root` `GET /opds` (navigation: "Plain English", "All books"), `opds.plain` `GET /opds/plain?page=N`, `opds.all` `GET /opds/all?page=N` (50 per page, title order), `opds.epub` `GET /opds/books/<int:book_id>.epub`. Also `plainly_build(db, book_id) -> tuple[Path, list]` in `plainly/routes/opds.py` (used by Task 10).

- [ ] **Step 1: Write the failing tests**

```python
def test_root_is_navigation_feed():  # 200, Content-Type starts with 'application/atom+xml', two nav entries
def test_plain_feed_lists_only_plain_books():
def test_all_feed_paginates():  # 51 books → page 1 has rel=next, page 2 has 1 entry
def test_epub_download():  # 200, mimetype application/epub+zip, Content-Disposition attachment; filename="<Title> - <Author>.epub"
def test_unknown_book_404():
def test_links_respect_prefix():  # X-Forwarded-Prefix /plainly → hrefs start with /plainly/opds/
def test_opds_is_not_publicly_cached():  # Cache-Control has no 'public'
```

- [ ] **Step 2: Run** — expect FAIL (404s).
- [ ] **Step 3: Implement** routes; `updated` = latest of book row timestamps available (`created_at` if nothing newer) in RFC 3339.
- [ ] **Step 4: Run** the new file, then the full suite `pytest tests/ -q` — expect PASS, record pass count.
- [ ] **Step 5: Device check (owner present).** Run Plainly locally on `0.0.0.0:5001` only if the owner agrees, or after deploy: in KOReader add catalog `…/plainly/opds`, download one Plain English book, check TOC, pop-ups, illustration. Record result in WORK_LOG.
- [ ] **Step 6: Docs + commit.** `docs/plainly/PRD.md` (KOReader catalog user flow), `docs/plainly/ERD.md` (routes). `git commit -m "feat(plainly): OPDS catalog and EPUB downloads for KOReader"`

## Stage 2: Device passwords and the Distill catalog

### Task 5: Shared device-password store

**Files:**
- Create: `shared/auth/device_passwords.py`
- Test: `tests/shared/test_device_passwords.py`

**Interfaces:**
- Produces: `DevicePasswordStore(path: Path, clock=time.time)` with
  - `create(email: str, label: str) -> tuple[str, str]` → `(id, password)`
  - `check_password(email: str, password: str) -> bool`
  - `check_key(email: str, md5_hex: str) -> bool`
  - `list(email: str) -> list[dict]` (`id, label, created, last_used`)
  - `revoke(email: str, password_id: str) -> bool`
  - `store_for(user_db_path: Path) -> DevicePasswordStore` module function using `DEVICE_PASSWORDS_DB` or default beside `user_db_path`.
  - Both checks update `last_used` on success; email compared lowercase.

- [ ] **Step 1: Write the failing tests**

```python
def test_password_format():  # re.fullmatch(r'[a-hjkmnp-z2-9]{4}(-[a-hjkmnp-z2-9]{4}){3}', pw)
def test_check_password_and_key_share_one_hash():  # check_password(e, pw) and check_key(e, md5(pw).hexdigest()) both True
def test_no_normalisation():  # pw.replace('-', '') and pw.upper() → False
def test_wrong_email_rejected():
def test_revoke():  # after revoke both checks False
def test_last_used_updates():
def test_plaintext_never_stored():  # pw not in file bytes; md5(pw) not in file bytes
def test_two_apps_share_one_file(tmp_path, monkeypatch):  # DEVICE_PASSWORDS_DB set → store_for(a) and store_for(b) see the same rows
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** (chmod 0600 like `PairingStore`). **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(auth): shared device-password store for KOReader"`

### Task 6: Device passwords in `install_pairing` and `/pair/devices`

**Files:**
- Modify: `shared/auth/device_pairing.py` (`install_pairing(..., device_password_endpoints=frozenset())`; `resolve_identity`; `/pair/devices` create/revoke), `shared/templates/shared/kindle/pairing.html` (new section and a `mode='password_created'` view)
- Test: `tests/shared/test_device_password_auth.py` (a minimal Flask app that calls `install_pairing(app, AuthConfig(mode='required', allowed_emails=frozenset({ALLOWED})), user_db, ..., device_password_endpoints={'probe'})` and registers a `probe` view plus a non-listed `private` view; `DEVICE_PASSWORDS_DB` monkeypatched to `tmp_path`)

**Interfaces:**
- Consumes: Task 5.
- Produces: `app.extensions['device_passwords']` (the store); `require_device_password_or_login` behaviour: on endpoints in `device_password_endpoints`, a valid `Authorization: Basic` sets `g.user_id`; missing/invalid → 401 + `WWW-Authenticate: Basic realm="<app_name>"` (when no other identity). Helper `identity_from_kosync_headers(headers) -> Identity | None` exported for Task 10.

- [ ] **Step 1: Write the failing tests**

```python
def test_basic_auth_opens_opds_endpoint():  # register a dummy endpoint in the set; 200 with correct creds
def test_basic_auth_ignored_elsewhere():  # same creds on the library page → 401/redirect as unauthenticated
def test_wrong_or_revoked_password_401_with_challenge():  # WWW-Authenticate: Basic realm="Distill"
def test_malformed_basic_header_is_401():  # 'Basic !!!', 'Basic ' + b64('nocolon'), b64(b'\xff:\xff')
def test_non_allowlisted_email_401():
def test_devices_page_creates_password_with_google_only():  # POST with X-Remote-Email + csrf → page shows password once; Basic-authed request to /pair/devices does not reach it
def test_devices_page_lists_and_revokes():
def test_kosync_header_identity():  # identity_from_kosync_headers({'x-auth-user': e, 'x-auth-key': md5}) → Identity(e)
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** Create/revoke reuse `store.csrf(email, scope)` with scopes `'password-create'`, `'password-revoke'`. The created view shows: password, username (email), catalog URLs, sync URL `https://pengyaochen.com/summra/kosync`, and "Document matching: Binary".
- [ ] **Step 4: Run** new tests + `tests/distill/test_pairing.py` + `tests/shared/test_pchauth_integration.py` — PASS.
- [ ] **Step 5: Docs + commit.** `docs/shared/ERD.md` (auth: device passwords), `docs/shared/PRD.md` (devices page). `git commit -m "feat(auth): KOReader device passwords on /pair/devices"`

### Task 7: Distill EPUB adapter and OPDS routes

**Files:**
- Create: `distill/epub_export.py`, `distill/opds_routes.py`
- Modify: `distill/app_base.py` (register blueprint before nothing else changes order; pass `device_password_endpoints={'opds.root', 'opds.epub', 'opds.cover'}`), `distill/config.py` (`EPUB_CACHE_DIR`, env `DISTILL_EPUB_CACHE_DIR`, default beside `DISTILL_DB` as `<stem>-epub-cache`)
- Test: `tests/distill/test_epub_export.py`, `tests/distill/test_opds_routes.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 6; `DistillDatabase.get_book_by_slug`, `get_chapters`, `get_image`, `list_books`, `books.content_checksum`, cover via `cover_image_id` → `images.name`.
- Produces: `distill_epub_book(db, book_id) -> EpubBook | None` (one element per block, `unit_id = f'u{chapter_id}-{block_index}'`, matching Distill's summary units; Overview (ordinal 0) and Sources chapters included as they are in the web reader); `distill_build(db, book_id) -> tuple[Path, list]`; endpoints `opds.root` `GET /opds`, `opds.epub` `GET /opds/books/<slug>.epub`, `opds.cover` `GET /opds/covers/<slug>.jpg`.

- [ ] **Step 1: Write the failing tests** (use `SAMPLE_BOOK`/`write_book` from `tests/distill/conftest.py`)

```python
def test_blocks_become_elements_with_unit_ids():  # chapter '1. First' → kinds ['p','ul','table','p','image'], unit ids u<cid>-0..4
def test_images_embedded():  # 'images/cover.jpg' in EpubBook.images
def test_opds_root_requires_device_password():  # no auth → 401 Basic challenge; Basic ok → acquisition feed with my-book
def test_epub_and_cover_download_with_password():
def test_google_session_still_works_for_opds():  # X-Remote-Email header → 200
def test_web_pages_still_reject_basic_auth():
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** new files + `pytest tests/distill -q` — PASS.
- [ ] **Step 5: Docs + commit.** `docs/distill/{PRD,ERD}.md`. `git commit -m "feat(distill): OPDS catalog with device-password access"`

### Task 8: Apache exception for Distill OPDS

**Files:**
- Modify: `deploy/distill/distill.conf`, `deploy/distill/RUNBOOK.md`, `deploy/distill/distill.env.example` (`DEVICE_PASSWORDS_DB=/opt/summra/data/device_passwords.db`), `deploy/plainly/service.env.example` (same line)
- Test: `tests/distill/test_distill_apache_conf.py`

- [ ] **Step 1: Write the failing test**

```python
def test_opds_location_skips_oidc_and_scrubs_header():
    # a <LocationMatch "^/distill/opds(/.*)?$"> block exists, contains 'AuthType None', 'Require all granted',
    # 'RequestHeader unset X-Remote-Email', and does NOT contain 'X-Remote-Email %{OIDC_CLAIM_email}'
def test_opds_block_comes_after_distill_location():  # index of the LocationMatch > index of '<Location /distill/>'
def test_env_examples_share_device_password_db():  # both env examples set the same DEVICE_PASSWORDS_DB
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Edit** conf, env examples, RUNBOOK (one paragraph: what the exception exposes and why). **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -m "deploy(distill): Apache exception for the KOReader catalog"`
- [ ] **Step 6: Owner gate.** Stop and show the owner the Apache diff before any deploy. Deploy only with their OK, via `distill.scripts.deploy_code` and the RUNBOOK's Apache steps; then on the Oasis: create a password, add `…/distill/opds`, download a book, revoke, confirm 401.

## Stage 3: Position sync

### Task 9: Partial MD5, builds table and XPointer translation

**Files:**
- Create: `shared/kosync/__init__.py`, `shared/kosync/digest.py`, `shared/kosync/builds.py`, `shared/kosync/xpointer.py`
- Modify: `shared/epub/cache.py` (on build, record `partial_md5` + map in the app's builds table via an optional `on_build(md5: str, position_map: list)` callback)
- Test: `tests/shared/test_kosync_digest.py`, `tests/shared/test_kosync_builds.py`, `tests/shared/test_kosync_xpointer.py`

**Interfaces:**
- Produces:
  - `partial_md5(data: bytes) -> str` — MD5 over `data[o:o+1024]` for `o in [0] + [1024 << (2*i) for i in range(11)]`, stopping at the first `o >= len(data)`.
  - `EpubBuilds(conn_factory)` (table `epub_builds(document_md5 TEXT PRIMARY KEY, book_id INTEGER NOT NULL, source_checksum TEXT NOT NULL, position_map TEXT NOT NULL, created TIMESTAMP)` created on init) with `record(md5, book_id, checksum, position_map)`, `get(md5) -> dict | None` (`book_id, position_map`), `latest(book_id) -> dict | None`.
  - `xpointer_to_unit(xpointer: str, position_map) -> str | None` — parses `/body/DocFragment[n]/body/<tag>[k]...`; element without unit → first unit of that chapter; malformed/out of range → None.
  - `unit_to_xpointer(unit_id: str, position_map) -> tuple[str, float] | None` — `('/body/DocFragment[n]/body/<tag>[k]/text().0', percentage)`, percentage = unit's index among all units / total units.

- [ ] **Step 1: Write the failing tests**

```python
def test_partial_md5_small_file():  # 100 bytes → md5(data[0:1024])
def test_partial_md5_samples_offsets():  # 20_000 bytes → md5(data[0:1024]+data[1024:2048]+data[4096:5120]+data[16384:17408])
def test_partial_md5_of_known_fixture():  # tests/shared/fixtures/kosync/sample.epub vs value recorded from KOReader's metadata.epub.lua (filled in Step 5)
def test_xpointer_round_trip():  # unit_to_xpointer then xpointer_to_unit returns same unit, for first, middle, last
def test_xpointer_inside_illustration_maps_to_first_unit():  # .../body/img[1] → first unit of that chapter
def test_xpointer_with_text_offset_and_nested_path():  # '/body/DocFragment[2]/body/p[3]/em/text().5' → unit of p[3] in chapter 2
def test_malformed_or_out_of_range_xpointer_is_none():
def test_builds_record_and_latest():
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS (fixture test skipped until Step 5 with `pytest.skip` only if the value file is absent).
- [ ] **Step 5: Device check.** Copy one built EPUB to the Oasis, open it once, read `partial_md5_checksum` from its `.sdr/metadata.epub.lua`, save the EPUB as the fixture and the value in `tests/shared/fixtures/kosync/sample.md5`. Run the fixture test — PASS. If it differs, fix `partial_md5` and the design doc.
- [ ] **Step 6: Commit** `git commit -m "feat(kosync): KOReader partial MD5, EPUB build registry, XPointer mapping"`

### Task 10: Sync routes

**Files:**
- Create: `shared/kosync/routes.py`, `shared/kosync/store.py`
- Modify: `shared/auth/user_models.py` (`VALID_CAUSES` += `'koreader_sync'`), `plainly/app_base.py`, `distill/app_base.py` (register `kosync_blueprint`)
- Test: `tests/shared/test_kosync_routes.py`

**Interfaces:**
- Consumes: Tasks 6 (`identity_from_kosync_headers`, allowlist), 9; `user_db.apply_mutation`, `get_book_projection`, `content_db.resolve_reader_marker`.
- Produces:
  - `KosyncProgress(user_db_path)` table `koreader_progress(user_id, document_md5, progress, percentage, device, device_id, updated REAL, PRIMARY KEY(user_id, document_md5))`; `save(...)`, `get(user_id, md5)`, `latest_for_documents(user_id, md5s) -> dict | None`.
  - `kosync_blueprint(content_db_getter, user_db, builds: EpubBuilds, sync_mode: Callable[[int], str], peer_url: str | None) -> Blueprint` mounted at `/kosync`, blueprint name `kosync`. It authenticates itself with `identity_from_kosync_headers`; each app adds its `kosync.*` endpoints to `install_pairing`'s `public_endpoints` so Distill's required-mode hook does not answer 401 first (test `test_distill_required_mode_does_not_block_kosync`). Distill passes `peer_url='http://127.0.0.1:5001/kosync'` from env `KOSYNC_PEER_URL`; Plainly passes `None`.
  - Forwarding: for a PUT/GET whose document is not in `builds`, if `peer_url` is set, forward the same method, path, body and `x-auth-*` headers with a 3 s timeout; on connection error or timeout answer as unknown (`{}` for GET, store-and-ack for PUT).

- [ ] **Step 1: Write the failing tests** (Flask test clients for both apps; the Plainly peer reached through a monkeypatched forwarder that calls the Plainly test client)

```python
def test_users_create_refused(): assert put/post → 403
def test_users_auth_ok_and_401():
def test_put_then_get_same_document_returns_exact_raw_record():
def test_put_writes_web_progress_in_mapped_mode():  # projection mode 'plain' current_marker.paragraph_id == unit; book status not 'finished'
def test_web_newer_than_kindle_wins_on_get():  # apply a web mutation after the PUT → GET returns unit_to_xpointer(web unit)
def test_side_by_side_web_position_counts_for_plainly():
def test_summary_mode_web_progress_ignored_for_plainly():
def test_old_build_position_maps_to_current_units():  # PUT on build A, GET on build B of same book → translated xpointer
def test_unmappable_position_kept_raw_without_web_write():
def test_plainly_document_forwarded_from_distill():
def test_unknown_document_returns_empty_even_if_peer_down():  # GET → 200 {}
def test_bad_key_401():
def test_distill_required_mode_does_not_block_kosync():  # Distill app in mode 'required', valid x-auth headers → 200
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** Web write: `resolve_reader_marker(book_id, {'mode': m, 'paragraph_id': '<cid>.<ord>', 'offset': 0})`, mutation `{'book_id', 'mode', 'mutation_id': uuid4, 'device_id': 'koreader-'+device_id, 'device_sequence': int(time.time()*1000), 'base_revision': current mode revision, 'event_cause': 'koreader_sync'}`; retry once on `conflict` with the new revision. Unit id ↔ paragraph id: `u<cid>-<ord>` ↔ `<cid>.<ord>`. GET timestamps compare `koreader_progress.updated` with `mode_reading_state.current_updated_at` (UTC).
- [ ] **Step 4: Run** new tests, then `pytest tests/ -q` — PASS, record count.
- [ ] **Step 5: Docs + commit.** `docs/shared/ERD.md` (sync), `docs/shared/PRD.md` (sync user flow). `git commit -m "feat(kosync): KOReader progress sync with web reader translation"`

### Task 11: `/summra/kosync` Apache fragment and rollout

**Files:**
- Create: `deploy/summra/kosync.conf`
- Modify: `deploy/distill/RUNBOOK.md` (install step for the fragment), `deploy/distill/distill.env.example` (`KOSYNC_PEER_URL=http://127.0.0.1:5001/kosync`), `deploy/README.md` (list the fragment)
- Test: `tests/shared/test_kosync_apache_conf.py`

- [ ] **Step 1: Write the failing test**

```python
def test_kosync_fragment_proxies_to_distill_without_oidc():
    # flat 'ProxyPass /summra/kosync/ http://127.0.0.1:5002/kosync/' and ProxyPassReverse;
    # <Location /summra/kosync/> has 'AuthType None', 'Require all granted', 'RequestHeader unset X-Remote-Email'
def test_nothing_else_under_summra():  # no other ProxyPass/Alias for '/summra/' in deploy/**/*.conf
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Write** the fragment and docs. **Step 4: Run** — PASS. **Step 5: Commit** `git commit -m "deploy: /summra/kosync Apache fragment"`
- [ ] **Step 6: Owner gate, then device acceptance.** Show the owner the fragment; deploy with their OK via `deploy_code` + RUNBOOK. On both Kindles: set Progress sync server `https://pengyaochen.com/summra/kosync`, log in, Document matching = Binary. Read a few pages on the Oasis → open on the Paperwhite (lands there) → open on the web (same paragraph) → read further on the web → reopen on the Oasis (offered the newer position). Record results in WORK_LOG.

---

## Self-review notes

- Spec coverage: device passwords (5, 6), Apache (8, 11), EPUB builder incl. reproducibility, ids, position map, pop-ups, illustrations (1, 2), adapters (2, 7), OPDS (3, 4, 7), sync protocol, forwarding, builds, translation, newest-wins, no finish (9, 10), verification on devices (4, 8, 9, 11), docs per task.
- Proportion: plan pins names, values and tests; bodies left to the implementer except the partial-MD5 offsets and the mutation payload, which the code cannot infer.
