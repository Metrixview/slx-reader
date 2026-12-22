"""SYNTHETIC SLG format 1 logs for tests. Stdlib only.

Never real sonar data: a seeded random echogram (noise every ping, so a one-ping shift shows), a made-up seabed, made-up
positions. The layout is the one slx.reader reads (format 1, block size 3200, packet 3072 samples): flags
0x6d04 (base layout) and, on every BLOCK_ALT-th block, 0x6d94 (bits 0x0010 + 0x0080: water temperature at +10 and two
extra fields before the position). Write to temp or gitignored dirs only.

Positions are made up: the default track starts in open ocean at lat -0.6, lon -25.1 and moves 1e-6 deg per ping
(DEFAULT_LAT / DEFAULT_LON; tools/prepublish_check.py allows exactly these values)."""
import math
import random
import struct
from pathlib import Path

BS = 3200
DEFAULT_LAT, DEFAULT_LON = -0.6, -25.1
NS = 3072
FT = 0.3048
R_EARTH = 6356752.3142
BLOCK_ALT = 37                # every 37th block uses the 0x6d94 layout
RANGES_FT = (60.0, 82.5, 110.7, 47.3)
_WATER = bytes(k % 48 for k in range(256))   # water column noise 0-47
_BELOW = bytes(min(255, 60 + k) for k in range(256))


def _merc(lat, lon):
    y = R_EARTH * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return int(round(y)), int(round(math.radians(lon) * R_EARTH))


def ping(rng: random.Random, i: int, lower_ft: float, depth_ft: float) -> bytes:
    """One packet: surface ring-down (some saturated), noisy water, a bright seabed echo at depth, fading below."""
    s = bytearray(rng.randbytes(NS).translate(_WATER))
    bottom = int(depth_ft / lower_ft * NS) if depth_ft > 0 else NS
    for k in range(min(NS, 60 + i % 17)):
        s[k] = 255 if k < 12 else 150 + s[k] * 2
    for k in range(bottom, min(NS, bottom + 120)):
        s[k] = max(s[k], 255 - (k - bottom) - rng.randrange(40))
    b2 = min(NS, bottom + 120)
    s[b2:] = bytes(s[b2:]).translate(_BELOW)
    if i % 53 == 0 and bottom > 900:   # a synthetic "fish" now and then
        for k in range(bottom // 2, bottom // 2 + 25):
            s[k] = 200 + rng.randrange(40)
    return bytes(s)


def write(path: Path, n: int, seed: int = 2437, lat: float = DEFAULT_LAT,
          lon: float = DEFAULT_LON) -> list[tuple[float, float]]:
    """Write n pings to path; returns (lower_m, depth_m) per ping as the reader decodes them (float32 ft x 0.3048)."""
    rng = random.Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = []
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 1, 0, BS) + b"\0\0\0\0")
        for i in range(n):
            lower = RANGES_FT[(i // 300) % len(RANGES_FT)] + (0.004 if i % 7 == 0 else 0.0)
            depth = lower * (0.55 + 0.25 * math.sin(i / 400.0)) if i % 211 else 0.0   # 0 = no depth this ping
            alt = i % BLOCK_ALT == 5
            flags = 0x6D94 if alt else 0x6D04
            e = 8 if alt else 0
            b = bytearray(BS)
            struct.pack_into("<H", b, 0, flags)
            struct.pack_into("<ff", b, 2, lower, depth)
            if alt:
                struct.pack_into("<f", b, 10, 19.5)
            y, x = _merc(lat + i * 1e-6, lon + i * 1e-6)
            struct.pack_into("<ii", b, 10 + e, y, x)
            struct.pack_into("<I", b, 26 + e, i * 66)
            struct.pack_into("<ff", b, 30 + e, 1.5, 1.0)
            struct.pack_into("<H", b, 42 + e, NS)
            b[44 + e:44 + e + NS] = ping(rng, i, lower, depth)
            f.write(bytes(b))
            l32, d32 = struct.unpack("<ff", struct.pack("<ff", lower, depth))
            out.append((l32 * FT, d32 * FT))
    return out
