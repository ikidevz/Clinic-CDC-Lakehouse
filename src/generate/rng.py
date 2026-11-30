from __future__ import annotations

import random
import zlib


def stream_seed(seed: int, day: int, name: str, salt: str = "") -> int:
    return zlib.crc32(f"{seed}:{day}:{name}:{salt}".encode())


def rng(seed: int, day: int, name: str, salt: str = "") -> random.Random:
    return random.Random(stream_seed(seed, day, name, salt))
