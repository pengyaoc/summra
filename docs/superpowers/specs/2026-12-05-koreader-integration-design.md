# KOReader integration: OPDS catalogs, EPUB export, device passwords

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

## Non-goals (v1)

- Reading-position sync (KOReader's sync-server endpoints). The design keeps
  it possible later: EPUBs are byte-for-byte reproducible, and device
  passwords identify the owner.
- Audio. KOReader cannot play text-synced audio.
- Summaries in Plainly EPUBs (`summary` units).
- A username/password login for browsers. Browsers keep using Google.
- Covering WordPress pages or other apps that do not use `shared/auth`.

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

- New table `device_passwords` in the existing `PairingStore` DB: `id`
  (random), `email`, `label`, `secret_hash` (SHA-256 of the password, like
  `device_sessions.token_hash`), `created`, `last_used`. No expiry.
- Password format: 16 random characters from a lowercase alphabet with no
  look-alike characters (no `0/o`, `1/l/i`), shown as four groups of four,
  e.g. `k7qm-3xtd-9wpa-r2hv` (~78 bits). The check ignores dashes and case.
  Because the password is random, a fast hash is enough. No bcrypt is needed.
- `/pair/devices` (still Google-only via Apache `OIDCUnAuthAction auth`)
  gains a "New KOReader password" form with a label field. The password is
  shown once on the next page together with the catalog URL and username to
  enter. The list shows each password's label, created and last-used dates,
  and a Revoke button. Create and revoke both use the existing CSRF scheme,
  with new scopes.
- Passwords are per app, like pairings today: a Distill password does not
  work on Plainly.
- Checking: `install_pairing` gains a `device_password_endpoints` set. For
  requests to those endpoints only, `resolve_identity` reads
  `Authorization: Basic` and checks it as follows:
  - The username must equal an allowlisted email (case-insensitive).
  - The password's hash must match a non-revoked row for that email.
  - On success it sets `g.user_id` and updates `last_used`.
  - On failure it returns `401` with `WWW-Authenticate: Basic realm="<App>"`.
    KOReader shows its login prompt on that response.
  - The header is ignored on every other endpoint.
- No rate limiting: a ~78-bit random password cannot be guessed online.
  Failed attempts are logged with the source IP.

### 2. Apache

- `deploy/distill/distill.conf`: add a `LocationMatch` for the Distill OPDS
  routes (`^/distill/opds(/.*)?$`) with `AuthType None`,
  `Require all granted`, and `RequestHeader unset X-Remote-Email`. It must
  also pass the `Authorization` header through to gunicorn (verify that
  `mod_proxy` forwards it, which it does by default). Downloads live under
  that prefix: `/distill/opds/books/<slug>.epub`.
- Plainly: its reading is already public, so no Apache change. The Plainly
  catalog is anonymous. It also accepts a device password, so it is ready
  for sync later.
- The Apache change is reviewed with the owner before it is deployed.

### 3. EPUB builder (`shared/epub/`)

- Hand-written EPUB 3 with the standard library `zipfile`, with no new
  dependency. Output is reproducible: fixed zip timestamps, sorted entries,
  `mimetype` stored first and uncompressed, and a stable `dc:identifier`
  (`urn:<app>:<book id or slug>`). The same content gives the same bytes.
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
    cover image. Chapter illustrations are left out of v1.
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

## Verification

- Unit tests (pytest, test first):
  - device password create, check, revoke and scope (a password is rejected
    on a non-KOReader endpoint, and on `/pair/devices`);
  - wrong email, revoked password and missing header all give 401;
  - EPUB is reproducible (two builds give the same bytes);
  - every block type renders;
  - Plainly pop-up pairing, including gaps, a book without Plain English,
    and verse;
  - OPDS feeds parse as Atom with the expected links.
- `epubcheck` on one Distill book (with a table and an image) and one Plainly
  Plain English book: 0 errors.
- On the Oasis: add both catalogs, download one book from each, check the
  table of contents, tables, images and pop-ups, then revoke the password
  and confirm the Distill catalog refuses it.
- Docs: `docs/shared/ERD.md` + `PRD.md` (EPUB builder, device passwords),
  `docs/plainly/*`, `docs/distill/*` (catalogs), `deploy/distill/RUNBOOK.md`
  (Apache exception), `WORK_LOG.md`.

## Suggested order

1. `shared/epub` builder plus the Plainly adapter and Plainly OPDS (public,
   with no auth work). Try it on the Oasis.
2. Device passwords plus the Distill adapter, Distill OPDS and the Apache
   exception.
3. Later, separately: reading-position sync.

## Left to the builder

The exact OPDS template markup, the stylesheet, cache directory layout and
eviction, page size for Plainly feeds, the form copy on `/pair/devices`, and
the two "builder's call" items above.
