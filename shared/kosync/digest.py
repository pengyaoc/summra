"""KOReader's "Binary" document id (frontend/util.lua `util.partialMD5`)."""
import hashlib

_OFFSETS = [0] + [1024 << (2 * i) for i in range(11)]  # lshift(1024, -2) wraps to 0 in LuaJIT


def partial_md5(data: bytes) -> str:
    digest = hashlib.md5()
    for offset in _OFFSETS:
        if offset >= len(data):
            break
        digest.update(data[offset:offset + 1024])
    return digest.hexdigest()
