import hashlib
import json
import sqlite3

import pytest

from distill.models import DistillDatabase
from distill.scripts import live_audio
from shared.audio.spoken import spoken_checksum, spoken_units


@pytest.fixture
def live(tmp_path, sample_book, write_book):
    db = DistillDatabase(tmp_path / 'live' / 'distill.db')
    return db, db.import_book(write_book(sample_book))


def _save(db, chapter, checksum=None, voice='say:system', key_data=b'opus'):
    checksum = checksum or spoken_checksum(spoken_units(chapter))
    db.save_chapter_audio(chapter['id'], key_data, [], 1, checksum, voice, 'say', None)


def _planned(plan):
    return {c['chapter_id'] for b in plan['books'] for c in b['chapters']}


def test_todo_lists_missing_chapters_with_units_and_checksum(live):
    db, book_id = live
    plan = live_audio.todo(db.db_path, None)
    [book] = plan['books']
    assert book['slug'] == 'my-book' and book['lang'] == 'en'
    first = db.get_chapters(book_id)[0]
    entry = next(c for c in book['chapters'] if c['chapter_id'] == first['id'])
    units = spoken_units(first)
    assert entry['mode'] == 'summary'
    assert entry['units'] == [[u.paragraph_id, u.parts] for u in units]
    assert entry['checksum'] == spoken_checksum(units)
    assert entry['chars'] == sum(len(p) for u in units for p in u.parts)
    assert len(book['chapters']) == len(db.get_chapters(book_id))


def test_todo_leaves_out_current_chapters_and_includes_stale_and_cut_off(live):
    db, book_id = live
    current, stale, cut_off, *rest = db.get_chapters(book_id)
    for chapter in rest:
        _save(db, chapter)
    _save(db, current)
    _save(db, stale, checksum='old')
    _save(db, cut_off, voice='siri:zh-CN-D@1.0')
    assert _planned(live_audio.todo(db.db_path, None)) == {stale['id'], cut_off['id']}


def test_todo_book_with_everything_current_is_left_out(live):
    db, book_id = live
    for chapter in db.get_chapters(book_id):
        _save(db, chapter)
    assert live_audio.todo(db.db_path, None) == {'books': []}


def test_todo_book_filter(live, sample_book, write_book):
    db, _ = live
    db.import_book(write_book({**sample_book, 'slug': 'other-book', 'title': 'Other'}))
    assert sorted(b['slug'] for b in live_audio.todo(db.db_path, None)['books']) == ['my-book', 'other-book']
    assert [b['slug'] for b in live_audio.todo(db.db_path, 'other-book')['books']] == ['other-book']


def test_todo_unknown_slug_fails(live):
    db, _ = live
    with pytest.raises(ValueError, match='not live: nope'):
        live_audio.todo(db.db_path, 'nope')


def test_todo_cli_prints_one_json_line_and_does_not_write(live, capsys):
    db, _ = live
    before = hashlib.sha256(db.db_path.read_bytes()).hexdigest()
    assert live_audio.main(['todo', '--db', str(db.db_path)]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and json.loads(out[0])['books'][0]['slug'] == 'my-book'
    assert hashlib.sha256(db.db_path.read_bytes()).hexdigest() == before


def test_todo_cli_unknown_slug_exits_1(live, capsys):
    db, _ = live
    assert live_audio.main(['todo', '--db', str(db.db_path), '--book', 'nope']) == 1
    assert 'not live: nope' in capsys.readouterr().err
