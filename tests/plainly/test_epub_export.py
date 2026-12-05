"""Plainly → EpubBook: Plain English with the original paragraph as a pop-up.

Paragraphs come from the reader's own pairing (`_reader_chapter_units`), so
EPUB paragraph i is side-by-side row i and unit ids match the web reader.
"""
import io
import logging

import pytest
from PIL import Image

from plainly.epub_export import plainly_epub_book, plainly_sync_mode


@pytest.fixture
def db(test_db_path):
    from plainly import models
    return models.Database(db_path=test_db_path)


def _chapter_id(db, book_id, number):
    conn = db.get_connection()
    try:
        return conn.execute('SELECT id FROM chapters WHERE book_id = ? AND chapter_number = ?',
                            (book_id, number)).fetchone()['id']
    finally:
        conn.close()


def _book(db, original='First original.\nSecond original.', plain='First plain.\nSecond plain.', title='Store', **kw):
    book_id = db.add_book(title=title, author='A', filename=f'{title}.txt', full_text='x', **kw)
    db.add_chapter(book_id, 1, 'One', 'Summary.', original, modern_english_text=plain)
    return book_id


def _png(path, width, height=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (width, height), 'blue').save(path, 'PNG')


def test_plain_book_shows_plain_with_original_popups(db, tmp_path):
    book_id = _book(db)
    cid = _chapter_id(db, book_id, 1)
    book = plainly_epub_book(db, book_id, static_dir=tmp_path)
    elements = book.chapters[0].elements
    assert [e.kind for e in elements] == ['plain', 'plain']
    assert [e.text for e in elements] == ['First plain.', 'Second plain.']
    assert [e.note_text for e in elements] == ['First original.', 'Second original.']
    assert [e.unit_id for e in elements] == [f'u{cid}-0', f'u{cid}-1']
    assert plainly_sync_mode(db, book_id) == 'plain'


def test_gap_shows_original_inline_without_popup(db, tmp_path):
    book_id = db.add_book(title='Gap', author='A', filename='gap.txt', full_text='x')
    db.add_chapter(book_id, 1, 'One', 'S', 'Has plain.', modern_english_text='Plain here.')
    db.add_chapter(book_id, 2, 'Two', 'S', 'No plain yet.', modern_english_text=None)
    book = plainly_epub_book(db, book_id, static_dir=tmp_path)
    gap = book.chapters[1].elements[0]
    assert gap.text == 'No plain yet.' and gap.note_text is None


def test_book_without_plain_english_is_original_only(db, tmp_path):
    book_id = _book(db, plain=None)
    book = plainly_epub_book(db, book_id, static_dir=tmp_path)
    assert [e.text for e in book.chapters[0].elements] == ['First original.', 'Second original.']
    assert all(e.note_text is None for e in book.chapters[0].elements)
    assert plainly_sync_mode(db, book_id) == 'original'


def test_uneven_paragraph_counts(db, tmp_path):
    more_original = plainly_epub_book(db, _book(db, original='a\nb\nc', plain='A\nB', title='More original'), static_dir=tmp_path)
    els = more_original.chapters[0].elements
    assert [(e.text, e.note_text) for e in els] == [('A', 'a'), ('B', 'b'), ('c', None)]
    more_plain = plainly_epub_book(db, _book(db, original='a\nb', plain='A\nB\nC', title='More plain'), static_dir=tmp_path)
    els = more_plain.chapters[0].elements
    assert [(e.text, e.note_text) for e in els] == [('A', 'a'), ('B', 'b'), ('C', None)]


def test_verse_book_passages_keep_lines(db, tmp_path):
    book_id = _book(db, original='Line one\nLine two\n\nLine three', plain='First passage.\nSecond passage.',
                    is_poetry=True)
    els = plainly_epub_book(db, book_id, static_dir=tmp_path).chapters[0].elements
    assert els[0].verse is True
    assert els[0].note_text == 'Line one\nLine two'


def test_illustration_embedded_and_downscaled(db, tmp_path):
    book_id = db.add_book(title='Ill', author='A', filename='ill.txt', full_text='x')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.', illustration_url=f'/static/illustrations/{book_id}/1.png')
    _png(tmp_path / 'illustrations' / str(book_id) / '1.png', 2000)
    ill = plainly_epub_book(db, book_id, static_dir=tmp_path).chapters[0].illustration
    assert ill is not None and ill.media_type == 'image/png'
    assert Image.open(io.BytesIO(ill.data)).width <= 1400


def test_missing_illustration_is_skipped_with_warning(db, tmp_path, caplog):
    book_id = db.add_book(title='Ill', author='A', filename='ill2.txt', full_text='x')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.', illustration_url=f'/static/illustrations/{book_id}/1.png')
    with caplog.at_level(logging.WARNING):
        book = plainly_epub_book(db, book_id, static_dir=tmp_path)
    assert book.chapters[0].illustration is None
    assert 'illustration' in caplog.text


def test_part_titles_from_sections(db, tmp_path):
    book_id = db.add_book(title='Parts', author='A', filename='parts.txt', full_text='x')
    section_id = db.add_book_section(book_id, 'part', 1, 'Book I')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.', section_id=section_id)
    assert plainly_epub_book(db, book_id, static_dir=tmp_path).chapters[0].part_title == 'Book I'


def test_cover_from_static_dir(db, tmp_path):
    book_id = db.add_book(title='Cov', author='A', filename='cov.txt', full_text='x',
                          cover_image_url='/static/covers/9.png')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.')
    _png(tmp_path / 'covers' / '9.png', 300)
    cover = plainly_epub_book(db, book_id, static_dir=tmp_path).cover
    assert cover is not None and cover.name.startswith('cover')


def test_identifier_is_stable(db, tmp_path):
    book_id = _book(db)
    assert plainly_epub_book(db, book_id, static_dir=tmp_path).identifier == f'urn:plainly:{book_id}'


def test_unknown_book_is_none(db, tmp_path):
    assert plainly_epub_book(db, 999999, static_dir=tmp_path) is None


def _jpg(path, width=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (width, 10), 'green').save(path, 'JPEG')


def test_stored_png_path_resolves_to_real_jpg_variant(db, tmp_path):
    # Production stores '/static/illustrations/<book>/<n>.png' and 'covers/<id>.png',
    # but the files on disk are <base>.jpg and <base>.webp (see pages._cover_base).
    book_id = db.add_book(title='Variants', author='A', filename='var.txt', full_text='x',
                          cover_image_url='covers/77.png')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.', illustration_url=f'/static/illustrations/{book_id}/1.png')
    _jpg(tmp_path / 'illustrations' / str(book_id) / '1.jpg')
    (tmp_path / 'illustrations' / str(book_id) / '1.webp').write_bytes(b'RIFF')
    _jpg(tmp_path / 'covers' / '77.jpg')
    book = plainly_epub_book(db, book_id, static_dir=tmp_path)
    assert book.chapters[0].illustration is not None and book.chapters[0].illustration.media_type == 'image/jpeg'
    assert book.cover is not None and book.cover.media_type == 'image/jpeg'
