"""OPDS catalog for KOReader: /opds (all books), /opds/books/<slug>.epub and
/opds/covers/<slug>.jpg. Owner-only: Google, or a device password (HTTP Basic,
see `device_password_endpoints` in app_base)."""
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
from typing import List, Optional, Tuple

from flask import Blueprint, Response, abort, current_app, make_response, request, send_file

from distill.epub_export import distill_epub_book
from shared.auth.pchauth.flask_adapter import login_required
from shared.epub.builder import build_epub
from shared.epub.cache import EpubCache, OnBuild
from shared.kosync.builds import record_download
from shared.opds.feed import OpdsEntry, render_feed
from shared.web import get_content_db

bp = Blueprint('opds', __name__)
FORMAT_VERSION = '1'  # bump when the EPUB layout changes, to rebuild cached files
ENDPOINTS = frozenset({'opds.root', 'opds.epub', 'opds.cover'})


def cache_dir(db) -> Path:
    return Path(os.environ.get('DISTILL_EPUB_CACHE_DIR')
                or Path(db.db_path).with_name(Path(db.db_path).stem + '-epub-cache'))


def _checksum(db, book: dict) -> str:
    book_id = book['id']
    text = db.ensure_reader_content(book_id)['source_checksum']
    with closing(db.get_connection()) as conn:
        images = [tuple(row) for row in conn.execute(
            'SELECT name, storage_key FROM images WHERE book_id = ? ORDER BY name', (book_id,))]
    metadata = [book[key] for key in ('slug', 'title', 'author', 'lang', 'cover_image')]
    return hashlib.sha256(json.dumps([FORMAT_VERSION, text, metadata, images]).encode('utf-8')).hexdigest()


def distill_build(db, book_id: int, on_build: Optional[OnBuild] = None) -> Optional[Tuple[Path, List]]:
    book = db.get_book(book_id)
    if not book:
        return None
    return EpubCache(cache_dir(db)).get('distill', book['slug'], _checksum(db, book),
                                        lambda: build_epub(distill_epub_book(db, book_id)), on_build=on_build)


def _updated(book: dict) -> str:
    return str(book.get('imported_at') or '2000-01-01 00:00:00').replace(' ', 'T')[:19] + 'Z'


@bp.route('/opds')
@login_required
def root():
    base = request.script_root
    entries = []
    for book in get_content_db().list_books():
        cover = f"{base}/opds/covers/{book['slug']}.jpg" if book.get('cover_image') else None
        entries.append(OpdsEntry(
            id=f"urn:distill:{book['slug']}", title=book['title'], author=book.get('author') or '',
            lang=book.get('lang') or 'en', updated=_updated(book),
            epub_href=f"{base}/opds/books/{book['slug']}.epub", cover_href=cover, thumb_href=cover))
    entries.sort(key=lambda e: e.updated, reverse=True)
    response = Response(render_feed('urn:distill:opds', 'Distill', f'{base}/opds', entries=entries),
                        mimetype='application/atom+xml')
    response.headers['Content-Type'] = 'application/atom+xml;charset=utf-8'
    response.headers['Cache-Control'] = 'private, no-cache'
    return response


@bp.route('/opds/books/<slug>.epub')
@login_required
def epub(slug):
    db = get_content_db()
    book = db.get_book_by_slug(slug)
    built = distill_build(db, book['id']) if book else None
    if not built:
        abort(404)
    record_download(current_app.extensions.get('kosync_user_db'), built[0], book['id'], built[1])
    name = f"{book['title']} - {book.get('author') or 'Distill'}.epub".replace('/', '-')
    response = send_file(built[0], mimetype='application/epub+zip', as_attachment=True, download_name=name)
    response.headers['Cache-Control'] = 'private, no-cache'
    return response


@bp.route('/opds/covers/<slug>.jpg')
@login_required
def cover(slug):
    db = get_content_db()
    book = db.get_book_by_slug(slug)
    image = None
    if book and book.get('cover_thumbnail_token'):
        image = db.get_cover_thumbnail(slug, book['cover_thumbnail_token'], 'jpg')
    if book and image is None and book.get('cover_image'):
        image = db.get_image(book['id'], book['cover_image'])
    if not image:
        abort(404)
    response = make_response(image[1])
    response.mimetype = image[0]
    response.headers['Cache-Control'] = 'private, max-age=3600'
    return response
