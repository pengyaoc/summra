"""KOReader's "Binary" document id: util.partialMD5.

KOReader seeks to lshift(1024, 2*i) for i = -1..10 and hashes 1024-byte
samples until a read hits end of file. LuaJIT's bit.lshift masks the shift
count to 5 bits, so i = -1 (count -2 → 30) wraps to offset 0.
"""
import hashlib
from pathlib import Path

import pytest

from shared.kosync.digest import partial_md5

FIXTURE = Path(__file__).parent / 'fixtures' / 'kosync'


def test_partial_md5_small_file():
    data = bytes(range(100))
    assert partial_md5(data) == hashlib.md5(data).hexdigest()  # offset 0 only; 1024 is past the end


def test_partial_md5_samples_offsets():
    data = bytes(i % 251 for i in range(20_000))
    expected = hashlib.md5(data[0:1024] + data[1024:2048] + data[4096:5120] + data[16384:17408]).hexdigest()
    assert partial_md5(data) == expected


def test_partial_md5_short_last_sample():
    data = bytes(i % 7 for i in range(1500))
    assert partial_md5(data) == hashlib.md5(data[0:1024] + data[1024:1500]).hexdigest()


def test_partial_md5_of_known_fixture():
    epub, md5 = FIXTURE / 'sample.epub', FIXTURE / 'sample.md5'
    if not (epub.is_file() and md5.is_file()):
        pytest.skip('device fixture not recorded yet (plan Task 9 Step 5)')
    assert partial_md5(epub.read_bytes()) == md5.read_text().strip()
