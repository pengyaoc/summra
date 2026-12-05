"""Device passwords for KOReader, shared by every app on the VM.

Created and revoked on /pair/devices (Google sign-in only). KOReader's OPDS
catalog sends the password (HTTP Basic); its progress sync sends only
md5(password) as `x-auth-key`. The stored hash is sha256(md5(password)), so
one value checks both. Passwords are random (~78 bits): a fast hash is
enough, and nothing is normalised: the password is typed exactly as shown.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Tuple

ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'


def _key_hash(md5_hex: str) -> str:
    return hashlib.sha256((md5_hex or '').lower().encode('ascii', 'ignore')).hexdigest()


def _password_md5(password: str) -> str:
    return hashlib.md5((password or '').encode('utf-8')).hexdigest()


class DevicePasswordStore:
    def __init__(self, path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS device_passwords (
                id TEXT PRIMARY KEY, email TEXT NOT NULL, label TEXT NOT NULL,
                secret_hash TEXT UNIQUE NOT NULL, created REAL NOT NULL, last_used REAL)''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def create(self, email: str, label: str) -> Tuple[str, str]:
        raw = ''.join(secrets.choice(ALPHABET) for _ in range(16))
        password = '-'.join(raw[i:i + 4] for i in range(0, 16, 4))
        password_id = secrets.token_hex(8)
        with self._db() as db:
            db.execute('INSERT INTO device_passwords VALUES (?,?,?,?,?,NULL)',
                       (password_id, email.strip().lower(), (label or 'KOReader').strip()[:60],
                        _key_hash(_password_md5(password)), self.clock()))
        return password_id, password

    def check_key(self, email: str, md5_hex: str) -> bool:
        wanted = _key_hash(md5_hex)
        with self._db() as db:
            rows = db.execute('SELECT id, secret_hash FROM device_passwords WHERE email = ?',
                              ((email or '').strip().lower(),)).fetchall()
            for row in rows:
                if hmac.compare_digest(row['secret_hash'], wanted):
                    db.execute('UPDATE device_passwords SET last_used = ? WHERE id = ?', (self.clock(), row['id']))
                    return True
        return False

    def check_password(self, email: str, password: str) -> bool:
        return self.check_key(email, _password_md5(password))

    def list(self, email: str) -> List[Dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute(
                'SELECT id, label, created, last_used FROM device_passwords WHERE email = ? ORDER BY created DESC',
                ((email or '').strip().lower(),))]

    def revoke(self, email: str, password_id: str) -> bool:
        with self._db() as db:
            return db.execute('DELETE FROM device_passwords WHERE id = ? AND email = ?',
                              (password_id, (email or '').strip().lower())).rowcount == 1


def store_for(user_db_path) -> DevicePasswordStore:
    """The VM-wide store (env DEVICE_PASSWORDS_DB), else one beside the app's user DB."""
    path = os.environ.get('DEVICE_PASSWORDS_DB') or Path(user_db_path).with_name('device_passwords.db')
    return DevicePasswordStore(path)
