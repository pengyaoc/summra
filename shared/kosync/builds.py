"""Every EPUB build a Kindle may hold, keyed by KOReader's document id.

Kept in the app's content DB. Old builds stay, so a download made before a
book was republished still maps through its own position map."""
import json
import time
from typing import Callable, Dict, List, Optional


class EpubBuilds:
    def __init__(self, connect: Callable):
        self.connect = connect
        conn = connect()
        try:
            with conn:
                conn.execute('''CREATE TABLE IF NOT EXISTS epub_builds (
                    document_md5 TEXT PRIMARY KEY, book_id INTEGER NOT NULL, source_checksum TEXT NOT NULL,
                    position_map TEXT NOT NULL, created REAL NOT NULL)''')
                conn.execute('CREATE INDEX IF NOT EXISTS epub_builds_book ON epub_builds(book_id, created)')
        finally:
            conn.close()

    def record(self, document_md5: str, book_id: int, checksum: str, position_map: List) -> None:
        conn = self.connect()
        try:
            with conn:
                conn.execute('''INSERT INTO epub_builds VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(document_md5) DO NOTHING''',
                             (document_md5, book_id, checksum, json.dumps(position_map), time.time()))
        finally:
            conn.close()

    def _row(self, where: str, params: tuple) -> Optional[Dict]:
        conn = self.connect()
        try:
            row = conn.execute('SELECT * FROM epub_builds ' + where, params).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return {'document_md5': row['document_md5'], 'book_id': row['book_id'],
                'position_map': json.loads(row['position_map'])}

    def get(self, document_md5: str) -> Optional[Dict]:
        row = self._row('WHERE document_md5 = ?', (document_md5,))
        return {'book_id': row['book_id'], 'position_map': row['position_map']} if row else None

    def latest(self, book_id: int) -> Optional[Dict]:
        return self._row('WHERE book_id = ? ORDER BY created DESC, rowid DESC LIMIT 1', (book_id,))

    def documents(self, book_id: int) -> List[str]:
        conn = self.connect()
        try:
            return [r[0] for r in conn.execute('SELECT document_md5 FROM epub_builds WHERE book_id = ?', (book_id,))]
        finally:
            conn.close()


def record_download(connect: Callable, epub_path, book_id: int, position_map: List) -> str:
    """Register a served EPUB under KOReader's id for it (idempotent); returns the id."""
    from pathlib import Path
    from shared.kosync.digest import partial_md5
    document = partial_md5(Path(epub_path).read_bytes())
    EpubBuilds(connect).record(document, book_id, Path(epub_path).stem, position_map)
    return document
