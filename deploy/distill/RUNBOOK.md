# Deploying Distill (same VM)

> Moved from `CLAUDE.md` on 2026-11-11 so agent instructions stay short. `CLAUDE.md` links here; this file is the source of truth.

Distill is the owner-only summary reader at `/distill` on the same host. It shares Plainly's checkout, venv and `<SERVICE_USER>`, but runs its own gunicorn.

**Shape:**
- **Service.** Unit `<DISTILL_UNIT>`, a systemd *user* unit for `<SERVICE_USER>`, installed from `deploy/distill/distill.service`. It runs `gunicorn -c deploy/gunicorn_config.py distill.app_prod:app`.
- **Settings.** `EnvironmentFile=<REMOTE_REPO_PATH>/distill.env` is VM-only, mode 600, and made from `deploy/distill/distill.env.example`. It sets:
  - `GUNICORN_BIND=127.0.0.1:<DISTILL_PORT>`, plus its own `GUNICORN_PROC_NAME` and `GUNICORN_PIDFILE`
  - absolute `DISTILL_DB` / `DISTILL_USER_DB` under `<REMOTE_REPO_PATH>/data/`
  - `DISTILL_AUTH_MODE=required`, `DISTILL_ALLOWED_EMAILS=<owner email>`
- **Apache.** The fragment `/etc/apache2/service-locations/distill.conf` is installed from `deploy/distill/distill.conf`.
  - It sets `OIDCUnAuthAction auth`, so signed-out visitors go to Google sign-in.
  - Everything is proxied to gunicorn, static files included. There is no Apache `Alias`: Distill's static files must not skip sign-in or be cached `public`.
- **App guard.** `distill.app_prod` refuses to start unless the auth mode is `required`, and the app returns 403 to any non-allow-listed email.
- **Database.** `distill.db` holds the content; images and audio are files in `distill-media/`. **The live DB is the source of truth for book text** (since 2026-11-30). Every machine, the Mac or a cloud agent's VM, publishes by importing into it directly, and nothing ever sends book text from a local DB to the VM. **A local `data/distill.db` is staging**: use it for tests and previews; it may drift from live, and the scripts below cope with that.
  - `venv/bin/python -m distill.scripts.push_book <folder> --dry-run`, then `... <folder> --deploy` publishes one book. The book is checked locally first. Then the script backs up the live DB (`media_transfer backup`), uploads the folder as one SHA256-checked tarball, and runs the VM's own `push_book` as `<SERVICE_USER>` against the live DB. It removes the staging copy, then checks integrity, that the book is live under the id the VM gave it, and that the app returns 401, and prints the URL. No restart, and no local DB is written. A slug that is already live is refused; `--replace` updates it in place and keeps its book and chapter ids.
  - `venv/bin/python -m distill.scripts.pull_db [--book SLUG ...]` makes the local copy of every live book (or the named ones) exactly the live one, ids included, and fetches its images. Live wins: a staging book that holds a live book's id, its slug under another id, or one of its chapter/image ids is dropped and replaced in the same transaction, and the pull names it. Other staging books, and local audio of unchanged chapters, are left alone.
  - `venv/bin/python -m distill.scripts.deploy_db` sends only audio, in one transaction with the service running, after backing up the live DB. A chapter's audio goes only when that chapter is identical live (book, slug, ordinal, text); others are skipped and counted, never fatal, and live audio is never deleted. Only the audio files of rows it sends are uploaded. Every run ends by checking the VM (integrity, every sent audio row identical, its files present, 401), so a run with nothing to send is a full check.
  - **Audio catches up on the Mac.** A book pushed from a cloud agent is readable at once; its Listen button appears when the Mac runs `make_audio --app distill --book <slug> --jobs 4 --deploy` (pulls that book, records, sends the audio). `make_audio --app distill --all --jobs 4 --deploy` pulls every live book and records whatever is missing or stale across the live library, skipping staging-only books.
  - Settings come from the gitignored `deploy/distill/deploy.local.env` (override with `--config`). Make it from `deploy/distill/deploy.local.env.example`. Keys: `DISTILL_VM_INSTANCE`, `_ZONE`, `_PROJECT`, `_ACCOUNT`, `_SERVICE_USER`, `_REMOTE_DB`, `_UNIT`, `_PORT`, and `DISTILL_SITE_URL`. Optional `DISTILL_VM_SSH_USER` (log in as `user@instance`) and `DISTILL_VM_IAP=1` (`--tunnel-through-iap`) apply to every script.
  - The VM needs current code for these (`push_book`, `db_patch snapshot`, `media_transfer pack`): run `deploy_code` after merging a change to them. A SHA256 mismatch stops before anything changes. Never push `distill_user.db`: it holds reading progress.
  - Run one publisher at a time; nothing locks the live DB against two imports at once.

**From a cloud agent's VM** (Muse, Dots, ...; first done by hand for *Justice*, book 94, 2026-11-30). The same `push_book --deploy` works there. It needs:
- a Summra checkout at `origin/main` with its venv, for `push_book`'s local validation;
- `gcloud` signed in as `DISTILL_VM_ACCOUNT` (`gcloud auth login <account> --no-launch-browser`; the owner opens the link and pastes back the code);
- a `deploy/distill/deploy.local.env` with `DISTILL_VM_SSH_USER=<owner login>` and `DISTILL_VM_IAP=1`. Never commit it.

Gotchas from the first run:
- Plain SSH to port 22 is blocked from such VMs, so use IAP.
- gcloud logs in as the local user, often `root`, which gets `Permission denied (publickey)`. That is what `DISTILL_VM_SSH_USER` fixes.
- If gcloud's key upload fails with HTTP 411 (the egress proxy drops `Content-length`), add `<user>:<~/.ssh/google_compute_engine.pub>` to the instance's `ssh-keys` metadata with `curl` against the Compute `setMetadata` API. GET the instance first for the fingerprint.
- Audio stays on the Mac: run `make_audio --book <slug> --deploy` there afterwards. It pulls the book first.

**Chapter audio (Listen).** Audio is rendered on the Mac only (macOS voices), never on the VM.
- English uses `say` with the system voice (Siri Voice 2). Chinese uses Mandarin Siri Voice 4 at rate 1.0, through InkChinese's `pipeline/siri_tts.py`; set `DISTILL_SIRI_TTS_PATH` / `DISTILL_SIRI_PYTHON` in `deploy.local.env`.
- Commands:
  - `venv/bin/python -m shared.audio.make_audio --app distill --book <slug> --dry-run` estimates the hours from the local copy (run `pull_db` first for a book published elsewhere).
  - `... --book <slug> --deploy` pulls that book's live text (`pull_db --book`), renders only stale or missing chapters, then sends only the audio rows and new audio files (`deploy_db`). With `--all --deploy` it pulls every live book and records only live books.
  - `--all` covers the library.
  - English records at 48 kHz and each chapter is stored only as Opus 24 kbps (ffmpeg; iPhones need iOS 17+). Chapters made before 2026-11-08 are AAC; `... --all --opus-only` converts them to Opus without re-rendering (their AAC stays local, only Opus deploys). `say` at 48 kHz needs its voice reference re-approved once (`--approve-voice`).
  - Use `--jobs 4` for every language (about 3× faster than one at a time on the M1 Pro; speed stops improving past 6–8). Run only one `make_audio` recording at a time. Each voice call times out and retries 3 times if one hangs.
- A run stops if a voice no longer matches its approved reference clip (`data/distill-voice-refs/`). After listening to a sample, re-approve with `--approve-voice`.

**First install** (as done 2026-10-26). Run as root via `gcloud compute ssh`:
1. `pip install -r distill/requirements.txt` in the venv (Pillow).
2. Copy the env file from the example and fill in the allow-list.
3. Copy the unit to `/home/<SERVICE_USER>/.config/systemd/user/`, then `daemon-reload` and `enable --now <DISTILL_UNIT>`.
4. Copy `distill.conf` into `service-locations/`, run `apachectl configtest`, then `systemctl reload apache2`.

**Code deploy:** after pushing `main`, run `venv/bin/python -m distill.scripts.deploy_code`. It refuses unpushed commits or a diverged VM checkout, fast-forwards the VM, restarts Distill, and checks the app returns 401. When a change affects Plainly and `DISTILL_VM_PLAINLY_UNIT` / `DISTILL_VM_PLAINLY_PORT` are set in `deploy.local.env`, it also restarts Plainly and checks for a 200. A pip install stays manual; it says when one is needed. Run it before any content or audio deploy, so the VM's schema and scripts are current.

**Restart:** the same service-control commands as Plainly, with `<DISTILL_UNIT>`.

**Verify after deploy:**

```sh
# On the VM: anonymous 401, stranger 403, owner 200
curl -sS -o /dev/null -w 'anon %{http_code}\n' http://127.0.0.1:<DISTILL_PORT>/
curl -sS -o /dev/null -H 'X-Remote-Email: stranger@example.com' -w 'stranger %{http_code}\n' http://127.0.0.1:<DISTILL_PORT>/
curl -sS -o /dev/null -H 'X-Remote-Email: <owner email>' -w 'owner %{http_code}\n' http://127.0.0.1:<DISTILL_PORT>/
# Public: a signed-out request is redirected to accounts.google.com
curl -sS -o /dev/null -w '%{http_code} -> %{redirect_url}\n' https://<SITE_HOST>/distill/
```
