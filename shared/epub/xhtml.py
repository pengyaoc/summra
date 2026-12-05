"""XHTML for one EPUB body element.

Mirrors the shared block vocabulary (shared/reader/blocks.py render_block),
but XML-escaped: blocks.escape_text emits &nbsp;, which XHTML does not define.
"""
import xml.etree.ElementTree as ET
from typing import Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

from shared.epub.model import EpubElement
from shared.reader.blocks import _EM_RE, _STRONG_RE

NOTE_MARK = '†'


def xml_inline(text) -> str:
    """Escape, then **bold** / *italic*; escape only if markup would cross."""
    plain = escape((text or '').strip())
    marked = _EM_RE.sub(r'<em>\1</em>', _STRONG_RE.sub(r'<strong>\1</strong>', plain))
    try:
        ET.fromstring(f'<x>{marked}</x>')
    except ET.ParseError:
        return plain
    return marked


def _lines(text: str, verse: bool) -> str:
    if not verse:
        return escape((text or '').strip())
    return '<br/>'.join(escape(line.strip()) for line in (text or '').splitlines() if line.strip())


def _attrs(el: EpubElement, extra: str = '') -> str:
    ident = f' id="{el.unit_id}"' if el.unit_id else ''
    return f'{ident}{extra}'


def render_element(el: EpubElement, note_id: Optional[str] = None) -> Tuple[str, str]:
    """(tag, xhtml) for one element. `note_id` adds a pop-up marker (plain only)."""
    if el.kind == 'plain':
        marker = (f'<sup><a epub:type="noteref" href="#{note_id}">{NOTE_MARK}</a></sup>'
                  if note_id else '')
        return 'p', f'<p{_attrs(el)}>{_lines(el.text, el.verse)}{marker}</p>'

    block = el.block or {}
    kind = block.get('type', el.kind)

    def items(values):
        return ''.join(f'<li>{xml_inline(v)}</li>' for v in values or [])

    def cells(row, tag):
        return ''.join(f'<{tag}>{xml_inline(c)}</{tag}>' for c in row or [])

    if kind == 'h':
        return 'h2', f'<h2{_attrs(el)}>{xml_inline(block.get("text"))}</h2>'
    if kind == 'quote':
        return 'blockquote', f'<blockquote{_attrs(el)}><p>{xml_inline(block.get("text"))}</p></blockquote>'
    if kind in ('ul', 'ol'):
        return kind, f'<{kind}{_attrs(el)}>{items(block.get("items"))}</{kind}>'
    if kind == 'keypoints':
        attrs = _attrs(el, ' class="keypoints"')
        return 'ul', f'<ul{attrs}>{items(block.get("items"))}</ul>'
    if kind == 'table':
        header = block.get('header')
        head = f'<thead><tr>{cells(header, "th")}</tr></thead>' if header else ''
        rows = ''.join(f'<tr>{cells(row, "td")}</tr>' for row in block.get('rows') or [])
        return 'table', f'<table{_attrs(el)}>{head}<tbody>{rows}</tbody></table>'
    if kind == 'image':
        caption = block.get('caption')
        figcaption = f'<figcaption>{xml_inline(caption)}</figcaption>' if caption else ''
        return 'figure', (f'<figure{_attrs(el)}><img src={quoteattr(block.get("src") or "")} '
                          f'alt=""/>{figcaption}</figure>')
    return 'p', f'<p{_attrs(el)}>{xml_inline(block.get("text"))}</p>'


def render_note(note_id: str, el: EpubElement) -> str:
    return (f'<aside epub:type="footnote" id="{note_id}">'
            f'<p>{_lines(el.note_text, el.verse)}</p></aside>')
