"""On-disk EPUB cache keyed by app, book and content checksum."""
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

Build = Callable[[], Tuple[bytes, List]]
OnBuild = Callable[[bytes, List], None]
SUPERSEDED_GRACE_SECONDS = 24 * 60 * 60


class EpubCache:
    def __init__(self, cache_dir: Path):
        self.dir = Path(cache_dir)

    @staticmethod
    def _write(folder: Path, path: Path, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.tmp-')
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def get(self, app: str, book_key: str, checksum: str, build: Build,
            on_build: Optional[OnBuild] = None) -> Tuple[Path, List]:
        """(epub path, position map). Builds only when this checksum is new."""
        book_dir = self.dir / app / str(book_key)  # one folder per book: cleanup never crosses books
        book_dir.mkdir(parents=True, exist_ok=True)
        stem = checksum
        path, map_path = book_dir / f'{stem}.epub', book_dir / f'{stem}.map.json'
        if path.is_file():
            try:
                position_map = json.loads(map_path.read_text(encoding='utf-8'))
                os.utime(path)
                os.utime(map_path)
                return path, position_map
            except (FileNotFoundError, json.JSONDecodeError):
                pass
        data, position_map = build()
        self._write(book_dir, map_path, json.dumps(position_map).encode('utf-8'))
        self._write(book_dir, path, data)
        if on_build:
            on_build(data, position_map)
        cutoff = time.time() - SUPERSEDED_GRACE_SECONDS
        for old in book_dir.iterdir():
            if old in (path, map_path) or not old.name.endswith(('.epub', '.map.json')):
                continue
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
        return path, position_map
