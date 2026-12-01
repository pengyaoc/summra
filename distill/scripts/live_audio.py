"""Run on the VM against the live DB: which chapters need audio, and installing recorded audio.

Usage (as the service user):
  python -m distill.scripts.live_audio todo --db DB [--book SLUG]
  python -m distill.scripts.live_audio apply --db DB --media-dir DIR < rows.json

The Mac's make_audio --deploy runs these over SSH (distill.scripts.live_record), so
recording never needs a local copy of the live library. Each prints one JSON line.
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from distill.audio_app import MODES
from distill.models import DistillDatabase
from shared.audio.spoken import spoken_checksum
from shared.media import MediaStore


def todo(db_path: Path, slug=None) -> dict:
    """Live chapters whose audio is missing or stale, with what each one says."""
    db = DistillDatabase(Path(db_path))
    if slug is None:
        books = db.list_books()
    else:
        books = [b for b in [db.get_book_by_slug(slug)] if b]
        if not books:
            raise ValueError(f'not live: {slug}')
    planned = []
    for book in books:
        chapters = {c['id']: c for c in db.get_chapters(book['id'])}
        entries = []
        for mode in MODES:
            for chapter_id in db.stale_or_missing_audio(book['id'], mode):
                units = db.audio_spoken_units(chapters[chapter_id], mode)
                entries.append({'chapter_id': chapter_id, 'mode': mode, 'checksum': spoken_checksum(units),
                                'chars': sum(len(part) for unit in units for part in unit.parts),
                                'units': [[unit.paragraph_id, unit.parts] for unit in units]})
        if entries:
            planned.append({'slug': book['slug'], 'lang': book.get('lang') or 'en', 'chapters': entries})
    return {'books': planned}


def apply(db_path: Path, media_dir: Path, rows: list) -> dict:
    """Install recorded audio in one transaction; a chapter whose text changed since `todo` is skipped."""
    store = MediaStore(media_dir)
    for row in rows:  # every file before any row refers to it
        try:
            store.verify(row['storage_key'])
        except (OSError, ValueError) as error:
            raise ValueError(f"media missing: {row['storage_key']} ({error})") from error
    db = DistillDatabase(Path(db_path))
    applied, skipped = 0, []
    with closing(sqlite3.connect(db.db_path, timeout=30, isolation_level=None)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            for row in rows:
                found = conn.execute('SELECT book_id FROM chapters WHERE id = ?', (row['chapter_id'],)).fetchone()
                chapter = found and next((c for c in db.get_chapters(found[0]) if c['id'] == row['chapter_id']), None)
                if not chapter or spoken_checksum(db.audio_spoken_units(chapter, row['mode'])) != row['text_checksum']:
                    skipped.append([row['chapter_id'], row['mode']])
                    continue
                conn.execute('''INSERT OR REPLACE INTO chapter_audio
                    (chapter_id, mode, storage_key, text_checksum, duration_ms, voice, engine, rate, timings, deploy_key)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (row['chapter_id'], row['mode'], row['storage_key'], row['text_checksum'], row['duration_ms'],
                     row['voice'], row['engine'], row['rate'], json.dumps(row['timings']), row['storage_key']))
                applied += 1
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return {'applied': applied, 'skipped': skipped}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Live chapter audio: list what to record, install what was recorded.')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('todo')
    listing.add_argument('--db', type=Path, required=True)
    listing.add_argument('--book')
    install = commands.add_parser('apply', help='rows JSON on stdin: {"rows": [...]}')
    install.add_argument('--db', type=Path, required=True)
    install.add_argument('--media-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'todo':
            result = todo(args.db, args.book)
        else:
            result = apply(args.db, args.media_dir, json.load(sys.stdin)['rows'])
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
