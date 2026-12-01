"""shared.kindle: config-driven Kindle pages, progress and assets, tested on
a bare Flask app with a fake host (no Plainly)."""
import re
from pathlib import Path

import pytest
from flask import Blueprint, Flask, render_template_string

from shared import web
from shared.auth import user_models
from shared.kindle import pages, progress
from shared.reader.config import KindleOptions, ReaderConfig, ReaderFeatures, ReaderMode

ROOT = Path(__file__).resolve().parents[2]
KINDLE_UA = ('Mozilla/5.0 (X11; U; Linux armv7l like Android; en-us) AppleWebKit/531.2+ '
             '(KHTML, like Gecko) Version/5.0 Safari/533.2+ Kindle/3.0+')
DESKTOP_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/130.0.0.0 Safari/537.36'


def make_config(kindle=True, text_modes=(('plain', 'Plain'), ('original', 'Original'))):
    return ReaderConfig(
        app_name='Host', cache_db_name='host', cache_visibility='private',
        modes=(ReaderMode('original', 'Original'), ReaderMode('plain', 'Plain')),
        default_modes=('original',), features=ReaderFeatures(kindle=kindle),
        kindle=KindleOptions(text_modes, text_modes[0][0]) if kindle else None,
    )


def make_app(config):
    """Two web routes in blueprint 'pages'; Kindle serves only pages.index."""
    app = Flask(__name__)
    web.install_shared_ui(app)
    bp = Blueprint('pages', __name__)

    @bp.route('/')
    def index():
        return 'WEB'

    @bp.route('/other')
    def other():
        return 'WEB OTHER'

    @bp.route('/books/<slug>')
    def book(slug):
        return 'WEB BOOK'

    app.register_blueprint(bp)
    kbp = Blueprint('kindle', __name__)
    pages.register_kindle_pages(
        kbp, {'pages.index': lambda: 'KINDLE', 'pages.book': lambda slug: f'KINDLE {slug}'}, config)
    app.register_blueprint(kbp)
    return app


def get(app, path, ua=KINDLE_UA, **kw):
    return app.test_client().get(path, headers={'User-Agent': ua}, **kw)


def test_register_kindle_pages_noop_when_feature_off():
    app = make_app(make_config(kindle=False))
    resp = get(app, '/')
    assert resp.get_data(as_text=True) == 'WEB'
    assert 'Vary' not in resp.headers


def test_dispatches_only_in_kindle_mode():
    app = make_app(make_config())
    assert get(app, '/').get_data(as_text=True) == 'KINDLE'
    assert get(app, '/books/moby').get_data(as_text=True) == 'KINDLE moby'
    assert get(app, '/', ua=DESKTOP_UA).get_data(as_text=True) == 'WEB'
    assert get(app, '/other').get_data(as_text=True) == 'WEB OTHER'
    assert get(app, '/?kindle=0').get_data(as_text=True) == 'WEB'
    assert get(app, '/?kindle=1', ua=DESKTOP_UA).get_data(as_text=True) == 'KINDLE'
    assert app.test_client().post('/', headers={'User-Agent': KINDLE_UA}).status_code == 405


def test_kindle_query_sets_cookie_on_app_path():
    app = make_app(make_config())
    resp = get(app, '/?kindle=1', ua=DESKTOP_UA, base_url='http://localhost/')
    cookie = resp.headers['Set-Cookie']
    assert cookie.startswith('kindle=1') and 'Path=/' in cookie
    with app.test_request_context('/x', base_url='http://localhost/host/'):
        assert pages.cookie_path() == '/host/'


def test_vary_headers_on_kindle_endpoints():
    app = make_app(make_config())
    vary = get(app, '/', ua=DESKTOP_UA).headers['Vary']
    assert 'User-Agent' in vary and 'Cookie' in vary
    assert 'Vary' not in get(app, '/other').headers


def test_helpers_paginate_and_url():
    app = Flask(__name__)
    assert pages.paginate(list(range(10)), 4, 2) == ([4, 5, 6, 7], 2, 3)
    assert pages.paginate(list(range(10)), 4, 9) == ([8, 9], 3, 3)
    assert pages.paginate([], 4, 1) == ([], 1, 1)
    with app.test_request_context('/x?page=abc', base_url='http://localhost/host/'):
        assert pages.page_number() == 1
        assert pages.url('/books', q='a b', page=None, x='') == '/host/books?q=a+b'
    with app.test_request_context('/x?page=0'):
        assert pages.page_number() == 1
    with app.test_request_context('/x', headers={'Cookie': 'kfs=5'}):
        assert pages.font_size() == 5
    with app.test_request_context('/x', headers={'Cookie': 'kfs=11'}):
        assert pages.font_size() == 6


def render_reader(config, text_urls, text='plain'):
    app = Flask(__name__)
    web.install_shared_ui(app)
    app.jinja_env.globals['asset_v'] = lambda f: ''
    app.jinja_env.globals['base_path'] = ''
    template = ("{% extends 'shared/kindle/reader_base.html' %}"
                "{% block flow_class %} verse{% endblock %}"
                "{% block flow_body %}<p data-i=\"0\">Hi</p>{% endblock %}")
    book = {'id': 1, 'slug': 's', 'title': 'T'}
    chapter = {'chapter_number': 1, 'chapter_title': 'One'}
    with app.test_request_context('/'):
        return render_template_string(
            template, reader_config=config, app_name=config.app_name, book=book, chapter=chapter,
            text=text, text_urls=text_urls, font_size=3, start=0, chars_before=0, chapter_chars=1,
            total_chars=1, cookie_path='/', sync_url=None, prev_url=None, next_url=None,
            next_title=None, auth_enabled=False, signed_in=False, signin_url='')


def test_text_row_hidden_for_single_text_mode():
    one = make_config(text_modes=(('original', 'Original'),))
    html = render_reader(one, {'original': '/o'}, text='original')
    assert 'row-label">Text' not in html
    two = render_reader(make_config(), {'plain': '/p', 'original': '/o'})
    assert 'row-label">Text' in two
    assert re.search(r'class="btn keep on" href="/p">Plain</a>', two)
    assert re.search(r'class="btn keep" href="/o">Original</a>', two)
    assert '<title>One — T</title>' in two and 'flow verse' in two and 'data-i="0"' in two


def test_text_row_omits_modes_without_a_url():
    html = render_reader(make_config(), {'original': '/o'}, text='original')
    assert '>Plain</a>' not in html and 'href="/o"' in html


def test_account_context_and_render(tmp_path):
    users = user_models.UserDatabase(tmp_path / 'u.db')
    uid = users.upsert_user_by_email('a@example.com')
    app = Flask(__name__)
    with app.test_request_context('/x', base_url='http://localhost/host/'):
        ctx = pages.account_context(users, uid)
        assert ctx['auth_enabled'] and ctx['signed_in'] and ctx['account_email'] == 'a@example.com'
        out = pages.account_context(users, None)
        assert out['signed_in'] is False and out['signin_url'] == '/host/login?logout=%2Fhost%2Flogin'
        assert pages.account_context(None, 5)['signed_in'] is False
        assert pages.account_context(None, None)['auth_enabled'] is False


def test_shared_glue_account_user_id_render_page_and_not_found(monkeypatch):
    from flask import g
    from shared.progress import routes as progress_routes
    assert (pages.LIBRARY_PAGE_SIZE, pages.READING_ON_HOME, pages.CONTENTS_PAGE_SIZE) == (7, 3, 8)
    app = Flask(__name__)
    web.install_shared_ui(app)
    app.jinja_env.globals['asset_v'] = lambda f: ''
    with app.test_request_context('/'):
        g.user_id = 5
        monkeypatch.setattr(progress_routes, 'user_db', None)
        assert pages.account_user_id() is None   # auth off: nobody is signed in
        monkeypatch.setattr(progress_routes, 'user_db', type(
            'Users', (), {'get_user_by_id': staticmethod(lambda uid: {'email': 'a@example.com'})})())
        assert pages.account_user_id() == 5
        body, status_code, headers = pages.not_found_page()
        assert status_code == 404 and headers['Cache-Control'] == 'private, no-cache'
        # An explicit id (an app's own auth boundary) overrides the default.
        assert pages.account_user_id() == 5
        body, status_code, _ = pages.not_found_page(user_id=None)
        assert status_code == 404


class FakeContent:
    def __init__(self, terminal='1.3'):
        self.terminal = terminal

    def resolve_reader_marker(self, book_id, marker):
        if marker['paragraph_id'] == 'bad':
            return None
        chapter, ordinal = map(int, marker['paragraph_id'].split('.'))
        return {'book_id': book_id, 'mode': marker['mode'], 'content_version': 'v1', 'chapter_id': chapter,
                'paragraph_id': marker['paragraph_id'], 'offset': 0.0, 'quote': '',
                'ordinal': ordinal, 'word_position': ordinal * 10}

    def get_reader_manifest(self, book_id):
        return {'modes': [{'mode': 'plain', 'terminal_paragraph_id': self.terminal}]}

    def recover_reader_marker(self, book_id, marker):
        return marker


@pytest.fixture
def users(tmp_path):
    return user_models.UserDatabase(tmp_path / 'u.db')


def status(users, uid):
    return users.get_book_projection(uid, 1)['book']['status']


def record(users, uid, paragraph, **kw):
    args = dict(mode='plain', quote=None, forward=True, seconds=5, finished=False)
    args.update(kw)
    return progress.record_page(users, FakeContent(), uid, 1, paragraph_id=paragraph, **args)


def test_record_page_completion_only_on_terminal_forward(users):
    uid = users.upsert_user_by_email('a@example.com')
    payload, code = record(users, uid, '1.0', quote='Call me', seconds=999)
    assert (code, payload['result']) == (200, 'accepted') and payload['success'] is True
    state = users.get_book_projection(uid, 1)['modes'][0]
    assert state['current_marker']['quote'] == 'Call me'
    # finished but not the terminal paragraph, then terminal but not forward: not finished
    assert record(users, uid, '1.1', finished=True)[1] == 200
    assert status(users, uid) != 'finished'
    assert record(users, uid, '1.3', finished=True, forward=False)[1] == 200
    assert status(users, uid) != 'finished'
    assert record(users, uid, '1.3', finished=True, forward=True)[1] == 200
    assert status(users, uid) == 'finished'


def test_record_page_rejects_unknown_paragraph(users):
    uid = users.upsert_user_by_email('a@example.com')
    assert record(users, uid, 'bad') == ({'error': 'Unknown paragraph'}, 400)


def test_saved_marker_ignores_unlisted_modes(users):
    uid = users.upsert_user_by_email('a@example.com')
    record(users, uid, '7.2')
    content = FakeContent()
    assert pages_saved(users, content, uid, ('plain', 'original')) == (7, 2, 'plain')
    assert pages_saved(users, content, uid, ('original',)) is None
    assert pages_saved(users, content, uid + 1, ('plain',)) is None


@pytest.mark.parametrize('field', ['book_id', 'ch', 'p'])
def test_save_progress_rejects_bool_ints(users, field):
    uid = users.upsert_user_by_email('a@example.com')
    body = {'book_id': 1, 'ch': 1, 'p': 1, 'text': 'plain'}
    body[field] = True
    with Flask(__name__).test_request_context('/', method='POST', json=body):
        response, code = progress.save_progress(
            make_config(), users, FakeContent(), uid, lambda *args: ('1.1', None))
    assert code == 400 and response.get_json() == {'error': 'Invalid position'}


def pages_saved(users, content, uid, modes):
    return pages.saved_marker(users, content, uid, 1, modes)


def test_kindle_js_collects_data_i_units():
    src = (ROOT / 'shared/static/js/kindle.js').read_text()
    assert "getElementsByTagName('*')" in src and "getAttribute('data-i')" in src
    assert "var paragraphs = flow.getElementsByTagName('p')" not in src
    assert "getElementsByTagName('p')[0]" in src   # lineHeight still reads the first <p>


def test_kindle_script_is_es5():
    """The older Kindle browser is WebKit 531 (Safari 4): no let/const,
    arrow functions, classes, template literals or classList."""
    src = (ROOT / 'shared/static/js/kindle.js').read_text()
    for pattern in (r'\blet\s', r'\bconst\s', r'=>', r'\bclass\s', '`', r'classList'):
        assert not re.search(pattern, src), pattern


@pytest.mark.parametrize('arguments', [['--unsupported'], ['-i', '-r', '0x123'], ['-l', '-T', 'unexpected']])
def test_native_window_fallback_rejects_unknown_operations(arguments):
    import subprocess

    command = ['sh', str(ROOT / 'deploy/kindle/restore.sh'), '--wmctrl']
    assert subprocess.run(command + arguments).returncode == 1


@pytest.mark.parametrize('engine', ['mesquite', 'chromium'])
@pytest.mark.parametrize('mode', ['--current', 'launch'])
@pytest.mark.parametrize('scenario', ['home', 'sleep', 'helper_failure', 'policy_failure'])
def test_native_launcher_restores_and_cleans_up(tmp_path, scenario, engine, mode):
    """Exercise shell supervision with fake native tools, without touching X11."""
    import os
    import subprocess

    source = (ROOT / 'deploy/kindle/session.sh').read_text()
    state = tmp_path / 'state'
    title = tmp_path / 'title'
    original = 'L:A_N:application_PC:TS_ID:com.lab126.browser'
    if engine == 'chromium':
        original += '_WT:true'
    title.write_text(original)
    counter = tmp_path / 'counter'
    counter.write_text('0')
    bindir = tmp_path / 'bin'
    bindir.mkdir()

    def executable(name, body):
        path = bindir / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)
        return path

    wm = executable('wmctrl', '''if [ "$1" = '-m' ]; then
exit 0
elif [ "$1" = '-l' ]; then
cat "$TEST_TITLE" | awk '{print "0x123 0 kindle " $0}'
else
printf '%s' "$5" > "$TEST_TITLE"
fi
''')
    executable('sleep', '/bin/sleep 0.05\n')
    chromium = executable('chromium', 'exit 0\n') if engine == 'chromium' else tmp_path / 'no-chromium'
    executable('lipc-set-prop', '''if [ "$2" = start ]; then
printf '%s\n' "$3" >> "$TEST_LAUNCHES"
: > "$TEST_STARTED"
fi
''')
    executable('lipc-get-prop', '''if [ "$2" = state ]; then
n=$(cat "$TEST_COUNTER"); n=$((n+1)); echo "$n" > "$TEST_COUNTER"
if [ "$TEST_SCENARIO" = sleep ] && [ "$n" -ge 2 ] && [ "$n" -le 4 ]; then
 echo screenSaver
else echo active; fi
else
n=$(cat "$TEST_COUNTER")
if [ "$TEST_MODE" = launch ] && [ ! -f "$TEST_STARTED" ]; then echo com.lab126.KPPMainApp
elif [ "$n" -ge 8 ]; then echo com.lab126.KPPMainApp
else echo com.lab126.browser; fi
fi
''')
    helper = '''mock_viewport_policy() { [ "$TEST_SCENARIO" != policy_failure ]; }
start_chromium_policy() {
  printf '%s' "$CHROMIUM_START_URL" > "$TEST_BOOTSTRAP"
  if [ "$TEST_SCENARIO" = policy_failure ]; then return 1; fi
  echo ready > "$STATE/chromium-ready"
  while [ ! -f "$STATE/stop" ]; do /bin/sleep 0.01; done
}
start_gestures() {
  echo ready > "$STATE/gesture-ready"
  if [ "$TEST_SCENARIO" = helper_failure ]; then /bin/sleep 0.12; return; fi
  while [ ! -f "$STATE/stop" ]; do /bin/sleep 0.01; done
}
'''
    start = source.index('start_gestures() {')
    end = source.index('if [ "${1:-}" = \'--gesture-self-test\' ]; then')
    source = source[:start] + helper + source[end:]
    source = source.replace('install_viewport_policy ||', 'mock_viewport_policy ||')
    source = source.replace('BASE=/mnt/us/distill-fullscreen/native', f'BASE={tmp_path}')
    source = source.replace('STATE=/tmp/distill-native-fullscreen', f'STATE={state}')
    source = source.replace('WM=/mnt/us/koreader/wmctrl', f'WM={wm}')
    source = source.replace('CHROMIUM=/usr/bin/chromium/bin/kindle_browser', f'CHROMIUM={chromium}')
    restore = (ROOT / 'deploy/kindle/restore.sh').read_text()
    restore = restore.replace('STATE=/tmp/distill-native-fullscreen', f'STATE={state}')
    restore = restore.replace('WM=/mnt/us/koreader/wmctrl', f'WM={wm}')
    (tmp_path / 'restore.sh').write_text(restore)
    (tmp_path / 'restore.sh').chmod(0o755)
    script = tmp_path / 'session.sh'
    script.write_text(source)
    env = dict(os.environ, PATH=f'{bindir}:' + os.environ['PATH'],
               TEST_TITLE=str(title), TEST_COUNTER=str(counter), TEST_SCENARIO=scenario,
               TEST_MODE=mode, TEST_STARTED=str(tmp_path / 'started'),
               TEST_LAUNCHES=str(tmp_path / 'launches'), TEST_BOOTSTRAP=str(tmp_path / 'bootstrap'),
               DISTILL_FULLSCREEN_SECONDS='0')
    result = subprocess.run(['sh', str(script), mode], env=env,
                            capture_output=True, text=True, timeout=10)
    policy_failed = scenario == 'policy_failure'
    assert result.returncode == (1 if policy_failed else 0), result.stdout + result.stderr
    assert title.read_text() == original
    assert not state.exists()
    if mode == 'launch':
        launch_url = ('https://pengyaochen.com/distill/app-icons/icon-32.png?native-startup=1'
                      if engine == 'chromium' else 'https://pengyaochen.com/distill/')
        assert (tmp_path / 'launches').read_text().splitlines() == [
            'app://com.lab126.browser/?view=' + launch_url]
    else:
        assert not (tmp_path / 'launches').exists()
    if engine == 'chromium':
        assert (tmp_path / 'bootstrap').read_text() == (
            'https://pengyaochen.com/distill/' if mode == 'launch' else '')
    if policy_failed:
        message = ('Chromium display policy failed; toolbar retained.' if engine == 'chromium'
                   else 'Native viewport policy unavailable; toolbar retained.')
        assert message in result.stdout
        assert 'Fullscreen active' not in result.stdout
    elif scenario == 'sleep':
        assert 'Wake: fullscreen restored without navigation.' in result.stdout
    elif scenario == 'helper_failure':
        assert 'Gesture handler exited; restoring toolbar.' in result.stdout


def test_native_viewport_policy_navigation_and_lifecycle():
    """Execute the installed ES5 policy against a fake privileged browser API."""
    import subprocess

    source = subprocess.check_output(
        ['sh', str(ROOT / 'deploy/kindle/session.sh'), '--viewport-policy-source'],
        text=True)
    for pattern in (r'\blet\s', r'\bconst\s', r'=>', r'\bclass\s', '`'):
        assert not re.search(pattern, source), pattern
    harness = r'''
const vm = require('vm'), assert = require('assert');
const source = require('fs').readFileSync(0, 'utf8');
function events(obj = {}) {
  const listeners = {};
  obj.addEventListener = (name, fn) => (listeners[name] ||= new Set()).add(fn);
  obj.removeEventListener = (name, fn) => listeners[name].delete(fn);
  obj.emit = (name, value) => [...(listeners[name] || [])].forEach(fn => fn(value));
  obj.count = name => (listeners[name] || new Set()).size;
  return obj;
}
const calls = [], timers = new Map(); let serial = 0;
const toggle = name => ({disable: () => calls.push(name + ':off'),
                         enable: () => calls.push(name + ':on')});
const viewport = {autoZoom: toggle('auto'), doubleTap: toggle('double'),
  horizontalScrollBar: {set: value => calls.push('horizontal:' + value)},
  verticalScrollBar: {set: value => calls.push('vertical:' + value)},
  zoomFactor: {set: value => calls.push(['zoom', value])},
  position: {set: (x,y) => calls.push(['position',x,y])}};
const doc = () => events({body: {clientWidth: 1115}});
const reader = 'https://pengyaochen.com/distill/books/test/read?ch=4#p=3';
const page = {location: {href: reader}, document: doc(), outerWidth: 1072};
const content = events({viewport, window: page});
const manager = events();
const context = {window: {kindleApp: {contentWindow: {get: () => content},
  applicationManager: manager, logging: {createEventLogger: () => ({info(){}})}}},
  setTimeout: fn => {timers.set(++serial, fn); return serial;},
  clearTimeout: id => timers.delete(id)};
vm.createContext(context);
function run() { vm.runInContext(source, context); }
function flush() { const pending = [...timers.values()]; timers.clear(); pending.forEach(fn=>fn()); }
function locked() {
  assert(calls.includes('auto:off')); assert(calls.includes('double:off'));
  assert(calls.includes('horizontal:hidden')); assert(calls.includes('vertical:hidden'));
  assert(calls.some(c => c[0] === 'zoom' && Math.abs(c[1] - 1072/1115) < 1e-9));
  assert(calls.some(c => c[0] === 'position' && c[1] === 0 && c[2] === 0));
}
run(); flush(); locked(); assert.equal(page.document.count('click'), 1);
// Both directions must reassert scale after the website/native click handlers.
for(let i=0; i<6; i++) { calls.length=0; page.document.emit('click'); flush(); locked(); }
const oldDoc = page.document;
page.document = doc(); page.location.href = reader.replace('ch=4','ch=5');
content.emit('urlChange',page.location.href); content.emit('documentLoad'); flush();
assert.equal(oldDoc.count('click'),0); assert.equal(page.document.count('click'),1);
// Replacement never accumulates listeners or delayed resets.
run(); flush(); assert.equal(content.count('urlChange'),1);
assert.equal(manager.count('pause'),1); assert.equal(page.document.count('click'),1);
calls.length=0; page.document.emit('click'); manager.emit('pause'); flush();
assert(calls.includes('auto:on')); assert(calls.includes('double:on'));
assert(calls.includes('horizontal:auto')); assert(calls.includes('vertical:auto'));
assert(!calls.some(c=>c[0] === 'zoom')); assert.equal(page.document.count('click'),0);
calls.length=0; manager.emit('go'); flush(); locked();
// Library, ordinary browsing and explicit non-Kindle views release native controls.
for(const url of ['https://pengyaochen.com/distill/',
 'https://pengyaochen.com.evil.test/distill/books/test/read',
 'http://pengyaochen.com/distill/books/test/read', reader + '&kindle=0',
 'https://example.com/distill/books/test/read']) {
 page.location.href = reader; content.emit('documentLoad'); flush(); calls.length=0;
 page.location.href = url; content.emit('urlChange',url); flush();
 assert(calls.includes('auto:on')); assert(calls.includes('double:on'));
assert(calls.includes('horizontal:auto')); assert(calls.includes('vertical:auto'));
 assert(!calls.some(c=>c[0] === 'zoom')); assert.equal(page.document.count('click'),0);
}
page.location.href='https://pengyaochen.com/plainly/books/test/read?ch=2';
content.emit('documentLoad'); flush(); calls.length=0;
manager.emit('unload'); flush(); assert(calls.includes('auto:on'));
assert.equal(content.count('documentLoad'),0); assert.equal(manager.count('go'),0);
assert(!context.window.__distillReaderViewportPolicy); assert.equal(timers.size,0);
'''
    subprocess.run(['node', '-e', harness], input=source, text=True,
                   check=True, capture_output=True, timeout=10)


def test_native_viewport_sidecar_installation(tmp_path):
    """Real installer writes a readable policy, checks readiness and refuses conflicts."""
    import os
    import subprocess

    source = (ROOT / 'deploy/kindle/session.sh').read_text()
    source = source[source.index('viewport_policy_source() {'):
                    source.index('if [ "${1:-}" = \'--viewport-policy-source\' ]; then')]
    policy = tmp_path / 'policy.js'
    messages = tmp_path / 'messages'
    messages.write_text('browser:distill_viewport::DISTILL_VIEWPORT_READY:123-456:\n')
    source = source.replace('/var/local/mesquite/browser/distill-viewport-policy.js', str(policy))
    source = source.replace('/var/log/messages', str(messages))
    source = source.replace('lipc-set-prop com.lab126.appmgrd start', 'true')
    source += '\nTOKEN=123-456\ninstall_viewport_policy\n'
    env = dict(os.environ)

    def install():
        return subprocess.run(['sh', '-c', source], env=env, capture_output=True, timeout=10)

    assert install().returncode == 0
    assert policy.stat().st_mode & 0o777 == 0o644  # Mesquite is uid 9000, not root.
    assert 'DISTILL_VIEWPORT_READY:123-456' in policy.read_text()
    assert install().returncode == 0  # owned sidecar replacement
    policy.write_text('unrelated local file')
    assert install().returncode == 1
    assert policy.read_text() == 'unrelated local file'
    policy.unlink()
    policy.symlink_to(messages)
    assert install().returncode == 1
    assert messages.read_text().startswith('browser:')


def test_oasis_first_navigation_waits_for_a_slow_first_page():
    """Chromium answers Page.navigate only once the page commits. On the Oasis a
    first visit (Plainly, 2026-11-30) took over the 4s command limit, which ended
    the display policy and left the browser bars up with no gesture to hide them.
    No Lua runtime here: guard the source of the on-device policy."""
    source = (ROOT / 'deploy/kindle/session.sh').read_text()
    assert re.search(r"local function call\(method, params, seconds\)", source)
    assert re.search(r"socket\.gettime\(\) \+ \(seconds or 4\)", source)  # other commands keep 4s
    navigate = re.search(r"call\('Page\.navigate', \{url = start_url\}, (\d+)\)", source)
    assert navigate and int(navigate.group(1)) >= 20


def test_closing_the_browser_ends_the_oasis_helpers_cleanly():
    """Closing the browser destroys its window and DevTools connection.
    Gesture helper: its hot loop is JIT-compiled, so the first X error calls the
    Lua error handler from compiled code and LuaJIT aborts with "PANIC: ... (bad
    callback)" (reproduced on the Oasis 2026-11-30; jit.off() survives it).
    Display policy: a closed DevTools connection is the browser going away, not a
    failure. No Lua runtime here: guard the on-device source."""
    source = (ROOT / 'deploy/kindle/session.sh').read_text()
    gestures = source[source.index('start_gestures() {'):source.index("if [ \"${1:-}\" = '--gesture-self-test' ]")]
    assert gestures.index('jit.off()') < gestures.index('x.XSetErrorHandler(handler)')
    policy = source[source.index('start_chromium_policy() {'):]
    policy = policy[:policy.index('\nLUA\n')]
    assert 'Browser closed; display policy stopped' in policy
    assert re.search(r"if not ok and not browser_closed\(err\) then error\(err\) end", policy)
