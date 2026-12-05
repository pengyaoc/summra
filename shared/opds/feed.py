"""Render OPDS 1.2 Atom feeds: acquisition (books) or navigation (sub-feeds)."""
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from jinja2 import Environment, FileSystemLoader

OPDS_ACQ_TYPE = 'application/atom+xml;profile=opds-catalog;kind=acquisition'
OPDS_NAV_TYPE = 'application/atom+xml;profile=opds-catalog;kind=navigation'
EPOCH = '2000-01-01T00:00:00Z'

_env = Environment(loader=FileSystemLoader(str(Path(__file__).resolve().parents[1] / 'templates')),
                   autoescape=True, trim_blocks=True, lstrip_blocks=True)


@dataclass(frozen=True)
class OpdsEntry:
    id: str
    title: str
    author: str
    lang: str
    updated: str
    epub_href: str
    cover_href: Optional[str] = None
    thumb_href: Optional[str] = None
    cover_type: str = 'image/jpeg'


def render_feed(feed_id: str, title: str, self_href: str, entries: Optional[List[OpdsEntry]] = None,
                nav: Optional[List[Tuple[str, str]]] = None, next_href: Optional[str] = None) -> str:
    entries = entries or []
    updated = max((e.updated for e in entries), default=EPOCH)
    return _env.get_template('shared/opds/feed.xml').render(
        feed_id=feed_id, title=title, self_href=self_href, entries=entries, nav=nav or [],
        next_href=next_href, updated=updated, self_type=OPDS_NAV_TYPE if nav else OPDS_ACQ_TYPE,
        acq_type=OPDS_ACQ_TYPE)
