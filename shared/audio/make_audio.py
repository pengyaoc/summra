"""Record chapter audio on the owner's Mac for either app, in English or Chinese.

Usage:
  python -m shared.audio.make_audio --app {distill,plainly} (--book SLUG | --all) [--mode MODE] [--dry-run]
                                    [--approve-voice] [--opus-only] [--jobs N] [--db PATH] [--config PATH] [--deploy]

Each app describes itself in <app>/audio_app.py; a book's `lang` picks the voice (English if it has none).

Only chapters whose audio is missing or stale are rendered, so an interrupted run
resumes where it stopped. Every run first checks each voice against the approved
reference clip; --approve-voice records a new reference after you have listened.
"""
import argparse
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from importlib import import_module
from pathlib import Path

from shared.audio.assemble import encode_opus, render_chapter
from shared.audio.spoken import SpokenUnit
from shared.audio.engines import (
    RenderFailed, VoiceMismatch, VoiceUnavailable, check_reference, engine_for,
)
from shared.media import MediaStore

CHARS_PER_SECOND = {'en': 15, 'zh': 4.5}
# A live chapter that fails any of these stops its book; the book's finished chapters are still sent.
CHAPTER_ERRORS = (RenderFailed, RuntimeError, ValueError, OSError)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / 'deploy' / 'distill' / 'deploy.local.env'
SIRI_KEYS = ('DISTILL_SIRI_TTS_PATH', 'DISTILL_SIRI_PYTHON')  # paths, resolved against the repo root
GATEWAY_KEYS = ('DISTILL_TTS_GATEWAY_URL', 'DISTILL_TTS_GATEWAY_VOICE')  # taken as written


def _voice_settings(path: Path) -> dict:
    """The Chinese voice settings from the local settings file (Siri paths resolved, gateway keys as is)."""
    if not Path(path).is_file():
        return {}
    found = {}
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        key, _, value = line.partition('=')
        key, value = key.strip(), value.strip().strip('"\'')
        if key in SIRI_KEYS and value:
            found[key] = str((REPO_ROOT / value).resolve())
        elif key in GATEWAY_KEYS and value:
            found[key] = value
    return found


def _app(name: str):
    return import_module(f'{name}.audio_app')


def _lang(book: dict) -> str:
    return book.get('lang') or 'en'


def _render_one(app_name: str, db_path: str, book_id: int, chapter_id: int, lang: str, settings: dict, mode: str) -> tuple:
    """Render and save one chapter; returns (chapter_id, duration_ms, seconds taken)."""
    started = time.monotonic()
    db = _app(app_name).open_db(Path(db_path))
    chapter = next(c for c in db.get_chapters(book_id) if c['id'] == chapter_id)
    engine = engine_for(lang, settings)
    with tempfile.TemporaryDirectory(prefix='book-audio-') as work:
        opus, timings, duration_ms, checksum = render_chapter(db.audio_spoken_units(chapter, mode), engine, Path(work))
    db.save_chapter_audio(chapter_id, opus, timings, duration_ms, checksum, engine.voice_id(), engine.name,
                          getattr(engine, 'rate', None), mode=mode)
    db.set_deploy_audio(chapter_id, opus, mode=mode)  # the same file: new chapters keep no AAC
    return chapter_id, duration_ms, time.monotonic() - started


def _encode_missing_opus(db) -> int:
    """Make the Opus copy for every older chapter that has only AAC; no voices are used."""
    todo = db.missing_deploy_audio()
    with tempfile.TemporaryDirectory(prefix='distill-opus-') as work:
        for chapter_id in todo:
            key = db.get_chapter_audio_key(chapter_id)
            db.set_deploy_audio(chapter_id, encode_opus(db.media.get(key), Path(work)))
    return len(todo)


def _spoken_chars(db, chapter: dict, mode: str) -> int:
    return sum(len(part) for unit in db.audio_spoken_units(chapter, mode) for part in unit.parts)


def _render_book(app_name, db_path, book, todo, settings, jobs, mode) -> bool:
    """Render `todo` chapter ids; stop the book on the first failure. True if all done."""
    print(f'{book["slug"]} [{mode}]: rendering {len(todo)} chapter(s)', flush=True)
    if jobs <= 1:
        for chapter_id in todo:
            try:
                _, ms, took = _render_one(app_name, str(db_path), book['id'], chapter_id, _lang(book), settings, mode)
            except RenderFailed as error:
                print(f'  chapter {chapter_id}: FAILED, stopping {book["slug"]}: {error}', file=sys.stderr)
                return False
            print(f'  chapter {chapter_id}: {ms / 1000:.0f}s of audio in {took:.0f}s', flush=True)
        return True
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(_render_one, app_name, str(db_path), book['id'], cid, _lang(book), settings, mode): cid for cid in todo}
        for future in as_completed(futures):
            try:
                _, ms, took = future.result()
            except RenderFailed as error:
                print(f'  chapter {futures[future]}: FAILED, stopping {book["slug"]}: {error}', file=sys.stderr)
                for other in futures:
                    other.cancel()
                return False
            print(f'  chapter {futures[future]}: {ms / 1000:.0f}s of audio in {took:.0f}s', flush=True)
    return True


def _render_units_one(units: list, lang: str, settings: dict, media_root: str, chapter_id: int, mode: str) -> dict:
    """Render one live chapter from what it says; the Opus file goes into `media_root`. Returns its audio row."""
    engine = engine_for(lang, settings)
    with tempfile.TemporaryDirectory(prefix='book-audio-') as work:
        opus, timings, duration_ms, checksum = render_chapter([SpokenUnit(p, parts) for p, parts in units], engine, Path(work))
    return {'chapter_id': chapter_id, 'mode': mode, 'storage_key': MediaStore(media_root).put(opus),
            'text_checksum': checksum, 'duration_ms': duration_ms, 'voice': engine.voice_id(), 'engine': engine.name,
            'rate': getattr(engine, 'rate', None), 'timings': timings}


def _record_live(app, args, ref_dir: Path) -> int:
    """--deploy for an app that records from the live site: the VM says what to record; the local DB is never opened."""
    live = app.live
    try:
        settings = live.load_settings(args.config)
        plan = live.plan(settings, None if args.all else args.book)
    except Exception as error:
        print(f'Live plan failed, nothing recorded: {error}', file=sys.stderr)
        return 1
    books = plan['books']
    if args.dry_run:
        for book in books:
            for mode in sorted({c['mode'] for c in book['chapters']}):
                todo = [c for c in book['chapters'] if c['mode'] == mode]
                seconds = sum(c['chars'] for c in todo) / CHARS_PER_SECOND.get(book['lang'], 15)
                print(f'{book["slug"]} [{book["lang"]}, {mode}]: {len(todo)} to render (~{seconds / 3600:.1f} h of audio)')
        if not books:
            print('Nothing to record.')
        return 0
    voices = _voice_settings(args.config)
    try:
        for lang in sorted({book['lang'] for book in books}):
            check_reference(engine_for(lang, voices), ref_dir, approve=args.approve_voice)
    except (VoiceMismatch, VoiceUnavailable, RenderFailed, ValueError, KeyError) as error:
        print(f'Voice check failed: {error}', file=sys.stderr)
        return 1
    ok = True
    try:
        sender = live.LiveSender(settings)
        with tempfile.TemporaryDirectory(prefix='distill-live-audio-') as media_root:
            store = MediaStore(media_root)
            for book in books:
                rows, finished = _render_live_book(book, voices, media_root, args.jobs)
                ok = finished and ok
                if rows:
                    result = sender.send(store, rows)
                    print(f'{book["slug"]}: sent {result["applied"]}, skipped {len(result["skipped"])}', flush=True)
                    for chapter_id, mode in result['skipped']:
                        print(f'  chapter {chapter_id} [{mode}]: text changed live while recording; not sent')
        sender.verify()
        sender.cleanup()  # the run's own backup goes only once the check has passed
    except Exception as error:
        print(f'Deploy failed: {error}', file=sys.stderr)
        return 1
    print('Deployed audio.')
    return 0 if ok else 1


def _render_live_book(book: dict, voices: dict, media_root: str, jobs: int) -> tuple:
    """(rows of the chapters that finished, whether all did); a failed chapter stops the book."""
    print(f'{book["slug"]}: rendering {len(book["chapters"])} chapter(s)', flush=True)
    calls = [(c['units'], book['lang'], voices, media_root, c['chapter_id'], c['mode']) for c in book['chapters']]
    rows = []

    def done(row, took):
        rows.append(row)
        print(f'  chapter {row["chapter_id"]}: {row["duration_ms"] / 1000:.0f}s of audio in {took:.0f}s', flush=True)

    if jobs <= 1:
        for call in calls:
            started = time.monotonic()
            try:
                row = _render_units_one(*call)
            except CHAPTER_ERRORS as error:
                print(f'  chapter {call[4]}: FAILED, stopping {book["slug"]}: {error}', file=sys.stderr)
                return rows, False
            done(row, time.monotonic() - started)
        return rows, True
    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(_render_units_one, *call): call[4] for call in calls}
        for future in as_completed(futures):
            try:
                row = future.result()
            except CHAPTER_ERRORS as error:
                print(f'  chapter {futures[future]}: FAILED, stopping {book["slug"]}: {error}', file=sys.stderr)
                for other in futures:
                    other.cancel()
                return rows, False
            done(row, time.monotonic() - started)
    return rows, True


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(description='Record chapter audio.')
    parser.add_argument('--app', required=True, choices=('distill', 'plainly'))
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--book', help='book slug')
    target.add_argument('--all', action='store_true', help='every book')
    parser.add_argument('--dry-run', action='store_true', help='report what would be rendered; render nothing')
    parser.add_argument('--approve-voice', action='store_true', help='record the current voices as approved')
    parser.add_argument('--jobs', type=int, default=2, help='chapters rendered at once')
    parser.add_argument('--mode', help="one reading mode, e.g. Plainly's original or plain; default: all of the app's")
    parser.add_argument('--db', type=Path)
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    parser.add_argument('--opus-only', action='store_true',
                        help='only convert older AAC-only chapters to Opus; render nothing')
    parser.add_argument('--deploy', action='store_true',
                        help="record straight from the live site: the VM lists what needs audio and the "
                             "recordings are installed there; the local DB is not used")
    args = parser.parse_args(argv)
    if args.deploy and args.opus_only:
        parser.error('--opus-only converts local AAC files; it cannot be combined with --deploy')

    app = _app(args.app)
    if args.deploy:
        if getattr(app, 'live', None) is None:
            print(f'--deploy is not available for {args.app} yet', file=sys.stderr)
            return 2
        return _record_live(app, args, Path(app.DEFAULT_DB).parent / 'distill-voice-refs')
    modes = (args.mode,) if args.mode else app.MODES
    db_path = args.db or app.DEFAULT_DB
    db = app.open_db(db_path)
    books = app.books(db) if args.all else [b for b in [db.get_book_by_slug(args.book)] if b]
    if not books:
        print(f'No such book: {args.book}', file=sys.stderr)
        return 1
    if args.opus_only:
        print(f'Encoded {_encode_missing_opus(db)} Opus copies.')
        return 0
    settings = _voice_settings(args.config)
    plan = [(book, mode, db.stale_or_missing_audio(book['id'], mode)) for book in books for mode in modes]

    if args.dry_run:
        for book, mode, todo in plan:
            chapters = db.get_chapters(book['id'])
            pending = [c for c in chapters if c['id'] in set(todo)]
            seconds = sum(_spoken_chars(db, c, mode) for c in pending) / CHARS_PER_SECOND.get(_lang(book), 15)
            print(f'{book["slug"]} [{_lang(book)}, {mode}]: {len(chapters)} chapters, '
                  f'{len(chapters) - len(todo)} current or empty, {len(todo)} to render (~{seconds / 3600:.1f} h of audio)')
        return 0

    ref_dir = Path(db_path).parent / 'distill-voice-refs'
    try:
        for lang in sorted({_lang(book) for book, _, todo in plan if todo or args.approve_voice}):
            check_reference(engine_for(lang, settings), ref_dir, approve=args.approve_voice)
    except (VoiceMismatch, VoiceUnavailable, RenderFailed, ValueError, KeyError) as error:
        print(f'Voice check failed: {error}', file=sys.stderr)
        return 1

    ok = True
    for book, mode, todo in plan:
        if todo:
            ok = _render_book(args.app, db_path, book, todo, settings, args.jobs, mode) and ok
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
