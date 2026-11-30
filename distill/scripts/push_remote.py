"""Import one Distill book folder straight into the live database on the VM.

Called by `push_book <folder> --deploy` on every machine, Mac and cloud agents'
VMs alike: the live DB is the source of truth for book text, and no local DB is used.

The live DB is backed up first, the folder is uploaded and hash-checked, and the
VM's own push_book imports it as the service user. Only this book changes. A slug
already live is refused unless `replace` is set. No restart: the app reads the DB
on demand. Audio stays a Mac step (`make_audio`).
"""
import json
import re
import shlex
import subprocess
import tarfile
import tempfile
from pathlib import Path

from distill.scripts.deploy_db import REQUIRED_KEYS, DeployError, _remote_media, _ssh, _upload, _vm_target, _gcloud_flags

REMOTE_BOOK_UPLOAD = 'distill-book.tar.gz'  # relative to the ssh user's home, which the service user cannot read


def _live_books(settings: dict, run, patcher: str, remote_db: str) -> dict:
    """{slug: book id} on the live site."""
    live = json.loads(_ssh(settings, run, f'{patcher} hashes --db {shlex.quote(remote_db)}', 'reading live books'))
    return {slug: int(book_id) for book_id, slug in live['slugs'].items()}


def push_remote(folder: Path, slug: str, settings: dict, replace: bool = False, run=subprocess.run) -> int:
    """Return the live book id. `folder` must already pass validate_book."""
    missing = [key for key in REQUIRED_KEYS if not settings.get(key)]
    if missing:
        raise DeployError(f'missing deploy setting(s): {", ".join(missing)}')
    svc = shlex.quote(settings['DISTILL_VM_SERVICE_USER'])
    remote_db = settings['DISTILL_VM_REMOTE_DB']
    repo_root = Path(settings.get('DISTILL_VM_REPO_ROOT') or Path(remote_db).parent.parent)
    helper, remote_media = _remote_media(settings)
    python = shlex.quote(str(repo_root / 'venv/bin/python'))
    pythonpath = f'PYTHONPATH={shlex.quote(str(repo_root))}'
    patcher = f'sudo -u {svc} env {pythonpath} {python} -m distill.scripts.db_patch'
    # The service's media dir, not the default beside the DB, in case distill.env overrides it.
    importer = (f'sudo -u {svc} env {pythonpath} DISTILL_MEDIA_DIR={shlex.quote(remote_media)} '
                f'{python} -m distill.scripts.push_book')

    def ssh(command: str, what: str) -> str:
        return _ssh(settings, run, command, what)

    exists = run(['gcloud', 'compute', 'ssh', _vm_target(settings), f'--command=test -f {shlex.quote(remote_db)}',
                  *_gcloud_flags(settings)], capture_output=True, text=True)
    if exists.returncode != 0:
        raise DeployError(f'no live database at {remote_db}: nothing to import into')
    live = _live_books(settings, run, patcher, remote_db)
    if slug in live and not replace:
        raise DeployError(f'{slug} is already live as book {live[slug]}; pass --replace to update it')

    ssh(f'{helper} backup --db {shlex.quote(remote_db)} --owner {svc}', 'snapshot of the live database')
    with tempfile.TemporaryDirectory(prefix='distill-book-upload-') as temporary:
        archive = Path(temporary) / REMOTE_BOOK_UPLOAD
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(folder, arcname='book')
        _upload(settings, run, archive, REMOTE_BOOK_UPLOAD, 'book upload')

    # Unpack where the service user can read it, import as that user (WAL files stay
    # writable by the app), and always remove the staging copy.
    stage = ssh(f'stage=$(sudo -u {svc} mktemp -d) && sudo tar -xzf ~/{REMOTE_BOOK_UPLOAD} -C "$stage" '
                f'--no-same-owner && sudo chown -R {svc}: "$stage" && echo "$stage"', 'unpacking the book').strip()
    try:
        out = ssh(f'{importer} {shlex.quote(stage)}/book --db {shlex.quote(remote_db)}', 'import on the VM')
    finally:
        ssh(f'sudo rm -rf {shlex.quote(stage)} ~/{REMOTE_BOOK_UPLOAD}', 'staging cleanup')
    imported = re.search(r'Imported \S+ as book (\d+)', out)
    if not imported:
        raise DeployError(f'import on the VM printed no book id: {out.strip()[-300:]}')
    book_id = int(imported.group(1))

    # Read the VM back: sound, the book live under its id, the app still behind auth.
    ssh(f'{patcher} check --db {shlex.quote(remote_db)}', 'integrity check of the live database')
    if _live_books(settings, run, patcher, remote_db).get(slug) != book_id:
        raise DeployError(f'{slug} is not live as book {book_id} after the import')
    code = ssh(f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{settings['DISTILL_VM_PORT']}/",
               'local auth check').strip()
    if code != '401':
        raise DeployError(f'expected HTTP 401 from the app (up, auth required), got {code!r}')
    return book_id
