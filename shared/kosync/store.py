"""KOReader's own progress records, kept exactly as sent (in the app's user DB file)."""
import sqlite3
import time
from contextlib import closing
from typing import Dict, List, Optional


def now() -> float:
    return time.time()


class KosyncProgress:
    def __init__(self, db_path):
        self.db_path = db_path
        with closing(self._connect()) as conn, conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS koreader_progress (
                user_id INTEGER NOT NULL, document_md5 TEXT NOT NULL, progress TEXT NOT NULL,
                percentage REAL NOT NULL, device TEXT, device_id TEXT, updated REAL NOT NULL,
                PRIMARY KEY (user_id, document_md5))''')

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def save(self, user_id: int, document: str, progress: str, percentage: float,
             device: str, device_id: str) -> float:
        stamp = now()
        with closing(self._connect()) as conn, conn:
            conn.execute('''INSERT INTO koreader_progress VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, document_md5) DO UPDATE SET progress = excluded.progress,
                    percentage = excluded.percentage, device = excluded.device,
                    device_id = excluded.device_id, updated = excluded.updated''',
                         (user_id, document, progress, percentage, device, device_id, stamp))
        return stamp

    def get(self, user_id: int, document: str) -> Optional[Dict]:
        return self.latest_for_documents(user_id, [document])

    def latest_for_documents(self, user_id: int, documents: List[str]) -> Optional[Dict]:
        if not documents:
            return None
        marks = ','.join('?' * len(documents))
        with closing(self._connect()) as conn:
            row = conn.execute(f'''SELECT * FROM koreader_progress WHERE user_id = ? AND document_md5 IN ({marks})
                ORDER BY updated DESC LIMIT 1''', (user_id, *documents)).fetchone()
        return dict(row) if row else None
