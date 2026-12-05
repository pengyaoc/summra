"""Device passwords for KOReader: one store for every app on the VM.

KOReader's catalog sends the password itself (HTTP Basic); its progress sync
sends md5(password) as x-auth-key. One stored hash must check both.
"""
import hashlib
import re

from shared.auth.device_passwords import DevicePasswordStore, store_for

EMAIL = 'me@example.com'
FORMAT = re.compile(r'[a-hjkmnp-z2-9]{4}(-[a-hjkmnp-z2-9]{4}){3}')


def _md5(text):
    return hashlib.md5(text.encode('utf-8')).hexdigest()


def test_password_format(tmp_path):
    _, password = DevicePasswordStore(tmp_path / 'p.db').create(EMAIL, 'Oasis')
    assert FORMAT.fullmatch(password)


def test_check_password_and_key_share_one_hash(tmp_path):
    store = DevicePasswordStore(tmp_path / 'p.db')
    _, password = store.create(EMAIL, 'Oasis')
    assert store.check_password(EMAIL, password)
    assert store.check_key(EMAIL, _md5(password))
    assert store.check_password(EMAIL.upper(), password)  # email is case-insensitive


def test_no_normalisation(tmp_path):
    store = DevicePasswordStore(tmp_path / 'p.db')
    _, password = store.create(EMAIL, 'Oasis')
    assert not store.check_password(EMAIL, password.replace('-', ''))
    assert not store.check_password(EMAIL, password.upper())


def test_wrong_email_rejected(tmp_path):
    store = DevicePasswordStore(tmp_path / 'p.db')
    _, password = store.create(EMAIL, 'Oasis')
    assert not store.check_password('other@example.com', password)
    assert not store.check_key('other@example.com', _md5(password))


def test_revoke(tmp_path):
    store = DevicePasswordStore(tmp_path / 'p.db')
    password_id, password = store.create(EMAIL, 'Oasis')
    assert not store.revoke('other@example.com', password_id)
    assert store.revoke(EMAIL, password_id)
    assert not store.check_password(EMAIL, password)
    assert not store.check_key(EMAIL, _md5(password))


def test_list_and_last_used(tmp_path):
    now = [1000.0]
    store = DevicePasswordStore(tmp_path / 'p.db', clock=lambda: now[0])
    password_id, password = store.create(EMAIL, 'Oasis')
    assert [(r['id'], r['label'], r['last_used']) for r in store.list(EMAIL)] == [(password_id, 'Oasis', None)]
    now[0] = 2000.0
    store.check_password(EMAIL, password)
    assert store.list(EMAIL)[0]['last_used'] == 2000.0
    assert store.list('other@example.com') == []


def test_plaintext_never_stored(tmp_path):
    path = tmp_path / 'p.db'
    _, password = DevicePasswordStore(path).create(EMAIL, 'Oasis')
    raw = path.read_bytes()
    assert password.encode() not in raw and _md5(password).encode() not in raw


def test_two_apps_share_one_file(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVICE_PASSWORDS_DB', str(tmp_path / 'shared.db'))
    _, password = store_for(tmp_path / 'plainly' / 'summra.db').create(EMAIL, 'Oasis')
    assert store_for(tmp_path / 'distill' / 'distill_user.db').check_password(EMAIL, password)


def test_default_path_beside_user_db(tmp_path, monkeypatch):
    monkeypatch.delenv('DEVICE_PASSWORDS_DB', raising=False)
    assert store_for(tmp_path / 'summra.db').path == tmp_path / 'device_passwords.db'
