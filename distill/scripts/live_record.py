"""The Mac's side of recording straight from the live site: live_audio over SSH.

`plan` asks the VM which chapters need audio. `LiveSender` sends each book's recordings
(media first, then rows), checks the VM at the end, and removes the run's own backup.
Nothing here reads or writes the Mac's Distill DB: that one is a test DB.
"""
import json
import shlex
import subprocess
import tempfile
from pathlib import Path

from distill.scripts.deploy_db import (
    REMOTE_MEDIA_UPLOAD, REQUIRED_KEYS, DeployError, _gcloud_flags, _remote_media, _remote_media_keys, _ssh,
    _upload, _vm_target,
    load_settings,  # noqa: F401  make_audio reads the deploy settings through this module
)
from distill.scripts.media_transfer import pack_keys

REMOTE_ROWS = 'distill.live-audio.json'  # relative to the ssh user's home
BACKUP_NAME = 'distill-live-audio'


def _settings_ok(settings: dict) -> None:
    missing = [key for key in REQUIRED_KEYS if not settings.get(key)]
    if missing:
        raise DeployError(f'missing deploy setting(s): {", ".join(missing)}')


def _vm_module(settings: dict, module: str) -> str:
    """A distill.scripts module on the VM, run as the service user (so SQLite's WAL files stay its own)."""
    remote_db = settings['DISTILL_VM_REMOTE_DB']
    repo_root = Path(settings.get('DISTILL_VM_REPO_ROOT') or Path(remote_db).parent.parent)
    return (f'sudo -u {shlex.quote(settings["DISTILL_VM_SERVICE_USER"])} env PYTHONPATH={shlex.quote(str(repo_root))} '
            f'{shlex.quote(str(repo_root / "venv/bin/python"))} -m distill.scripts.{module}')


def _last_json(out: str, what: str):
    """The JSON a VM command printed on its last line; anything before it is ignored."""
    lines = out.strip().splitlines()
    try:
        return json.loads(lines[-1])
    except (IndexError, ValueError) as error:
        raise DeployError(f'{what}: no JSON reply from the VM') from error


def plan(settings: dict, slug=None, run=subprocess.run) -> dict:
    """Live chapters that need audio, as `live_audio todo` lists them."""
    _settings_ok(settings)
    book = f' --book {shlex.quote(slug)}' if slug else ''
    live_audio = _vm_module(settings, 'live_audio')
    command = f'{live_audio} todo --db {shlex.quote(settings["DISTILL_VM_REMOTE_DB"])}{book}'
    return _last_json(_ssh(settings, run, command, 'listing live chapters to record'), 'listing live chapters')


class LiveSender:
    def __init__(self, settings: dict, run=subprocess.run):
        _settings_ok(settings)
        self.settings, self.run = settings, run
        self.remote_db = settings['DISTILL_VM_REMOTE_DB']
        self.helper, self.remote_media = _remote_media(settings)
        self.backup = str(Path(self.remote_db).parent / 'backups' / f'{BACKUP_NAME}.tar.gz')
        self.backed_up = False
        self.sent = []  # every applied row of this run, for verify()

    def _ssh(self, command: str, what: str) -> str:
        return _ssh(self.settings, self.run, command, what)

    def send(self, store, rows: list) -> dict:
        """Install one book's recordings live; returns {'applied', 'skipped'}."""
        svc = shlex.quote(self.settings['DISTILL_VM_SERVICE_USER'])
        if not self.backed_up:  # before this run's first write; the shared distill-latest stays as it is
            self._ssh(f'{self.helper} backup --db {shlex.quote(self.remote_db)} --owner {svc} --name {BACKUP_NAME}',
                      'backup of the live database')
            self.backed_up = True
        new = sorted({row['storage_key'] for row in rows} - _remote_media_keys(self.settings, self.run))
        live_audio = _vm_module(self.settings, 'live_audio')
        try:
            with tempfile.TemporaryDirectory(prefix='distill-live-audio-') as temporary:
                if new:
                    archive = Path(temporary) / REMOTE_MEDIA_UPLOAD
                    pack_keys(store, new, archive)
                    _upload(self.settings, self.run, archive, REMOTE_MEDIA_UPLOAD, 'audio upload')
                    self._ssh(f'{self.helper} install ~/{REMOTE_MEDIA_UPLOAD} '
                              f'--media-dir {shlex.quote(self.remote_media)} --owner {svc}', 'verified audio installation')
                payload = Path(temporary) / REMOTE_ROWS
                payload.write_text(json.dumps({'rows': rows}, ensure_ascii=False), encoding='utf-8')
                _upload(self.settings, self.run, payload, REMOTE_ROWS, 'audio rows upload')
            out = self._ssh(f'{live_audio} apply --db {shlex.quote(self.remote_db)} '
                            f'--media-dir {shlex.quote(self.remote_media)} < ~/{REMOTE_ROWS}', 'installing audio rows')
        finally:  # also after a failure; a failed cleanup must not hide the real error
            self.run(['gcloud', 'compute', 'ssh', _vm_target(self.settings),
                      f'--command=rm -f ~/{REMOTE_ROWS} ~/{REMOTE_MEDIA_UPLOAD}', *_gcloud_flags(self.settings)],
                     capture_output=True, text=True)
        result = _last_json(out, 'installing audio rows')
        skipped = {tuple(key) for key in result['skipped']}
        self.sent += [row for row in rows if (row['chapter_id'], row['mode']) not in skipped]
        return result

    def verify(self) -> None:
        """The VM after the run: sound, every applied chapter current, its file present, still behind auth."""
        self._ssh(f"{_vm_module(self.settings, 'db_patch')} check --db {shlex.quote(self.remote_db)}",
                  'integrity check of the live database')
        still = {(c['chapter_id'], c['mode']) for b in plan(self.settings, None, self.run)['books'] for c in b['chapters']}
        missing = [row['chapter_id'] for row in self.sent if (row['chapter_id'], row['mode']) in still]
        if missing:
            raise DeployError(f'audio of {len(missing)} chapter(s) is not live after the run: {missing[:10]}')
        absent = {row['storage_key'] for row in self.sent} - _remote_media_keys(self.settings, self.run)
        if absent:
            raise DeployError(f'{len(absent)} audio file(s) missing on the VM after the run')
        port = self.settings['DISTILL_VM_PORT']
        code = self._ssh(f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/", 'local auth check').strip()
        if code.splitlines()[-1:] != ['401']:
            raise DeployError(f'expected HTTP 401 from the app (up, auth required), got {code!r}')

    def cleanup(self) -> None:
        """Remove this run's backup; call only after verify() passed."""
        if self.backed_up:
            self._ssh(f'sudo rm -f {shlex.quote(self.backup)}', 'removing the run backup')
