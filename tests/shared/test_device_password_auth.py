"""Device passwords at the auth boundary (install_pairing).

KOReader reaches only the endpoints an app lists in
`device_password_endpoints`, with HTTP Basic (email + device password).
Creating and revoking passwords needs a real Google identity.
"""
import base64
import hashlib
import re
from pathlib import Path

import pytest
from flask import Flask, g, jsonify
from jinja2 import FileSystemLoader

from shared.auth.device_pairing import identity_from_kosync_headers, install_pairing
from shared.auth.pchauth.config import AuthConfig
from shared.auth.user_models import UserDatabase

ALLOWED = 'me@example.com'
GOOGLE = {'X-Remote-Email': ALLOWED}
SHARED_TEMPLATES = Path(__file__).resolve().parents[2] / 'shared' / 'templates'


def _basic(user, password):
    return {'Authorization': 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVICE_PASSWORDS_DB', str(tmp_path / 'device_passwords.db'))
    app = Flask(__name__)
    app.jinja_loader = FileSystemLoader(str(SHARED_TEMPLATES))
    user_db = UserDatabase(tmp_path / 'users.db')
    install_pairing(app, AuthConfig(mode='required', allowed_emails=frozenset({ALLOWED})), user_db,
                    app_id='testapp', app_name='Distill', env_prefix='TESTAPP',
                    library_endpoint='private', login_endpoint='private',
                    device_password_endpoints={'probe'})

    @app.route('/probe')
    def probe():
        return jsonify(user_id=g.user_id)

    @app.route('/private')
    def private():
        return jsonify(user_id=g.user_id)

    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def password(app):
    return app.extensions['device_passwords'].create(ALLOWED, 'Oasis')[1]


def _get(client, path, headers=None):
    return client.get(path, headers=headers or {}, base_url='https://localhost')


def _csrf(response):
    return re.search(rb'name="csrf" value="([^"]+)"', response.data)[1].decode()


def test_basic_auth_opens_listed_endpoint(client, password):
    response = _get(client, '/probe', _basic(ALLOWED, password))
    assert response.status_code == 200 and response.json['user_id'] is not None


def test_basic_auth_ignored_elsewhere(client, password):
    assert _get(client, '/private', _basic(ALLOWED, password)).status_code == 401


def test_missing_wrong_or_revoked_password_401_with_challenge(app, client, password):
    for headers in ({}, _basic(ALLOWED, 'nope-nope-nope-nope')):
        response = _get(client, '/probe', headers)
        assert response.status_code == 401
        assert response.headers['WWW-Authenticate'] == 'Basic realm="Distill"'
    store = app.extensions['device_passwords']
    store.revoke(ALLOWED, store.list(ALLOWED)[0]['id'])
    assert _get(client, '/probe', _basic(ALLOWED, password)).status_code == 401


def test_malformed_basic_header_is_401(client):
    for value in ('Basic !!!', 'Basic ' + base64.b64encode(b'nocolon').decode(),
                  'Basic ' + base64.b64encode(b'\xff:\xff').decode(), 'Bearer abc', 'Basic'):
        assert _get(client, '/probe', {'Authorization': value}).status_code == 401, value


def test_non_allowlisted_email_401(app, client):
    other = app.extensions['device_passwords'].create('other@example.com', 'X')[1]
    assert _get(client, '/probe', _basic('other@example.com', other)).status_code == 401


def test_google_session_still_works_on_listed_endpoint(client):
    assert _get(client, '/probe', GOOGLE).status_code == 200


def test_devices_page_creates_password_with_google_only(app, client):
    page = _get(client, '/pair/devices', GOOGLE)
    assert page.status_code == 200 and b'KOReader' in page.data
    created = client.post('/pair/devices', data={'action': 'create_password', 'label': 'Oasis', 'csrf': _csrf(page)},
                          headers=GOOGLE, base_url='https://localhost')
    assert created.status_code == 200
    password = re.search(rb'class="code">([a-z2-9-]{19})<', created.data)[1].decode()
    assert app.extensions['device_passwords'].check_password(ALLOWED, password)
    assert b'/summra/kosync' in created.data and b'/opds' in created.data
    # a device password cannot reach the management page
    assert _get(client, '/pair/devices', _basic(ALLOWED, password)).status_code == 401


def test_devices_page_needs_csrf(app, client):
    _get(client, '/pair/devices', GOOGLE)
    response = client.post('/pair/devices', data={'action': 'create_password', 'label': 'X', 'csrf': 'forged'},
                           headers=GOOGLE, base_url='https://localhost')
    assert response.status_code == 403
    assert app.extensions['device_passwords'].list(ALLOWED) == []


def test_devices_page_lists_and_revokes(app, client, password):
    page = _get(client, '/pair/devices', GOOGLE)
    assert b'Oasis' in page.data
    password_id = app.extensions['device_passwords'].list(ALLOWED)[0]['id']
    response = client.post('/pair/devices', data={'action': 'revoke_password', 'password_id': password_id,
                                                  'csrf': _csrf(page)},
                           headers=GOOGLE, base_url='https://localhost')
    assert response.status_code == 302
    assert app.extensions['device_passwords'].list(ALLOWED) == []


def test_kosync_header_identity(app, password):
    store, config = app.extensions['device_passwords'], AuthConfig(mode='required', allowed_emails=frozenset({ALLOWED}))
    key = hashlib.md5(password.encode()).hexdigest()
    assert identity_from_kosync_headers({'x-auth-user': ALLOWED, 'x-auth-key': key}, store, config).email == ALLOWED
    assert identity_from_kosync_headers({'x-auth-user': ALLOWED, 'x-auth-key': 'bad'}, store, config) is None
    assert identity_from_kosync_headers({}, store, config) is None


def test_pairing_pages_let_browsers_send_their_origin(client):
    # Under 'no-referrer' Chrome serializes a form POST's Origin as "null", so the
    # Origin check refused every create/revoke from a real browser (403, live 2026-12-06).
    # 'same-origin' sends the real Origin to this site and still no referrer elsewhere.
    assert _get(client, '/pair/devices', GOOGLE).headers['Referrer-Policy'] == 'same-origin'


def test_create_with_the_sites_real_origin_succeeds(app, client):
    page = _get(client, '/pair/devices', GOOGLE)
    created = client.post('/pair/devices', data={'action': 'create_password', 'label': 'Oasis', 'csrf': _csrf(page)},
                          headers={**GOOGLE, 'Origin': 'https://pengyaochen.com'}, base_url='https://localhost')
    assert created.status_code == 200


def test_create_with_null_origin_is_still_refused(client):
    page = _get(client, '/pair/devices', GOOGLE)
    refused = client.post('/pair/devices', data={'action': 'create_password', 'label': 'X', 'csrf': _csrf(page)},
                          headers={**GOOGLE, 'Origin': 'null'}, base_url='https://localhost')
    assert refused.status_code == 403
