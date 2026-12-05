"""KOReader progress sync (/kosync) with translation to and from the web reader.

KOReader talks to one server (/summra/kosync → Distill). Distill answers for
its own books and forwards other documents to Plainly. Positions translate
through each EPUB build's position map, and the most recent side wins.
"""
import base64
import hashlib
import json
from pathlib import Path

import pytest

from shared.auth.device_passwords import DevicePasswordStore
from shared.auth.pchauth.config import AuthConfig
from shared.auth.user_models import UserDatabase
from shared.kosync import routes as kosync_routes
from shared.kosync import store as kosync_store
from shared.kosync.builds import builds_for
from shared.kosync.digest import partial_md5
from shared.kosync.xpointer import unit_to_xpointer

from .conftest import pin_platform_globals

ALLOWED = 'me@example.com'


@pytest.fixture(autouse=True)
def _shared_password_db(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVICE_PASSWORDS_DB', str(tmp_path / 'device_passwords.db'))
    monkeypatch.setenv('DISTILL_EPUB_CACHE_DIR', str(tmp_path / 'distill-epub-cache'))


@pytest.fixture
def distill(tmp_path, monkeypatch, sample_book, write_book):
    from distill.app_base import create_app
    from distill.models import DistillDatabase
    pin_platform_globals(monkeypatch)
    content_db = DistillDatabase(tmp_path / 'distill.db')
    book_id = content_db.import_book(write_book(sample_book))
    user_db = UserDatabase(tmp_path / 'distill_user.db')
    app = create_app(content_db, user_db, AuthConfig(mode='required', allowed_emails=frozenset({ALLOWED})))
    password = app.extensions['device_passwords'].create(ALLOWED, 'Oasis')[1]
    return app.test_client(), content_db, user_db, book_id, password


def _key(password):
    return hashlib.md5(password.encode()).hexdigest()


def _kh(password):
    return {'x-auth-user': ALLOWED, 'x-auth-key': _key(password), 'Accept': 'application/vnd.koreader.v1+json'}


def _download(client, path, password):
    auth = {'Authorization': 'Basic ' + base64.b64encode(f'{ALLOWED}:{password}'.encode()).decode()}
    response = client.get(path, headers=auth, base_url='https://localhost')
    assert response.status_code == 200
    return partial_md5(response.data)


def _map(user_db, document):
    return builds_for(user_db).get(document)['position_map']


def _builds_map(app, document):
    """The position map recorded for a downloaded document, wherever the app keeps builds."""
    return builds_for(app.app.extensions['kosync_user_db']).get(document)['position_map']


def _chapter_id(content_db, book_id, title):
    return next(c['id'] for c in content_db.get_chapters(book_id) if c['title'] == title)


def _put(client, password, document, progress, device='Oasis', device_id='dev-1', percentage=0.5):
    return client.put('/kosync/syncs/progress', headers=_kh(password),
                      json={'document': document, 'progress': progress, 'percentage': percentage,
                            'device': device, 'device_id': device_id})


def _get(client, password, document):
    return client.get(f'/kosync/syncs/progress/{document}', headers=_kh(password))


def _web_marker(user_db, uid, book_id, mode):
    projection = user_db.get_book_projection(uid, book_id)
    state = next((m for m in projection['modes'] if m['mode'] == mode), None)
    return state and state['current_marker']['paragraph_id'], projection


_SEQUENCE = iter(range(1, 10_000))


def _web_read(content_db, user_db, uid, book_id, mode, paragraph_id):
    marker = content_db.resolve_reader_marker(book_id, {'mode': mode, 'paragraph_id': paragraph_id, 'offset': 0})
    projection = user_db.get_book_projection(uid, book_id)
    state = next((m for m in projection['modes'] if m['mode'] == mode), None)
    result = user_db.apply_mutation(uid, {
        'book_id': book_id, 'mode': mode, 'mutation_id': 'web-' + paragraph_id, 'device_id': 'browser-1',
        'device_sequence': next(_SEQUENCE), 'base_revision': state['revision'] if state else 0, 'event_cause': 'page_turn',
    }, marker, None)
    assert result['result'] == 'accepted'


def test_users_create_refused(distill):
    client = distill[0]
    assert client.post('/kosync/users/create', json={'username': 'x', 'password': 'y'}).status_code == 403


def test_users_auth_ok_and_401(distill):
    client, *_, password = distill
    ok = client.get('/kosync/users/auth', headers=_kh(password))
    assert ok.status_code == 200 and ok.json == {'authorized': 'OK'}
    assert client.get('/kosync/users/auth', headers={'x-auth-user': ALLOWED, 'x-auth-key': 'bad'}).status_code == 401


def test_bad_key_401(distill):
    client, *_ = distill
    assert _put(client, 'wrong-password', 'abc', '/body/DocFragment[1]').status_code == 401
    assert _get(client, 'wrong-password', 'abc').status_code == 401


def test_distill_required_mode_does_not_block_kosync(distill):
    client, *_, password = distill
    assert _get(client, password, 'unknown-doc').status_code == 200


def test_put_then_get_same_document_returns_exact_raw_record(distill):
    client, content_db, _, book_id, password = distill
    document = _download(client, '/opds/books/my-book.epub', password)
    progress = '/body/DocFragment[2]/body/p[2]/text().17'
    put = _put(client, password, document, progress, percentage=0.42)
    assert put.status_code == 200 and put.json['document'] == document and isinstance(put.json['timestamp'], int)
    got = _get(client, password, document).json
    assert (got['progress'], got['percentage'], got['device'], got['device_id']) == (progress, 0.42, 'Oasis', 'dev-1')


def test_put_writes_web_progress_in_mapped_mode(distill):
    client, content_db, user_db, book_id, password = distill
    document = _download(client, '/opds/books/my-book.epub', password)
    cid = _chapter_id(content_db, book_id, '1. First')
    xpointer, _ = unit_to_xpointer(f'u{cid}-3', _map(user_db, document))
    assert _put(client, password, document, xpointer).status_code == 200
    uid = user_db.upsert_user_by_email(ALLOWED)
    paragraph, projection = _web_marker(user_db, uid, book_id, 'summary')
    assert paragraph == f'{cid}.3'
    assert projection['book']['status'] == 'in_progress'


def test_web_newer_than_kindle_wins_on_get(distill, monkeypatch):
    client, content_db, user_db, book_id, password = distill
    document = _download(client, '/opds/books/my-book.epub', password)
    cid = _chapter_id(content_db, book_id, '1. First')
    monkeypatch.setattr(kosync_store, 'now', lambda: 1_000_000.0)  # the Kindle read long ago
    _put(client, password, document, unit_to_xpointer(f'u{cid}-0', _map(user_db, document))[0])
    uid = user_db.upsert_user_by_email(ALLOWED)
    _web_read(content_db, user_db, uid, book_id, 'summary', f'{cid}.3')
    got = _get(client, password, document).json
    assert got['progress'] == unit_to_xpointer(f'u{cid}-3', _map(user_db, document))[0]
    assert got['device'] == 'web'


def test_kindle_newer_than_web_wins_on_get(distill, monkeypatch):
    client, content_db, user_db, book_id, password = distill
    document = _download(client, '/opds/books/my-book.epub', password)
    cid = _chapter_id(content_db, book_id, '1. First')
    uid = user_db.upsert_user_by_email(ALLOWED)
    _web_read(content_db, user_db, uid, book_id, 'summary', f'{cid}.3')
    monkeypatch.setattr(kosync_store, 'now', lambda: 4_000_000_000.0)
    progress = '/body/DocFragment[2]/body/p[1]/text().5'
    _put(client, password, document, progress)
    assert _get(client, password, document).json['progress'] == progress


def test_old_build_position_maps_to_current_units(distill, monkeypatch, sample_book, write_book):
    client, content_db, user_db, book_id, password = distill
    old = _download(client, '/opds/books/my-book.epub', password)
    cid = _chapter_id(content_db, book_id, '1. First')
    _put(client, password, old, unit_to_xpointer(f'u{cid}-3', _map(user_db, old))[0])
    # Republish with new text in another chapter: a different file, the same units.
    # (Distill keeps chapter ids by ordinal, so inserting a chapter would renumber
    # them; the web reader loses its place then too.)
    sample_book['parts'][0]['chapters'][1]['blocks'].append({'type': 'p', 'text': 'Added later.'})
    content_db.import_book(write_book(sample_book))
    new = _download(client, '/opds/books/my-book.epub', password)
    assert new != old
    cid = _chapter_id(content_db, book_id, '1. First')
    got = _get(client, password, new).json
    assert got['progress'] == unit_to_xpointer(f'u{cid}-3', _map(user_db, new))[0]


def test_unmappable_position_kept_raw_without_web_write(distill):
    client, content_db, user_db, book_id, password = distill
    document = _download(client, '/opds/books/my-book.epub', password)
    assert _put(client, password, document, 'garbage').status_code == 200
    uid = user_db.upsert_user_by_email(ALLOWED)
    assert _web_marker(user_db, uid, book_id, 'summary')[0] is None
    assert _get(client, password, document).json['progress'] == 'garbage'


def test_unknown_document_returns_empty_even_if_peer_down(distill, monkeypatch):
    client, *_, password = distill
    monkeypatch.setenv('KOSYNC_PEER_URL', 'http://127.0.0.1:9/kosync')
    monkeypatch.setattr(kosync_routes, '_forward', lambda *a, **k: None)  # peer unreachable
    got = _get(client, password, 'f' * 32)
    assert got.status_code == 200 and got.json == {}
    assert _put(client, password, 'f' * 32, '/body/DocFragment[1]').status_code == 200


# --- Plainly peer ---------------------------------------------------------


@pytest.fixture
def plainly(test_db_path, tmp_path, monkeypatch):
    from plainly import app_base, config, models
    from plainly.routes import common
    db = models.Database(db_path=test_db_path)
    monkeypatch.setattr(app_base, 'db', db)
    monkeypatch.setattr(common, 'db', db)
    monkeypatch.setattr(config, 'EPUB_CACHE_DIR', tmp_path / 'plainly-epub-cache')
    monkeypatch.setattr(config, 'STATIC_DIR', tmp_path / 'static')
    # app_base is built once at import: swap in this test's user DB and password store.
    monkeypatch.setitem(app_base.app.extensions, 'kosync_user_db', UserDatabase(tmp_path / 'plainly_user.db'))
    monkeypatch.setitem(app_base.app.extensions, 'device_passwords', DevicePasswordStore(tmp_path / 'device_passwords.db'))
    book_id = db.add_book(title='Peer', author='A', filename='peer.txt', full_text='x')
    db.add_chapter(book_id, 1, 'One', 'S', 'Orig a.\nOrig b.\nOrig c.', modern_english_text='Plain a.\nPlain b.\nSide c.')
    app_base.app.testing = True
    return app_base.app.test_client(), db, book_id


def test_side_by_side_and_summary_web_progress_for_plainly(plainly, monkeypatch):
    from plainly import app_base
    client, db, book_id = plainly
    password = app_base.app.extensions['device_passwords'].create(ALLOWED, 'Oasis')[1]
    document = _download(client, f'/opds/books/{book_id}.epub', password)
    cid = db.get_chapters(book_id)[0]['id']
    user_db = app_base.app.extensions['kosync_user_db']
    uid = user_db.upsert_user_by_email(ALLOWED)
    _web_read(db, user_db, uid, book_id, 'summary', f'{cid}.0')
    assert _get(client, password, document).json == {}  # summary mode is not in the EPUB
    _web_read(db, user_db, uid, book_id, 'side_by_side', f'{cid}.2')
    got = _get(client, password, document).json
    assert got['progress'] == unit_to_xpointer(f'u{cid}-2', _map(app_base.app.extensions['kosync_user_db'], document))[0]


def test_plainly_document_forwarded_from_distill(distill, plainly, monkeypatch):
    from plainly import app_base
    d_client, *_, password = distill
    p_client, db, book_id = plainly
    document = _download(p_client, f'/opds/books/{book_id}.epub', password)
    monkeypatch.setenv('KOSYNC_PEER_URL', 'http://peer/kosync')

    def forward(peer_url, method, path, headers, body):
        response = p_client.open(path, method=method, headers=headers, data=body,
                                 content_type='application/json')
        return response.status_code, response.data
    monkeypatch.setattr(kosync_routes, '_forward', forward)
    progress = '/body/DocFragment[1]/body/p[2]/text().0'
    assert _put(d_client, password, document, progress).status_code == 200
    assert _get(d_client, password, document).json['progress'] == progress
    cid = db.get_chapters(book_id)[0]['id']
    user_db = app_base.app.extensions['kosync_user_db']
    uid = user_db.upsert_user_by_email(ALLOWED)
    assert _web_marker(user_db, uid, book_id, 'plain')[0] == f'{cid}.1'


def test_plainly_build_survives_content_db_replacement(plainly, test_db_path, tmp_path, monkeypatch):
    # The Plainly runbook copies a local database.db over the VM's. Builds must not
    # live there, or every Kindle download made before the copy stops syncing.
    import shutil
    from plainly import app_base, models
    from plainly.routes import common
    client, db, book_id = plainly
    replacement = tmp_path / 'replacement.db'
    shutil.copy(test_db_path, replacement)  # the "local" copy, made before any download
    password = app_base.app.extensions['device_passwords'].create(ALLOWED, 'Oasis')[1]
    document = _download(client, f'/opds/books/{book_id}.epub', password)
    position_map = _builds_map(app_base, document)
    swapped = models.Database(db_path=replacement)
    monkeypatch.setattr(common, 'db', swapped)
    monkeypatch.setattr(app_base, 'db', swapped)
    cid = swapped.get_chapters(book_id)[0]['id']
    assert _put(client, password, document, unit_to_xpointer(f'u{cid}-2', position_map)[0]).status_code == 200
    user_db = app_base.app.extensions['kosync_user_db']
    uid = user_db.upsert_user_by_email(ALLOWED)
    assert _web_marker(user_db, uid, book_id, 'plain')[0] == f'{cid}.2'


def test_plainly_only_user_syncs_through_distill(distill, plainly, monkeypatch):
    # /summra/kosync always reaches Distill; a Plainly invitee is not on Distill's
    # allowlist, so Distill must hand the request to Plainly instead of refusing it.
    from plainly import app_base
    d_client = distill[0]
    p_client, db, book_id = plainly
    password = app_base.app.extensions['device_passwords'].create('invitee@example.com', 'Kindle')[1]
    monkeypatch.setenv('KOSYNC_PEER_URL', 'http://peer/kosync')

    def forward(peer_url, method, path, headers, body):
        response = p_client.open(path, method=method, headers=headers, data=body, content_type='application/json')
        return response.status_code, response.data
    monkeypatch.setattr(kosync_routes, '_forward', forward)
    headers = {'x-auth-user': 'invitee@example.com', 'x-auth-key': _key(password)}
    assert d_client.get('/kosync/users/auth', headers=headers).status_code == 200
    document = _download(p_client, f'/opds/books/{book_id}.epub', password)
    put = d_client.put('/kosync/syncs/progress', headers=headers,
                       json={'document': document, 'progress': '/body/DocFragment[1]', 'percentage': 0.1,
                             'device': 'K', 'device_id': 'k1'})
    assert put.status_code == 200
    assert d_client.get(f'/kosync/syncs/progress/{document}', headers=headers).json['progress'] == '/body/DocFragment[1]'
