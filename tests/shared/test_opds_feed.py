"""OPDS 1.2 feeds that KOReader's catalog browser can read."""
import xml.etree.ElementTree as ET

from shared.opds.feed import OPDS_ACQ_TYPE, OpdsEntry, render_feed

ATOM = '{http://www.w3.org/2005/Atom}'


def _entry(**kw):
    values = dict(id='urn:plainly:1', title='Moby-Dick', author='Herman Melville', lang='en',
                  updated='2026-12-05T00:00:00Z', epub_href='/plainly/opds/books/1.epub',
                  cover_href='/plainly/static/covers/1.png', thumb_href='/plainly/static/covers/1.png',
                  cover_type='image/png')
    values.update(kw)
    return OpdsEntry(**values)


def _links(element):
    return {link.get('rel'): link for link in element.findall(f'{ATOM}link')}


def test_acquisition_entry_links():
    feed = ET.fromstring(render_feed('urn:plainly:all', 'All books', '/plainly/opds/all', entries=[_entry()]))
    entry = feed.find(f'{ATOM}entry')
    links = _links(entry)
    acquisition = links['http://opds-spec.org/acquisition']
    assert acquisition.get('type') == 'application/epub+zip'
    assert acquisition.get('href') == '/plainly/opds/books/1.epub'
    assert links['http://opds-spec.org/image'].get('type') == 'image/png'
    assert 'http://opds-spec.org/image/thumbnail' in links
    assert entry.find(f'{ATOM}author/{ATOM}name').text == 'Herman Melville'
    assert _links(feed)['self'].get('type') == OPDS_ACQ_TYPE


def test_entry_without_cover_has_no_image_links():
    entry = ET.fromstring(render_feed('f', 'F', '/f', entries=[_entry(cover_href=None, thumb_href=None)])) \
        .find(f'{ATOM}entry')
    assert 'http://opds-spec.org/image' not in _links(entry)


def test_navigation_feed_and_next_link():
    feed = ET.fromstring(render_feed('urn:plainly:root', 'Plainly', '/plainly/opds',
                                     nav=[('Plain English', '/plainly/opds/plain'), ('All books', '/plainly/opds/all')],
                                     next_href='/plainly/opds?page=2'))
    entries = feed.findall(f'{ATOM}entry')
    assert [e.find(f'{ATOM}title').text for e in entries] == ['Plain English', 'All books']
    assert _links(entries[0])['subsection'].get('type') == OPDS_ACQ_TYPE
    assert _links(feed)['next'].get('href') == '/plainly/opds?page=2'


def test_titles_are_escaped():
    xml = render_feed('f', 'A & B <C>', '/f', entries=[_entry(title='A & B <C>', author='X & Y')])
    feed = ET.fromstring(xml)
    assert feed.find(f'{ATOM}title').text == 'A & B <C>'
