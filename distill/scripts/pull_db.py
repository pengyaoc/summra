"""Bring the live site's book text and images down into this machine's Distill DB.

Usage: python -m distill.scripts.pull_db [--book SLUG ...] [--db PATH] [--config PATH]

The live DB is the source of truth for book text; a local DB is staging, free to
drift. A pull makes the local copy of each live book (or of each --book) exactly the
live one, ids included, and fetches the images it lacks. Live wins: a staging book
that holds one of those ids, or the same slug under another id, is dropped first and
reported. Other staging books are left alone. Audio rows are never pulled: the Mac
records them. make_audio --deploy runs this first.
"""
import argparse
import hashlib
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from distill import config
from distill.models import DistillDatabase
from distill.scripts.db_patch import apply_patch, build_patch, patch_size, row_hashes
from distill.scripts.deploy_db import (
    DEFAULT_CONFIG, REQUIRED_KEYS, DeployError, _gcloud, _gcloud_flags, _remote_media, _ssh, _upload, _vm_target,
    load_settings,
)
from distill.scripts.media_transfer import install_archive, list_keys, media_keys

PULLED_TABLES = ('books', 'images', 'cover_thumbnails', 'chapters')
REMOTE_SNAPSHOT = 'distill.pull.db'  # all relative to the ssh user's home
REMOTE_KEYS = 'distill-media.keys'
REMOTE_MEDIA = 'distill-media.pull.tar'


def _download(settings: dict, run, command: str, remote: str, local: Path, what: str) -> None:
    """Run `command` (as root) to write ~/remote, hand it to the ssh user, copy it here and check its SHA256."""
    out = _ssh(settings, run, f'{command} && sudo chown "$(id -un)" ~/{remote} && sha256sum ~/{remote}', what)
    _gcloud(settings, run, 'scp', f'{_vm_target(settings)}:{remote}', str(local), what=f'{what} download')
    last = (out.strip().splitlines() or [''])[-1]  # sha256sum's line; `command` may print first
    if last.split()[:1] != [hashlib.sha256(local.read_bytes()).hexdigest()]:
        raise DeployError(f'{what}: SHA256 mismatch after download; local DB unchanged')


def _clashing_books(mine: dict, live: dict) -> list:
    """Local book ids that hold a live book's id or slug, or one of its row ids, for another book."""
    live_ids = {slug: book_id for book_id, slug in live['slugs'].items()}
    clashing = {book_id for book_id, slug in mine['slugs'].items()
                if live['slugs'].get(book_id, slug) != slug or live_ids.get(slug, book_id) != book_id}
    for table in ('images', 'cover_thumbnails', 'chapters'):
        theirs = live['tables'][table]
        clashing |= {str(book_id) for key, (_, book_id) in mine['tables'][table].items()
                     if key in theirs and str(theirs[key][1]) != str(book_id)}
    return sorted(clashing, key=int)


def _without_books(hashes: dict, book_ids: list) -> dict:
    """Row hashes as if those books were already gone."""
    return {'slugs': {i: slug for i, slug in hashes['slugs'].items() if i not in book_ids},
            'tables': {table: {key: row for key, row in rows.items() if str(row[1]) not in book_ids}
                       for table, rows in hashes['tables'].items()}}


def _keep_only(snapshot: Path, slugs: list) -> None:
    with closing(sqlite3.connect(snapshot)) as live, live:
        live.execute('PRAGMA foreign_keys = ON')
        absent = set(slugs) - {row[0] for row in live.execute('SELECT slug FROM books')}
        if absent:
            raise DeployError(f'not live: {", ".join(sorted(absent))}')
        live.execute(f'DELETE FROM books WHERE slug NOT IN ({", ".join("?" * len(slugs))})', slugs)


def pull_db(db_path: Path, settings: dict, slugs=None, run=subprocess.run) -> dict:
    """Return {'changed', 'media', 'dropped': staging slugs replaced, 'live': pulled slugs}."""
    missing = [key for key in REQUIRED_KEYS if not settings.get(key)]
    if missing:
        raise DeployError(f'missing deploy setting(s): {", ".join(missing)}')
    db_path = Path(db_path)
    local = DistillDatabase(db_path)  # creates the schema on a fresh machine
    remote_db = settings['DISTILL_VM_REMOTE_DB']
    repo_root = Path(settings.get('DISTILL_VM_REPO_ROOT') or Path(remote_db).parent.parent)
    helper, remote_media = _remote_media(settings)
    patcher = (f'sudo env PYTHONPATH={shlex.quote(str(repo_root))} '
               f'{shlex.quote(str(repo_root / "venv/bin/python"))} -m distill.scripts.db_patch')
    try:
        with tempfile.TemporaryDirectory(prefix='distill-pull-') as temporary:
            snapshot = Path(temporary) / 'live.db'
            _download(settings, run, f'{patcher} snapshot --db {shlex.quote(remote_db)} --out ~/{REMOTE_SNAPSHOT}',
                      REMOTE_SNAPSHOT, snapshot, 'snapshot of the live database')
            if slugs:
                _keep_only(snapshot, slugs)
            with closing(sqlite3.connect(snapshot)) as live, closing(sqlite3.connect(db_path)) as mine:
                live_rows, my_rows = row_hashes(live), row_hashes(mine)
                clashing = _clashing_books(my_rows, live_rows)
                patch = build_patch(live, _without_books(my_rows, clashing), tables=PULLED_TABLES,
                                    here='on the live site', there='locally')
            if clashing:  # live wins: those staging books go, in the same transaction (children cascade)
                patch['delete']['books'] = [[int(book_id)] for book_id in clashing]

            # Images first, so no pulled row points at a file this machine lacks.
            needed = sorted(set(media_keys(snapshot, tables=('images', 'cover_thumbnails'))) - set(list_keys(local.media.root)))
            if needed:
                keys = Path(temporary) / REMOTE_KEYS
                keys.write_text('\n'.join(needed) + '\n')
                _upload(settings, run, keys, REMOTE_KEYS, 'media key list')
                archive = Path(temporary) / REMOTE_MEDIA
                _download(settings, run, f'{helper} pack --media-dir {shlex.quote(remote_media)} '
                          f'--keys ~/{REMOTE_KEYS} --out ~/{REMOTE_MEDIA}', REMOTE_MEDIA, archive, 'media archive')
                install_archive(archive, config.media_dir_for(db_path))
            if patch_size(patch):
                apply_patch(db_path, patch)
    except (ValueError, OSError, sqlite3.Error) as error:
        raise DeployError(f'pull failed, local DB unchanged: {error}') from error
    finally:
        run(['gcloud', 'compute', 'ssh', _vm_target(settings),
             f'--command=rm -f ~/{REMOTE_SNAPSHOT} ~/{REMOTE_KEYS} ~/{REMOTE_MEDIA}', *_gcloud_flags(settings)],
            capture_output=True, text=True)
    return {'changed': patch_size(patch) - len(clashing), 'media': len(needed),
            'dropped': [my_rows['slugs'][book_id] for book_id in clashing], 'live': sorted(live_rows['slugs'].values())}


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(description="Copy the live site's book text and images into this machine's DB.")
    parser.add_argument('--book', action='append', dest='slugs', metavar='SLUG', help='pull only this book (repeatable)')
    parser.add_argument('--db', type=Path, default=config.DATABASE_PATH)
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    try:
        summary = pull_db(args.db, load_settings(args.config), slugs=args.slugs)
    except DeployError as e:
        print(f'Pull failed: {e}', file=sys.stderr)
        return 1
    print(f'Pulled from the live site: {summary["changed"]} row(s) changed, {summary["media"]} media files fetched')
    if summary['dropped']:
        print(f'Replaced staging books that clashed with live: {", ".join(summary["dropped"])}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
