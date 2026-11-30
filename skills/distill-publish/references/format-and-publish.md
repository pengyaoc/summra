# Format and publishing reference

## Format v1

The active checkout's `distill/book_format.py` is authoritative. Minimal article:

```json
{
  "format": 1,
  "slug": "example-research-2026-10-31",
  "title": "Example Research",
  "author": "Author as credited by the source",
  "lang": "en",
  "categories": ["Equity research"],
  "overview": [],
  "parts": [{
    "title": null,
    "chapters": [{
      "title": "Source section title",
      "blocks": [
        {"type": "p", "text": "Complete source paragraph."},
        {"type": "h", "text": "Source subheading"},
        {"type": "ul", "items": ["First item", "Second item"]},
        {"type": "table", "presentation": "grid",
         "header": ["Metric", "Value"], "rows": [["Revenue", "$100 million"]]}
      ]
    }]
  }],
  "sources": [{"type": "p", "text": "Original title, credited author, date, and source URL where available. Published in full; formatting adapted for Distill."}]
}
```

Use actual source attribution, not the example values. `author` may be omitted; never guess authorship. `lang` is two lowercase letters. The format permits omitting `cover`, but this workflow creates a dated cover by default: add `"cover": "images/cover.png"` (or a real JPEG path) after saving the artwork there. See the entrypoint's Dated covers section for date selection and cover-only update safeguards. Empty `overview` creates no Overview chapter; nonempty `sources` adds a terminal Source chapter. Preserve the original bibliography in the original text even when adding provenance here.

Block shapes:

| Type | Fields |
| --- | --- |
| `p`, `h`, `quote` | `text`: string |
| `ul`, `ol`, `keypoints` | `items`: list of strings |
| `table` | `header`: list of strings; `rows`: list of lists of strings; optional `presentation`: `grid` |
| `image` | `src`: `images/<filename>.jpg` or `.png`; optional `caption`: string |

All cell values are strings. Check rectangularity yourself; the validator does not enforce equal row lengths. Plain tables without `presentation: "grid"` keep the existing labeled flow presentation. `keypoints` is supported, but not required for a full-content publication. Images are validated by actual file encoding, not extension alone. Inline text accepts `**bold**` and `*italic*`; unbalanced markers, HTML, and Markdown hyperlinks fail validation. Unsupported headings/lists/formulas require a faithful adaptation, not deletion.

## Commands and staging

Run from the repository root with its existing virtual environment. Replace `/path/to/staged-entry` and scratch paths with real task paths:

```bash
venv/bin/python -m distill.scripts.push_book /path/to/staged-entry --dry-run
venv/bin/python -m distill.scripts.push_book /path/to/staged-entry --db /tmp/distill-publish-TASK/content.db
```

The scratch import writes only the selected content DB and its associated media directory. For a preview, run the app with both scratch DB paths and an unused port:

```bash
DISTILL_DB=/tmp/distill-publish-TASK/content.db DISTILL_USER_DB=/tmp/distill-publish-TASK/users.db PORT=5003 venv/bin/python -m distill.app
```

Inspect `/books/<slug>` and its reader; production adds `/distill`. Confirm current app configuration if the preview requires authentication. Do not change production auth to make testing easier.

## Catalog preflight and deployment

Read settings from gitignored `deploy/distill/deploy.local.env`; the shape is documented in `deploy/distill/deploy.local.env.example`. Do not print secrets, commit that file, or invent VM coordinates. The current owner's usual VM is `wordpress-2-vm`, repo `/opt/summra`; trust the current config over this historical hint.

**The live DB is the source of truth for book text.** Publishing imports straight into it from any machine (the Mac or a cloud agent's VM); no local DB is involved, so there is no local/live catalog to reconcile first. For read-only inspection use `sqlite3.Connection.backup()` rather than `cp` on an open SQLite DB (WAL can hold committed data). A useful live inventory, read on the VM:

```sql
SELECT id, slug, title, author, lang, sources, categories, content_checksum
FROM books ORDER BY id;
```

Preflight: check whether the slug is already live. A new entry needs no flag. Updating a live entry needs `--replace`, and only when the request is to update that entry. Re-importing a slug keeps the book ID and chapter IDs by ordinal, not by heading text; do not casually reorder an existing entry.

```bash
venv/bin/python -m distill.scripts.push_book /path/to/staged-entry --deploy             # new entry
venv/bin/python -m distill.scripts.push_book /path/to/staged-entry --deploy --replace   # update a live entry
```

This validates locally and backs up the live databases (`media_transfer backup`). It uploads the folder as one SHA256-checked tarball and imports it on the VM, as the service user, with the VM's own `push_book`, into the live DB with Distill still running. Then it checks integrity, that the slug is live under the id the VM assigned, and that the app still returns 401, and it prints the URL. Only this entry changes. Account/progress databases are backed up, not changed. A slug that is already live without `--replace` stops it before anything changes. Nothing locks the live DB, so avoid two publishers at once.

If it fails, read which step failed (the message names it) before retrying; the live DB backup is `backups/distill-latest.tar.gz` beside it on the VM. Fix the concrete failure. Stop on missing deployment access and report the actionable blocker. From a cloud agent's VM, `deploy/distill/RUNBOOK.md` ("From a cloud agent's VM") lists the gcloud login, `DISTILL_VM_SSH_USER` / `DISTILL_VM_IAP` settings and known gotchas.

Expected final link: `https://pengyaochen.com/distill/books/<slug>`. Validate it with the authenticated reader; a sign-in redirect alone does not prove the entry exists. Use the existing reader manifest/segment requests observed in browser or route tests rather than inventing endpoint paths. No separate EPUB export is needed for Distill's Kindle browser mode.
