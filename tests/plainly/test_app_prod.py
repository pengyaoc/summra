"""Tests for plainly/app_prod.py — the production entrypoint's own routes
(everything else is covered by tests/plainly/test_api_routes_characterization.py
against the shared app_base routes).

Previously this file was a print-based smoke script collected by pytest as
3 tests with zero assert statements — each "test" returned True/False and
printed instead of failing, so it passed unconditionally regardless of
whether anything actually worked, and it hit the real, 200+MB production
database directly. Rewritten to assert real behavior.

"""
import pytest

from plainly import app_prod, models, config  # noqa: F401


def test_app_prod_imports_cleanly():
    from plainly import app_prod, models, config  # noqa: F401


@pytest.fixture
def client():
    # app_prod's own routes (/health, /api/tts/*, /api/admin/*) don't touch
    # the database at all, so no seeded db / monkeypatch is needed here.
    app_prod.app.testing = True
    return app_prod.app.test_client()


def test_health_check(client):
    resp = client.get('/health')
    assert resp.status_code == 200
    assert resp.get_json() == {'status': 'healthy'}


def test_tts_generate_without_cached_audio_returns_404(client):
    """Production never generates TTS live — without a pre-generated file
    cached under this id, the endpoint must say so, not attempt generation."""
    resp = client.post('/api/tts/generate', json={'id': 'no-such-audio-id'})
    assert resp.status_code == 404
    data = resp.get_json()
    assert data['success'] is False


def test_tts_generate_missing_id_returns_400(client):
    resp = client.post('/api/tts/generate', json={})
    assert resp.status_code == 400


def test_tts_stop_is_a_noop(client):
    """No generation happens in prod, so /api/tts/stop must always succeed
    without doing anything — verifies it doesn't error even with no active
    generation to stop."""
    resp = client.post('/api/tts/stop')
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True


def test_admin_chapter_update_disabled_in_production(client):
    resp = client.put('/api/admin/chapters/1/1', json={})
    assert resp.status_code == 403
    assert resp.get_json()['success'] is False


def test_dev_editor_uses_its_own_content_store(client, tmp_path, monkeypatch):
    from plainly import app as dev

    db = models.Database(tmp_path / 'content.db')
    book_id = db.add_book('Book', 'Author', 'book.txt', 'Original')
    db.add_chapter(book_id, 1, 'Chapter', 'Summary', 'Original')
    monkeypatch.setitem(dev.app.config, 'CONTENT_DB', db)
    url = f'/api/admin/chapters/{book_id}/1'

    assert client.put(url, json={'chapter_text': 'Revised'}).status_code == 403
    assert dev.app.test_client().put(url, json={'chapter_text': 'Revised'}).status_code == 200
    assert db.get_chapter(book_id, 1)['chapter_text'] == 'Revised'


def test_expected_routes_are_registered():
    """The routes app_prod.py itself defines, plus a couple of shared
    app_base routes it inherits, must all be present on the app object."""
    routes = {str(rule) for rule in app_prod.app.url_map.iter_rules()}
    for expected in ['/health', '/api/tts/generate', '/api/tts/stop', '/api/books']:
        assert any(expected in r for r in routes), f"missing route: {expected}"


def test_dev_app_also_serves_recordings_only(client):
    """The dev server shares production's route, so no speech is generated on request."""
    from pathlib import Path
    from plainly import app_base
    assert '/api/tts/generate' not in Path(app_base.__file__).with_name('app.py').read_text()
    assert '/api/tts/generate' in Path(app_base.__file__).read_text()
    assert client.post('/api/tts/generate', json={'id': 'no-such-audio-id', 'text': 'Hello there world'}).status_code == 404
