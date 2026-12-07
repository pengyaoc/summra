import pytest

from shared.audio.engines import RenderFailed, VoiceMismatch
from shared.audio import make_audio
from shared.audio.spoken import SpokenUnit, spoken_checksum, spoken_units
from distill.models import DistillDatabase


class FakeEngine:
    name, lang, repeatable = 'fake', 'en', True

    def voice_id(self):
        return 'fake-voice'


@pytest.fixture
def env(tmp_path, monkeypatch, sample_book, write_book):
    db_path = tmp_path / 'distill.db'
    db = DistillDatabase(db_path)
    first = db.import_book(write_book(sample_book))
    second_book = {**sample_book, 'slug': 'other-book', 'title': 'Other'}
    second = db.import_book(write_book(second_book))
    rendered, checks = [], []
    monkeypatch.setattr(make_audio, 'engine_for', lambda lang, settings: FakeEngine())
    monkeypatch.setattr(make_audio, 'check_reference', lambda engine, ref_dir, approve=False: checks.append(approve))

    def fake_render(units, engine, work_dir):
        chapter_id = int(units[0].paragraph_id.split('.')[0])
        rendered.append(chapter_id)
        return b'm4a-' + str(chapter_id).encode(), [], 10, spoken_checksum(units)

    monkeypatch.setattr(make_audio, 'render_chapter', fake_render)
    monkeypatch.setattr(make_audio, 'encode_opus', lambda aac, work_dir: b'opus-' + aac)
    return db, db_path, first, second, rendered, checks


def run(db_path, *args):
    return make_audio.main(['--app', 'distill', '--db', str(db_path), '--jobs', '1', '--config', '/nonexistent', *args])


def test_dry_run_writes_nothing(env, capsys):
    db, db_path, first, _, rendered, checks = env
    assert run(db_path, '--book', 'my-book', '--dry-run') == 0
    assert rendered == [] and checks == []
    assert db.book_audio(first) == []
    assert 'to render' in capsys.readouterr().out


def test_renders_then_skips_current_chapters(env):
    db, db_path, first, _, rendered, checks = env
    assert run(db_path, '--book', 'my-book') == 0
    count = len(db.get_chapters(first))
    assert len(rendered) == count and len(db.book_audio(first)) == count
    assert db.book_audio(first)[0]['timings'] == []
    rendered.clear()
    assert run(db_path, '--book', 'my-book') == 0
    assert rendered == []


def test_voice_mismatch_aborts_before_render(env, monkeypatch):
    _, db_path, _, _, rendered, _ = env

    def mismatch(engine, ref_dir, approve=False):
        raise VoiceMismatch('changed')

    monkeypatch.setattr(make_audio, 'check_reference', mismatch)
    assert run(db_path, '--all') == 1
    assert rendered == []


def test_approve_voice_is_passed_through(env):
    _, db_path, _, _, _, checks = env
    assert run(db_path, '--book', 'my-book', '--approve-voice') == 0
    assert checks == [True]


def test_render_failure_stops_book_continues_next(env, monkeypatch):
    db, db_path, first, second, rendered, _ = env
    first_ids = {c['id'] for c in db.get_chapters(first)}

    def flaky(units, engine, work_dir):
        chapter_id = int(units[0].paragraph_id.split('.')[0])
        rendered.append(chapter_id)
        if chapter_id in first_ids:
            raise RenderFailed('siri down')
        return b'x' + str(chapter_id).encode(), [], 10, spoken_checksum(units)

    monkeypatch.setattr(make_audio, 'render_chapter', flaky)
    assert run(db_path, '--all') == 1
    assert len([c for c in rendered if c in first_ids]) == 1
    assert len(db.book_audio(second)) == len(db.get_chapters(second))


def test_unknown_book_fails(env):
    assert run(env[1], '--book', 'nope') == 1


def test_render_stores_only_the_opus_file(env, monkeypatch):
    db, db_path, first, _, _, _ = env
    monkeypatch.setattr(make_audio, 'encode_opus', lambda *a: pytest.fail('new renders are not re-encoded'))
    assert run(db_path, '--book', 'my-book') == 0
    assert db.missing_deploy_audio() == []
    chapter_id = db.get_chapters(first)[0]['id']
    item = db.book_audio(first)[0]
    assert item['deploy_key'] == item['storage_key']
    assert db.media.get(item['deploy_key']) == b'm4a-' + str(chapter_id).encode()


def test_opus_only_encodes_missing_copies_without_rendering(env):
    db, db_path, first, _, rendered, checks = env
    chapter = db.get_chapters(first)[0]
    db.save_chapter_audio(chapter['id'], b'old-aac', [], 10, spoken_checksum(spoken_units(chapter)), 'v', 'say', None)
    assert db.missing_deploy_audio() == [chapter['id']]
    assert run(db_path, '--all', '--opus-only') == 0
    assert rendered == [] and checks == []
    assert db.missing_deploy_audio() == []
    assert db.media.get(db.book_audio(first)[0]['deploy_key']) == b'opus-old-aac'


def test_without_deploy_records_locally_and_never_asks_the_vm(env, monkeypatch):
    from distill.scripts import live_record
    db, db_path, first, _, rendered, _ = env
    monkeypatch.setattr(live_record, 'plan', lambda *a, **k: pytest.fail('asked the VM without --deploy'))
    assert run(db_path, '--book', 'my-book') == 0
    assert len(db.book_audio(first)) == len(db.get_chapters(first))


# --deploy records straight from the live site: the plan comes from the VM, the local DB is never opened.

def _entry(chapter_id, text='Hello there.'):
    units = [SpokenUnit(f'{chapter_id}.0', [f'Chapter {chapter_id}', text])]
    return {'chapter_id': chapter_id, 'mode': 'summary', 'checksum': spoken_checksum(units), 'chars': 25,
            'units': [[u.paragraph_id, u.parts] for u in units]}


class FakeSender:
    def __init__(self, events, fail=False):
        self.events, self.fail = events, fail

    def send(self, store, rows):
        if self.fail:
            from distill.scripts.deploy_db import DeployError
            raise DeployError('upload broke')
        for row in rows:
            assert store.get(row['storage_key']) == b'm4a-' + str(row['chapter_id']).encode()
            assert row['text_checksum'] and row['voice'] == 'fake-voice' and row['engine'] == 'fake'
        self.events.append(('send', sorted(r['chapter_id'] for r in rows)))
        return {'applied': len(rows), 'skipped': []}

    def verify(self):
        self.events.append(('verify',))

    def cleanup(self):
        self.events.append(('cleanup',))


@pytest.fixture
def live_env(tmp_path, monkeypatch):
    from distill.scripts import live_record
    rendered, events, checks = [], [], []
    books = {'books': [{'slug': 'b1', 'lang': 'en', 'chapters': [_entry(11), _entry(12)]},
                       {'slug': 'b2', 'lang': 'en', 'chapters': [_entry(21)]}]}
    state = {'plan': books, 'fail_send': False, 'asked': []}

    def fake_plan(settings, slug=None, run=None):
        state['asked'].append(slug)
        if isinstance(state['plan'], Exception):
            raise state['plan']
        return state['plan']

    monkeypatch.setattr(live_record, 'plan', fake_plan)
    monkeypatch.setattr(live_record, 'load_settings', lambda path: {})
    monkeypatch.setattr(live_record, 'LiveSender', lambda settings, run=None: FakeSender(events, state['fail_send']))
    monkeypatch.setattr(make_audio, 'engine_for', lambda lang, settings: FakeEngine())
    monkeypatch.setattr(make_audio, 'check_reference', lambda engine, ref_dir, approve=False: checks.append(approve))

    def fake_render(units, engine, work_dir):
        chapter_id = int(units[0].paragraph_id.split('.')[0])
        rendered.append(chapter_id)
        events.append(('render', chapter_id))
        if chapter_id in state.get('broken', ()):
            raise RenderFailed('voice hung')
        return b'm4a-' + str(chapter_id).encode(), [], 10, spoken_checksum(units)

    monkeypatch.setattr(make_audio, 'render_chapter', fake_render)
    missing_db = tmp_path / 'mac' / 'distill.db'
    return missing_db, rendered, events, checks, state


def live_run(db_path, *args):
    return make_audio.main(['--app', 'distill', '--db', str(db_path), '--jobs', '1', '--config', '/nonexistent',
                            '--deploy', *args])


def test_live_records_only_planned_chapters_and_never_opens_local_db(live_env):
    missing_db, rendered, events, checks, state = live_env
    assert live_run(missing_db, '--all') == 0
    assert sorted(rendered) == [11, 12, 21]
    assert state['asked'] == [None] and checks == [False]
    assert not missing_db.exists() and not missing_db.parent.exists()


def test_live_run_sends_each_book_before_the_next(live_env):
    missing_db, _, events, _, _ = live_env
    assert live_run(missing_db, '--all') == 0
    assert events == [('render', 11), ('render', 12), ('send', [11, 12]), ('render', 21), ('send', [21]),
                      ('verify',), ('cleanup',)]


def test_live_book_asks_for_that_book_only(live_env):
    missing_db, _, _, _, state = live_env
    state['plan'] = {'books': [state['plan']['books'][1]]}
    assert live_run(missing_db, '--book', 'b2') == 0
    assert state['asked'] == ['b2']


def test_live_dry_run_prints_plan_and_records_nothing(live_env, capsys):
    missing_db, rendered, events, checks, _ = live_env
    assert make_audio.main(['--app', 'distill', '--db', str(missing_db), '--config', '/nonexistent',
                            '--all', '--dry-run', '--deploy']) == 0
    out = capsys.readouterr().out
    assert 'b1 [en, summary]: 2 to render' in out and 'b2 [en, summary]: 1 to render' in out
    assert rendered == [] and events == [] and checks == []


def test_live_dry_run_with_nothing_to_record_says_so(live_env, capsys):
    missing_db, _, _, _, state = live_env
    state['plan'] = {'books': []}
    assert live_run(missing_db, '--all', '--dry-run') == 0
    assert 'Nothing to record.' in capsys.readouterr().out


def test_live_failed_chapter_still_sends_finished_ones(live_env):
    missing_db, _, events, _, state = live_env
    state['broken'] = {12}
    assert live_run(missing_db, '--all') == 1
    assert ('send', [11]) in events and ('send', [21]) in events
    assert events[-2:] == [('verify',), ('cleanup',)]


def test_live_unknown_book_exits_1(live_env):
    from distill.scripts.deploy_db import DeployError
    missing_db, rendered, events, _, state = live_env
    state['plan'] = DeployError('not live: nope')
    assert live_run(missing_db, '--book', 'nope') == 1
    assert rendered == [] and events == []


def test_live_send_failure_exits_1_without_verify(live_env):
    missing_db, _, events, _, state = live_env
    state['fail_send'] = True
    assert live_run(missing_db, '--all') == 1
    assert ('verify',) not in events and ('cleanup',) not in events


def test_live_nothing_to_record_sends_nothing(live_env):
    missing_db, rendered, events, checks, state = live_env
    state['plan'] = {'books': []}
    assert live_run(missing_db, '--all') == 0
    assert rendered == [] and checks == [] and events == [('verify',), ('cleanup',)]


def test_live_any_render_error_still_sends_finished_ones(live_env, monkeypatch):
    missing_db, _, events, _, state = live_env

    def ffmpeg_broke(units, engine, work_dir):
        chapter_id = int(units[0].paragraph_id.split('.')[0])
        events.append(('render', chapter_id))
        if chapter_id == 12:
            raise RuntimeError('ffmpeg failed')
        return b'm4a-' + str(chapter_id).encode(), [], 10, spoken_checksum(units)

    monkeypatch.setattr(make_audio, 'render_chapter', ffmpeg_broke)
    assert live_run(missing_db, '--all') == 1
    assert ('send', [11]) in events and ('send', [21]) in events


def test_opus_only_with_deploy_is_rejected(live_env):
    missing_db, rendered, events, _, _ = live_env
    with pytest.raises(SystemExit):
        live_run(missing_db, '--all', '--opus-only')
    assert rendered == [] and events == []


def test_voice_settings_reads_gateway_keys_without_resolving_them(tmp_path):
    from shared.audio.make_audio import _voice_settings
    config = tmp_path / 'deploy.local.env'
    config.write_text('DISTILL_SIRI_PYTHON=../x/python\n'
                      'DISTILL_TTS_GATEWAY_URL=http://127.0.0.1:8770\n'
                      'DISTILL_TTS_GATEWAY_VOICE="warm-a"\n'
                      'DISTILL_VM_INSTANCE=secret-vm\n')
    found = _voice_settings(config)
    assert found['DISTILL_TTS_GATEWAY_URL'] == 'http://127.0.0.1:8770'
    assert found['DISTILL_TTS_GATEWAY_VOICE'] == 'warm-a'
    assert found['DISTILL_SIRI_PYTHON'].endswith('/x/python') and found['DISTILL_SIRI_PYTHON'].startswith('/')
    assert 'DISTILL_VM_INSTANCE' not in found
