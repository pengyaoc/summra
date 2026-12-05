"""App-neutral book model for the EPUB builder. Each app adapts its own
content into these; the builder never imports an app."""
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass(frozen=True)
class EpubImage:
    name: str          # file name under OEBPS/images/
    media_type: str    # image/png or image/jpeg
    data: bytes


@dataclass(frozen=True)
class EpubElement:
    """One top-level body element.

    kind: a shared block type (p h ul ol quote keypoints table image), whose
    content is `block`; or 'plain', a Plainly paragraph showing `text`, with
    `note_text` (if any) as its tap-to-open pop-up.
    """
    kind: str
    unit_id: Optional[str]
    block: Optional[dict] = None
    text: Optional[str] = None
    note_text: Optional[str] = None
    verse: bool = False


@dataclass(frozen=True)
class EpubChapter:
    chapter_id: int
    title: str
    part_title: Optional[str]
    illustration: Optional[EpubImage]
    elements: List[EpubElement] = field(default_factory=list)


@dataclass(frozen=True)
class EpubBook:
    identifier: str
    title: str
    author: str
    lang: str
    cover: Optional[EpubImage]
    chapters: List[EpubChapter]
    images: List[EpubImage] = field(default_factory=list)
