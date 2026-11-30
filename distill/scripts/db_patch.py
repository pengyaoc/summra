"""Send only the content rows that differ between two copies of the Distill DB.

Deploys send the Mac's audio to the VM; pull_db brings the VM's book text to the Mac.
`hashes`, `apply` and `snapshot` run on the VM. Only books present in the local DB can lose rows,
so a book that exists only on the live site is never touched. The reader index is
left out: triggers mark changed books and the VM rebuilds it on demand.
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing

# How to find each row's owning book, parents first.
OWNER = {
    'books': ('books', 'id'),
    'images': ('images', 'book_id'),
    'cover_thumbnails': ('cover_thumbnails JOIN images ON images.id = cover_thumbnails.image_id', 'images.book_id'),
    'chapters': ('chapters', 'book_id'),
    'chapter_audio': ('chapter_audio JOIN chapters ON chapters.id = chapter_audio.chapter_id', 'chapters.book_id'),
}


def _columns(conn, table):
    info = conn.execute(f'PRAGMA table_info({table})').fetchall()
    return [row[1] for row in info], [row[1] for row in sorted((r for r in info if r[5]), key=lambda r: r[5])]


def _rows(conn, table):
    """Yield (key, row hash, owning book id, row values)."""
    columns, pk = _columns(conn, table)
    source, owner = OWNER[table]
    selected = ', '.join(f'{table}.{name}' for name in columns)
    for *values, book_id in conn.execute(f'SELECT {selected}, {owner} FROM {source}'):
        record = dict(zip(columns, values))
        digest = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        yield json.dumps([record[name] for name in pk]), digest, book_id, values


def row_hashes(conn) -> dict:
    return {'tables': {table: {key: [digest, book_id] for key, digest, book_id, _ in _rows(conn, table)} for table in OWNER},
            'slugs': {str(book_id): slug for book_id, slug in conn.execute('SELECT id, slug FROM books')}}


def _refuse_mismatched_books(local_slugs, remote_slugs, here, there):
    remote_ids = {slug: book_id for book_id, slug in remote_slugs.items()}
    for book_id, slug in local_slugs.items():
        if book_id in remote_slugs and remote_slugs[book_id] != slug:
            raise ValueError(f'Book {book_id} is {slug!r} {here} but {remote_slugs[book_id]!r} {there}')
        if book_id not in remote_slugs and slug in remote_ids:
            raise ValueError(f'{slug!r} is already book {remote_ids[slug]} {there}, but is book {book_id} {here}')


def build_patch(local, remote: dict, tables=tuple(OWNER), here='locally', there='on the live site') -> dict:
    """Rows to send so `remote` matches `local` for the books `local` holds, limited to `tables`."""
    local_slugs = {str(book_id): slug for book_id, slug in local.execute('SELECT id, slug FROM books')}
    _refuse_mismatched_books(local_slugs, remote['slugs'], here, there)
    patch = {'upsert': {}, 'delete': {}}
    for table in tables:
        theirs = remote['tables'].get(table, {})
        ours, changed = set(), []
        for key, digest, _, values in _rows(local, table):
            ours.add(key)
            if theirs.get(key, [None])[0] != digest:
                changed.append(values)
        if changed:
            patch['upsert'][table] = {'columns': _columns(local, table)[0], 'rows': changed}
        gone = [json.loads(key) for key, (_, book_id) in theirs.items()
                if key not in ours and str(book_id) in local_slugs]
        if gone:
            patch['delete'][table] = gone
    return patch


def build_audio_patch(local, remote: dict):
    """(patch, skipped keys): local audio rows to send, only for chapters identical on both sides.

    The local DB is staging and may drift from live, so a chapter's audio goes out only
    when its chapter row (book, ordinal, text) and its book's slug match live exactly.
    Nothing is deleted live and a drifted book never stops the deploy: its audio is skipped.
    """
    local_slugs = {str(book_id): slug for book_id, slug in local.execute('SELECT id, slug FROM books')}
    live_chapters = remote['tables'].get('chapters', {})
    ours = {key: (digest, book_id) for key, digest, book_id, _ in _rows(local, 'chapters')}
    theirs = remote['tables'].get('chapter_audio', {})
    rows, skipped = [], []
    for key, digest, book_id, values in _rows(local, 'chapter_audio'):
        chapter = json.dumps([json.loads(key)[0]])
        same_chapter = chapter in live_chapters and live_chapters[chapter][0] == ours[chapter][0]
        if not same_chapter or remote['slugs'].get(str(book_id)) != local_slugs[str(book_id)]:
            skipped.append(json.loads(key))
        elif theirs.get(key, [None])[0] != digest:
            rows.append(values)
    patch = {'upsert': {}, 'delete': {}}
    if rows:
        patch['upsert']['chapter_audio'] = {'columns': _columns(local, 'chapter_audio')[0], 'rows': rows}
    return patch, skipped


def patch_size(patch: dict) -> int:
    return sum(len(t['rows']) for t in patch['upsert'].values()) + sum(len(keys) for keys in patch['delete'].values())


def apply_patch(db_path, patch: dict) -> None:
    """All of it or none of it, with the site still running."""
    with closing(sqlite3.connect(db_path, timeout=30, isolation_level=None)) as conn:
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('PRAGMA defer_foreign_keys = ON')  # books and images refer to each other
            for table in reversed(list(OWNER)):
                pk = _columns(conn, table)[1]
                where = ' AND '.join(f'{name} = ?' for name in pk)
                conn.executemany(f'DELETE FROM {table} WHERE {where}', patch['delete'].get(table, []))
            for table in OWNER:
                if table in patch['upsert']:
                    _upsert(conn, table, patch['upsert'][table])
            conn.execute('COMMIT')
        except sqlite3.IntegrityError as error:
            conn.execute('ROLLBACK')
            raise ValueError(f'Patch broke a foreign key or uniqueness rule, nothing changed: {error}') from error
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def _upsert(conn, table, change):
    columns, rows = change['columns'], change['rows']
    pk = _columns(conn, table)[1]
    if table == 'chapters':  # free the (book, ordinal) slots so chapters can swap places
        conn.executemany('UPDATE chapters SET ordinal = -id WHERE id = ?', [(row[columns.index('id')],) for row in rows])
    updates = ', '.join(f'{name} = excluded.{name}' for name in columns if name not in pk)
    conn.executemany(f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({", ".join("?" * len(columns))}) '
                     f'ON CONFLICT({", ".join(pk)}) DO UPDATE SET {updates}', rows)


def integrity_problems(conn) -> list:
    """What SQLite finds wrong with a database: damaged pages and rows with a missing parent."""
    problems = [row[0] for row in conn.execute('PRAGMA quick_check') if row[0] != 'ok']
    problems += [f'{table} row {rowid} points at a missing {parent} row'
                 for table, rowid, parent, _ in conn.execute('PRAGMA foreign_key_check')]
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('hashes', 'apply', 'check', 'snapshot'))
    parser.add_argument('--db', required=True)
    parser.add_argument('--out', help='snapshot: where to write the consistent copy')
    args = parser.parse_args(argv)
    if args.command == 'snapshot':
        with closing(sqlite3.connect(f'file:{args.db}?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(args.out)) as target:
                source.backup(target)
    elif args.command == 'hashes':
        with closing(sqlite3.connect(f'file:{args.db}?mode=ro', uri=True)) as conn:
            json.dump(row_hashes(conn), sys.stdout)
    elif args.command == 'check':
        with closing(sqlite3.connect(f'file:{args.db}?mode=ro', uri=True)) as conn:
            problems = integrity_problems(conn)
        print('\n'.join(problems[:20]) or 'ok')
        if problems:
            sys.exit(1)
    else:
        patch = json.load(sys.stdin)
        apply_patch(args.db, patch)
        print('Applied rows:', patch_size(patch))


if __name__ == '__main__':
    main()
