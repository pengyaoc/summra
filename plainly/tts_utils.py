"""
Text cleanup for speech, and finding a pre-recorded summary's file.
"""

import re
from typing import Optional, Dict, Any
from pathlib import Path


def clean_text_for_speech(text: str) -> str:
    """
    Clean text for TTS by removing markdown/HTML formatting structures.
    Keeps natural punctuation for proper speech phrasing.

    This is provider-agnostic and works for any TTS engine.

    Args:
        text: Raw text with potential markdown/HTML formatting

    Returns:
        Cleaned text suitable for TTS
    """
    cleaned = text

    # Remove markdown and HTML formatting
    cleaned = re.sub(r'^#{1,6}\s+', '', cleaned, flags=re.MULTILINE)  # Headers
    cleaned = re.sub(r'\*\*([^*]+)\*\*', r'\1', cleaned)  # **bold**
    cleaned = re.sub(r'__([^_]+)__', r'\1', cleaned)      # __bold__
    cleaned = re.sub(r'\*([^*]+)\*', r'\1', cleaned)      # *italic*
    cleaned = re.sub(r'_([^_]+)_', r'\1', cleaned)        # _italic_
    cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)  # Links
    cleaned = re.sub(r'`([^`]+)`', r'\1', cleaned)  # Inline code
    cleaned = re.sub(r'^>\s+', '', cleaned, flags=re.MULTILINE)  # Blockquotes
    cleaned = re.sub(r'^[\-*_]{3,}\s*$', '', cleaned, flags=re.MULTILINE)  # Horizontal rules
    cleaned = re.sub(r'^[\s]*[-*+]\s+', '', cleaned, flags=re.MULTILINE)  # List markers
    cleaned = re.sub(r'^[\s]*\d+\.\s+', '', cleaned, flags=re.MULTILINE)  # Numbered lists
    cleaned = re.sub(r'<[^>]+>', '', cleaned)  # HTML tags

    # Replace special typography with standard characters
    cleaned = cleaned.replace('“', '"').replace('”', '"')
    cleaned = cleaned.replace('‘', "'").replace('’', "'")
    cleaned = cleaned.replace('«', '"').replace('»', '"')
    cleaned = cleaned.replace('…', '...')
    cleaned = cleaned.replace('—', ' - ').replace('–', ' - ')

    # Remove only formatting characters, keep natural punctuation
    # KEEP: . , ! ? ; : ' " - (for natural speech phrasing)
    # REMOVE: ` _ ( ) { } [ ] / \ | @ # $ % ^ & * + = ~ < >
    cleaned = re.sub(r'[`_(){}\[\]/\\|@#$%^&*+=~<>]', ' ', cleaned)

    # Remove zero-width and invisible Unicode characters
    cleaned = re.sub(r'[\u200B-\u200D\uFEFF]', '', cleaned)

    # Normalize whitespace
    cleaned = re.sub(r'\s+', ' ', cleaned)
    cleaned = cleaned.replace('\n', ' ').replace('\t', ' ').replace('\r', ' ')
    cleaned = re.sub(r'\s+', ' ', cleaned)
    cleaned = cleaned.strip()

    return cleaned


_RECORDING_FORMATS = (
    ('.m4a', 'recorded'),
    ('_gemini.opus', 'gemini-opus'),
    ('_gemini.wav', 'gemini'),
    ('_vits.wav', 'vits'),
    ('_complete.wav', 'vits_legacy'),
)


def find_cached_audio(audio_id: str, tts_output_dir: Path) -> Optional[tuple[Path, str]]:
    """Find the first available recording in playback priority order."""
    if not audio_id:
        return None
    for suffix, provider in _RECORDING_FORMATS:
        path = tts_output_dir / f'{audio_id}{suffix}'
        if path.is_file():
            return path, provider
    return None


def check_cached_audio(audio_id: str, tts_output_dir: Path, static_dir: Path) -> Optional[Dict[str, Any]]:
    """Return the URL and provider for a pre-recorded file."""
    recording = find_cached_audio(audio_id, tts_output_dir)
    if recording is None:
        return None
    path, provider = recording
    return {'audio_url': f'/static/{path.relative_to(static_dir).as_posix()}',
            'provider': provider, 'cached': True}
