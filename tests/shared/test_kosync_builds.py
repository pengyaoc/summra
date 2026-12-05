"""EpubBuilds: every EPUB a Kindle may hold, keyed by KOReader's document id."""
import sqlite3

from shared.kosync.builds import EpubBuilds


def _builds(tmp_path):
    path = tmp_path / 'content.db'

    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn
    return EpubBuilds(connect)


def test_builds_record_get_and_latest(tmp_path):
    builds, position_map = _builds(tmp_path), [[{'tag': 'p', 'index': 1, 'unit': 'u1-0'}]]
    builds.record('aaa', 7, 'c1', position_map)
    builds.record('bbb', 7, 'c2', position_map)
    assert builds.get('aaa') == {'book_id': 7, 'position_map': position_map}
    assert builds.get('zzz') is None
    assert builds.latest(7)['document_md5'] == 'bbb'
    assert builds.latest(8) is None


def test_record_is_idempotent(tmp_path):
    builds = _builds(tmp_path)
    builds.record('aaa', 7, 'c1', [])
    builds.record('aaa', 7, 'c1', [])
    assert builds.get('aaa')['book_id'] == 7
