"""SYNTHETIC SL2 / SL3 logs for tests. Stdlib only.

Never real sonar data: made-up pings, depths and positions, written to the layout in Oppmann's "Navico Sonar Log File
Format" (2021-06-02) as slx.reader documents it: 8-byte file header, frames back to back, each starting with its
own byte offset; SL2 header 144 bytes, SL3 168 (128 for channels 7 and 8). `write` returns what the reader should
decode for every frame, in file order. Write to temp or gitignored dirs only.

Positions are made up: the default track starts in open ocean at lat -0.5, lon -25.0 and moves 1e-5 / 2e-5 deg per round
(DEFAULT_LAT / DEFAULT_LON; tools/prepublish_check.py allows exactly these values)."""
import math
import random
import struct
from pathlib import Path

FT = 0.3048
R_EARTH = 6356752.3142
DEFAULT_LAT, DEFAULT_LON = -0.5, -25.0
NSAMP = {0: 900, 1: 900, 2: 1400, 5: 2800, 7: 600, 8: 600, 9: 400}   # bytes per packet by channel


def _merc(lat, lon):
    y = R_EARTH * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return int(round(y)), int(round(math.radians(lon) * R_EARTH))


def _f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


def header_size(fmt, ch):
    return 144 if fmt == 2 else (128 if ch in (7, 8) else 168)


def frame(fmt, pos, prev, ch, index, t_ms, upper_ft, lower_ft, depth_ft, keel_ft, freq, lat, lon, spd, temp, cog,
          flags, packet: bytes, created: int = -1) -> bytes:
    hs = header_size(fmt, ch)
    size = hs + len(packet)
    h = bytearray(hs)
    y, x = _merc(lat, lon)
    struct.pack_into("<I", h, 0, pos)
    if fmt == 2:
        struct.pack_into("<HHHHIff", h, 28, size, prev, ch, len(packet), index, upper_ft, lower_ft)
        h[53] = freq
        h[50] = 0xEE                       # sllib's frequency byte: something else, so a reader using +50 shows
        struct.pack_into("<ff", h, 64, depth_ft, keel_ft)
        struct.pack_into("<i", h, 60, created)
        nav, fl, tm = 100, 132, 140
    else:
        struct.pack_into("<IHHHHIff", h, 4, 10, size, prev, ch, 0, index, upper_ft, lower_ft)
        struct.pack_into("<HH", h, 44, len(packet), 0)
        struct.pack_into("<f", h, 48, depth_ft)
        h[52] = freq
        struct.pack_into("<i", h, 40, created)
        nav, fl, tm = 84, 116, 124
    struct.pack_into("<ffiifff", h, nav, spd, temp, x, y, 0.0, cog, -10000.0)
    struct.pack_into("<H", h, fl, flags)
    struct.pack_into("<I", h, tm, t_ms)
    return bytes(h) + packet


def write(path: Path, n: int, fmt: int = 2, channels=(0, 2), seed: int = 260, version: int = 1,
          lat: float = DEFAULT_LAT, lon: float = DEFAULT_LON, echo: str = "random", bad: dict | None = None,
          created: int | None = None, track=None, fix_every: int = 0, dt_ms: int = 100,
          t0_ms: int = 0, rounds: dict | None = None) -> list[dict]:
    """n rounds of one frame per channel; returns the expected decode per frame (file order).
    Options: created = CreationDateTime (POSIX) in the first frame of each channel, later frames get a
    counter (their t_ms), as the v2 samples; None = -1 everywhere (v0 / v1). track = [(lat, lon, depth_ft)] per round
    (overrides the straight line and the sine depth). fix_every = k > 0: only every k-th round has a fresh fix (0x0010
    set, new position); the rounds between clear 0x0010 and repeat the last fix, as some units do. dt_ms =
    time1 step per round, t0_ms = time1 of round 0. rounds = {channel: rounds it is written in} (others: every round),
    e.g. {0: range(5)} = primary only in the first 5 rounds.
    echo "random" = uniform bytes; "low" = echo-like: mostly small values with zero runs, as real packets (so stray
    u16 / u32 inside a packet look like small sizes / channels / offsets). bad = {frame number in file order:
    {"lower": ft, "depth": ft, "lon": deg}} overrides, for the invalid-value tests."""
    rng = random.Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    out, buf = [], bytearray(struct.pack("<HHHBB", fmt, version, 3200, 0, 0))
    prev, counts, j = 0, {}, 0
    for r in range(n):
        for ch in channels:
            if rounds and ch in rounds and r not in rounds[ch]:
                continue
            k = counts.get(ch, 0)
            counts[ch] = k + 1
            upper = 1.5 if ch == 2 else 0.0      # downscan zoomed: first sample not the surface
            lower = 20.0 + (r % 50) * 0.5
            depth = 8.0 + 4.0 * math.sin(r / 30.0)
            keel = 0.5
            flags = 0x0002 | 0x0004 | 0x0010 | 0x0080 if r % 23 else 0x0010   # every 23rd: no speed, temp, course
            la, lo = lat + r * 1e-5, lon + r * 2e-5
            if track is not None:
                la, lo, depth = track[r]
            if fix_every:
                fr = r - r % fix_every                 # the round of the last fresh fix
                if fr != r:
                    flags &= ~0x0010
                la, lo = (track[fr][:2] if track is not None else (lat + fr * 1e-5, lon + fr * 2e-5))
            o = (bad or {}).get(j, {})
            lower, depth, lo = o.get("lower", lower), o.get("depth", depth), o.get("lon", lo)
            j += 1
            if echo == "low":
                packet = bytes(0 if rng.random() < 0.3 else min(255, int(rng.expovariate(1 / 6)))
                               for _ in range(NSAMP[ch]))
            else:
                packet = rng.randbytes(NSAMP[ch])
            pos = len(buf)
            t_ms = t0_ms + r * dt_ms
            cr = -1 if created is None else created if k == 0 else t_ms
            fb = frame(fmt, pos, prev, ch, k, t_ms, upper, lower, depth, keel, 7 if ch == 0 else 3, la, lo,
                       2.5, 18.25, 1.0, flags, packet, cr)
            buf += fb
            prev = len(fb)
            y, x = _merc(la, lo)
            out.append({"channel": ch, "i": k, "frame": k, "t_ms": t_ms, "offset": pos, "created": cr,
                        "upper_m": _f32(upper) * FT, "lower_m": _f32(lower) * FT, "depth_m": _f32(depth) * FT,
                        "keel_m": _f32(keel) * FT if fmt == 2 else float("nan"),
                        "freq": 7 if ch == 0 else 3, "flags": flags,
                        "lat": math.degrees(2 * math.atan(math.exp(y / R_EARTH)) - math.pi / 2),
                        "lon": math.degrees(x / R_EARTH),
                        "speed_kn": _f32(2.5) if flags & 2 else float("nan"),
                        "temp_c": _f32(18.25) if flags & 4 else float("nan"),
                        "cog_deg": math.degrees(_f32(1.0)) % 360 if flags & 0x80 else float("nan"),
                        "samples": packet})
    path.write_bytes(bytes(buf))
    return out
