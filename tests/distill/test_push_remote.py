import hashlib
from functools import partial
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

from distill.scripts import push_book
from distill.scripts.deploy_db import DeployError
from distill.scripts.push_remote import push_remote as run_push_remote

SETTINGS = {
    'DISTILL_VM_INSTANCE': 'vm-1', 'DISTILL_VM_ZONE': 'zone-a', 'DISTILL_VM_PROJECT': 'proj',
    'DISTILL_VM_ACCOUNT': 'me@example.com', 'DISTILL_VM_SERVICE_USER': 'svc',
    'DISTILL_VM_REMOTE_DB': '/opt/x/data/distill.db', 'DISTILL_VM_UNIT': 'distill.service',
    'DISTILL_VM_PORT': '5002', 'DISTILL_SITE_URL': 'https://example.com/distill',
}
STAGE = '/tmp/tmp.abc123'


class FakeVM:
    """Records gcloud argv and plays a VM whose live DB holds `slugs` ({id: slug})."""

    def __init__(self, slugs=None, overrides=None, new_id=7):
        self.slugs = dict(slugs or {'3': 'other-book'})
        self.overrides = overrides or {}
        self.new_id = new_id
        self.calls = []
        self.upload_sha = None
        self.members = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        line = ' '.join(argv)
        for needle, (code, out) in self.overrides.items():
            if needle in line:
                return subprocess.CompletedProcess(argv, code, out, 'failed')
        out = ''
        if argv[:3] == ['gcloud', 'compute', 'scp']:
            self.upload_sha = hashlib.sha256(Path(argv[3]).read_bytes()).hexdigest()
            with tarfile.open(argv[3]) as tar:
                self.members = tar.getnames()
        elif 'sha256sum' in line:
            out = f'{self.upload_sha}  upload'
        elif 'db_patch hashes' in line:
            out = json.dumps({'tables': {}, 'slugs': self.slugs})
        elif 'mktemp -d' in line:
            out = STAGE + '\n'
        elif 'push_book' in line:
            slug = next((s for s in self.slugs.values() if s == 'my-book'), None)
            book_id = next((i for i, s in self.slugs.items() if s == slug), str(self.new_id))
            self.slugs[book_id] = 'my-book'
            out = f'Title: My Book\nImported my-book as book {book_id}\n'
        elif 'curl' in line:
            out = '401'
        return subprocess.CompletedProcess(argv, 0, out, '')

    def lines(self):
        return [' '.join(c) for c in self.calls]

    def has(self, needle):
        return any(needle in line for line in self.lines())

    def index(self, needle):
        return next(i for i, line in enumerate(self.lines()) if needle in line)


@pytest.fixture
def folder(sample_book, write_book):
    return write_book(sample_book)


def test_backs_up_uploads_imports_as_service_user_then_verifies(folder):
    vm = FakeVM()

    assert run_push_remote(folder, 'my-book', SETTINGS, run=vm) == 7

    order = [vm.index(n) for n in ('db_patch hashes', 'media_transfer backup', 'compute scp', 'mktemp -d',
                                   'push_book', 'rm -rf', 'db_patch check', 'curl')]
    assert order == sorted(order) and len(set(order)) == len(order)
    importer = vm.lines()[vm.index('push_book')]
    assert importer.startswith('gcloud compute ssh vm-1 --command=sudo -u svc env PYTHONPATH=/opt/x ')
    assert 'DISTILL_MEDIA_DIR=/opt/x/data/distill-media' in importer
    assert f'{STAGE}/book --db /opt/x/data/distill.db' in importer
    assert '--dry-run' not in importer
    assert {'book/book.json', 'book/images/cover.jpg'} <= set(vm.members)
    cleanup = vm.lines()[vm.index('rm -rf')]
    assert STAGE in cleanup and 'distill-book.tar.gz' in cleanup


def test_existing_slug_is_refused_before_anything_changes(folder):
    vm = FakeVM(slugs={'4': 'my-book'})

    with pytest.raises(DeployError, match='already live as book 4.*--replace'):
        run_push_remote(folder, 'my-book', SETTINGS, run=vm)

    assert not vm.has('backup') and not vm.has('compute scp') and not vm.has('push_book')


def test_replace_updates_an_existing_book_in_place(folder):
    vm = FakeVM(slugs={'4': 'my-book'})

    assert run_push_remote(folder, 'my-book', SETTINGS, replace=True, run=vm) == 4
    assert vm.has('media_transfer backup')


def test_missing_live_db_stops_before_upload(folder):
    vm = FakeVM(overrides={'test -f': (1, '')})

    with pytest.raises(DeployError, match='no live database'):
        run_push_remote(folder, 'my-book', SETTINGS, run=vm)
    assert not vm.has('compute scp')


def test_hash_mismatch_stops_before_import(folder):
    vm = FakeVM(overrides={'sha256sum': (0, 'deadbeef  upload')})

    with pytest.raises(DeployError, match='SHA256 mismatch'):
        run_push_remote(folder, 'my-book', SETTINGS, run=vm)
    assert not vm.has('push_book')


def test_failed_import_still_cleans_up_the_staging_folder(folder):
    vm = FakeVM(overrides={'push_book': (1, 'Invalid book')})

    with pytest.raises(DeployError, match='import on the VM failed'):
        run_push_remote(folder, 'my-book', SETTINGS, run=vm)
    assert vm.has(f'rm -rf {STAGE}')
    assert not vm.has('db_patch check')


def test_book_missing_after_import_fails(folder):
    vm = FakeVM()
    vm_call = vm.__call__

    def forgetful(argv, **kwargs):  # the VM loses the row: verification must notice
        result = vm_call(argv, **kwargs)
        if 'push_book' in ' '.join(argv):
            vm.slugs.pop('7')
        return result

    with pytest.raises(DeployError, match='not live'):
        run_push_remote(folder, 'my-book', SETTINGS, run=forgetful)


def test_iap_and_ssh_user_reach_every_gcloud_call(folder):
    vm = FakeVM()
    settings = {**SETTINGS, 'DISTILL_VM_SSH_USER': 'deployer', 'DISTILL_VM_IAP': '1'}

    run_push_remote(folder, 'my-book', settings, run=vm)

    gcloud = [c for c in vm.calls if c[0] == 'gcloud']
    assert all('--tunnel-through-iap' in c for c in gcloud)
    assert all(c[3] == 'deployer@vm-1' for c in gcloud if c[2] == 'ssh')
    scp = next(c for c in gcloud if c[2] == 'scp')
    assert scp[4] == 'deployer@vm-1:distill-book.tar.gz'


def test_without_iap_setting_no_tunnel_flag(folder):
    vm = FakeVM()

    run_push_remote(folder, 'my-book', {**SETTINGS, 'DISTILL_VM_IAP': '0'}, run=vm)

    assert not vm.has('--tunnel-through-iap')


def test_cli_deploy_validates_then_imports_on_the_vm_without_a_local_db(folder, tmp_path, monkeypatch, capsys):
    vm = FakeVM()
    monkeypatch.setattr(push_book, 'push_remote', partial(run_push_remote, run=vm))
    config = tmp_path / 'deploy.env'
    config.write_text('\n'.join(f'{k}={v}' for k, v in SETTINGS.items()))

    monkeypatch.setattr(push_book.config, 'DATABASE_PATH', tmp_path / 'local' / 'distill.db')

    assert push_book.main([str(folder), '--deploy', '--config', str(config)]) == 0

    assert not (tmp_path / 'local' / 'distill.db').exists()

    out = capsys.readouterr().out
    assert 'Chapters: 5' in out
    assert 'Imported my-book as book 7 on the VM' in out
    assert 'https://example.com/distill/books/my-book' in out


def test_cli_deploy_invalid_book_never_contacts_the_vm(folder, sample_book, tmp_path, monkeypatch):
    vm = FakeVM()
    monkeypatch.setattr(push_book, 'push_remote', partial(run_push_remote, run=vm))
    (folder / 'book.json').write_text(json.dumps({**sample_book, 'lang': ''}))
    config = tmp_path / 'deploy.env'
    config.write_text('\n'.join(f'{k}={v}' for k, v in SETTINGS.items()))

    assert push_book.main([str(folder), '--deploy', '--config', str(config)]) == 1
    assert vm.calls == []


@pytest.mark.parametrize('flags', [['--deploy', '--db', 'x.db'], ['--replace'], ['--remote']])
def test_cli_deploy_flag_conflicts(folder, flags):
    with pytest.raises(SystemExit):
        push_book.main([str(folder), *flags])


def test_cli_deploy_replace_reaches_the_vm(folder, tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(push_book, 'push_remote', lambda folder, slug, settings, replace: seen.update(replace=replace) or 4)
    config = tmp_path / 'deploy.env'
    config.write_text('\n'.join(f'{k}={v}' for k, v in SETTINGS.items()))

    assert push_book.main([str(folder), '--deploy', '--replace', '--config', str(config)]) == 0
    assert seen == {'replace': True}
