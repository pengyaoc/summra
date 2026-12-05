"""shared/epub: reproducible EPUB 3 built from app-neutral books.

KOReader downloads these over OPDS. Position sync later identifies a file by
its bytes and maps KOReader positions through the position map, so the build
must be byte-for-byte reproducible and the map must match the chapter body.
"""
import io
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from shared.epub.builder import build_epub
from shared.epub.model import EpubBook, EpubChapter, EpubElement, EpubImage

XHTML = '{http://www.w3.org/1999/xhtml}'


def _png(width=4, height=4):
    buf = io.BytesIO()
    Image.new('RGB', (width, height), 'red').save(buf, 'PNG')
    return buf.getvalue()


def _book(**overrides):
    fig = EpubImage('fig.png', 'image/png', _png())
    blocks = [
        {'type': 'p', 'text': 'Hello **world**.'},
        {'type': 'h', 'text': 'A heading'},
        {'type': 'ul', 'items': ['a', 'b']},
        {'type': 'ol', 'items': ['one']},
        {'type': 'quote', 'text': 'Quoted.'},
        {'type': 'keypoints', 'items': ['Key one']},
        {'type': 'table', 'header': ['h1', 'h2'], 'rows': [['x', 'y']]},
        {'type': 'image', 'src': 'images/fig.png', 'caption': 'A figure'},
    ]
    ch1 = EpubChapter(
        chapter_id=7, title='First', part_title='Part One',
        illustration=EpubImage('ill-7.png', 'image/png', _png()),
        elements=[EpubElement(kind=b['type'], unit_id=f'u7-{i}', block=b) for i, b in enumerate(blocks)],
    )
    ch2 = EpubChapter(
        chapter_id=8, title='Second', part_title='Part One', illustration=None,
        elements=[
            EpubElement(kind='plain', unit_id='u8-0', text='Plain one.', note_text='Original one.'),
            EpubElement(kind='plain', unit_id='u8-1', text='Shown inline.'),
            EpubElement(kind='plain', unit_id='u8-2', text='Verse plain.', note_text='line a\nline b', verse=True),
        ],
    )
    values = dict(identifier='urn:test:1', title='My Book', author='A. Writer', lang='en',
                  cover=EpubImage('cover.png', 'image/png', _png()), chapters=[ch1, ch2], images=[fig])
    values.update(overrides)
    return EpubBook(**values)


def _zip(data):
    return zipfile.ZipFile(io.BytesIO(data))


def _chapter(data, n):
    return _zip(data).read(f'OEBPS/c{n:03d}.xhtml').decode('utf-8')


def _body_children(xhtml):
    body = ET.fromstring(xhtml).find(f'{XHTML}body')
    return [child for child in body]


def test_same_book_builds_identical_bytes():
    assert build_epub(_book())[0] == build_epub(_book())[0]


def test_mimetype_first_and_stored():
    first = _zip(build_epub(_book())[0]).infolist()[0]
    assert first.filename == 'mimetype'
    assert first.compress_type == zipfile.ZIP_STORED
    assert _zip(build_epub(_book())[0]).read('mimetype') == b'application/epub+zip'


def test_every_block_type_renders():
    xhtml = _chapter(build_epub(_book())[0], 1)
    for snippet in ('<p', '<h2', '<ul', '<ol', '<blockquote', 'class="keypoints"', '<table', '<thead>',
                    '<img src="images/fig.png"', '<figcaption>', '<strong>world</strong>'):
        assert snippet in xhtml, snippet
    assert 'images/fig.png' in _zip(build_epub(_book())[0]).namelist() or \
        'OEBPS/images/fig.png' in _zip(build_epub(_book())[0]).namelist()


def test_table_has_header_row_and_no_overflow_style():
    data = build_epub(_book())[0]
    assert '<thead>' in _chapter(data, 1)
    assert 'overflow' not in _zip(data).read('OEBPS/style.css').decode('utf-8')


def test_unit_elements_carry_ids():
    xhtml = _chapter(build_epub(_book())[0], 1)
    for i in range(8):
        assert f'id="u7-{i}"' in xhtml


def test_plain_paragraph_gets_popup_note():
    xhtml = _chapter(build_epub(_book())[0], 2)
    assert 'epub:type="noteref"' in xhtml and 'href="#o-1"' in xhtml
    children = _body_children(xhtml)
    asides = [c for c in children if c.tag == f'{XHTML}aside']
    assert [a.get('id') for a in asides] == ['o-1', 'o-2']
    assert 'Original one.' in ''.join(asides[0].itertext())
    # notes come after every unit element
    last_unit = max(i for i, c in enumerate(children) if c.get('id', '').startswith('u'))
    assert all(children.index(a) > last_unit for a in asides)
    # a paragraph without a note has no marker
    shown = next(c for c in children if c.get('id') == 'u8-1')
    assert shown.find(f'.//{XHTML}a') is None


def test_verse_note_keeps_line_breaks():
    xhtml = _chapter(build_epub(_book())[0], 2)
    assert 'line a<br/>line b' in xhtml or 'line a<br />line b' in xhtml


def test_illustration_after_title():
    children = _body_children(_chapter(build_epub(_book())[0], 1))
    assert children[0].tag == f'{XHTML}h1'
    assert children[1].find(f'.//{XHTML}img').get('src') == 'images/ill-7.png'
    assert children[2].get('id') == 'u7-0'


def test_nav_nests_chapters_under_parts():
    nav = ET.fromstring(_zip(build_epub(_book())[0]).read('OEBPS/nav.xhtml'))
    part = nav.find(f'.//{XHTML}nav/{XHTML}ol/{XHTML}li')
    assert 'Part One' in ''.join(part.itertext())
    titles = [''.join(a.itertext()) for a in part.findall(f'{XHTML}ol/{XHTML}li/{XHTML}a')]
    assert titles == ['First', 'Second']


def test_cover_declared_in_opf():
    opf = _zip(build_epub(_book())[0]).read('OEBPS/content.opf').decode('utf-8')
    assert 'properties="cover-image"' in opf
    assert 'urn:test:1' in opf


def test_awkward_text_stays_well_formed():
    weird = 'A & B < C 😀 中文 *lone **a *b** c*'
    book = _book(title=weird, chapters=[EpubChapter(
        chapter_id=1, title=weird, part_title=None, illustration=None,
        elements=[EpubElement(kind='p', unit_id='u1-0', block={'type': 'p', 'text': weird}),
                  EpubElement(kind='plain', unit_id='u1-1', text=weird, note_text=weird)])])
    archive = _zip(build_epub(book)[0])
    for name in archive.namelist():
        if name.endswith(('.xhtml', '.opf', '.xml')):
            ET.fromstring(archive.read(name))


def test_position_map_matches_body():
    data, position_map = build_epub(_book())
    assert len(position_map) == 2
    assert position_map[0][:3] == [
        {'tag': 'h1', 'index': 1, 'unit': None},
        {'tag': 'figure', 'index': 1, 'unit': None},
        {'tag': 'p', 'index': 1, 'unit': 'u7-0'},
    ]
    for spine_index, entries in enumerate(position_map):
        children = [c for c in _body_children(_chapter(data, spine_index + 1)) if c.tag != f'{XHTML}aside']
        assert [e['tag'] for e in entries] == [c.tag.replace(XHTML, '') for c in children]
        assert [e['unit'] for e in entries] == [c.get('id') if (c.get('id') or '').startswith('u') else None
                                                for c in children]


def test_no_author_omits_empty_creator():
    # epubcheck RSC-005: dc:creator must not be empty (Distill research reports have no author).
    opf = _zip(build_epub(_book(author=''))[0]).read('OEBPS/content.opf').decode('utf-8')
    assert '<dc:creator></dc:creator>' not in opf and '<dc:creator/>' not in opf
