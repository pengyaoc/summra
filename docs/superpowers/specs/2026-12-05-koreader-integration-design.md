# KOReader integration: OPDS catalogs, EPUB export, device passwords, position sync

Date: 2026-12-05. Status: draft for owner approval.

## Intent

The owner reads on jailbroken Kindles (Paperwhite 3, Oasis) that already run
KOReader. Today both apps reach the Kindle through the stock web browser,
which needs a custom launcher, calibration and an always-on connection.
Instead, KOReader should download Plainly and Distill books as ordinary EPUB
files and read them offline with its own e-ink reader.

Only the owner and their Kindles use this. There are no other accounts.

## Goals

- Each app publishes an OPDS catalog that KOReader's built-in catalog
  browser (Search → OPDS catalog → Add catalog) can list and download from.
- Each book downloads as a valid EPUB that reads well in KOReader.
- Plainly books read as Plain English. Tapping a marker after a paragraph
  shows the original paragraph in KOReader's footnote pop-up.
- Distill, which is owner-only, is reachable from KOReader with a
  per-device password that the owner creates and revokes in a browser.
- Reading position syncs between the Kindles and the web reader, to the
  paragraph, through KOReader's built-in progress sync (owner chose
  "Kindles and web", 2026-12-05).

## Non-goals (v1)

- Live sync. KOReader sends and fetches positions on its own schedule
  (opening and closing a book, every few page turns), not continuously.
- Marking a book finished from KOReader. The web's completion rules (dwell
  time, reaching the end in order) stay web-only. KOReader reading sets the
  book to "reading".
- Syncing highlights, notes or bookmarks.
- Audio. KOReader cannot play text-synced audio.
- Summaries in Plainly EPUBs (`summary` units).
- A username/password login for browsers. Browsers keep using Google.
- Covering apps that do not use `shared/auth`.

## Anti-goals

- A device password that works beyond the KOReader routes. It must never
  open the web UI or `/pair/devices`, and must never create or revoke passwords.
- Any change that weakens Google sign-in for the rest of `/distill/`.
- A second copy of the paragraph-pairing logic.

## Approaches considered

1. **Device passwords in `shared/auth` (chosen).** They are managed on the
   existing Google-protected `/pair/devices` page and checked by the app
   (HTTP Basic auth) on the KOReader routes only. Apache gets a narrow no-OIDC
   exception for those routes, like `/pair` today. Revoking takes one click.
   Kindle browser pairings and KOReader passwords appear in one list. It
   covers every app built on `shared/auth`.
2. **Apache `AuthType Basic` with an htpasswd file.** It needs no app code
   and works for any app on the VM. Rejected: there is no management page,
   and adding or revoking a device means hand-editing the file on the VM
   over SSH, which the repo's deploy rules forbid.
3. **A main username/password login for every app and browser.** Rejected:
   the owner is the only user and already uses Google. It adds a browser
   attack surface for no benefit. KOReader would also store the main
   password in plain text.

## Design

### 1. Device passwords (`shared/auth/device_pairing.py`)

- New table `device_passwords` in one **shared** SQLite file for all apps
  on the VM: `/opt/summra/data/device_passwords.db`. Both services run as
  the same user with `ReadWritePaths=/opt/summra/data`. The path is set by
  the env var `DEVICE_PASSWORDS_DB`; locally it defaults beside each user DB.
  Columns: `id` (random), `email`, `label`, `secret_hash`, `created`,
  `last_used`. No expiry.
- `secret_hash` is SHA-256 of the lowercase hex MD5 of the exact password.
  KOReader's sync plugin sends only `md5(password)` (header `x-auth-key`),
  while the catalog sends the password itself (Basic auth). Storing a hash
  of the MD5 lets one stored value check both. The password must be typed
  exactly as shown, dashes included, with no normalisation.
- Password format: 16 random characters from a lowercase alphabet with no
  look-alike characters (no `0/o`, `1/l/i`), shown as four groups of four,
  e.g. `k7qm-3xtd-9wpa-r2hv` (~78 bits). Because the password is random, a
  fast hash is enough. No bcrypt is needed.
- `/pair/devices` (still Google-only via Apache `OIDCUnAuthAction auth`)
  gains a "New KOReader password" form with a label field. The password is
  shown once on the next page together with the catalog URL and username to
  enter. The list shows each password's label, created and last-used dates,
  and a Revoke button. Create and revoke both use the existing CSRF scheme,
  with new scopes.
- One password works for every app (catalogs and sync). KOReader has a
  single sync-server setting, so sync needs a password that covers both
  apps (see 6). `/pair/devices` on either app shows and manages the same
  list. Kindle browser pairings stay per app, unchanged.
- Checking: `install_pairing` gains a `device_password_endpoints` set. For
  requests to those endpoints only, `resolve_identity` reads
  `Authorization: Basic` and checks it as follows:
  - The username must equal an allowlisted email (case-insensitive).
  - The password's hash must match a non-revoked row for that email.
  - On success it sets `g.user_id` and updates `last_used`.
  - On failure it returns `401` with `WWW-Authenticate: Basic realm="<App>"`.
    KOReader shows its login prompt on that response.
  - The header is ignored on every other endpoint.
  - The sync routes check `x-auth-user` / `x-auth-key` the same way (see 6).
- No rate limiting: a ~78-bit random password cannot be guessed online.
  Failed attempts are logged with the source IP.

### 2. Apache

- `deploy/distill/distill.conf`: add a `LocationMatch` for the Distill OPDS
  routes (`^/distill/opds(/.*)?$`) with `AuthType None`,
  `Require all granted`, and `RequestHeader unset X-Remote-Email`. It must
  also pass the `Authorization` header through to gunicorn (verify that
  `mod_proxy` forwards it, which it does by default). Downloads live under
  that prefix: `/distill/opds/books/<slug>.epub`.
- Sync lives at the platform path `/summra/kosync/` (owner, 2026-12-05:
  Summra is the platform name, so the sync address belongs to neither app).
  A new fragment `deploy/summra/kosync.conf`, installed next to the others
  in `/etc/apache2/service-locations/`, has a flat
  `ProxyPass /summra/kosync/ http://127.0.0.1:5002/kosync/` (+ Reverse) and a
  `<Location /summra/kosync/>` with `AuthType None`, `Require all granted`,
  `RequestHeader unset X-Remote-Email` and `X-Forwarded-Proto https`. Nothing
  else is served under `/summra/`.
- Plainly: its reading is already public, so no Apache change. The Plainly
  catalog is anonymous. It also accepts a device password, so it is ready
  for sync later.
- The Apache change is reviewed with the owner before it is deployed.

### 3. EPUB builder (`shared/epub/`)

- Hand-written EPUB 3 with the standard library `zipfile`, with no new
  dependency. Output is reproducible: fixed zip timestamps, sorted entries,
  `mimetype` stored first and uncompressed, and a stable `dc:identifier`
  (`urn:<app>:<book id or slug>`). The same content gives the same bytes.
- Each top-level element in a chapter body that belongs to a web reader
  paragraph (unit) gets `id="u<chapter_id>-<ordinal>"`. The chapter body is
  kept flat (`h1`, illustration, then the unit elements, then footnote
  asides), so KOReader positions are easy to map back.
- Every build records a **position map**: for each chapter file (its spine
  index), the ordered list of top-level elements as `(tag, index among
  same-tag siblings, unit id)`. It is stored with the build (see 6).
- Input is an app-neutral book: title, author, language, cover image bytes,
  and chapters. Each chapter has an optional part title, a title and a list
  of blocks. The builder writes one XHTML file per chapter, `nav.xhtml`
  (table of contents with part/chapter nesting), `content.opf` and a small
  stylesheet. KOReader applies its own fonts and margins, so the stylesheet
  sets only structure.
- Block → XHTML: `p`, `h`, `ul`, `ol`, `quote` (`blockquote`), `keypoints`
  (a titled `aside`-style list), `table` (a real `table` with a `thead`
  header row; KOReader's engine splits tables across pages, so nothing
  scrolls), and `image` (`img` with alt text, file copied into the EPUB).
  Inline `**bold**` / `*italic*` become `strong`/`em`. All text is
  XML-escaped.
- Plainly pop-ups: each Plain English paragraph is followed by a
  superscript `<a epub:type="noteref" href="#o-N">`. The original paragraph
  sits at the end of the same chapter file in
  `<aside epub:type="footnote" id="o-N">`, which KOReader shows as a
  pop-up and hides from the normal page flow.
- Caching: built on request, cached on disk under the app's data dir,
  keyed by app, book and a content checksum. Distill uses its stored
  `content_checksum`. Plainly uses the reader index's `source_checksum`
  from `ensure_reader_content`. A republished book gets a new file the next
  time it is requested.

### 4. Content adapters

- **Distill**: book row plus `chapters.blocks` (already block JSON), images
  from the existing media store, cover from `cover_image_id`.
- **Plainly**: paragraphs come from `_reader_chapter_units` (the single
  pairing function the side-by-side reader uses), so row i pairs `plain[i]`
  with `original[i]`. Rules:
  - Book with Plain English: each chapter is Plain English paragraphs with
    pop-up originals. A `None` (gap) in `plain` shows the original paragraph
    inline with no pop-up.
  - Book without Plain English: original paragraphs only, no pop-ups.
  - Verse books: an original passage keeps its line breaks (`<br/>`) inside
    the pop-up.
  - Part titles come from `section_title`. The cover comes from the existing
    cover image.
  - Chapter illustrations are included (owner, 2026-12-05). When
    `illustration_url` is set, the file it names under
    `plainly/config.ILLUSTRATIONS_DIR` (`/static/illustrations/<book>/<n>.png`)
    is copied into the EPUB and shown full-width after the chapter title,
    the same place the web reader shows it. If the file is missing, that
    chapter is built without its illustration and a warning is logged; the
    download does not fail. Large PNGs are downscaled (max 1400 px, like
    Distill's figures) to keep the EPUB small.
  - Builder's call: whether a book with Plain English also offers an
    "original only" download.

### 5. OPDS catalogs

- OPDS 1.2 Atom feeds, rendered from Jinja templates.
  - Distill: `/distill/opds`, an acquisition feed of all books, newest first.
  - Plainly: `/plainly/opds`, a navigation feed with "Plain English" and
    "All books", each an acquisition feed paginated with `rel="next"`
    (Plainly has many books).
- Each entry has: title, author, language, `updated` (the book's last
  content change, so a newer version is visible), a cover and thumbnail link
  to the existing cover routes, and an acquisition link
  `type="application/epub+zip"`.
- The cover routes must also be reachable with device-password auth (Distill
  covers live under the owner-only prefix). Builder's call: serve covers
  under `/opds/` or add the existing cover endpoint to the device-password
  set and Apache exception.
- The EPUB response has `Content-Disposition: attachment;
  filename="<Title> - <Author>.epub"`, so KOReader saves a readable name.

### 6. Position sync (KOReader progress sync ↔ web reader)

KOReader's progress-sync plugin talks to one custom server URL, set in
KOReader as `https://pengyaochen.com/summra/kosync` with the owner's email
and device password. The setting "Document matching" must be **Binary**.

**Protocol (checked 2026-12-05 against KOReader master,
`plugins/kosync.koplugin/{main.lua,KOSyncClient.lua,api.json}`):** the
server URL, username and key live in one global `kosync.lua` settings file.
There is a single `custom_server`, with no per-book or per-folder choice,
which is why one URL fronts both apps. Every request carries `x-auth-user`,
`x-auth-key` (`md5(password)`) and `accept: application/vnd.koreader.v1+json`.
The PUT body may also carry an optional `metadata` object (`filename`,
`title`, `authors`), which is ignored. Binary matching (the default) uses the
`partial_md5_checksum` KOReader stores per book.
- `GET /users/auth`: 200 `{"authorized": "OK"}` when `x-auth-user` (email)
  and `x-auth-key` (`md5(password)`) match a device password, else 401.
- `POST /users/create`: always refused (403). Accounts are not created from
  KOReader.
- `PUT /syncs/progress` with `{document, progress, percentage, device,
  device_id}`: store it and answer `{document, timestamp}`.
- `GET /syncs/progress/<document>`: answer `{document, progress, percentage,
  device, device_id, timestamp}`, or `{}` when nothing is known.

**Where it lives:** the sync routes are shared code (`shared/kosync/`),
installed in both apps. Apache sends `/summra/kosync/` to Distill's copy
(builder's call: Distill or Plainly as the receiving app; nothing else in
the design depends on which). A document that
Distill does not know is forwarded over loopback (`127.0.0.1:5001`) to
Plainly's copy, with the same auth headers. That works because device
passwords are shared (see 1). Each app answers only for its own books.

**Builds table (per app content DB):** `epub_builds(document_md5 PK,
book_id, source_checksum, position_map JSON, created)`. `document_md5` is
KOReader's "Binary" partial MD5 of the EPUB file (`util.partialMD5`): MD5
over 1024-byte samples at offsets `0, 1024, 4096, 16384, …` (`1024 << 2i`
for `i = 0..10`, plus offset 0 for `i = -1`, because LuaJIT's `lshift` by a
negative count wraps to 0), stopping at the first offset past the end of the
file. Check it on the Oasis against the `partial_md5_checksum` KOReader
writes in the book's `.sdr/metadata.epub.lua`. Old builds stay in the table, so a Kindle with an older download of
a book still maps correctly.

**Raw store (per app user DB):** `koreader_progress(user_id, document_md5,
progress, percentage, device, device_id, updated)`, the last record per
document, kept exactly as KOReader sent it.

**On PUT:**
1. Save the raw record.
2. Translate `progress` (an XPointer such as
   `/body/DocFragment[4]/body/p[12]/text().38`) through that build's
   position map: `DocFragment[n]` gives the chapter file, the first step
   under `body` gives the top-level element, and the element gives the unit.
   A position inside a non-unit element (title, illustration) maps to the
   chapter's first unit.
3. Write it to the web reader as a normal progress update
   (`user_db.apply_mutation`) with `device_id = "koreader-<device_id>"` and
   `event_cause = "koreader_sync"`, based on the current revision so it
   always lands as the latest. Mode: Plainly `plain` (or `original` for a
   book without Plain English); Distill `summary`, its only mode. It never
   sets "finished".
4. A position that cannot be mapped (unknown build, malformed XPointer)
   keeps the raw record and skips the web write. It never fails the PUT.

**On GET for document D:** take the newest of:
- the raw record for D (returned exactly, so Kindle ↔ Kindle on the same
  download is exact);
- the newest raw record for another build of the same book, translated
  through its own map to a unit, then back through D's map;
- the web reader's position for that book, in the mapped mode and in
  side-by-side (Plainly; side-by-side row i is paragraph i), translated
  through D's map.

A unit becomes `/body/DocFragment[n]/body/<tag>[k]/text().0`, with
`percentage` from the unit's place in the book. Most recent wins, which
matches KOReader's own rule. Web progress in Plainly's `summary` mode is
ignored (summaries are not in the EPUB).

## Verification

- Unit tests (pytest, test first):
  - device password create, check, revoke and scope (a password is rejected
    on a non-KOReader endpoint, and on `/pair/devices`);
  - wrong email, revoked password and missing header all give 401;
  - EPUB is reproducible (two builds give the same bytes);
  - every block type renders;
  - Plainly pop-up pairing, including gaps, a book without Plain English,
    and verse;
  - a chapter illustration is embedded, and a missing illustration file is
    skipped without failing the build;
  - OPDS feeds parse as Atom with the expected links;
  - sync: auth via `x-auth-key`; `users/create` refused; PUT then GET round
    trip; XPointer ↔ unit translation (start, middle, a position inside the
    illustration, an unknown build); web-newer vs Kindle-newer on GET; an
    old build mapped to a new one; a Plainly document forwarded from
    Distill's endpoint; the partial MD5 matches a value computed by
    KOReader's own algorithm on a fixture file.
- `epubcheck` on one Distill book (with a table and an image) and one Plainly
  Plain English book: 0 errors.
- On the Oasis: add both catalogs, download one book from each, check the
  table of contents, tables, images and pop-ups, then revoke the password
  and confirm the Distill catalog refuses it.
- Sync on the devices: read a few pages on the Oasis, open the same book on
  the Paperwhite and on the web, and check each lands at that paragraph;
  then read further on the web and confirm KOReader offers the newer
  position.
- Docs: `docs/shared/ERD.md` + `PRD.md` (EPUB builder, device passwords),
  `docs/plainly/*`, `docs/distill/*` (catalogs), `deploy/distill/RUNBOOK.md`
  (Apache exception), `WORK_LOG.md`.

## Suggested order

1. `shared/epub` builder plus the Plainly adapter and Plainly OPDS (public,
   with no auth work). Try it on the Oasis.
2. Device passwords plus the Distill adapter, Distill OPDS and the Apache
   exception.
3. Position sync: builds table and position maps, the sync routes, the
   Distill → Plainly forward, and the web-reader translation.

## Left to the builder

The exact OPDS template markup, the stylesheet, cache directory layout and
eviction, page size for Plainly feeds, the form copy on `/pair/devices`, and
the two "builder's call" items above.
