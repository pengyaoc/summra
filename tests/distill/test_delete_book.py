import ast
from contextlib import closing
import json
from pathlib import Path

from PIL import Image

from distill.models import DistillDatabase
from distill.scripts import delete_book


def _write_png(path: Path, size=(200, 120)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', size, (240, 240, 240)).save(path, 'PNG')


def _import_two_books(tmp_path: Path):
    db_path = tmp_path / 'distill.db'
    db = DistillDatabase(db_path)

    for slug, title, color in (
        ('nvidia-equity-research-2026-10-31', 'NVIDIA Research', (200, 210, 220)),
        ('keep-book', 'Book to Keep', (100, 120, 140)),
    ):
        folder = tmp_path / f'src_{slug}'
        _write_png(folder / 'images' / f'{slug}-cover.png', (160, 240))
        _write_png(folder / 'images' / f'{slug}-chart.png', (220, 140))
        (folder / 'book.json').write_text(json.dumps({
            'format': 1,
            'slug': slug,
            'title': title,
            'lang': 'en',
            'cover': f'images/{slug}-cover.png',
            'categories': ['Equity research' if 'nvidia' in slug else 'History'],
            'overview': [{'type': 'p', 'text': f'Overview for {slug}'}],
            'parts': [{'title': None, 'chapters': [{'title': 'Ch 1', 'blocks': [
                {'type': 'p', 'text': f'Body for {slug}'},
                {'type': 'image', 'src': f'images/{slug}-chart.png', 'caption': 'Fig'},
            ]}]}],
            'sources': [],
        }), encoding='utf-8')
        book_id = db.import_book(folder)
        db.ensure_reader_content(book_id)
        chaps = db.get_chapters(book_id)
        payload = f'fake-opus-{slug}'.encode('utf-8')
        db.save_chapter_audio(
            chaps[0]['id'],
            data=payload,
            timings=[],
            duration_ms=1000,
            checksum='chk',
            voice='say:Alex@1.0',
            engine='say',
            rate=1.0,
        )
        db.set_deploy_audio(chaps[0]['id'], payload)

    return db_path, db


def test_delete_book_dry_run_and_real_delete_with_audio_and_media_prune(tmp_path):
    db_path, db = _import_two_books(tmp_path)
    nv_id = db.get_book_by_slug('nvidia-equity-research-2026-10-31')['id']
    keep_id = db.get_book_by_slug('keep-book')['id']

    with closing(db.get_connection()) as conn:
        nv_audio_key = conn.execute(
            'SELECT storage_key FROM chapter_audio WHERE chapter_id IN (SELECT id FROM chapters WHERE book_id=?)',
            (nv_id,),
        ).fetchone()[0]
        keep_audio_key = conn.execute(
            'SELECT storage_key FROM chapter_audio WHERE chapter_id IN (SELECT id FROM chapters WHERE book_id=?)',
            (keep_id,),
        ).fetchone()[0]

    # Dry run deletes nothing
    rc = delete_book.main(['nvidia-equity-research-2026-10-31', '--db', str(db_path), '--dry-run'])
    assert rc == 0
    assert db.get_book_by_slug('nvidia-equity-research-2026-10-31') is not None
    assert db.media.get(nv_audio_key) is not None

    # Real delete + prune deletes target book, chapters, images, thumbnails, audio, and reader_unit
    rc = delete_book.main(['nvidia-equity-research-2026-10-31', '--db', str(db_path), '--prune-media'])
    assert rc == 0
    assert db.get_book_by_slug('nvidia-equity-research-2026-10-31') is None
    assert db.get_book_by_slug('keep-book') is not None

    with closing(db.get_connection()) as conn:
        assert [tuple(r) for r in conn.execute('PRAGMA quick_check')] == [('ok',)]
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        assert conn.execute('SELECT COUNT(*) FROM reader_unit WHERE book_id=?', (nv_id,)).fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM reader_unit WHERE book_id=?', (keep_id,)).fetchone()[0] > 0

    assert db.media.get(nv_audio_key) is None
    assert db.media.get(keep_audio_key) is not None
    assert db.verify_media() > 0


def test_delete_book_unknown_slug_fails_cleanly(tmp_path):
    db_path, _ = _import_two_books(tmp_path)
    rc = delete_book.main(['missing-slug', '--db', str(db_path)])
    assert rc == 1


def test_delete_book_vm_python_311_syntax_compatibility():
    path = Path(__file__).resolve().parents[2] / 'distill' / 'scripts' / 'delete_book.py'
    ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 11))
