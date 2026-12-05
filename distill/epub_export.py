"""Distill book → EpubBook for KOReader.

One element per block, in reading order, with ids matching the reader's
summary units (`u<chapter_id>-<block index>`). Overview and Sources chapters
are included as the web reader shows them.
"""
from pathlib import Path
from typing import Dict, Optional

from shared.epub.images import epub_image
from shared.epub.model import EpubBook, EpubChapter, EpubElement, EpubImage


def _image(db, book_id: int, name: str) -> Optional[EpubImage]:
    found = db.get_image(book_id, name)
    return epub_image(Path(name).stem, found[1]) if found else None


def distill_epub_book(db, book_id: int) -> Optional[EpubBook]:
    book = db.get_book(book_id)
    if not book:
        return None
    images: Dict[str, EpubImage] = {}
    chapters = []
    for chapter in db.get_chapters(book_id):
        elements = []
        for index, block in enumerate(chapter['blocks']):
            if block.get('type') == 'image':
                name = Path(block.get('src') or '').name
                if name and name not in images:
                    image = _image(db, book_id, name)
                    if image:
                        images[name] = image
            elements.append(EpubElement(kind=block.get('type', 'p'), unit_id=f"u{chapter['id']}-{index}",
                                        block=block))
        chapters.append(EpubChapter(chapter_id=chapter['id'], title=chapter['title'],
                                    part_title=chapter.get('part_title'), illustration=None, elements=elements))
    cover = _image(db, book_id, book['cover_image']) if book.get('cover_image') else None
    return EpubBook(identifier=f"urn:distill:{book['slug']}", title=book['title'], author=book.get('author') or '',
                    lang=book.get('lang') or 'en', cover=cover, chapters=chapters,
                    images=[images[name] for name in sorted(images)])
