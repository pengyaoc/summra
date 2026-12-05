"""KOReader progress sync server (the kosync protocol) at /kosync.

KOReader has one sync-server setting, so `/summra/kosync` reaches one app.
That app answers for the EPUBs it built and forwards any other document to
its peer (env named by `peer_env`), with the same auth headers.

For a known document, a PUT stores KOReader's record as sent and also writes
the position to the web reader (paragraph-level, through the build's
position map). A GET returns the newest of: the raw record for this file, the
newest record for another download of the same book (translated), and the
web reader's own position (translated). Ties go to the Kindle.
"""
import calendar
import logging
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable, Optional, Tuple

from flask import Blueprint, Response, current_app, jsonify, request

from shared.auth.device_pairing import identity_from_kosync_headers
from shared.kosync.builds import builds_for
from shared.kosync.store import KosyncProgress
from shared.kosync.xpointer import unit_to_xpointer, xpointer_to_unit

logger = logging.getLogger(__name__)
ENDPOINTS = frozenset({'kosync.users_create', 'kosync.users_auth', 'kosync.put_progress', 'kosync.get_progress'})
_UNIT = re.compile(r'^u(\d+)-(\d+)$')
_PARAGRAPH = re.compile(r'^(\d+)\.(\d+)$')
_FORWARD_HEADERS = ('x-auth-user', 'x-auth-key', 'accept', 'content-type')


def _forward(peer_url: str, method: str, path: str, headers: dict, body: bytes) -> Optional[Tuple[int, bytes]]:
    """(status, body) from the peer app, or None if it cannot be reached."""
    url = peer_url.rstrip('/') + path[len('/kosync'):]
    req = urllib.request.Request(url, data=body or None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, OSError, ValueError) as error:
        logger.warning('kosync peer %s unreachable: %s', peer_url, error)
        return None


def _utc_epoch(text) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(text)[:19], '%Y-%m-%d %H:%M:%S')))
    except ValueError:
        return 0.0


def install_kosync(app, config, content_db: Callable, user_db, sync_mode: Callable[[int], str],
                   peer_env: Optional[str] = None) -> None:
    """Mount /kosync. `content_db()` returns the app's content DB; `sync_mode(book_id)`
    is the web reader mode KOReader positions map to."""
    app.extensions['kosync_user_db'] = user_db
    bp = Blueprint('kosync', __name__, url_prefix='/kosync')

    def users():
        return current_app.extensions['kosync_user_db']

    def identity_email() -> Optional[str]:
        passwords = current_app.extensions['device_passwords']
        if config.mode == 'off':  # local development: password only, no allowlist
            email, key = request.headers.get('x-auth-user', ''), request.headers.get('x-auth-key', '')
            return email.strip().lower() if email and key and passwords.check_key(email, key) else None
        found = identity_from_kosync_headers(request.headers, passwords, config)
        return found.email if found else None

    def builds():
        return builds_for(users())

    def peer() -> Optional[Response]:
        peer_url = os.environ.get(peer_env) if peer_env else None
        if not peer_url:
            return None
        headers = {k: request.headers[k] for k in _FORWARD_HEADERS if k in request.headers}
        result = _forward(peer_url, request.method, request.path, headers, request.get_data())
        if result is None:
            return None
        return Response(result[1], status=result[0], mimetype='application/json')

    def unauthorized():
        # Not on this app's allowlist (e.g. a Plainly-only user reaching Distill):
        # the peer re-checks the same headers against its own allowlist.
        forwarded = peer()
        return forwarded if forwarded is not None else (jsonify(message='Unauthorized'), 401)

    def response_for(document, progress, percentage, device, device_id, stamp):
        return {'document': document, 'progress': progress, 'percentage': percentage,
                'device': device, 'device_id': device_id, 'timestamp': int(stamp)}

    def write_web(user_id: int, build: dict, progress: str) -> None:
        unit = _UNIT.match(xpointer_to_unit(progress, build['position_map']) or '')
        if not unit:
            return
        book_id, mode = build['book_id'], sync_mode(build['book_id'])
        marker = content_db().resolve_reader_marker(
            book_id, {'mode': mode, 'paragraph_id': f'{unit[1]}.{unit[2]}', 'offset': 0})
        if not marker:
            return
        device_id = 'koreader-' + str((request.get_json(silent=True) or {}).get('device_id') or 'unknown')[:64]
        for attempt in range(2):
            state = next((m for m in users().get_book_projection(user_id, book_id)['modes']
                          if m['mode'] == mode), None)
            result = users().apply_mutation(user_id, {
                'book_id': book_id, 'mode': mode, 'mutation_id': uuid.uuid4().hex, 'device_id': device_id,
                'device_sequence': time.time_ns() // 1000 + attempt,
                'base_revision': state['revision'] if state else 0,
                'event_cause': 'koreader_sync', 'sequential_boundaries_delta': 2,
            }, marker, marker)
            if result['result'] != 'conflict':
                return

    @bp.route('/users/create', methods=['POST'])
    def users_create():
        return jsonify(message='Accounts are created on the devices page, not from KOReader.'), 403

    @bp.route('/users/auth', methods=['GET'])
    def users_auth():
        return jsonify(authorized='OK') if identity_email() else unauthorized()

    @bp.route('/syncs/progress', methods=['PUT'])
    def put_progress():
        email = identity_email()
        if not email:
            return unauthorized()
        data = request.get_json(silent=True) or {}
        document, progress = str(data.get('document') or ''), data.get('progress')
        if not document or not isinstance(progress, str):
            return jsonify(message='document and progress are required'), 400
        build = builds().get(document)
        if build is None:
            forwarded = peer()
            if forwarded is not None:
                return forwarded
        try:
            percentage = float(data.get('percentage') or 0)
        except (TypeError, ValueError):
            percentage = 0.0
        user_id = users().upsert_user_by_email(email)
        stamp = KosyncProgress(users().db_path).save(user_id, document, progress, percentage,
                                                     str(data.get('device') or ''), str(data.get('device_id') or ''))
        if build is not None:
            try:
                write_web(user_id, build, progress)
            except Exception:  # never fail KOReader's save over the web copy
                logger.exception('kosync: web progress write failed for %s', document)
        return jsonify(document=document, timestamp=int(stamp))

    @bp.route('/syncs/progress/<document>', methods=['GET'])
    def get_progress(document):
        email = identity_email()
        if not email:
            return unauthorized()
        build = builds().get(document)
        if build is None:
            forwarded = peer()
            if forwarded is not None:
                return forwarded
        user_id = users().upsert_user_by_email(email)
        store = KosyncProgress(users().db_path)
        raw = store.get(user_id, document)
        if build is None:
            return jsonify(response_for(document, raw['progress'], raw['percentage'], raw['device'],
                                        raw['device_id'], raw['updated']) if raw else {})

        position_map, book_id = build['position_map'], build['book_id']
        candidates = []  # (timestamp, priority, response); Kindle wins ties
        if raw:
            candidates.append((raw['updated'], 2, response_for(document, raw['progress'], raw['percentage'],
                                                                raw['device'], raw['device_id'], raw['updated'])))
        other_docs = [d for d in builds().documents(book_id) if d != document]
        other = store.latest_for_documents(user_id, other_docs)
        if other:
            other_build = builds().get(other['document_md5'])
            translated = unit_to_xpointer(xpointer_to_unit(other['progress'], other_build['position_map']) or '',
                                          position_map)
            if translated:
                candidates.append((other['updated'], 1, response_for(
                    document, translated[0], translated[1], other['device'], other['device_id'], other['updated'])))
        mode = sync_mode(book_id)
        modes = {mode, 'side_by_side'} if mode == 'plain' else {mode}
        for state in users().get_book_projection(user_id, book_id)['modes']:
            if state['mode'] not in modes or str(state.get('last_device_id') or '').startswith('koreader-'):
                continue
            paragraph = _PARAGRAPH.match(str((state.get('current_marker') or {}).get('paragraph_id') or ''))
            translated = paragraph and unit_to_xpointer(f'u{paragraph[1]}-{paragraph[2]}', position_map)
            if translated:
                stamp = _utc_epoch(state.get('current_updated_at'))
                candidates.append((stamp, 0, response_for(document, translated[0], translated[1],
                                                           'web', 'summra-web', stamp)))
        if not candidates:
            return jsonify({})
        return jsonify(max(candidates, key=lambda c: (c[0], c[1]))[2])

    app.register_blueprint(bp)
