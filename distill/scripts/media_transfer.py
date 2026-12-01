"""Verified media transfer, one consistent metadata backup per Distill app, and pruning of unused media."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone

from distill import config
from distill.media import MediaStore


MEDIA_TABLES = ('images', 'cover_thumbnails', 'chapter_audio')


def media_keys(db_path, tables=MEDIA_TABLES):
    with closing(sqlite3.connect(f'file:{Path(db_path)}?mode=ro', uri=True)) as db:
        keys = set()
        for table in tables:
            columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
            if not columns:
                continue
            if 'storage_key' not in columns:
                raise ValueError('Legacy image BLOBs: run distill.scripts.migrate_media first')
            keys.update(row[0] for row in db.execute(f'SELECT storage_key FROM {table}'))
            if 'deploy_key' in columns:
                keys.update(row[0] for row in db.execute(f'SELECT deploy_key FROM {table} WHERE deploy_key IS NOT NULL'))
        return sorted(keys)


def verify_media(db_path, media_dir=None, tables=MEDIA_TABLES):
    """Check every object the DB references exists locally with the right hash."""
    store = MediaStore(media_dir if media_dir is not None else config.media_dir_for(db_path))
    keys = media_keys(db_path, tables)
    for key in keys:
        store.verify(key)
    return store, keys


@contextmanager
def media_archive(db_path, media_dir=None, exclude=frozenset(), tables=MEDIA_TABLES):
    """Verify every referenced object, then tar only those not in `exclude`."""
    store, keys = verify_media(db_path, media_dir, tables)
    keys = [key for key in keys if key not in exclude]
    if not keys:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix='distill-media-upload-') as temporary:
        archive = Path(temporary) / 'media.tar'
        pack_keys(store, keys, archive)
        yield archive


def pack_keys(store, keys, archive):
    """Tar the named objects in the layout install_archive expects; a missing object raises."""
    with tarfile.open(archive, 'w') as tar:
        for key in keys:
            store.verify(key)
            tar.add(store.path(key), arcname=f'{key[:2]}/{key}', recursive=False)
    Path(archive).chmod(0o600)


def _owner(path, owner):
    if owner:
        account = pwd.getpwnam(owner)
        os.chown(path, account.pw_uid, account.pw_gid)


def list_keys(media_dir):
    """Storage keys already present in a media directory (none if it is missing)."""
    root = Path(media_dir)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.glob('??/*') if re.fullmatch(r'[0-9a-f]{64}', p.name))


def install_archive(archive, media_dir, owner=None):
    """Install only verified hash-named regular files; never delete old objects."""
    store = MediaStore(media_dir)
    count = 0
    with tarfile.open(archive, 'r:') as tar:
        for member in tar:
            key = member.name.rsplit('/', 1)[-1]
            path = store.path(key)  # validates a lowercase SHA256 key
            if not member.isfile() or member.name != f'{key[:2]}/{key}':
                raise ValueError('Invalid media archive member')
            with tar.extractfile(member) as source:
                data = source.read()
            if hashlib.sha256(data).hexdigest() != key:
                raise ValueError('Media archive checksum mismatch')
            store.put(data)
            for item in (store.root, path.parent, path):
                _owner(item, owner)
            count += 1
    return count


PRUNE_GRACE_SECONDS = 24 * 3600  # never touch objects young enough to be mid-write by the app


def _backup_media_keys(db_path):
    """Keys referenced by the content DB inside the one `<stem>-latest.tar.gz` backup."""
    db_path = Path(db_path)
    archive = db_path.parent / 'backups' / f'{db_path.stem}-latest.tar.gz'
    if not archive.is_file():
        return set()
    with tempfile.TemporaryDirectory(prefix='.distill-prune-', dir=archive.parent) as temporary:
        with tarfile.open(archive, 'r:gz') as tar:
            member = tar.getmember(db_path.name)  # KeyError: a backup we cannot read stops the prune
            if not member.isfile():
                raise ValueError('Unexpected backup member')
            snapshot = Path(temporary) / db_path.name
            with tar.extractfile(member) as source:
                snapshot.write_bytes(source.read())
        return set(media_keys(snapshot))


def prune_media(db_path, media_dir=None, grace_seconds=PRUNE_GRACE_SECONDS, now=None):
    """Delete media objects referenced by neither the live DB nor its one backup.

    Keeps everything the latest metadata backup needs, so restoring it still works,
    and anything modified within `grace_seconds`. Returns (count, bytes) removed.
    """
    import time
    store = MediaStore(media_dir if media_dir is not None else config.media_dir_for(db_path))
    keep = set(media_keys(db_path)) | _backup_media_keys(db_path)
    cutoff = (time.time() if now is None else now) - grace_seconds
    removed = freed = 0
    for key in list_keys(store.root):
        if key in keep:
            continue
        path = store.path(key)
        stat = path.stat()
        if stat.st_mtime > cutoff:
            continue
        path.unlink()
        removed += 1
        freed += stat.st_size
    return removed, freed


def backup_metadata(db_path, owner=None, name=None):
    """Atomically replace the one app archive after verifying SQLite snapshots.

    File media is immutable and backed up separately; `prune_media` keeps every
    object this snapshot references, so restoring it still works. No account/progress writes.
    """
    db_path = Path(db_path)
    if name is not None and not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
        raise ValueError(f'Bad backup name: {name!r}')
    destination = db_path.parent / 'backups' / f'{name or db_path.stem + "-latest"}.tar.gz'
    destination.parent.mkdir(parents=True, exist_ok=True)
    sources = [db_path, db_path.with_name(db_path.stem + '_user.db'),
               db_path.with_name(db_path.stem + '_pairing.db')]
    with tempfile.TemporaryDirectory(prefix='.distill-snapshot-', dir=destination.parent) as temporary:
        temporary = Path(temporary)
        manifest = {'created_utc': datetime.now(timezone.utc).isoformat(), 'files': {}}
        for path in sources:
            if not path.is_file():
                continue
            snapshot = temporary / path.name
            with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as source:
                with closing(sqlite3.connect(snapshot)) as target:
                    source.backup(target)
                    if target.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                        raise ValueError('Snapshot integrity check failed')
            snapshot.chmod(0o600)
            manifest['files'][path.name] = {'sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                                           'bytes': snapshot.stat().st_size}
        (temporary / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        pending = temporary / 'snapshot.tar.gz'
        with tarfile.open(pending, 'w:gz') as tar:
            for name in [*manifest['files'], 'manifest.json']:
                tar.add(temporary / name, arcname=name, recursive=False)
        pending.chmod(0o600)
        with tarfile.open(pending, 'r:gz') as tar:
            if set(tar.getnames()) != set(manifest['files']) | {'manifest.json'}:
                raise ValueError('Unexpected snapshot archive members')
            for name, entry in manifest['files'].items():
                if hashlib.sha256(tar.extractfile(name).read()).hexdigest() != entry['sha256']:
                    raise ValueError('Snapshot archive checksum mismatch')
        _owner(pending, owner)
        os.replace(pending, destination)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    install = commands.add_parser('install')
    install.add_argument('archive', type=Path)
    install.add_argument('--media-dir', type=Path, required=True)
    install.add_argument('--owner')
    listing = commands.add_parser('list')
    listing.add_argument('--media-dir', type=Path, required=True)
    backup = commands.add_parser('backup')
    backup.add_argument('--db', type=Path, required=True)
    backup.add_argument('--owner')
    backup.add_argument('--name', help='archive name under backups/ (default: <db stem>-latest)')
    pack = commands.add_parser('pack', help='tar the objects named in a file, one key per line (pull_db)')
    pack.add_argument('--media-dir', type=Path, required=True)
    pack.add_argument('--keys', type=Path, required=True)
    pack.add_argument('--out', type=Path, required=True)
    prune = commands.add_parser('prune', help='delete media referenced by neither the live DB nor its backup')
    prune.add_argument('--db', type=Path, required=True)
    prune.add_argument('--media-dir', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'list':
        for key in list_keys(args.media_dir):
            print(key)
    elif args.command == 'pack':
        keys = [line.strip() for line in args.keys.read_text().splitlines() if line.strip()]
        pack_keys(MediaStore(args.media_dir), keys, args.out)
        print('Packed media objects:', len(keys))
    elif args.command == 'prune':
        removed, freed = prune_media(args.db, args.media_dir)
        print(f'Pruned unused media objects: {removed} ({freed / 2**20:.1f} MB)')
    elif args.command == 'install':
        print('Verified media objects:', install_archive(args.archive, args.media_dir, args.owner))
    else:
        print('Verified metadata backup:', backup_metadata(args.db, args.owner, args.name))


if __name__ == '__main__':
    main()
