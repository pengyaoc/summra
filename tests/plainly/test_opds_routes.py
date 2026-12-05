"""Plainly OPDS catalog for KOReader: navigation, paged book lists, EPUB downloads."""
import io
import xml.etree.ElementTree as ET
import zipfile

import pytest

ATOM = '{http://www.w3.org/2005/Atom}'


@pytest.fixture
def db(test_db_path):
    from plainly import models
    return models.Database(db_path=test_db_path)


@pytest.fixture
def client(db, monkeypatch, tmp_path):
    from plainly import app_base, config
    from plainly.routes import common
    monkeypatch.setattr(app_base, 'db', db)
    monkeypatch.setattr(common, 'db', db)
    monkeypatch.setattr(config, 'EPUB_CACHE_DIR', tmp_path / 'epub-cache')
    monkeypatch.setattr(config, 'STATIC_DIR', tmp_path / 'static')
    app_base.app.testing = True
    return app_base.app.test_client()


def _add(db, title, plain=True):
    book_id = db.add_book(title=title, author='Writer', filename=f'{title}.txt', full_text='x')
    db.add_chapter(book_id, 1, 'One', 'S', 'Original text.', modern_english_text='Plain text.' if plain else None)
    return book_id


def _feed(resp):
    assert resp.status_code == 200, resp.status_code
    assert resp.content_type.startswith('application/atom+xml')
    return ET.fromstring(resp.data)


def _titles(feed):
    return [e.find(f'{ATOM}title').text for e in feed.findall(f'{ATOM}entry')]


def _links(element):
    return {link.get('rel'): link.get('href') for link in element.findall(f'{ATOM}link')}


def test_root_is_navigation_feed(client):
    assert _titles(_feed(client.get('/opds'))) == ['Plain English', 'All books']


def test_plain_feed_lists_only_plain_books(client, db):
    _add(db, 'Has Plain')
    _add(db, 'No Plain', plain=False)
    assert _titles(_feed(client.get('/opds/plain'))) == ['Has Plain']
    assert _titles(_feed(client.get('/opds/all'))) == ['Has Plain', 'No Plain']


def test_all_feed_paginates(client, db):
    for n in range(51):
        _add(db, f'Book {n:02d}', plain=False)
    page1 = _feed(client.get('/opds/all'))
    assert len(_titles(page1)) == 50
    assert _links(page1)['next'].endswith('/opds/all?page=2')
    page2 = _feed(client.get('/opds/all?page=2'))
    assert _titles(page2) == ['Book 50'] and 'next' not in _links(page2)


def test_epub_download(client, db):
    book_id = _add(db, 'Moby')
    resp = client.get(f'/opds/books/{book_id}.epub')
    assert resp.status_code == 200
    assert resp.mimetype == 'application/epub+zip'
    assert 'attachment' in resp.headers['Content-Disposition']
    assert 'Moby - Writer.epub' in resp.headers['Content-Disposition']
    archive = zipfile.ZipFile(io.BytesIO(resp.data))
    assert 'Plain text.' in archive.read('OEBPS/c001.xhtml').decode('utf-8')


def test_feed_links_point_at_downloads(client, db):
    book_id = _add(db, 'Moby')
    entry = _feed(client.get('/opds/plain')).find(f'{ATOM}entry')
    assert _links(entry)['http://opds-spec.org/acquisition'] == f'/opds/books/{book_id}.epub'


def test_unknown_book_404(client):
    assert client.get('/opds/books/999999.epub').status_code == 404


def test_links_respect_prefix(client, db):
    _add(db, 'Moby')
    feed = _feed(client.get('/opds/plain', headers={'X-Forwarded-Prefix': '/plainly'}))
    entry = feed.find(f'{ATOM}entry')
    assert _links(entry)['http://opds-spec.org/acquisition'].startswith('/plainly/opds/books/')
    assert _links(feed)['self'].startswith('/plainly/opds/')


def test_opds_is_not_publicly_cached(client, db):
    book_id = _add(db, 'Moby')
    for path in ('/opds', '/opds/plain', f'/opds/books/{book_id}.epub'):
        assert 'public' not in client.get(path).headers.get('Cache-Control', '')


def test_cover_link_points_at_existing_jpg_variant(client, db, tmp_path):
    from PIL import Image
    book_id = db.add_book(title='Covered', author='W', filename='covered.txt', full_text='x',
                          cover_image_url='covers/55.png')
    db.add_chapter(book_id, 1, 'One', 'S', 'Text.', modern_english_text='Plain.')
    (tmp_path / 'static' / 'covers').mkdir(parents=True)
    Image.new('RGB', (4, 4), 'red').save(tmp_path / 'static' / 'covers' / '55.jpg', 'JPEG')
    entry = _feed(client.get('/opds/plain')).find(f'{ATOM}entry')
    links = {link.get('rel'): link for link in entry.findall(f'{ATOM}link')}
    image = links['http://opds-spec.org/image']
    assert image.get('href') == '/static/covers/55.jpg' and image.get('type') == 'image/jpeg'
