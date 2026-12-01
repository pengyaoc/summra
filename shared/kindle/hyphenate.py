"""Soft hyphens for the Kindle reader's justified text.

The Kindle browser ignores CSS `hyphens: auto`, so a justified line that cannot
fit the next long word stretches its gaps instead. A Kindle book hyphenates
there; soft hyphens (U+00AD) let the browser do the same, and stay invisible
unless a line breaks at one.
"""
import re
from functools import lru_cache

import pyphen
from markupsafe import Markup

SOFT_HYPHEN = '­'
_MARKUP_RE = re.compile(r'(<[^>]*>|&#?\w+;)')  # tags and entities pass through untouched
_WORD_RE = re.compile(r'[^\W\d_]{5,}')
_REGION = {'en': 'en_US'}  # pyphen's bare `en` breaks British-style (re-spons-ib-il-ity)


@lru_cache(maxsize=None)
def _dictionary(lang):
    lang = (lang or '').replace('-', '_')
    found = pyphen.language_fallback(_REGION.get(lang, lang))
    return pyphen.Pyphen(lang=found) if found else None


def hyphenate_html(html, lang):
    """`html` with soft hyphens in its words; unchanged when `lang` has no dictionary."""
    dictionary = _dictionary(lang)
    if dictionary is None:
        return html
    parts = _MARKUP_RE.split(str(html))
    for i in range(0, len(parts), 2):  # even indexes are text between tags
        parts[i] = _WORD_RE.sub(lambda m: dictionary.inserted(m.group(), SOFT_HYPHEN), parts[i])
    return Markup(''.join(parts))
