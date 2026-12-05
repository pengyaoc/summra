"""deploy/distill/distill.conf: the KOReader catalog skips Google sign-in, nothing else.

KOReader cannot complete Google sign-in; the app checks its device password.
The exception must scrub any client-sent X-Remote-Email and never set one.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONF = (ROOT / 'deploy/distill/distill.conf').read_text()


def _block(pattern):
    m = re.search(r'<LocationMatch "' + re.escape(pattern) + r'">(.*?)</LocationMatch>', CONF, re.S)
    assert m, f'no LocationMatch for {pattern}'
    return m.group(1), m.start()


def test_opds_location_skips_oidc_and_scrubs_header():
    body, _ = _block('^/distill/opds(/.*)?$')
    assert 'AuthType None' in body
    assert 'Require all granted' in body
    assert 'RequestHeader unset X-Remote-Email' in body
    assert 'OIDC_CLAIM_email' not in body


def test_opds_block_comes_after_distill_location():
    _, start = _block('^/distill/opds(/.*)?$')
    assert start > CONF.index('<Location /distill/>')


def test_opds_pattern_matches_only_the_catalog():
    pattern = re.compile(r'^/distill/opds(/.*)?$')
    assert pattern.match('/distill/opds') and pattern.match('/distill/opds/books/x.epub')
    assert not pattern.match('/distill/opdsx') and not pattern.match('/distill/')


def test_env_examples_share_device_password_db():
    line = 'DEVICE_PASSWORDS_DB=/opt/summra/data/device_passwords.db'
    assert line in (ROOT / 'deploy/distill/distill.env.example').read_text()
    assert line in (ROOT / 'deploy/plainly/service.env.example').read_text()
