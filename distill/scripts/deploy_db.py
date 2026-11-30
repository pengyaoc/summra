"""Send the Mac's chapter audio to the production VM, row by row.

Usage: python -m distill.scripts.deploy_db [--db PATH] [--config PATH]

The live DB is the source of truth for book text (`push_book --deploy` writes it,
`pull_db` copies it down); the local DB is staging and may drift. So only audio is
sent: a chapter's `chapter_audio` rows go only when that chapter (book, slug, ordinal,
text) is identical live, the rest are skipped and counted, and live audio is never
deleted. The audio files the VM lacks go with them. The site keeps running. Account/progress databases are backed
up but never changed. The one latest metadata archive is atomically refreshed, and
media referenced by neither the live DB nor that archive is then deleted.

Every run ends by reading the VM back, so a run with nothing to send is a full check.
"""
import argparse
from contextlib import closing
import tempfile
import hashlib
import json
import sqlite3
import subprocess
import sys
import shlex
from pathlib import Path

from shared.audio.store import create_audio_tables
from distill import config
from distill.scripts.db_patch import build_audio_patch, patch_size
from distill.scripts.media_transfer import media_archive, media_keys, verify_media

DEFAULT_CONFIG = config.BASE_DIR / 'deploy' / 'distill' / 'deploy.local.env'
REQUIRED_KEYS = (
    'DISTILL_VM_INSTANCE', 'DISTILL_VM_ZONE', 'DISTILL_VM_PROJECT', 'DISTILL_VM_ACCOUNT',
    'DISTILL_VM_SERVICE_USER', 'DISTILL_VM_REMOTE_DB', 'DISTILL_VM_UNIT', 'DISTILL_VM_PORT',
)
SHIPPED_TABLES = ('chapter_audio',)
REMOTE_PATCH = 'distill.patch.json'  # relative to the ssh user's home: the VM's /tmp is small
REMOTE_MEDIA_UPLOAD = 'distill-media.new.tar'


class DeployError(Exception):
    pass


def load_settings(path: Path) -> dict:
    """Parse a KEY=VALUE file; blank lines and # comments are skipped."""
    if not path.is_file():
        raise DeployError(f'deploy config not found: {path} (copy deploy/distill/deploy.local.env.example)')
    settings = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, _, value = line.partition('=')
            settings[key.strip()] = value.strip()
    return settings


def _gcloud_flags(settings: dict) -> list:
    flags = [f'--zone={settings["DISTILL_VM_ZONE"]}', f'--project={settings["DISTILL_VM_PROJECT"]}',
             f'--account={settings["DISTILL_VM_ACCOUNT"]}']
    if settings.get('DISTILL_VM_IAP', '').lower() in ('1', 'true', 'yes'):
        flags.append('--tunnel-through-iap')  # cloud agents' VMs can only reach Google over HTTPS
    return flags


def _vm_target(settings: dict) -> str:
    """The VM as gcloud ssh/scp address it: user@instance when a login user is set (gcloud defaults to the local one)."""
    user = settings.get('DISTILL_VM_SSH_USER')
    return f'{user}@{settings["DISTILL_VM_INSTANCE"]}' if user else settings['DISTILL_VM_INSTANCE']


def _gcloud(settings: dict, run, verb: str, *args: str, what: str) -> str:
    result = run(['gcloud', 'compute', verb, *args, *_gcloud_flags(settings)], capture_output=True, text=True)
    if result.returncode != 0:
        raise DeployError(f'{what} failed: {(result.stderr or result.stdout or "").strip()}')
    return result.stdout or ''


def _ssh(settings: dict, run, command: str, what: str) -> str:
    return _gcloud(settings, run, 'ssh', _vm_target(settings), f'--command={command}', what=what)


def _upload(settings: dict, run, local: Path, remote: str, what: str) -> None:
    """Copy a file to the ssh user's home, private, and check its SHA256 there."""
    digest = hashlib.sha256(local.read_bytes()).hexdigest()
    _gcloud(settings, run, 'scp', str(local), f'{_vm_target(settings)}:{remote}', what=what)
    _ssh(settings, run, f'chmod 600 ~/{remote}', f'{what} permissions')
    if _ssh(settings, run, f'sha256sum ~/{remote}', f'{what} hash').split()[:1] != [digest]:
        raise DeployError(f'{what}: SHA256 mismatch after upload; live site unchanged')


def _remote_media(settings: dict):
    """(media_transfer helper command on the VM, VM media directory)."""
    remote_db = settings['DISTILL_VM_REMOTE_DB']
    repo_root = Path(settings.get('DISTILL_VM_REPO_ROOT') or Path(remote_db).parent.parent)
    remote_media = settings.get('DISTILL_VM_MEDIA_DIR') or str(Path(remote_db).with_name(Path(remote_db).stem + '-media'))
    helper = (f'sudo env PYTHONPATH={shlex.quote(str(repo_root))} '
              f'{shlex.quote(str(repo_root / "venv/bin/python"))} -m distill.scripts.media_transfer')
    return helper, remote_media


def _remote_media_keys(settings: dict, run) -> frozenset:
    """Media keys the VM already holds, so a push uploads only new objects."""
    helper, remote_media = _remote_media(settings)
    result = run(['gcloud', 'compute', 'ssh', _vm_target(settings),
                  f'--command={helper} list --media-dir {shlex.quote(remote_media)}', *_gcloud_flags(settings)],
                 capture_output=True, text=True)
    if result.returncode != 0:
        raise DeployError(f'listing VM media failed: {(result.stderr or result.stdout or "").strip()}')
    return frozenset(line.strip() for line in (result.stdout or '').splitlines() if line.strip())


def _deploy_db(db_path: Path, settings: dict, run, media_dir: Path) -> dict:
    instance = _vm_target(settings)
    svc = settings['DISTILL_VM_SERVICE_USER']
    remote_db = settings['DISTILL_VM_REMOTE_DB']
    port = settings['DISTILL_VM_PORT']
    gcloud_flags = _gcloud_flags(settings)

    def ssh(command: str, what: str) -> str:
        return _ssh(settings, run, command, what)

    def upload(local: Path, remote: str, what: str) -> None:
        _upload(settings, run, local, remote, what)

    exists = run(['gcloud', 'compute', 'ssh', instance, f'--command=test -f {shlex.quote(remote_db)}', *gcloud_flags],
                 capture_output=True, text=True)
    if exists.returncode != 0:
        raise DeployError(f'no live database at {remote_db}: nothing to apply changes to')

    # What to send, before anything is uploaded. The local DB is staging: audio of a
    # chapter that differs from live is skipped and dropped from this throwaway snapshot.
    helper, remote_media = _remote_media(settings)
    repo_root = Path(settings.get('DISTILL_VM_REPO_ROOT') or Path(remote_db).parent.parent)
    patcher = (f'sudo -u {shlex.quote(svc)} env PYTHONPATH={shlex.quote(str(repo_root))} '
               f'{shlex.quote(str(repo_root / "venv/bin/python"))} -m distill.scripts.db_patch')
    live = json.loads(ssh(f'{patcher} hashes --db {shlex.quote(remote_db)}', 'reading live rows'))
    with closing(sqlite3.connect(db_path)) as snapshot:
        patch, skipped = build_audio_patch(snapshot, live)
        with snapshot:
            snapshot.executemany('DELETE FROM chapter_audio WHERE chapter_id = ? AND mode = ?', skipped)

    # Install verified immutable media before activating any references to it.
    with media_archive(db_path, media_dir=media_dir, exclude=_remote_media_keys(settings, run),
                       tables=SHIPPED_TABLES) as archive:
        if archive is not None:
            upload(archive, REMOTE_MEDIA_UPLOAD, 'media upload')
            ssh(f'{helper} install ~/{REMOTE_MEDIA_UPLOAD} --media-dir {shlex.quote(remote_media)} '
                f'--owner {shlex.quote(svc)}', 'verified media installation')

    if patch_size(patch):
        # One consistent archive includes existing content/accounts/pairing DBs.
        ssh(f'{helper} backup --db {shlex.quote(remote_db)} --owner {shlex.quote(svc)}',
            'snapshot of the live database')
        patch_file = db_path.with_name('patch.json')
        patch_file.write_text(json.dumps(patch, ensure_ascii=False), encoding='utf-8')
        upload(patch_file, REMOTE_PATCH, 'patch upload')
        # Run as the service user, so SQLite's WAL files stay writable by the app.
        ssh(f'{patcher} apply --db {shlex.quote(remote_db)} < ~/{REMOTE_PATCH}', 'applying the patch')
        ssh(f'rm -f ~/{REMOTE_PATCH}', 'temporary patch cleanup')

    # Read the VM back: sound, every local row identical, every media file present.
    ssh(f'{patcher} check --db {shlex.quote(remote_db)}', 'integrity check of the live database')
    after = json.loads(ssh(f'{patcher} hashes --db {shlex.quote(remote_db)}', 're-reading live rows'))
    with closing(sqlite3.connect(db_path)) as snapshot:
        differing = patch_size(build_audio_patch(snapshot, after)[0])
        rows = snapshot.execute('SELECT COUNT(*) FROM chapter_audio').fetchone()[0]
    if differing:
        raise DeployError(f'{differing} row(s) still differ on the VM after the deploy')
    wanted = media_keys(db_path, tables=SHIPPED_TABLES)
    absent = set(wanted) - _remote_media_keys(settings, run)
    if absent:
        raise DeployError(f'{len(absent)} media file(s) missing on the VM after the deploy')

    # Still up, and still behind auth.
    code = ssh(f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/", 'local auth check').strip()
    if code != '401':
        raise DeployError(f'expected HTTP 401 from the app (up, auth required), got {code!r}')

    if archive is not None:  # the local file is gone with the `with`; this is the VM's copy
        ssh(f'rm -f ~/{REMOTE_MEDIA_UPLOAD}', 'temporary media upload cleanup')

    # Content is live and verified: drop media neither the live DB nor its one backup uses.
    # A failure here leaves extra files behind, never a broken site, so it only warns.
    pruned = run(['gcloud', 'compute', 'ssh', instance,
                  f'--command={helper} prune --db {shlex.quote(remote_db)} --media-dir {shlex.quote(remote_media)}',
                  *gcloud_flags], capture_output=True, text=True)
    prune_note = ((pruned.stdout or '').strip() if pruned.returncode == 0
                  else f'skipped ({(pruned.stderr or pruned.stdout or "").strip()[:200]})')
    return {'changed': patch_size(patch), 'rows': rows, 'media': len(wanted), 'prune': prune_note,
            'skipped': len(skipped)}


def _ship_deploy_audio(snapshot) -> None:
    """Bring the shipped DB's audio table up to date and point it at the Opus files, so older chapters' AAC stays on the Mac."""
    if 'chapter_audio' in {row[0] for row in snapshot.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        with snapshot:
            create_audio_tables(snapshot)
    if 'deploy_key' in {row[1] for row in snapshot.execute('PRAGMA table_info(chapter_audio)')}:
        with snapshot:
            snapshot.execute('UPDATE chapter_audio SET storage_key = deploy_key WHERE deploy_key IS NOT NULL')


def deploy_db(db_path: Path, settings: dict, run=subprocess.run) -> dict:
    db_path = Path(db_path)
    missing = [key for key in REQUIRED_KEYS if not settings.get(key)]
    if missing:
        raise DeployError(f'missing deploy setting(s): {", ".join(missing)}')
    if not db_path.is_file():
        raise DeployError(f'database not found: {db_path}')
    try:
        # Verify local references before any upload or service mutation.
        with tempfile.TemporaryDirectory(prefix='distill-content-upload-') as temporary:
            snapshot = Path(temporary) / 'distill.db'
            with closing(sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)) as source:
                with closing(sqlite3.connect(snapshot)) as target:
                    source.backup(target)
                    _ship_deploy_audio(target)
                    if target.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                        raise ValueError('Content snapshot integrity check failed')
            media_dir = config.media_dir_for(db_path)
            verify_media(snapshot, media_dir, tables=SHIPPED_TABLES)  # before any remote call
            return _deploy_db(snapshot, settings, run, media_dir)
    except (ValueError, OSError, sqlite3.Error) as error:
        raise DeployError(f'Media preparation/deployment failed: {error}') from error


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(description="Send the Mac's chapter audio to the VM.")
    parser.add_argument('--db', type=Path, default=config.DATABASE_PATH)
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    try:
        summary = deploy_db(args.db, load_settings(args.config))
    except DeployError as e:
        print(f'Deploy failed: {e}', file=sys.stderr)
        return 1
    print(f'Deployed audio: {summary["changed"]} row(s) changed')
    print(f'Verified on the VM: integrity ok, {summary["rows"]} rows match, {summary["media"]} media files present')
    if summary.get('skipped'):
        print(f'{summary["skipped"]} audio row(s) not sent: their chapters differ from live '
              '(make_audio --deploy pulls the live text and re-records them)')
    if summary.get('prune'):
        print(f'Unused media: {summary["prune"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
