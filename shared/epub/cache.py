"""On-disk EPUB cache: one file per (app, book), rebuilt when content changes."""
import json
import os
import tempfile
from pathlib import Path
from typing import Callable, List, Optional, Tuple

Build = Callable[[], Tuple[bytes, List]]
OnBuild = Callable[[bytes, List], None]


class EpubCache:
    def __init__(self, cache_dir: Path):
        self.dir = Path(cache_dir)

    @staticmethod
    def _write(folder: Path, path: Path, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.tmp-')
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
        os.replace(tmp, path)

    def get(self, app: str, book_key: str, checksum: str, build: Build,
            on_build: Optional[OnBuild] = None) -> Tuple[Path, List]:
        """(epub path, position map). Builds only when this checksum is new."""
        book_dir = self.dir / app / str(book_key)  # one folder per book: cleanup never crosses books
        book_dir.mkdir(parents=True, exist_ok=True)
        stem = checksum[:16]
        path, map_path = book_dir / f'{stem}.epub', book_dir / f'{stem}.map.json'
        if path.is_file() and map_path.is_file():
            return path, json.loads(map_path.read_text(encoding='utf-8'))
        data, position_map = build()
        self._write(book_dir, map_path, json.dumps(position_map).encode('utf-8'))
        self._write(book_dir, path, data)
        if on_build:
            on_build(data, position_map)
        for old in book_dir.iterdir():
            if old.name not in (path.name, map_path.name) and not old.name.startswith('.tmp-'):
                old.unlink(missing_ok=True)
        return path, position_map
