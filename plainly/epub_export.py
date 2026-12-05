"""Plainly book → EpubBook for KOReader.

Plain English paragraphs, each with its original paragraph as a pop-up.
Paragraph i is the reader's side-by-side row i (`_reader_chapter_units`), so
unit ids match the web reader's sync mode ('plain', or 'original' for a book
without Plain English).
"""
import logging
from pathlib import Path
from typing import List, Optional

from plainly import config
from shared.epub.images import epub_image
from shared.epub.model import EpubBook, EpubChapter, EpubElement

logger = logging.getLogger(__name__)


def static_image_path(static_dir: Path, url: Optional[str]) -> Optional[Path]:
    """The file behind a stored cover/illustration URL. Stored URLs are nominal
    ('covers/38.png', '/static/illustrations/38/1.png'); the files on disk are
    <base>.jpg and <base>.webp (see pages._cover_base). Only JPEG/PNG go in an EPUB."""
    from plainly.routes.pages import _cover_base
    base = _cover_base(url or '')
    if not base:
        return None
    root = Path(static_dir).resolve()
    original = url.lstrip('/')
    original = original[len('static/'):] if original.startswith('static/') else original
    for name in (original, base + '.jpg', base + '.jpeg', base + '.png'):
        path = (root / name).resolve()
        if root in path.parents and path.is_file() and path.suffix.lower() in ('.jpg', '.jpeg', '.png'):
            return path
    return None


def _load(static_dir: Path, url: Optional[str], stem: str, what: str):
    path = static_image_path(static_dir, url)
    if path is None:
        if url:
            logger.warning('EPUB: %s %s not found; built without it', what, url)
        return None
    return epub_image(stem, path.read_bytes())


def _plain_coverage(db, chapters) -> bool:
    return bool(db._reader_plain_coverage(chapters))


def plainly_sync_mode(db, book_id: int) -> str:
    conn = db.get_connection()
    try:
        chapters = db._reader_load_chapters(conn, book_id)
    finally:
        conn.close()
    return 'plain' if _plain_coverage(db, chapters) else 'original'


def _elements(chapter_id: int, units: dict, coverage: bool, verse: bool) -> List[EpubElement]:
    originals = units['original']
    if not coverage:
        return [EpubElement(kind='plain', unit_id=f'u{chapter_id}-{i}', text=text, verse=verse)
                for i, text in enumerate(originals)]
    plains = units['plain']
    elements = []
    for i in range(max(len(originals), len(plains))):
        original = originals[i] if i < len(originals) else None
        plain = plains[i] if i < len(plains) else None
        # A plain-mode unit exists only for rows within the plain list.
        unit_id = f'u{chapter_id}-{i}' if i < len(plains) else None
        if plain is None:
            elements.append(EpubElement(kind='plain', unit_id=unit_id, text=original, verse=verse))
        else:
            elements.append(EpubElement(kind='plain', unit_id=unit_id, text=plain,
                                        note_text=original, verse=verse))
    return elements


def plainly_epub_book(db, book_id: int, static_dir: Path = config.STATIC_DIR) -> Optional[EpubBook]:
    book = db.get_book(book_id)
    if not book:
        return None
    conn = db.get_connection()
    try:
        chapters = db._reader_load_chapters(conn, book_id)
    finally:
        conn.close()
    verse = bool(book.get('is_poetry'))
    coverage = _plain_coverage(db, chapters)
    epub_chapters = []
    for chapter in chapters:
        units = db._reader_chapter_units(chapter, verse, coverage)
        epub_chapters.append(EpubChapter(
            chapter_id=chapter['id'],
            title=chapter.get('chapter_title') or f"Chapter {chapter['chapter_number']}",
            part_title=chapter.get('section_title'),
            illustration=_load(static_dir, chapter.get('illustration_url'),
                               f"ill-{chapter['id']}", 'illustration'),
            elements=_elements(chapter['id'], units, coverage, verse),
        ))
    return EpubBook(
        identifier=f'urn:plainly:{book_id}', title=book['title'], author=book.get('author') or '',
        lang='en', cover=_load(static_dir, book.get('cover_image_url'), 'cover', 'cover'),
        chapters=epub_chapters,
    )
