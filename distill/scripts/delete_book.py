"""Delete one or more books (and their chapters, audio, images, and reader index) from Distill.

Usage:
    python -m distill.scripts.delete_book <slug> [<slug> ...] [--db PATH] [--media-dir PATH] [--dry-run] [--prune-media]
"""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sys

from distill import config
from distill.models import DistillDatabase
from distill.scripts.media_transfer import backup_metadata, prune_media


def delete_books(
    db_path: Path,
    slugs: list[str],
    *,
    media_dir: Path | None = None,
    dry_run: bool = False,
    prune: bool = False,
    grace_seconds: int = 0,
) -> list[dict]:
    """Delete named slugs from `db_path`. Raises ValueError if any slug is missing."""
    db_path = Path(db_path)
    if not db_path.is_file():
        raise ValueError(f'Distill database not found: {db_path}')

    db = DistillDatabase(db_path, media_dir=media_dir)
    summaries: list[dict] = []
    with closing(db.get_connection()) as conn:
        for slug in slugs:
            row = conn.execute('SELECT id, title FROM books WHERE slug = ?', (slug,)).fetchone()
            if not row:
                raise ValueError(f'Book slug not found in {db_path}: {slug!r}')
            book_id = int(row['id'])
            chapters = conn.execute('SELECT COUNT(*) FROM chapters WHERE book_id = ?', (book_id,)).fetchone()[0]
            images = conn.execute('SELECT COUNT(*) FROM images WHERE book_id = ?', (book_id,)).fetchone()[0]
            audio = conn.execute(
                'SELECT COUNT(*) FROM chapter_audio WHERE chapter_id IN (SELECT id FROM chapters WHERE book_id = ?)',
                (book_id,),
            ).fetchone()[0]
            units = conn.execute('SELECT COUNT(*) FROM reader_unit WHERE book_id = ?', (book_id,)).fetchone()[0]
            summaries.append({
                'id': book_id,
                'slug': slug,
                'title': row['title'],
                'chapters': chapters,
                'images': images,
                'audio': audio,
                'reader_units': units,
            })

        if dry_run:
            return summaries

        with conn:
            conn.execute('BEGIN IMMEDIATE')
            for item in summaries:
                bid = item['id']
                conn.execute('DELETE FROM reader_unit WHERE book_id = ?', (bid,))
                conn.execute('DELETE FROM books WHERE id = ?', (bid,))
            qc = [tuple(r) for r in conn.execute('PRAGMA quick_check').fetchall()]
            if qc != [('ok',)]:
                raise ValueError(f'SQLite quick_check failed after delete: {qc}')
            fk = [tuple(r) for r in conn.execute('PRAGMA foreign_key_check').fetchall()]
            if fk:
                raise ValueError(f'SQLite foreign_key_check failed after delete: {fk}')

    if prune:
        backup_metadata(db_path)
        removed, freed = prune_media(db_path, db.media.root, grace_seconds=grace_seconds)
        for item in summaries:
            item['pruned_objects'] = removed
            item['pruned_bytes'] = freed

    return summaries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Delete book(s) and audio from a Distill database.')
    parser.add_argument('slugs', nargs='+', help='Distill book slug(s) to remove')
    parser.add_argument('--db', type=Path, default=config.DATABASE_PATH)
    parser.add_argument('--media-dir', type=Path)
    parser.add_argument('--dry-run', action='store_true', help='report counts without modifying the database')
    parser.add_argument('--prune-media', action='store_true', help='refresh metadata backup and prune unreferenced media')
    parser.add_argument('--grace-seconds', type=int, default=0, help='skip pruning media newer than N seconds (default: 0)')
    args = parser.parse_args(argv)

    try:
        summaries = delete_books(
            args.db,
            args.slugs,
            media_dir=args.media_dir,
            dry_run=args.dry_run,
            prune=args.prune_media,
            grace_seconds=args.grace_seconds,
        )
    except ValueError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1

    action = 'Would delete' if args.dry_run else 'Deleted'
    for item in summaries:
        print(
            f'{action} {item["slug"]} (book {item["id"]}): '
            f'{item["chapters"]} chapters, {item["audio"]} audio, '
            f'{item["images"]} images, {item["reader_units"]} reader units'
        )
    if args.prune_media and not args.dry_run and summaries:
        print(
            f'Pruned unused media objects: {summaries[0].get("pruned_objects", 0)} '
            f'({summaries[0].get("pruned_bytes", 0) / 2**20:.1f} MB)'
        )
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
