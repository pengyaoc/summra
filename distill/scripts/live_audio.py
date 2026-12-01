"""Run on the VM against the live DB: which chapters need audio, and installing recorded audio.

Usage (as the service user):
  python -m distill.scripts.live_audio todo --db DB [--book SLUG]
  python -m distill.scripts.live_audio apply --db DB --media-dir DIR < rows.json

The Mac's make_audio --deploy runs these over SSH (distill.scripts.live_record), so
recording never needs a local copy of the live library. Each prints one JSON line.
"""
import argparse
import json
import sys
from pathlib import Path

from distill.audio_app import MODES
from distill.models import DistillDatabase
from shared.audio.spoken import spoken_checksum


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Live chapter audio: list what to record, install what was recorded.')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('todo')
    listing.add_argument('--db', type=Path, required=True)
    listing.add_argument('--book')
    args = parser.parse_args(argv)
    try:
        result = todo(args.db, args.book)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
