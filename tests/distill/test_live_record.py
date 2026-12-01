import contextlib
import hashlib
import io
import shlex
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from distill.models import DistillDatabase
from distill.scripts import db_patch, live_audio, live_record, media_transfer
from distill.scripts.deploy_db import DeployError
from shared.media import MediaStore

MODULES = {'live_audio': live_audio.main, 'media_transfer': media_transfer.main, 'db_patch': db_patch.main}


class FakeVM:
    """Plays gcloud: the VM-side scripts run for real against a 'live' DB; ssh and scp are faked.

    Like the real VM, every script's own output comes back with a line of noise first.
    """

    def __init__(self, live_db, home):
        self.live_db, self.home = live_db, home
        self.calls = []
        self.corrupt_uploads = False
        self.http = '401'

    def _sha(self, name):
        return hashlib.sha256((self.home / name).read_bytes()).hexdigest()

    def _script(self, command):
        before, _, after = command.partition(' -m distill.scripts.')
        module, *rest = after.split(' ', 1)
        rest = rest[0] if rest else ''
        stdin = None
        if ' < ~/' in rest:
            rest, _, name = rest.partition(' < ~/')
            stdin = (self.home / name.strip()).read_text()
        words = [w.replace('~/', f'{self.home}/') for w in shlex.split(rest)]
        if '--owner' in words:  # no chown in tests
            i = words.index('--owner')
            del words[i:i + 2]
        if words and words[0] == 'install':
            words[1] = words[1].replace('~/', f'{self.home}/')
        printed = io.StringIO()
        old_stdin = sys.stdin
        try:
            if stdin is not None:
                sys.stdin = io.StringIO(stdin)
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
                code = MODULES[module](words)
        finally:
            sys.stdin = old_stdin
        return (code or 0), 'noise line\n' + printed.getvalue()

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        line = ' '.join(argv)
        code, out = 0, ''
        if argv[2] == 'scp':
            source, target = argv[3], argv[4]
            if source.startswith('vm-1:'):
                shutil.copy(self.home / source.split(':', 1)[1], target)
            else:
                shutil.copy(source, self.home / target.split(':', 1)[1])
                if self.corrupt_uploads:
                    with open(self.home / target.split(':', 1)[1], 'ab') as f:
                        f.write(b'x')
        else:
            command = next(a for a in argv if a.startswith('--command=')).split('=', 1)[1]
            if ' -m distill.scripts.' in command:
                code, out = self._script(command)
            elif command.startswith('sha256sum ~/'):
                out = f'{self._sha(command.split("~/")[1].split()[0])}  x'
            elif 'curl' in command:
                out = self.http
            elif command.startswith('sudo rm -f ') or command.startswith('rm -f '):
                for path in shlex.split(command)[2 + command.startswith('sudo'):]:
                    Path(path.replace('~/', f'{self.home}/')).unlink(missing_ok=True)
        return subprocess.CompletedProcess(argv, code, out, '' if code == 0 else 'remote failure')

    def lines(self):
        return [' '.join(c) for c in self.calls]

    def has(self, needle):
        return any(needle in line for line in self.lines())


@pytest.fixture
def vm(tmp_path, sample_book, write_book):
    live = DistillDatabase(tmp_path / 'live' / 'distill.db')
    book_id = live.import_book(write_book(sample_book))
    home = tmp_path / 'home'
    home.mkdir()
    fake = FakeVM(live.db_path, home)
    fake.live, fake.book_id = live, book_id
    fake.settings = {
        'DISTILL_VM_INSTANCE': 'vm-1', 'DISTILL_VM_ZONE': 'zone-a', 'DISTILL_VM_PROJECT': 'proj',
        'DISTILL_VM_ACCOUNT': 'me@example.com', 'DISTILL_VM_SERVICE_USER': 'svc',
        'DISTILL_VM_REMOTE_DB': str(live.db_path), 'DISTILL_VM_UNIT': 'distill.service', 'DISTILL_VM_PORT': '5002',
    }
    return fake


def _record(store, entry, data):
    key = store.put(data)
    return {'chapter_id': entry['chapter_id'], 'mode': entry['mode'], 'storage_key': key,
            'text_checksum': entry['checksum'], 'duration_ms': 1000, 'voice': 'say:system', 'engine': 'say',
            'rate': None, 'timings': []}


def _backups(vm):
    return Path(vm.settings['DISTILL_VM_REMOTE_DB']).parent / 'backups'


def test_plan_reads_json_after_noise(vm):
    plan = live_record.plan(vm.settings, None, run=vm)
    assert plan['books'][0]['slug'] == 'my-book'
    assert vm.has('sudo -u svc') and vm.has('live_audio todo')


def test_plan_of_one_book(vm):
    assert [b['slug'] for b in live_record.plan(vm.settings, 'my-book', run=vm)['books']] == ['my-book']


def test_plan_unknown_slug_raises(vm):
    with pytest.raises(DeployError, match='remote failure'):
        live_record.plan(vm.settings, 'nope', run=vm)


def test_send_backs_up_once_uploads_only_new_media_and_applies(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    sender = live_record.LiveSender(vm.settings, run=vm)
    first = sender.send(store, [_record(store, entries[0], b'one')])
    second = sender.send(store, [_record(store, entries[1], b'two')])
    assert first == second == {'applied': 1, 'skipped': []}
    assert sum('media_transfer backup' in line for line in vm.lines()) == 1
    assert (_backups(vm) / 'distill-live-audio.tar.gz').is_file()
    heard = {a['chapter_id'] for a in vm.live.book_audio(vm.book_id)}
    assert heard == {entries[0]['chapter_id'], entries[1]['chapter_id']}


def test_send_skips_media_the_vm_already_has(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    vm.live.media.put(b'same')  # already on the VM
    sender = live_record.LiveSender(vm.settings, run=vm)
    sender.send(store, [_record(store, entries[0], b'same')])
    assert not vm.has('media_transfer install')


def test_send_skipped_rows_are_reported(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    row = {**_record(store, entries[0], b'one'), 'text_checksum': 'text-before-a-live-edit'}
    result = live_record.LiveSender(vm.settings, run=vm).send(store, [row])
    assert result == {'applied': 0, 'skipped': [[entries[0]['chapter_id'], 'summary']]}


def test_upload_hash_mismatch_stops_before_apply(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    vm.corrupt_uploads = True
    with pytest.raises(DeployError, match='SHA256'):
        live_record.LiveSender(vm.settings, run=vm).send(store, [_record(store, entries[0], b'one')])
    assert not vm.has('live_audio apply')


def test_verify_passes_after_send_and_fails_on_non_401(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    sender = live_record.LiveSender(vm.settings, run=vm)
    sender.send(store, [_record(store, entries[0], b'one')])
    sender.verify()
    assert vm.has('db_patch check')
    vm.http = '200'
    with pytest.raises(DeployError, match='401'):
        sender.verify()


def test_verify_fails_when_applied_audio_is_not_live(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    sender = live_record.LiveSender(vm.settings, run=vm)
    sender.send(store, [_record(store, entries[0], b'one')])
    with sqlite3.connect(vm.live.db_path) as conn:
        conn.execute('DELETE FROM chapter_audio')
    with pytest.raises(DeployError, match='not live'):
        sender.verify()


def test_cleanup_removes_only_the_run_backup(vm, tmp_path):
    media_transfer.backup_metadata(vm.live.db_path)  # the shared distill-latest.tar.gz
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    sender = live_record.LiveSender(vm.settings, run=vm)
    sender.send(store, [_record(store, entries[0], b'one')])
    sender.verify()
    sender.cleanup()
    assert not (_backups(vm) / 'distill-live-audio.tar.gz').exists()
    assert (_backups(vm) / 'distill-latest.tar.gz').is_file()


def test_backup_name_writes_its_own_archive(tmp_path, sample_book, write_book):
    db = DistillDatabase(tmp_path / 'live' / 'distill.db')
    db.import_book(write_book(sample_book))
    path = media_transfer.backup_metadata(db.db_path, name='distill-live-audio')
    assert path == db.db_path.parent / 'backups' / 'distill-live-audio.tar.gz' and path.is_file()
    assert not (db.db_path.parent / 'backups' / 'distill-latest.tar.gz').exists()


def test_live_record_never_touches_local_db(vm, tmp_path, monkeypatch):
    from distill import config
    local = tmp_path / 'mac' / 'distill.db'
    monkeypatch.setattr(config, 'DATABASE_PATH', local)
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    sender = live_record.LiveSender(vm.settings, run=vm)
    sender.send(store, [_record(store, entries[0], b'one')])
    sender.verify()
    sender.cleanup()
    assert not local.exists() and not local.parent.exists()


def test_vm_code_parses_on_the_vm_python():
    """The VM's venv is Python 3.11: nothing the VM imports may need newer syntax (e.g. 3.12 f-string quotes)."""
    old = shutil.which('python3.11') or shutil.which('python3.10')
    if not old:
        pytest.skip('no Python 3.11 or 3.10 here to check with')
    root = Path(__file__).resolve().parents[2]
    files = sorted(str(p) for d in ('distill', 'shared') for p in (root / d).rglob('*.py'))
    script = 'import sys\nfor f in sys.argv[1:]:\n    compile(open(f, encoding="utf-8").read(), f, "exec")\n'
    result = subprocess.run([old, '-c', script, *files], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]


def test_failed_apply_still_removes_the_uploads(vm, tmp_path):
    entries = live_record.plan(vm.settings, None, run=vm)['books'][0]['chapters']
    store = MediaStore(tmp_path / 'recorded')
    row = {**_record(store, entries[0], b'one'), 'chapter_id': 'not-a-number'}
    real = vm._script

    def broken_apply(command):
        if 'live_audio apply' in command:
            return 1, 'noise line\n'
        return real(command)

    vm._script = broken_apply
    with pytest.raises(DeployError, match='installing audio rows'):
        live_record.LiveSender(vm.settings, run=vm).send(store, [row])
    left = sorted(p.name for p in vm.home.iterdir())
    assert 'distill.live-audio.json' not in left and 'distill-media.new.tar' not in left
