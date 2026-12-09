"""Distill OPDS catalog: owner-only, reachable from KOReader with a device password."""
import base64
import io
import xml.etree.ElementTree as ET
import zipfile

import pytest

from .conftest import ALLOWED, HEADERS

ATOM = '{http://www.w3.org/2005/Atom}'


@pytest.fixture
def env(app_env, tmp_path, monkeypatch):
    monkeypatch.setenv('DISTILL_EPUB_CACHE_DIR', str(tmp_path / 'epub-cache'))
    client = app_env[0]
    password = client.application.extensions['device_passwords'].create(ALLOWED, 'Oasis')[1]
    auth = {'Authorization': 'Basic ' + base64.b64encode(f'{ALLOWED}:{password}'.encode()).decode()}
    return client, auth


@pytest.fixture(autouse=True)
def _shared_password_db(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVICE_PASSWORDS_DB', str(tmp_path / 'device_passwords.db'))


def _get(client, path, headers):
    return client.get(path, headers=headers, base_url='https://localhost')


def _links(element):
    return {link.get('rel'): link.get('href') for link in element.findall(f'{ATOM}link')}


def test_opds_root_requires_device_password(env):
    client, auth = env
    response = _get(client, '/opds', {})
    assert response.status_code == 401 and response.headers['WWW-Authenticate'] == 'Basic realm="Distill"'
    feed = ET.fromstring(_get(client, '/opds', auth).data)
    entry = feed.find(f'{ATOM}entry')
    assert entry.find(f'{ATOM}title').text == 'My Book'
    assert _links(entry)['http://opds-spec.org/acquisition'] == '/opds/books/my-book.epub'


def test_epub_and_cover_download_with_password(env):
    client, auth = env
    response = _get(client, '/opds/books/my-book.epub', auth)
    assert response.status_code == 200 and response.mimetype == 'application/epub+zip'
    assert 'My Book - A. Writer.epub' in response.headers['Content-Disposition']
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert 'OEBPS/images/cover.jpg' in archive.namelist()
    entry = ET.fromstring(_get(client, '/opds', auth).data).find(f'{ATOM}entry')
    cover = _get(client, _links(entry)['http://opds-spec.org/image'], auth)
    assert cover.status_code == 200 and cover.mimetype.startswith('image/')


def test_unknown_book_404(env):
    client, auth = env
    assert _get(client, '/opds/books/nope.epub', auth).status_code == 404
    assert _get(client, '/opds/covers/nope.jpg', auth).status_code == 404


def test_download_rebuilds_after_language_or_chapter_change(env, app_env, sample_book, write_book):
    from contextlib import closing

    client, auth = env
    _, db, _, book_id = app_env
    url = '/opds/books/my-book.epub'
    original = _get(client, url, auth).data

    sample_book['lang'] = 'fr'
    db.import_book(write_book(sample_book))
    french = _get(client, url, auth).data
    assert french != original

    with closing(db.get_connection()) as conn, conn:
        conn.execute("UPDATE chapters SET title = 'Revised heading' WHERE book_id = ? AND ordinal = 1", (book_id,))
    revised = _get(client, url, auth).data
    assert revised != french
    with zipfile.ZipFile(io.BytesIO(revised)) as archive:
        assert b'Revised heading' in archive.read('OEBPS/nav.xhtml')


def test_google_session_still_works_for_opds(env):
    client, _ = env
    assert _get(client, '/opds', HEADERS).status_code == 200


def test_web_pages_still_reject_basic_auth(env):
    client, auth = env
    assert _get(client, '/', {**auth, 'Accept': 'application/json'}).status_code == 401
