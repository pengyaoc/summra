import contextlib
import hashlib
import io
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from distill.models import DistillDatabase
from distill.scripts import db_patch, media_transfer
from distill.scripts.deploy_db import DeployError
from distill.scripts.pull_db import pull_db

SETTINGS = {
    'DISTILL_VM_INSTANCE': 'vm-1', 'DISTILL_VM_ZONE': 'zone-a', 'DISTILL_VM_PROJECT': 'proj',
    'DISTILL_VM_ACCOUNT': 'me@example.com', 'DISTILL_VM_SERVICE_USER': 'svc',
    'DISTILL_VM_REMOTE_DB': '/opt/x/data/distill.db', 'DISTILL_VM_UNIT': 'distill.service',
    'DISTILL_VM_PORT': '5002',
}


class FakeVM:
    """Plays gcloud against a real 'live' DB: the VM-side scripts run for real, ssh and scp are faked."""

    def __init__(self, live, home, overrides=None):
        self.live, self.home, self.overrides = live, home, overrides or {}
        self.calls = []
        self.corrupt_downloads = False

    def _sha(self, name):
        return hashlib.sha256((self.home / name).read_bytes()).hexdigest()

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        line = ' '.join(argv)
        for needle, (code, out) in self.overrides.items():
            if needle in line:
                return subprocess.CompletedProcess(argv, code, out, 'failed')
        out = ''
        if argv[2] == 'scp':
            source, target = argv[3], argv[4]
            if source.startswith('vm-1:'):
                shutil.copy(self.home / source.split(':', 1)[1], target)
                if self.corrupt_downloads:
                    with open(target, 'ab') as f:
                        f.write(b'x')
            else:
                shutil.copy(source, self.home / target.split(':', 1)[1])
        elif 'db_patch snapshot' in line:
            db_patch.main(['snapshot', '--db', str(self.live.db_path), '--out', str(self.home / 'distill.pull.db')])
            out = f'{self._sha("distill.pull.db")}  x'
        elif 'media_transfer pack' in line:
            printed = io.StringIO()  # the real VM prints pack's summary before sha256sum's line
            with contextlib.redirect_stdout(printed):
                media_transfer.main(['pack', '--media-dir', str(self.live.media.root), '--keys',
                                     str(self.home / 'distill-media.keys'), '--out', str(self.home / 'distill-media.pull.tar')])
            out = f'{printed.getvalue()}{self._sha("distill-media.pull.tar")}  x'
        elif 'sha256sum' in line:
            out = f'{self._sha(line.split("sha256sum ~/")[1].split()[0])}  x'
        return subprocess.CompletedProcess(argv, 0, out, '')

    def lines(self):
        return [' '.join(c) for c in self.calls]

    def has(self, needle):
        return any(needle in line for line in self.lines())


@pytest.fixture
def sites(tmp_path, sample_book, write_book):
    """A live DB and a Mac DB that start with the same book (the Mac also has its audio)."""
    live = DistillDatabase(tmp_path / 'live' / 'distill.db')
    book_id = live.import_book(write_book(sample_book))
    mac_db = tmp_path / 'mac' / 'distill.db'
    mac_db.parent.mkdir()
    with contextlib.closing(sqlite3.connect(live.db_path)) as source, \
            contextlib.closing(sqlite3.connect(mac_db)) as target:
        source.backup(target)
    mac = DistillDatabase(mac_db)
    if live.media.root != mac.media.root:
        shutil.copytree(live.media.root, mac.media.root, dirs_exist_ok=True)
    chapter_id = mac.get_chapters(book_id)[0]['id']
    mac.save_chapter_audio(chapter_id, b'aac', [], 1, 'c', 'say:system', 'say', None)
    home = tmp_path / 'home'
    home.mkdir()
    return live, mac, home, book_id


def titles(db):
    return {b['slug']: b['title'] for b in db.list_books()}


def test_a_book_published_on_the_vm_arrives_with_its_images(sites, sample_book, tmp_path):
    live, mac, home, _ = sites
    folder = tmp_path / 'remote-book'
    shutil.copytree(tmp_path / 'images', folder / 'images')
    (folder / 'images' / 'cover.jpg').write_bytes((folder / 'images' / 'cover.jpg').read_bytes() + b'new')
    import json
    (folder / 'book.json').write_text(json.dumps({**sample_book, 'slug': 'from-the-vm', 'title': 'From the VM'}))
    new_id = live.import_book(folder)
    vm = FakeVM(live, home)

    summary = pull_db(mac.db_path, SETTINGS, run=vm)

    assert mac.get_book_by_slug('from-the-vm')['id'] == new_id
    assert summary['changed'] > 0 and summary['media'] >= 1
    for key in live.media_keys():
        assert mac.media.get(key) == live.media.get(key)


def test_live_text_replaces_stale_local_text_and_keeps_local_audio(sites):
    live, mac, home, book_id = sites
    with sqlite3.connect(live.db_path) as conn:
        conn.execute("UPDATE books SET title = 'Edited on the VM' WHERE id = ?", (book_id,))
    audio_before = mac.book_audio(book_id)

    pull_db(mac.db_path, SETTINGS, run=FakeVM(live, home))

    assert titles(mac)['my-book'] == 'Edited on the VM'
    assert mac.book_audio(book_id) == audio_before


def test_a_book_only_on_the_mac_is_left_alone(sites, sample_book, write_book):
    live, mac, home, _ = sites
    mac.import_book(write_book({**sample_book, 'slug': 'mac-draft', 'title': 'Draft'}))

    pull_db(mac.db_path, SETTINGS, run=FakeVM(live, home))

    assert titles(mac)['mac-draft'] == 'Draft'


def test_nothing_new_on_the_vm_fetches_no_media(sites):
    live, mac, home, _ = sites
    vm = FakeVM(live, home)

    summary = pull_db(mac.db_path, SETTINGS, run=vm)

    assert summary == {'changed': 0, 'media': 0, 'dropped': [], 'live': ['my-book']}
    assert not vm.has('media_transfer pack')


def test_live_wins_over_a_staging_book_holding_its_id(sites):
    live, mac, home, book_id = sites
    with sqlite3.connect(live.db_path) as conn:
        conn.execute("UPDATE books SET slug = 'someone-else', title = 'Live book' WHERE id = ?", (book_id,))

    summary = pull_db(mac.db_path, SETTINGS, run=FakeVM(live, home))

    assert summary['dropped'] == ['my-book']
    assert mac.get_book_by_slug('my-book') is None
    assert mac.get_book_by_slug('someone-else')['id'] == book_id
    assert [c['id'] for c in mac.get_chapters(book_id)] == [c['id'] for c in live.get_chapters(book_id)]


def test_a_staging_copy_under_another_id_is_replaced_by_the_live_ids(sites, sample_book, write_book):
    live, mac, home, book_id = sites
    with sqlite3.connect(mac.db_path) as conn:
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('DELETE FROM books WHERE id = ?', (book_id,))
    staged = mac.import_book(write_book(sample_book))  # AUTOINCREMENT: a new id
    assert staged != book_id

    summary = pull_db(mac.db_path, SETTINGS, run=FakeVM(live, home))

    assert summary['dropped'] == ['my-book']
    assert mac.get_book_by_slug('my-book')['id'] == book_id
    assert [c['id'] for c in mac.get_chapters(book_id)] == [c['id'] for c in live.get_chapters(book_id)]


def test_a_staging_draft_whose_chapter_ids_collide_with_live_is_dropped(sites, sample_book, write_book):
    live, mac, home, _ = sites
    draft = mac.import_book(write_book({**sample_book, 'slug': 'mac-draft'}))
    draft_chapters = [c['id'] for c in mac.get_chapters(draft)]
    remote = live.import_book(write_book({**sample_book, 'slug': 'from-the-vm'}))
    live_chapters = [c['id'] for c in live.get_chapters(remote)]
    assert set(draft_chapters) & set(live_chapters)  # both took the next free chapter ids

    summary = pull_db(mac.db_path, SETTINGS, run=FakeVM(live, home))

    assert 'mac-draft' in summary['dropped']
    assert [c['id'] for c in mac.get_chapters(mac.get_book_by_slug('from-the-vm')['id'])] == live_chapters


def test_pull_of_one_book_leaves_other_live_books_out(sites, sample_book, write_book):
    live, mac, home, _ = sites
    live.import_book(write_book({**sample_book, 'slug': 'from-the-vm'}))
    live.import_book(write_book({**sample_book, 'slug': 'also-live'}))

    pull_db(mac.db_path, SETTINGS, slugs=['from-the-vm'], run=FakeVM(live, home))

    assert mac.get_book_by_slug('from-the-vm') is not None
    assert mac.get_book_by_slug('also-live') is None


def test_pulling_a_book_that_is_not_live_fails(sites):
    live, mac, home, _ = sites

    with pytest.raises(DeployError, match='not live: nope'):
        pull_db(mac.db_path, SETTINGS, slugs=['nope'], run=FakeVM(live, home))


def test_snapshot_hash_mismatch_changes_nothing_and_cleans_up(sites):
    live, mac, home, book_id = sites
    with sqlite3.connect(live.db_path) as conn:
        conn.execute("UPDATE books SET title = 'Edited on the VM' WHERE id = ?", (book_id,))
    vm = FakeVM(live, home)
    vm.corrupt_downloads = True

    with pytest.raises(DeployError, match='SHA256'):
        pull_db(mac.db_path, SETTINGS, run=vm)
    assert titles(mac)['my-book'] == 'My Book'
    assert vm.has('rm -f ~/distill.pull.db')


def test_snapshot_runs_on_the_live_db_and_is_handed_to_the_ssh_user(sites):
    live, mac, home, _ = sites
    vm = FakeVM(live, home)

    pull_db(mac.db_path, SETTINGS, run=vm)

    snapshot = next(line for line in vm.lines() if 'db_patch snapshot' in line)
    assert '--db /opt/x/data/distill.db --out ~/distill.pull.db' in snapshot
    assert 'PYTHONPATH=/opt/x' in snapshot and 'chown' in snapshot


def test_a_fresh_machine_with_no_db_gets_the_whole_live_catalog(sites, tmp_path):
    live, _, home, book_id = sites
    fresh = tmp_path / 'fresh' / 'distill.db'

    pull_db(fresh, SETTINGS, run=FakeVM(live, home))

    assert DistillDatabase(fresh).get_book_by_slug('my-book')['id'] == book_id
