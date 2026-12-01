import re

from .conftest import ALLOWED, HEADERS

KINDLE_PW = ('Mozilla/5.0 (X11; U; Linux armv7l like Android; en-us) AppleWebKit/531.2+ '
             '(KHTML, like Gecko) Version/5.0 Safari/533.2+ Kindle/3.0+')
KINDLE_HEADERS = {**HEADERS, 'User-Agent': KINDLE_PW}


def kget(client, url):
    return client.get(url, headers=KINDLE_HEADERS)


def body(response):
    return response.get_data(as_text=True)


def save(client, **payload):
    payload = {'forward': False, 'seconds': 1, 'finished': False, 'text': 'summary', **payload}
    return client.post('/api/kindle/progress', json=payload, headers=KINDLE_HEADERS)


def big_book(sample_book, n=10):
    sample_book.update(slug='big-book', title='Big Book')
    sample_book['parts'] = [{'title': 'Part A', 'chapters': [
        {'title': f'{i}. Chapter {i}', 'blocks': [{'type': 'p', 'text': f'text {i}'}]} for i in range(1, n + 1)]}]
    return sample_book


def projection(user_db, book_id):
    return user_db.get_book_projection(user_db.upsert_user_by_email(ALLOWED), book_id)


def test_kindle_library_reading_now_and_all_books(app_env):
    client, _, _, book_id = app_env
    html = body(kget(client, '/'))
    assert 'class="kindle' in html and 'kindle.css' in html
    assert 'Reading now' not in html and 'href="/books/my-book"' in html
    assert 'name="q"' not in html and 'class="tabs"' not in html
    for _ in range(2):  # two forward page turns: the book counts as started
        assert save(client, book_id=book_id, ch=2, p=0, forward=True, seconds=30).status_code == 200
    html = body(kget(client, '/'))
    assert html.index('Reading now') < html.index('All books')
    assert 'href="/books/my-book/read"' in html and 'Chapter 2 of 4' in html


def test_kindle_library_paginates_all_books(app_env, sample_book, write_book):
    client, content_db, _, _ = app_env
    for i in range(8):
        sample_book.update(slug=f'b{i}', title=f'Book {i}')
        content_db.import_book(write_book(sample_book))
    page1, page2 = body(kget(client, '/')), body(kget(client, '/?page=2'))
    assert len(re.findall(r'href="/books/[^"/]+"', page1)) == 4 and 'page=2' in page1
    assert len(re.findall(r'href="/books/[^"/]+"', page2)) == 4 and 'page=1' in page2


def test_kindle_book_contents_has_part_headings_and_paginates(app_env, sample_book, write_book):
    client, content_db, _, _ = app_env
    html = body(kget(client, '/books/my-book'))
    assert html.count('class="part"') == 1 and 'Part One' in html
    assert 'href="/books/my-book/read?ch=1"' in html and 'href="/books/my-book/read?ch=3"' in html
    content_db.import_book(write_book(big_book(sample_book)))
    page1 = body(kget(client, '/books/big-book'))
    assert page1.count('/read?ch=') == 8 and 'page=2' in page1
    page2 = body(kget(client, '/books/big-book?page=2'))
    assert page2.count('/read?ch=') == 4  # Overview, 10 chapters, and Source


def test_kindle_book_contents_marks_saved_place(app_env):
    client, _, _, book_id = app_env
    assert 'You are here' not in body(kget(client, '/books/my-book'))
    save(client, book_id=book_id, ch=2, p=0)
    html = body(kget(client, '/books/my-book'))
    assert 'Continue reading' in html and html.count('You are here') == 1
    assert html.index('read?ch=2') < html.index('You are here') < html.index('read?ch=3')


def test_kindle_reader_renders_blocks_with_data_i(app_env):
    html = body(kget(app_env[0], '/books/my-book/read?ch=1'))
    assert '<html lang="en" class="kindle' in html
    assert 'data-text="summary"' in html and 'shared/js/kindle.js' in html
    assert '<p data-i="0">one two three</p>' in html
    assert re.search(r'<ul[^>]* data-i="1"', html) and re.search(r'<table[^>]* data-i="2"', html)
    assert '<figure class="reader-figure" data-i="4"><img src="images/cover.jpg"' in html
    assert 'data-chars=' in html and 'data-before=' in html and 'data-sync="/api/kindle/progress"' in html
    assert 'type="module"' not in html


def test_research_grid_cells_are_readable_and_keep_progress(app_env, sample_book, write_book):
    from html import unescape
    client, db, _, _ = app_env
    table = {'type': 'table', 'presentation': 'grid',
             'header': ['Company', 'P/E', 'Notes'],
             'rows': [['NVIDIA', '**14.0x**', 'safe & sound'], ['AMD', '45.1x', 'Long ' * 500]]}
    sample_book['parts'][0]['chapters'][0]['blocks'] = [table]
    db.import_book(write_book(sample_book))
    html = body(kget(client, '/books/my-book/read?ch=1'))
    assert '<table' not in html
    assert html.count('class="reader-table-cell" data-i="0"') == 6
    assert '<strong>NVIDIA — P/E:</strong> <strong>14.0x</strong>' in html
    assert 'safe &amp; sound' in html
    assert 'Long ' * 499 in unescape(html)
    # The existing table block index is also the saved progress coordinate.
    assert save(client, book_id=app_env[3], ch=1, p=0).status_code == 200


def test_kindle_source_is_last_and_readable(app_env):
    client, content_db, _, book_id = app_env
    source = content_db.get_chapters(book_id)[-1]
    html = body(kget(client, '/books/my-book'))
    assert f'read?ch={source["ordinal"]}' in html and '>Source</span>' in html
    html = body(kget(client, f'/books/my-book/read?ch={source["ordinal"]}'))
    assert '<p data-i="0">src</p>' in html


def test_kindle_uses_jpeg_cover_fallback(app_env):
    client, db, _, bid = app_env
    token = db.get_book(bid)['cover_thumbnail_token']
    html = body(kget(client, '/books/my-book'))
    assert f'/books/my-book/cover/{token}.jpg' in html
    assert '.avif' not in html and '.webp' not in html
    image = kget(client, f'/books/my-book/cover/{token}.jpg')
    assert image.status_code == 200 and image.mimetype == 'image/jpeg'


def test_kindle_reader_lang_follows_book(app_env, sample_book, write_book):
    client, content_db, _, _ = app_env
    sample_book.update(slug='zh-book', lang='zh')
    content_db.import_book(write_book(sample_book))
    assert '<html lang="zh" class="kindle' in body(kget(client, '/books/zh-book/read'))


def test_kindle_reader_has_no_text_row(app_env):
    html = body(kget(app_env[0], '/books/my-book/read?ch=1'))
    assert 'row-label">Text' not in html
    assert 'id="smaller"' in html


def test_kindle_large_sizes_and_chinese_fonts_survive_reload(client):
    html = body(kget(client, '/books/my-book/read'))
    assert 'fs-6 font-song' in html and 'data-font-size-max="10"' in html
    assert 'data-reading-font="song"' in html and 'data-reading-font="hei"' in html
    client.set_cookie('kfs', '10')
    client.set_cookie('kff', 'hei')
    html = body(kget(client, '/books/my-book/read'))
    assert 'fs-10 font-hei' in html and 'class="btn on">黑体' in html
    # Both cookies are preferences, never raw CSS or markup.
    client.set_cookie('kfs', '11')
    client.set_cookie('kff', '<script>')
    html = body(kget(client, '/books/my-book/read'))
    assert 'fs-6 font-song' in html and 'font-<script>' not in html


def test_kindle_reader_resumes_saved_chapter_and_index(app_env):
    client, _, _, book_id = app_env
    assert 'data-ch="0"' in body(kget(client, '/books/my-book/read'))
    save(client, book_id=book_id, ch=1, p=3)
    html = body(kget(client, '/books/my-book/read'))
    assert 'data-ch="1"' in html and 'data-start="3"' in html
    explicit = body(kget(client, '/books/my-book/read?ch=2'))
    assert 'data-ch="2"' in explicit and 'data-start="0"' in explicit
    assert kget(client, '/books/my-book/read?ch=99').status_code == 404
    assert kget(client, '/books/my-book/read?ch=x').status_code == 404


def test_kindle_reader_honours_web_chapter_id(app_env):
    """A web contents link (?chapter=<id>) opened on a Kindle lands on that chapter."""
    client, content_db, _, book_id = app_env
    chapters = content_db.get_chapters(book_id)
    target = chapters[2]
    html = body(kget(client, f"/books/my-book/read?chapter={target['id']}"))
    assert f"data-ch=\"{target['ordinal']}\"" in html and 'data-start="0"' in html
    # An explicit ch wins; an unknown or malformed id is a 404.
    assert f"data-ch=\"{chapters[1]['ordinal']}\"" in body(
        kget(client, f"/books/my-book/read?chapter={target['id']}&ch={chapters[1]['ordinal']}"))
    assert kget(client, '/books/my-book/read?chapter=999999').status_code == 404
    assert kget(client, '/books/my-book/read?chapter=x').status_code == 404


def test_kindle_progress_records_summary_marker_with_quote(app_env):
    client, content_db, user_db, book_id = app_env
    chapter = content_db.get_chapters(book_id)[1]
    response = save(client, book_id=book_id, ch=1, p=3, forward=True, seconds=5)
    assert response.status_code == 200 and response.get_json()['success'] is True
    state = projection(user_db, book_id)
    assert state['book']['last_mode'] == 'summary'
    marker = next(m for m in state['modes'] if m['mode'] == 'summary')['current_marker']
    assert marker['paragraph_id'] == f"{chapter['id']}.3"
    assert marker['quote'] == 'The fourth block has a distinctive phrase.'


def test_kindle_progress_quote_is_single_spaced(app_env):
    client, _, user_db, book_id = app_env
    save(client, book_id=book_id, ch=1, p=2)
    marker = projection(user_db, book_id)['modes'][0]['current_marker']
    assert marker['quote'] == 'h1 h2 x y'


def test_kindle_progress_rejects_unconfigured_text(app_env):
    client, _, _, book_id = app_env
    for bad in ({'text': 'plain'}, {'text': 'original'}, {'text': None}, {'p': -1}, {'p': '1'},
                {'p': 50}, {'ch': 99}, {'ch': 'x'}, {'book_id': 999}):
        assert save(client, **{'book_id': book_id, 'ch': 1, 'p': 0, **bad}).status_code == 400, bad


def test_kindle_progress_completion_on_last_block_forward_only(app_env):
    client, _, user_db, book_id = app_env
    save(client, book_id=book_id, ch=3, p=0, forward=False, finished=True)
    assert projection(user_db, book_id)['book']['status'] != 'finished'
    save(client, book_id=book_id, ch=2, p=0, forward=True, finished=True)
    assert projection(user_db, book_id)['book']['status'] != 'finished'
    save(client, book_id=book_id, ch=4, p=0, forward=True, finished=True)
    assert projection(user_db, book_id)['book']['status'] != 'finished'


def test_kindle_off_switch_serves_web_pages(app_env):
    client = app_env[0]
    html = body(client.get('/books/my-book/read?kindle=0', headers=KINDLE_HEADERS))
    assert 'class="kindle' not in html and 'window.READER_CONFIG' in html
    assert 'class="kindle' not in body(kget(client, '/'))
    assert 'class="kindle' in body(kget(client, '/?kindle=1'))


def test_kindle_pages_and_progress_need_the_allow_list(app_env):
    client = app_env[0]
    for headers, status in (({'User-Agent': KINDLE_PW}, 401),
                            ({'User-Agent': KINDLE_PW, 'X-Remote-Email': 'stranger@example.com'}, 403)):
        for url in ('/', '/books/my-book', '/books/my-book/read', '/books/my-book/read?ch=1', '/?kindle=1'):
            response = client.get(url, headers=headers)
            assert response.status_code == status, (url, status)
            assert 'class="kindle' not in body(response)
        post = client.post('/api/kindle/progress', json={'book_id': 1, 'ch': 1, 'p': 0, 'text': 'summary'},
                           headers=headers)
        assert post.status_code == status


def test_kindle_reader_unicode_digit_chapter_is_404(app_env):
    assert kget(app_env[0], '/books/my-book/read?ch=%C2%B2').status_code == 404


def test_kindle_progress_quote_is_none_for_captionless_image(app_env):
    from distill.kindle_routes import _position
    _, content_db, _, book_id = app_env
    unit_id, quote = _position(content_db, book_id, 1, 4, 'summary')
    assert quote is None and unit_id.endswith('.4')
    assert _position(content_db, book_id, 1, 2, 'summary')[1] == 'h1 h2 x y'


def test_kindle_feature_off_serves_web_and_404s_progress(app_env, monkeypatch):
    import importlib
    from dataclasses import replace

    from distill import app_base, kindle_routes, reader_config
    from shared.auth.pchauth.config import AuthConfig
    from shared.reader.config import ReaderFeatures
    client, content_db, user_db, _ = app_env
    off = replace(reader_config.DISTILL_READER, features=ReaderFeatures(progress=True, kindle=False), kindle=None)
    monkeypatch.setattr(kindle_routes, 'DISTILL_READER', off)
    assert client.post('/api/kindle/progress', json={'book_id': 1, 'ch': 1, 'p': 0, 'text': 'summary'},
                       headers=KINDLE_HEADERS).status_code == 404
    # An app built with the feature off never registers the Kindle dispatch.
    monkeypatch.setattr(reader_config, 'DISTILL_READER', off)
    try:
        monkeypatch.setattr(app_base, 'kindle_bp', importlib.reload(kindle_routes).bp)
        app = app_base.create_app(content_db, user_db, AuthConfig(mode='required', allowed_emails=frozenset({ALLOWED})))
        assert 'class="kindle' not in body(app.test_client().get('/', headers=KINDLE_HEADERS))
    finally:
        monkeypatch.undo()
        importlib.reload(kindle_routes)


def test_kindle_reader_hyphenates_english_for_justified_lines(app_env, sample_book, write_book):
    # The Kindle browser ignores CSS hyphens, so justified lines open wide word gaps.
    # Soft hyphens let long words break the way a Kindle book does.
    client, db, _, _ = app_env
    sample_book['parts'][0]['chapters'][0]['blocks'] = [
        {'type': 'p', 'text': 'Shared civic responsibility & **accountability**.'},
        {'type': 'image', 'src': 'images/cover.jpg', 'caption': 'Responsibility'}]
    db.import_book(write_book(sample_book))
    html = body(kget(client, '/books/my-book/read?ch=1'))
    assert 're\u00adspon\u00adsi\u00adbil\u00adi\u00adty' in html
    assert '<strong>ac\u00adcount\u00adabil\u00adi\u00adty</strong>' in html
    assert 'class="reader-figure" data-i="1"><img src="images/cover.jpg"' in html  # tags untouched
    assert '&amp;' in html and 'Shared civic' in html  # entities and short words untouched


def test_kindle_reader_does_not_hyphenate_other_languages(app_env, sample_book, write_book):
    client, db, _, _ = app_env
    sample_book.update(slug='zh-book', lang='zh')
    sample_book['parts'][0]['chapters'][0]['blocks'] = [{'type': 'p', 'text': '责任 responsibility'}]
    db.import_book(write_book(sample_book))
    assert '\u00ad' not in body(kget(client, '/books/zh-book/read?ch=1'))
