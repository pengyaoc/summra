"""Image bytes → EpubImage, downscaled so EPUBs stay small on e-readers."""
import io
from typing import Optional

from PIL import Image

from shared.epub.model import EpubImage

MAX_SIDE = 1400
_TYPES = {'PNG': ('image/png', '.png'), 'JPEG': ('image/jpeg', '.jpg')}


def epub_image(stem: str, data: bytes) -> Optional[EpubImage]:
    """`stem` plus the real format's extension; None if not a PNG/JPEG."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            if fmt not in _TYPES:
                return None
            if max(img.size) > MAX_SIDE:
                img.thumbnail((MAX_SIDE, MAX_SIDE))
                out = io.BytesIO()
                img.save(out, fmt)
                data = out.getvalue()
    except Exception:
        return None
    media_type, ext = _TYPES[fmt]
    return EpubImage(stem + ext, media_type, data)
