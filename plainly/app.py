"""
Development Flask application.
Adds chapter editing to its own Plainly app instance.
"""
from flask import jsonify, request

# Absolute imports work for both `python plainly/app.py` (dev) and gunicorn's
# `plainly.app_prod:app` (prod): `plainly` is installed as an editable
# package (see pyproject.toml), so it resolves from anywhere.
from plainly import config
from plainly.app_base import create_app, logger, ensure_directories
from shared.web import get_content_db

app = create_app(development=True)


@app.route('/api/admin/chapters/<int:book_id>/<int:chapter_number>', methods=['PUT'])
def update_chapter_admin(book_id, chapter_number):
    """Admin endpoint to update chapter text and modern English text (development only)"""
    # Verify we're in development mode
    if not app.config.get('IS_DEVELOPMENT', False):
        return jsonify({
            'success': False,
            'error': 'Admin endpoints are only available in development mode'
        }), 403

    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': 'JSON chapter data required'}), 400
        chapter_text = data.get('chapter_text')
        modern_english_text = data.get('modern_english_text')

        if chapter_text is None and modern_english_text is None:
            return jsonify({
                'success': False,
                'error': 'At least one field (chapter_text or modern_english_text) must be provided'
            }), 400
        if any(value is not None and not isinstance(value, str) for value in (chapter_text, modern_english_text)):
            return jsonify({'success': False, 'error': 'Chapter text must be a string'}), 400

        db = get_content_db()
        updated = db.update_chapter_both_texts(
            book_id=book_id,
            chapter_number=chapter_number,
            chapter_text=chapter_text,
            modern_english_text=modern_english_text,
        )
        if not updated:
            return jsonify({
                'success': False,
                'error': f'Chapter {chapter_number} not found for book {book_id}'
            }), 404

        logger.info(f"Updated chapter {chapter_number} for book {book_id}")

        return jsonify({
            'success': True,
            'message': f'Chapter {chapter_number} updated successfully'
        })

    except Exception as e:
        logger.error(f"Error updating chapter: {e}")
        return jsonify({
            'success': False,
            'error': 'Internal server error'
        }), 500


if __name__ == '__main__':
    # Ensure data directories exist
    ensure_directories()

    # Run the app
    app.run(
        host=config.FLASK_HOST,
        port=config.FLASK_PORT,
        debug=config.FLASK_DEBUG
    )
