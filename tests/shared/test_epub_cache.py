"""EpubCache: build an EPUB once per content checksum, keep its position map."""
from shared.epub.cache import EpubCache


def _builder(calls, data=b'epub-bytes', position_map=None):
    def build():
        calls.append(1)
        return data, position_map or [[{'tag': 'h1', 'index': 1, 'unit': None}]]
    return build


def test_builds_once_per_checksum(tmp_path):
    cache, calls = EpubCache(tmp_path), []
    first = cache.get('plainly', '7', 'abc', _builder(calls))
    second = cache.get('plainly', '7', 'abc', _builder(calls))
    assert len(calls) == 1
    assert first[0] == second[0] and first[0].read_bytes() == b'epub-bytes'


def test_new_checksum_rebuilds_and_drops_old_file(tmp_path):
    cache, calls = EpubCache(tmp_path), []
    old, _ = cache.get('plainly', '7', 'abc', _builder(calls, b'old'))
    new, _ = cache.get('plainly', '7', 'def', _builder(calls, b'new'))
    assert len(calls) == 2
    assert new.read_bytes() == b'new' and not old.exists()
    other, _ = cache.get('plainly', '70', 'abc', _builder(calls, b'other'))
    assert new.exists() and other.exists()  # book 70 does not evict book 7


def test_position_map_round_trips(tmp_path):
    cache, calls = EpubCache(tmp_path), []
    position_map = [[{'tag': 'p', 'index': 2, 'unit': 'u1-0'}]]
    cache.get('distill', 'my-book', 'abc', _builder(calls, position_map=position_map))
    _, cached_map = EpubCache(tmp_path).get('distill', 'my-book', 'abc', _builder(calls))
    assert cached_map == position_map and len(calls) == 1


def test_on_build_called_only_when_built(tmp_path):
    cache, calls, seen = EpubCache(tmp_path), [], []
    on_build = lambda data, position_map: seen.append(data)  # noqa: E731
    cache.get('plainly', '7', 'abc', _builder(calls), on_build=on_build)
    cache.get('plainly', '7', 'abc', _builder(calls), on_build=on_build)
    assert seen == [b'epub-bytes']


def test_slug_prefix_does_not_evict_other_book(tmp_path):
    cache, calls = EpubCache(tmp_path), []
    other, _ = cache.get('distill', 'my-book-2', 'abc', _builder(calls, b'other'))
    cache.get('distill', 'my-book', 'def', _builder(calls, b'mine'))
    assert other.exists()
