"""Compose an isolated Plainly Flask application."""
from flask import Flask, jsonify, request, render_template
from flask_cors import CORS
import os
import logging

# Absolute imports work for both `python plainly/app.py` (dev) and gunicorn's
# `plainly.app_prod:app` (prod): `plainly` is installed as an editable
# package (see pyproject.toml), so it resolves from anywhere.
from plainly import config
from plainly import models
from plainly import tts_utils
from plainly.routes import common, pages, books, taxonomy, authors, blog, system, kindle, opds

from dataclasses import replace

from plainly.reader_config import PLAINLY_READER
from shared.audio.routes import audio_blueprint
from shared.auth import user_models
from shared.reader.platform import install_reader_platform
from shared.web import get_content_db, install_shared_ui, install_web_basics
from shared.auth.pchauth.config import AuthConfig
from shared.auth.pchauth.config import load_config as load_pchauth_config
from shared.auth.device_pairing import install_pairing
from shared.kosync.routes import install_kosync
from plainly.epub_export import plainly_sync_mode

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def create_app(content_db=None, user_db=None, *, development=False) -> Flask:
    # Create Flask app
    app = Flask(__name__,
                static_folder='frontend/static',
                template_folder='frontend/templates')

    # Google identity comes from Apache's trusted header. Kindle pairing uses
    # separate opaque, database-backed cookies; Flask sessions need no SECRET_KEY.
    CORS(app, supports_credentials=True)

    app.config['CONTENT_DB'] = models.Database(config.DATABASE_PATH) if content_db is None else content_db
    feature_auth, feature_blog = config.FEATURE_AUTH, config.FEATURE_BLOG
    app.config['FEATURE_BLOG'] = feature_blog
    reader = replace(PLAINLY_READER, features=replace(PLAINLY_READER.features, progress=feature_auth))
    if feature_auth and user_db is None:
        user_db = user_models.UserDatabase(config.USER_DATABASE_PATH, valid_hints=reader.hint_keys)
    if not feature_auth:
        user_db = None

    # Register blueprints — gated behind FEATURE_AUTH/FEATURE_BLOG so the routes
    # return clean 404s (not 403s) when a subsystem is dark.
    if feature_auth:
        # SUMMRA_AUTH_MODE unset (local dev/test default) means 'off', not
        # pchauth's own library default of 'required' — there's no Apache
        # gateway to supply X-Remote-Email outside the cohosted deployment, so
        # 'off' reproduces the old no-login behavior exactly and needs no
        # SUMMRA_ALLOWED_EMAILS configured. The cohosted deploy's service.env
        # sets SUMMRA_AUTH_MODE=optional and a real SUMMRA_ALLOWED_EMAILS
        # explicitly, at which point load_pchauth_config is what runs.
        if os.environ.get('SUMMRA_AUTH_MODE'):
            pchauth_config = load_pchauth_config(os.environ, prefix='SUMMRA')
        else:
            pchauth_config = AuthConfig(mode='off')
        install_pairing(
            app, pchauth_config, user_db, app_id='plainly', app_name='Plainly', env_prefix='SUMMRA',
            library_endpoint='pages.index', login_endpoint='pages.login',
        )
        # KOReader sync for Plainly's EPUBs; Distill's /kosync forwards them here.
        install_kosync(app, pchauth_config, get_content_db, user_db,
                       sync_mode=lambda book_id: plainly_sync_mode(get_content_db(), book_id))

    # Register the reader after installing auth.
    install_reader_platform(app, reader, get_content_db, user_db)

    app.register_blueprint(audio_blueprint(get_content_db, lambda view: view))  # recordings are as public as the books
    app.register_blueprint(system.bp)
    app.register_blueprint(pages.bp)
    app.register_blueprint(kindle.bp)
    app.register_blueprint(books.bp)
    app.register_blueprint(taxonomy.bp)
    app.register_blueprint(authors.bp)
    app.register_blueprint(opds.bp)
    if feature_blog:
        app.register_blueprint(blog.bp)

    app.config['IS_DEVELOPMENT'] = development

    # Add context processor to make environment available in templates
    @app.context_processor
    def inject_environment():
        """Make environment flag and feature flags available to all templates."""
        return {
            'is_development': app.config.get('IS_DEVELOPMENT', False),
            'feature_auth': feature_auth,
            'feature_blog': feature_blog,
            'base_path': request.script_root,
            'site_origin': common.site_origin(),
        }


    # HTTP Caching Headers
    @app.after_request
    def add_cache_headers(response):
        """Add appropriate cache control headers to responses"""
        # Static assets (images, CSS, JS) - cache for 1 year
        if request.path.startswith('/static/'):
            # Immutable static assets
            response.cache_control.max_age = 31536000  # 1 year
            response.cache_control.public = True
            response.cache_control.immutable = True
        # Authentication and reading-state responses are personal. They must not
        # enter the browser's shared HTTP cache: a stale Library projection hides
        # recently read books, and a shared cache is inappropriate for identity.
        elif (
            request.path == '/api/auth/check'
            or request.path == '/api/library'
            or request.path.startswith(('/api/progress/', '/api/hints/'))
            or request.method not in ('GET', 'HEAD')
        ):
            response.cache_control.no_cache = True
            response.cache_control.no_store = True
            response.cache_control.private = True
        # Public API responses - cache for 1 hour
        elif request.path.startswith('/api/') and 'Cache-Control' not in response.headers:
            response.cache_control.max_age = 3600  # 1 hour
            response.cache_control.public = True
            # Add ETag for conditional requests (only for successful responses)
            if response.status_code == 200:
                response.add_etag()
                # Check if client sent If-None-Match header
                response.make_conditional(request)
        # HTML pages - no cache (always fresh)
        elif request.path == '/' or request.path.endswith('.html'):
            response.cache_control.no_cache = True
            response.cache_control.no_store = True
            response.cache_control.must_revalidate = True
            response.cache_control.private = True  # home carries the reader's Continue reading

        return response


    # Registered after add_cache_headers so gzip runs before it (Flask runs
    # after_request hooks in reverse): the ETag is then computed over the gzipped
    # bytes, and mtime=0 keeps those bytes — and so the ETag — stable. Also wraps
    # the app with PrefixMiddleware and sets the asset_v Jinja global.
    install_web_basics(app, 'SUMMRA_STATIC_DIR_OVERRIDE')
    install_shared_ui(app)


    # Error handlers
    @app.errorhandler(404)
    def not_found(error):
        # /api/* misses stay JSON for API clients; every other unmatched URL
        # (a mistyped page route) falls through to the SPA shell so client-side
        # routing / friendly 404 UI can take over.
        if request.path.startswith('/api/'):
            return jsonify({
                'success': False,
                'error': 'Not found'
            }), 404
        return render_template('index.html'), 404


    @app.errorhandler(500)
    def internal_error(error):
        return jsonify({
            'success': False,
            'error': 'Internal server error'
        }), 500


    @app.route('/api/tts/generate', methods=['POST'])
    def generate_tts():
        """Find a pre-recorded summary (speech is never generated on request)"""
        try:
            data = request.get_json(silent=True)
            audio_id = data.get('id') if isinstance(data, dict) else None  # Unique identifier for caching

            if not isinstance(audio_id, str) or not audio_id or '/' in audio_id or '\\' in audio_id:
                return jsonify({
                    'success': False,
                    'error': 'No audio ID provided'
                }), 400

            # Check for cached audio using shared utility function
            cached_audio = tts_utils.check_cached_audio(audio_id, config.TTS_OUTPUT_DIR, config.STATIC_DIR)
            if cached_audio:
                logger.info(f"Using cached audio: {cached_audio['provider']}")
                return jsonify({
                    'success': True,
                    'audio_url': request.script_root + cached_audio['audio_url'],
                    'streaming': False,
                    'cached': cached_audio['cached'],
                    'provider': cached_audio['provider']
                })

            # No pre-generated audio found
            return jsonify({
                'success': False,
                'error': 'No recording for this summary yet.',
                'message': 'Please contact administrator if audio is missing.'
            }), 404

        except Exception as e:
            logger.error(f"Error checking for pre-generated audio: {e}")
            return jsonify({
                'success': False,
                'error': 'Internal server error'
            }), 500


    @app.route('/api/tts/stop', methods=['POST'])
    def stop_tts():
        """Nothing to stop: speech is never generated on request"""
        return jsonify({
            'success': True,
            'message': 'Nothing to stop'
        })

    return app


def ensure_directories():
    """Ensure data directories exist"""
    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    config.SUMMARIES_DIR.mkdir(parents=True, exist_ok=True)
    config.TTS_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
