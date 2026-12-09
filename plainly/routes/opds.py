"""OPDS catalog for KOReader: /opds (navigation), /opds/plain and /opds/all
(50 books per page), /opds/books/<id>.epub (built on request, cached).

Public, like the rest of Plainly's books."""
import hashlib
import json
from pathlib import Path
from typing import List, Optional, Tuple

from flask import Blueprint, Response, abort, current_app, request, send_file

from plainly.epub_export import plainly_epub_book, static_image_path
from plainly import config
from plainly.routes import common
from shared.epub.builder import build_epub
from shared.epub.cache import EpubCache, OnBuild
from shared.kosync.builds import record_download
from shared.opds.feed import OpdsEntry, render_feed

bp = Blueprint('opds', __name__)
PAGE_SIZE = 50
FORMAT_VERSION = '1'  # bump when the EPUB layout changes, to rebuild cached files
_COVER_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}


def _image_stamp(static_dir: Path, url: Optional[str]) -> str:
    path = static_image_path(static_dir, url)
    return f'{path}:{path.stat().st_mtime_ns}' if path else (url or '')


def _checksum(db, book: dict, static_dir: Path) -> str:
    """Text checksum plus the cover/illustration files, so a new image rebuilds too."""
    book_id = book['id']
    source = db.ensure_reader_content(book_id)['source_checksum']
    conn = db.get_connection()
    try:
        urls = [r['illustration_url'] for r in conn.execute(
            'SELECT illustration_url FROM chapters WHERE book_id = ? ORDER BY chapter_number', (book_id,))]
    finally:
        conn.close()
    stamps = [_image_stamp(static_dir, u) for u in urls + [book.get('cover_image_url')]]
    return hashlib.sha256(json.dumps([FORMAT_VERSION, source, book['title'], book['author'], stamps]).encode('utf-8')).hexdigest()


def plainly_build(db, book_id: int, on_build: Optional[OnBuild] = None) -> Optional[Tuple[Path, List]]:
    """(cached EPUB path, position map), or None for an unknown book."""
    book = db.get_book(book_id)
    if not book:
        return None
    static_dir = config.STATIC_DIR

    def build():
        return build_epub(plainly_epub_book(db, book_id, static_dir=static_dir))

    return EpubCache(config.EPUB_CACHE_DIR).get(
        'plainly', str(book_id), _checksum(db, book, static_dir), build, on_build=on_build)


def _atom(xml: str) -> Response:
    response = Response(xml, mimetype='application/atom+xml')
    response.headers['Content-Type'] = 'application/atom+xml;charset=utf-8'
    response.headers['Cache-Control'] = 'no-cache'
    return response


def _updated(book: dict) -> str:
    stamp = book.get('updated_at') or book.get('created_at') or '2000-01-01 00:00:00'
    return str(stamp).replace(' ', 'T')[:19] + 'Z'


def _entry(book: dict) -> OpdsEntry:
    base = request.script_root
    static_dir = Path(config.STATIC_DIR)
    cover = static_image_path(static_dir, book.get('cover_image_url'))
    cover_href = f'{base}/static/{cover.relative_to(static_dir.resolve()).as_posix()}' if cover else None
    return OpdsEntry(
        id=f"urn:plainly:{book['id']}", title=book['title'], author=book.get('author') or '', lang='en',
        updated=_updated(book), epub_href=f"{base}/opds/books/{book['id']}.epub",
        cover_href=cover_href, thumb_href=cover_href,
        cover_type=_COVER_TYPES.get(cover.suffix.lower() if cover else '', 'image/jpeg'))


def _book_feed(feed_id: str, title: str, endpoint_path: str, books: List[dict]) -> Response:
    try:
        page = max(1, int(request.args.get('page', 1)))
    except ValueError:
        page = 1
    start = (page - 1) * PAGE_SIZE
    base = request.script_root
    next_href = (f'{base}{endpoint_path}?page={page + 1}'
                 if start + PAGE_SIZE < len(books) else None)
    entries = [_entry(b) for b in books[start:start + PAGE_SIZE]]
    return _atom(render_feed(feed_id, title, f'{base}{endpoint_path}?page={page}', entries=entries,
                             next_href=next_href))


@bp.route('/opds')
def root():
    base = request.script_root
    return _atom(render_feed('urn:plainly:opds', 'Plainly', f'{base}/opds',
                             nav=[('Plain English', f'{base}/opds/plain'), ('All books', f'{base}/opds/all')]))


@bp.route('/opds/plain')
def plain():
    books = [b for b in common.content_db().get_all_books() if b.get('has_plain_english')]
    return _book_feed('urn:plainly:opds:plain', 'Plain English', '/opds/plain', books)


@bp.route('/opds/all')
def all_books():
    return _book_feed('urn:plainly:opds:all', 'All books', '/opds/all', common.content_db().get_all_books())


@bp.route('/opds/books/<int:book_id>.epub')
def epub(book_id):
    book = common.content_db().get_book(book_id)
    built = plainly_build(common.content_db(), book_id) if book else None
    if not built:
        abort(404)
    record_download(current_app.extensions.get('kosync_user_db'), built[0], book_id, built[1])
    name = f"{book['title']} - {book.get('author') or 'Plainly'}.epub".replace('/', '-')
    response = send_file(built[0], mimetype='application/epub+zip', as_attachment=True, download_name=name)
    response.headers['Cache-Control'] = 'no-cache'
    return response
