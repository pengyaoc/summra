"""Build a reproducible EPUB 3 from an EpubBook.

Same book in, same bytes out: KOReader's progress sync identifies a file by a
checksum of its bytes, so timestamps, entry order and zip metadata are fixed.
Returns the bytes and a position map: per chapter file (spine index), its
top-level body elements in order as {tag, index among same-tag siblings
(1-based, as XPointers count), unit}. Pop-up notes are not in the map.
"""
import io
import zipfile
from typing import Dict, List, Tuple
from xml.sax.saxutils import escape, quoteattr

from shared.epub.model import EpubBook, EpubChapter, EpubImage
from shared.epub.xhtml import render_element, render_note

ZIP_DATE = (1980, 1, 1, 0, 0, 0)
MODIFIED = '2000-01-01T00:00:00Z'  # fixed: dcterms:modified is required, a real time breaks reproducibility

STYLE = """body { margin: 0; }
h1 { margin: 0 0 1em; }
figure { margin: 1em 0; text-align: center; }
figure img, .illustration img { max-width: 100%; }
.illustration img { width: 100%; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #000; padding: 0.2em 0.3em; vertical-align: top; }
blockquote { margin: 1em 1.5em; }
sup a { text-decoration: none; }
"""

CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""

PositionMap = List[List[Dict]]


def _page(title: str, lang: str, body: str, epub_ns: bool = True) -> str:
    epub = ' xmlns:epub="http://www.idpf.org/2007/ops"' if epub_ns else ''
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml"{epub} lang={quoteattr(lang)} xml:lang={quoteattr(lang)}>'
            f'<head><meta charset="utf-8"/><title>{escape(title)}</title>'
            f'<link rel="stylesheet" type="text/css" href="style.css"/></head>'
            f'<body>{body}</body></html>\n')


def _chapter_file(index: int) -> str:
    return f'c{index:03d}.xhtml'


def _chapter(book: EpubBook, chapter: EpubChapter) -> Tuple[str, List[Dict]]:
    parts = [f'<h1>{escape(chapter.title)}</h1>']
    entries = [{'tag': 'h1', 'unit': None}]
    if chapter.illustration:
        parts.append(f'<figure class="illustration"><img src="images/{chapter.illustration.name}" alt=""/></figure>')
        entries.append({'tag': 'figure', 'unit': None})
    notes = []
    for element in chapter.elements:
        note_id = None
        if element.kind == 'plain' and element.note_text:
            note_id = f'o-{len(notes) + 1}'
            notes.append(render_note(note_id, element))
        tag, html = render_element(element, note_id)
        parts.append(html)
        entries.append({'tag': tag, 'unit': element.unit_id})
    counts: Dict[str, int] = {}
    for entry in entries:
        counts[entry['tag']] = counts.get(entry['tag'], 0) + 1
        entry['index'] = counts[entry['tag']]
    position = [{'tag': e['tag'], 'index': e['index'], 'unit': e['unit']} for e in entries]
    return _page(chapter.title, book.lang, ''.join(parts + notes)), position


def _nav(book: EpubBook) -> str:
    items, open_part = [], None
    for index, chapter in enumerate(book.chapters, 1):
        link = f'<li><a href="{_chapter_file(index)}">{escape(chapter.title)}</a></li>'
        if chapter.part_title != open_part:
            if open_part:
                items.append('</ol></li>')
            open_part = chapter.part_title
            if open_part:
                items.append(f'<li><a href="{_chapter_file(index)}">{escape(open_part)}</a><ol>')
        items.append(link)
    if open_part:
        items.append('</ol></li>')
    body = f'<nav epub:type="toc" id="toc"><h1>{escape(book.title)}</h1><ol>{"".join(items)}</ol></nav>'
    return _page(book.title, book.lang, body)


def _images(book: EpubBook) -> List[EpubImage]:
    """Every image once, by name (a cover may also appear in a chapter)."""
    seen: Dict[str, EpubImage] = {}
    for image in ([book.cover] if book.cover else []) + list(book.images) + \
            [c.illustration for c in book.chapters if c.illustration]:
        seen.setdefault(image.name, image)
    return [seen[name] for name in sorted(seen)]


def _opf(book: EpubBook, images: List[EpubImage]) -> str:
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    for index in range(1, len(book.chapters) + 1):
        manifest.append(f'<item id="c{index:03d}" href="{_chapter_file(index)}" media-type="application/xhtml+xml"/>')
    for index, image in enumerate(images, 1):
        cover = ' properties="cover-image"' if book.cover and image.name == book.cover.name else ''
        manifest.append(f'<item id="img{index:03d}" href="images/{image.name}" '
                        f'media-type="{image.media_type}"{cover}/>')
    spine = ''.join(f'<itemref idref="c{index:03d}"/>' for index in range(1, len(book.chapters) + 1))
    creator = f'<dc:creator>{escape(book.author)}</dc:creator>' if (book.author or '').strip() else ''
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<dc:identifier id="bookid">{escape(book.identifier)}</dc:identifier>'
            f'<dc:title>{escape(book.title)}</dc:title>'
            f'{creator}'
            f'<dc:language>{escape(book.lang)}</dc:language>'
            f'<meta property="dcterms:modified">{MODIFIED}</meta>'
            '</metadata>'
            f'<manifest>{"".join(manifest)}</manifest>'
            f'<spine>{spine}</spine>'
            '</package>\n')


def _write(archive: zipfile.ZipFile, name: str, data, compress: int) -> None:
    info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
    info.compress_type = compress
    info.create_system = 3
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def build_epub(book: EpubBook) -> Tuple[bytes, PositionMap]:
    files: Dict[str, bytes] = {'META-INF/container.xml': CONTAINER.encode('utf-8'),
                               'OEBPS/style.css': STYLE.encode('utf-8'),
                               'OEBPS/nav.xhtml': _nav(book).encode('utf-8')}
    position_map: PositionMap = []
    for index, chapter in enumerate(book.chapters, 1):
        xhtml, positions = _chapter(book, chapter)
        files[f'OEBPS/{_chapter_file(index)}'] = xhtml.encode('utf-8')
        position_map.append(positions)
    images = _images(book)
    for image in images:
        files[f'OEBPS/images/{image.name}'] = image.data
    files['OEBPS/content.opf'] = _opf(book, images).encode('utf-8')

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        _write(archive, 'mimetype', b'application/epub+zip', zipfile.ZIP_STORED)
        for name in sorted(files):
            _write(archive, name, files[name], zipfile.ZIP_DEFLATED)
    return buffer.getvalue(), position_map
