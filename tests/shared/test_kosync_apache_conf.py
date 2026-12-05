"""deploy/summra/kosync.conf: KOReader's one sync server, /summra/kosync → Distill.

The app authenticates every sync call itself (x-auth-user / x-auth-key), so
Apache skips Google sign-in here and only scrubs a client-sent identity header.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONF = (ROOT / 'deploy/summra/kosync.conf').read_text()


def test_kosync_fragment_proxies_to_distill_without_oidc():
    assert re.search(r'^ProxyPass\s+/summra/kosync/\s+http://127\.0\.0\.1:5002/kosync/\s*$', CONF, re.M)
    assert re.search(r'^ProxyPassReverse\s+/summra/kosync/\s+http://127\.0\.0\.1:5002/kosync/\s*$', CONF, re.M)
    block = re.search(r'<Location /summra/kosync/>(.*?)</Location>', CONF, re.S)
    assert block, 'no <Location /summra/kosync/>'
    body = block.group(1)
    assert 'AuthType None' in body and 'Require all granted' in body
    assert 'RequestHeader unset X-Remote-Email' in body
    assert 'OIDC_CLAIM_email' not in body


def test_nothing_else_under_summra():
    for conf in ROOT.glob('deploy/**/*.conf'):
        if conf.name == 'kosync.conf' or 'archive' in conf.parts:
            continue
        assert not re.search(r'(ProxyPass|Alias|Location)\S*\s+"?/summra/', conf.read_text()), conf


def test_distill_env_example_names_the_plainly_peer():
    assert 'KOSYNC_PEER_URL=http://127.0.0.1:5001/kosync' in (ROOT / 'deploy/distill/distill.env.example').read_text()
