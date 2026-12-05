"""Distill → EpubBook: one element per block, ids matching the reader's summary units."""
from distill.epub_export import distill_epub_book
from distill.models import DistillDatabase


def _db(tmp_path, write_book, sample_book):
    db = DistillDatabase(tmp_path / 'distill.db')
    return db, db.import_book(write_book(sample_book))


def test_blocks_become_elements_with_unit_ids(tmp_path, write_book, sample_book):
    db, book_id = _db(tmp_path, write_book, sample_book)
    book = distill_epub_book(db, book_id)
    first = next(c for c in book.chapters if c.title == '1. First')
    assert [e.kind for e in first.elements] == ['p', 'ul', 'table', 'p', 'image']
    assert [e.unit_id for e in first.elements] == [f'u{first.chapter_id}-{i}' for i in range(5)]
    assert first.part_title == 'Part One'


def test_overview_and_sources_included(tmp_path, write_book, sample_book):
    db, book_id = _db(tmp_path, write_book, sample_book)
    assert len(distill_epub_book(db, book_id).chapters) == len(db.get_chapters(book_id))


def test_images_and_cover_embedded(tmp_path, write_book, sample_book):
    db, book_id = _db(tmp_path, write_book, sample_book)
    book = distill_epub_book(db, book_id)
    assert [i.name for i in book.images] == ['cover.jpg']
    assert book.cover is not None and book.cover.name == 'cover.jpg'
    assert book.identifier == 'urn:distill:my-book' and book.lang == 'en'


def test_unknown_book_is_none(tmp_path):
    assert distill_epub_book(DistillDatabase(tmp_path / 'd.db'), 999) is None
