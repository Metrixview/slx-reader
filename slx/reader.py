"""Reader for Navico sonar logs (Lowrance / Simrad / B&G units): SLG format 1, SL2 format 2, SL3 format 3.

Standard library only. The layouts below were worked out from public format notes (H. Oppmann, "Navico Sonar Log
File Format", 2021-06-02), cross-checked against the independent readers python-sllib and sonarlight (no code from
either is used here) and against sample logs. Fields not listed are left alone.

SLG (format 1)
  File header 10 bytes: format u16 = 1, version u16, block size u16 (3200 seen), 4 more bytes. Then fixed blocks of
  block-size bytes:
    +0 flags u16 (0x6d04-0x6d07, 0x6d94-0x6d97, 0x6f94-0x6f95 seen). flags & 3 = number of extra 4-byte fields after
       the time; bits 0x0010 and 0x0080 each add one 4-byte field before the position (see `extra_fields`).
    +2 lower limit f32 (ft) = depth of the last echo sample; +6 water depth f32 (ft, the unit's own bottom pick).
    +10 latitude, +14 longitude: i32 Lowrance mercator (shifted +4 for each of flag bits 0x0010 and 0x0080).
    time u32 (ms) at +26 + 4 * (flags & 3) (+ the same shift), then f32 GPS speed (knots), f32 course over ground
       (radians), then f32 -10000 ("no data", likely heading).
    Flag 0x0010's field at +10 is the water temperature (deg C).
    packet size u16 at +42 + 4 * (flags & 3) (+ shift; 3072 seen), then that many echo samples (surface to lower
       limit), zero padded to the block size. An unmapped flag layout falls back to a search for the size 3072.
  No gain, frequency or sensitivity is recorded.

SL2 (format 2) and SL3 (format 3)
  File header 8 bytes: format u16 (2 / 3), version u16, bytes per sounding u16, debug u8, 0 u8. Then frames back to
  back, no gaps; each starts with u32 = its own byte offset in the file (the resync key).
  SL2 frame header 144 bytes: +28 frame size u16, +30 previous frame size, +32 channel u16, +34 packet size u16,
    +36 frame index u32 (counts per channel), +40 upper limit f32 ft, +44 lower limit f32 ft, +53 frequency u8
    (python-sllib reads +50), +60 creation time i32, +64 water depth f32 ft, +68 keel depth f32 ft, +100 GPS speed
    f32 kn, +104 water temperature f32 C, +108 easting i32, +112 northing i32 (Lowrance mercator, as SLG), +116 water
    speed f32 kn, +120 course over ground f32 rad, +124 altitude f32 ft, +128 heading f32 rad, +132 flags u16,
    +140 time u32 ms since the log started.
  SL3 frame header 168 bytes, 128 for channels 7 and 8: +8 frame size u16, +10 previous, +12 channel u16, +16 frame
    index u32, +20 upper limit, +24 lower limit (python-sllib names these two the other way round), +40 creation time
    i32, +44 packet size u16, +48 water depth f32 ft, +52 frequency u8, +84 GPS speed, +88 water temperature,
    +92 easting, +96 northing, +100 water speed, +104 course, +108 altitude, +112 heading, +116 flags u16,
    +124 time u32 ms; +128..+167 the last frame offsets per channel.
  Echo samples = the rest of the frame (frame size - header size). The packet size field agrees on every frame seen
    except SL3 v1 channel 9 (3D), where it is often larger than the frame.
  Flags: 0x0002 GPS speed valid, 0x0004 water temperature valid, 0x0010 position valid (a fresh fix), 0x0040 water
    speed valid, 0x0080 course valid, 0x0100 heading valid, 0x0200 altitude valid. speed_kn / temp_c / cog_deg are
    NaN when their flag is clear; lat / lon are always decoded. Some units (seen on an Elite 4 CHIRP) clear 0x0010 on
    most primary frames and repeat the last fix there.
  Channels (`CHANNELS`): 0 primary, 1 secondary, 2 downscan, 3 left sidescan, 4 right sidescan, 5 sidescan
    composite, 9 3D (SL3; structured packet), 10 debug digital, 11 debug noise (only with the header's debug byte
    set). 7 and 8 (SL3 only) are undocumented; on sample logs they behave as SL2's 10 and 11, hence the "?" names.
  Creation time (CreationDateTime): i32 POSIX seconds, -1 = not set. On version 2 logs only the FIRST frame of each
    channel holds it; later frames hold a small counter. Older logs hold -1 or a counter. Whether the value is UTC or
    the unit's local clock is not known. `creation` returns it only when it reads as a date in `CREATED_RANGE`.

Numbering
  `read` yields one channel (default 0 = primary, where depth and position come from). Frame.i counts that channel's
  frames from 0 in file order, so for SLG it is the block index. channel=None yields every frame. Frame.i counts the
  frames the reader kept: a frame lost to damage shifts every later i of its channel down by one, so i is a ping
  number for one read of one file only. Frame.frame (the file's own per-channel frame index) is the stable key.

Bad values
  A frame whose lower limit is 0 / NaN / inf (or upper limit not finite), depth NaN / inf / negative, or longitude
  outside +-180 gets Frame.bad = "lower" / "depth" / "position" and stats.bad += 1; `read` leaves it out unless
  keep_bad=True (callers often divide by lower_m). It still counts in Frame.i.

Damage (SL2 / SL3; never raises after a good file header)
  A frame counts when its offset field = its position + the current shift and the frame after it also does (or the
  file ends there). Otherwise a search finds the next position where CHAIN_LINKS frames chain with one shift
  0..MAX_SHIFT (offset field - position; non-zero when bytes were cut out earlier). The candidate's own frame must
  end inside the file, and a lone frame at the end needs shift 0, so stray values in an echo packet near the end
  cannot anchor it. Any shift is searched byte by byte over SCAN_WINDOW bytes per resync (SCAN_BUDGET per read),
  then shift 0 only with bytes.find (fast on long runs of junk).
  stats.resync += 1 and stats.skipped_bytes += the bytes passed over; junk after a good frame keeps that frame, a
  frame the next real frame starts inside is dropped. No frame in the rest of the file: stats.gave_up += 1 (the rest
  is skipped bytes). A last frame cut short is dropped (stats.truncated += 1).
"""
from __future__ import annotations

import math
import mmap
import os
import struct
from collections.abc import Generator, Iterator
from dataclasses import asdict, dataclass, field
from typing import BinaryIO, Union

StrPath = Union[str, "os.PathLike[str]"]

FT = 0.3048                  # metres per foot
R_EARTH = 6356752.3142       # Lowrance mercator constant (m)

CHANNELS: dict[int, str] = {
    0: "primary", 1: "secondary", 2: "downscan", 3: "left sidescan", 4: "right sidescan", 5: "sidescan composite",
    7: "debug digital?", 8: "debug noise?", 9: "3D", 10: "debug digital", 11: "debug noise"}
PRIMARY = 0
FREQUENCIES: dict[int, str] = {
    0: "200 kHz", 1: "50 kHz", 2: "83 kHz", 3: "455 kHz", 4: "800 kHz", 5: "38 kHz", 6: "28 kHz", 7: "130-210 kHz",
    8: "90-150 kHz", 9: "40-60 kHz", 10: "25-45 kHz", 160: "83/800 kHz"}

# SL2 / SL3 flag bits
FLAG_SPEED = 0x0002
FLAG_TEMP = 0x0004
FLAG_POSITION = 0x0010
FLAG_WATER_SPEED = 0x0040
FLAG_COURSE = 0x0080
FLAG_HEADING = 0x0100
FLAG_ALTITUDE = 0x0200

NAN = float("nan")
_INF = float("inf")


@dataclass
class Frame:
    """One ping (SLG block or SL2 / SL3 frame). Lengths in metres, angles in degrees."""
    i: int                     # index among the kept frames of its channel (from `start`)
    t_ms: int                  # ms since the log started
    lower_m: float             # depth of the last echo sample
    depth_m: float             # the unit's own bottom depth
    lat: float
    lon: float
    samples: bytes             # echo samples, surface (or upper limit) to lower limit
    speed_kn: float = NAN      # GPS speed, knots
    cog_deg: float = NAN       # course over ground
    temp_c: float = NAN        # water temperature
    # SL2 / SL3 only (SLG frames keep these defaults)
    channel: int = 0
    frame: int = -1            # the frame's own frame-index field (per channel)
    upper_m: float = 0.0       # depth of the first echo sample
    keel_m: float = NAN
    freq: int = -1             # FREQUENCIES code
    flags: int = 0
    offset: int = -1           # byte offset of the frame in the file
    bad: str = ""              # why the values cannot be used ("lower", "depth", "position"); "" = fine
    created: int = -1          # creation-time field (POSIX only on a v2 log's first frame per channel)

    @property
    def channel_name(self) -> str:
        return CHANNELS.get(self.channel, f"channel {self.channel}")


@dataclass
class ReadStats:
    """What a read passed over. Accumulates over every read it is given to."""
    size_scan: int = 0         # SLG blocks with an unmapped flag layout (packet size found by search)
    skipped: int = 0           # SLG blocks with no packet size found (skipped)
    resync: int = 0            # SL2 / SL3 searches for the next good frame after damage
    skipped_bytes: int = 0     # bytes passed over by those searches
    truncated: int = 0         # a cut-off last frame dropped
    gave_up: int = 0           # no frame found in the rest of the file
    bad: int = 0               # frames with unusable values (Frame.bad)

    def as_dict(self) -> dict[str, int]:
        return asdict(self)

    def __sub__(self, other: ReadStats) -> ReadStats:
        return ReadStats(**{k: v - getattr(other, k) for k, v in asdict(self).items()})


@dataclass
class LogInfo:
    """Summary of one log from a full read."""
    format: int
    version: int
    bytes_per_sounding: int    # SLG: block size
    channels: dict[int, int]   # frames per channel (bad frames included)
    stats: ReadStats = field(default_factory=ReadStats)

    def as_dict(self) -> dict[str, object]:
        return {"format": self.format, "version": self.version, "bytes_per_sounding": self.bytes_per_sounding,
                "channels": dict(self.channels), **self.stats.as_dict()}


def _read_head(path: StrPath) -> tuple[int, int, int]:
    with open(path, "rb") as f:
        head = f.read(10)
    if len(head) < 10:
        raise ValueError(f"{os.fspath(path)}: {len(head)} bytes, too short for a sonar log")
    fmt, ver, bs = struct.unpack_from("<HHH", head)
    return fmt, ver, bs


def extra_fields(flags: int) -> int:
    """SLG: bytes added before the position by flag bits 0x0010 and 0x0080 (4 each); 0x0200 adds none."""
    return 4 * (bool(flags & 0x0010) + bool(flags & 0x0080))


def plausible(size: int, size_at: int, bs: int) -> bool:
    """SLG: a packet size that fits the block."""
    return 64 <= size <= bs - size_at - 2


def _lat_lon(y: int, xm: int) -> tuple[float, float]:
    """Lowrance mercator (northing, easting) to degrees."""
    return math.degrees(2 * math.atan(math.exp(y / R_EARTH)) - math.pi / 2), math.degrees(xm / R_EARTH)


def read(path: StrPath, start: int = 0, channel: int | None = PRIMARY, keep_bad: bool = False,
         stats: ReadStats | None = None) -> Generator[Frame, None, None]:
    """Frames of an SLG / SL2 / SL3 log from ping `start` on.

    SL2 / SL3: only `channel` (None = every frame). Frames with unusable values (Frame.bad) are counted in stats.bad
    and left out unless keep_bad. Damage is skipped and counted in `stats` (a ReadStats to accumulate into; give one
    to see it). A file under 10 bytes or of another format raises ValueError when iteration starts. The file and its
    mmap close when the generator ends, is closed, or is dropped."""
    st = stats if stats is not None else ReadStats()
    with open(path, "rb") as f:
        head = f.read(10)
        if len(head) < 10:
            raise ValueError(f"{os.fspath(path)}: {len(head)} bytes, too short for a sonar log")
        fmt, _ver, bs = struct.unpack_from("<HHH", head)
        if fmt in (2, 3):
            yield from _read_sl(f, fmt, start, channel, keep_bad, st)
            return
        if fmt != 1:
            raise ValueError(f"{os.fspath(path)}: format {fmt}, only formats 1, 2 and 3 handled")
        yield from _read_slg(f, bs, start, st)


def _read_slg(f: BinaryIO, bs: int, start: int, st: ReadStats) -> Iterator[Frame]:
    f.seek(10 + start * bs)
    i = start
    while True:
        b = f.read(bs)
        if len(b) < bs:
            return
        flags = struct.unpack_from("<H", b)[0]
        x = 4 * (flags & 3)
        size_at = 42 + x + extra_fields(flags)
        size = struct.unpack_from("<H", b, size_at)[0]
        if not plausible(size, size_at, bs):
            st.size_scan += 1           # flag bits not mapped: look for the usual 3072
            found = next((j for j in range(42, 120, 2) if struct.unpack_from("<H", b, j)[0] == 3072), None)
            if found is None:
                st.skipped += 1
                i += 1
                continue
            size_at, size = found, 3072
        lower, depth = struct.unpack_from("<ff", b, 2)
        e = extra_fields(flags)         # 0x0010 (water temp) and 0x0080 fields sit before the position
        y, xm = struct.unpack_from("<ii", b, 10 + e)
        t_ms = struct.unpack_from("<I", b, 26 + x + e)[0]
        lat, lon = _lat_lon(y, xm)
        spd, cog = struct.unpack_from("<ff", b, 30 + x + e)
        temp = struct.unpack_from("<f", b, 10)[0] if flags & 0x0010 else NAN
        yield Frame(i, t_ms, lower * FT, depth * FT, lat, lon, b[size_at + 2:size_at + 2 + size],
                    spd if 0 <= spd < 100 else NAN,
                    math.degrees(cog) % 360 if 0 <= cog <= 7 else NAN,
                    temp if -5 < temp < 45 else NAN)
        i += 1


# SL2 / SL3 frame header fields
_SL2 = struct.Struct("<HHHHIff")                    # +28 size, prev, channel, packet, index, upper, lower
_SL2B = struct.Struct("<ff")                        # +64 depth, keel
_SL3 = struct.Struct("<HHHHIff")                    # +8 size, prev, channel, 0, index, upper, lower
_NAV = struct.Struct("<ffiifff")                    # speed, temp, easting, northing, water speed, course, altitude
_NAV_AT = {2: 100, 3: 84}
_FLAGS_AT = {2: 132, 3: 116}
_TIME_AT = {2: 140, 3: 124}
_CREATED_AT = {2: 60, 3: 40}                        # creation time i32
CREATED_RANGE = (946684800, 4102444800)             # 2000-01-01 .. 2100-01-01 UTC: what counts as a POSIX value
_MIN_HEAD = {2: 144, 3: 128}
_U32 = struct.Struct("<I")
CHAIN_LINKS = 3                                     # frames that must chain before a resync is accepted
SCAN_WINDOW = 256 * 1024                            # bytes searched for any shift per resync (then shift 0 only)
SCAN_BUDGET = 8 * 1024 * 1024                       # ... and per read in all
_MAX_FRAME = 65535
MAX_SHIFT = 1 << 26                                 # bytes that can have been cut out before a frame (64 MB)


def header_size(fmt: int, channel: int) -> int:
    """Frame header bytes: SL2 144; SL3 128 for channels 7 and 8, else 168."""
    if fmt == 2:
        return 144
    return 128 if channel in (7, 8) else 168


def _frame_at(m: mmap.mmap, pos: int, fmt: int) -> tuple[int, int, int] | None:
    """(frame size, channel, header size) if the sizes at pos are plausible for a frame header, else None. The first
    u32 (the frame's offset) is checked by the caller."""
    if pos + _MIN_HEAD[fmt] > len(m):
        return None
    if fmt == 2:
        size, _prev, ch = struct.unpack_from("<HHH", m, pos + 28)
    else:
        size, _prev, ch = struct.unpack_from("<HHH", m, pos + 8)
    hs = header_size(fmt, ch)
    if ch > 15 or size < hs:
        return None
    return size, ch, hs


def _chain(m: mmap.mmap, c: int, fmt: int, links: int = CHAIN_LINKS) -> bool:
    """True if frames start at c and after it for `links` frames (or to the end of the file), their offset fields
    all off from their positions by the same shift >= 0 (a file with bytes cut out keeps its later frames this way).
    The candidate's own frame must end inside the file; a later link may be the file's cut-off last frame. A lone
    frame at the end (nothing after it to chain with) needs shift 0: a damaged offset field would set any shift."""
    n = len(m)
    shift = _U32.unpack_from(m, c)[0] - c
    if not 0 <= shift <= MAX_SHIFT:
        return False
    p = c
    for k in range(links):
        h = _frame_at(m, p, fmt)
        if h is None or _U32.unpack_from(m, p)[0] - p != shift:
            return False
        if p + h[0] > n:
            return k > 0
        p += h[0]
        if p == n or p + _MIN_HEAD[fmt] > n:
            return k > 0 or (shift == 0 and _starts(m, p, shift))
    return True


def _starts(m: mmap.mmap, pos: int, shift: int) -> bool:
    """The offset field at pos says pos (+ shift); a tail under 4 bytes is too short to tell and counts."""
    return len(m) - pos < 4 or _U32.unpack_from(m, pos)[0] - pos == shift


def _next_ok(m: mmap.mmap, nxt: int, fmt: int, shift: int) -> bool:
    n = len(m)
    if nxt >= n or nxt + _MIN_HEAD[fmt] > n:
        return nxt >= n or _starts(m, nxt, shift)
    return _starts(m, nxt, shift) and _frame_at(m, nxt, fmt) is not None


def _resync(m: mmap.mmap, pos: int, fmt: int, window: int) -> tuple[int, int]:
    """The next position after pos where a chain of frames starts (_chain), or len(m) when there is none.
    Any shift >= 0 is tried byte by byte over the first `window` bytes; past that only shift 0 (offset field =
    position) is looked for, with find on the offset's top two bytes. Returns (position, bytes searched slowly)."""
    n = len(m)
    last = n - _MIN_HEAD[fmt]
    end = min(last + 1, pos + 1 + window)
    for c in range(pos + 1, end):
        if _frame_at(m, c, fmt) is not None and _chain(m, c, fmt):
            return c, end - pos - 1
    p = max(end, pos + 1)
    while p <= last:
        blk = ((p >> 16) + 1) << 16          # offsets c in [p, blk) share their top two bytes (at c + 2)
        q = m.find(struct.pack("<H", p >> 16), p + 2, min(n, blk + 4))
        if q < 0 or q - 2 >= blk:
            p = blk
            continue
        c = q - 2
        if c <= last and _U32.unpack_from(m, c)[0] == c and _frame_at(m, c, fmt) is not None and _chain(m, c, fmt):
            return c, end - pos - 1
        p = c + 1
    return n, max(0, end - pos - 1)


def _read_sl(f: BinaryIO, fmt: int, start: int, channel: int | None, keep_bad: bool,
             st: ReadStats) -> Iterator[Frame]:
    m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        n = len(m)
        budget = SCAN_BUDGET
        resume: int | None = None
        pos, shift = 8, 0       # shift = offset field - position (0 unless bytes were cut out before this frame)
        counts: dict[int, int] = {}
        while pos < n:
            if pos + _MIN_HEAD[fmt] > n and _starts(m, pos, shift):
                st.truncated += 1               # a tail too short for a header: a cut-off frame
                return
            h = _frame_at(m, pos, fmt)
            # a frame whose next frame does not start right is either followed by junk (keep it, skip the junk) or
            # has bytes cut out of it with a size field that still looks fine (drop it: the next real frame starts
            # inside its claimed extent)
            skip_to = None
            if h is None or not _starts(m, pos, shift):
                skip_to, used = _resync(m, pos, fmt, min(SCAN_WINDOW, budget))
                budget -= used
            elif not _next_ok(m, pos + h[0], fmt, shift):
                q, used = _resync(m, pos, fmt, min(SCAN_WINDOW, budget))
                budget -= used
                if q < pos + h[0]:
                    skip_to = q
                else:
                    resume = q
            if skip_to is not None:
                st.resync += 1
                st.skipped_bytes += skip_to - pos
                if skip_to < n:
                    shift = _U32.unpack_from(m, skip_to)[0] - skip_to
                else:
                    st.gave_up += 1             # no frame anywhere after the damage: the rest of the file skipped
                pos = skip_to
                continue
            assert h is not None
            size, ch, hs = h
            if pos + size > n:          # last frame cut short
                st.truncated += 1
                return
            k = counts.get(ch, 0)
            counts[ch] = k + 1
            if (channel is None or ch == channel) and k >= start:
                b = _frame(m, pos, fmt, size, ch, hs, k)
                if b.bad:
                    st.bad += 1
                if keep_bad or not b.bad:
                    yield b
            pos += size
            if resume is not None:          # junk after this frame
                st.resync += 1
                st.skipped_bytes += resume - pos
                if resume < n:
                    shift = _U32.unpack_from(m, resume)[0] - resume
                elif resume - pos > _MAX_FRAME:
                    st.gave_up += 1             # more junk after the last frame than one frame could be
                pos, resume = resume, None
    finally:
        m.close()


def _frame(m: mmap.mmap, pos: int, fmt: int, size: int, ch: int, hs: int, k: int) -> Frame:
    if fmt == 2:
        _s, _p, _c, _ps, index, upper, lower = _SL2.unpack_from(m, pos + 28)
        freq = m[pos + 53]
        depth, keel = _SL2B.unpack_from(m, pos + 64)
    else:
        _s, _p, _c, _z, index, upper, lower = _SL3.unpack_from(m, pos + 8)
        freq = m[pos + 52]
        depth = struct.unpack_from("<f", m, pos + 48)[0]
        keel = NAN
    spd, temp, xm, y, _ws, cog, _alt = _NAV.unpack_from(m, pos + _NAV_AT[fmt])
    flags = struct.unpack_from("<H", m, pos + _FLAGS_AT[fmt])[0]
    t_ms = _U32.unpack_from(m, pos + _TIME_AT[fmt])[0]
    created = struct.unpack_from("<i", m, pos + _CREATED_AT[fmt])[0]
    lat, lon = _lat_lon(y, xm)
    bad = ("lower" if not (0 < lower < _INF and math.isfinite(upper)) else
           "depth" if not (0 <= depth < _INF) else
           "position" if not (-180 <= lon <= 180) else "")
    return Frame(k, t_ms, lower * FT, depth * FT, lat, lon, m[pos + hs:pos + size],
                 spd if flags & FLAG_SPEED else NAN,
                 math.degrees(cog) % 360 if flags & FLAG_COURSE else NAN,
                 temp if flags & FLAG_TEMP else NAN,
                 ch, index, upper * FT, keel * FT, freq, flags, pos, bad, created)


def creation(path: StrPath, channel: int = PRIMARY) -> tuple[int, int] | None:
    """(POSIX seconds, t_ms of that frame) from the creation time of the channel's first frame (bad ones included),
    or None when the log has none there (SLG, SL2 / SL3 v0 / v1, -1, or a value outside CREATED_RANGE).
    Absolute time of a frame = posix + (frame.t_ms - t_ms) / 1000. UTC versus the unit's local clock is not known."""
    with open(path, "rb") as f:
        head = f.read(10)
    if len(head) < 10 or struct.unpack_from("<H", head)[0] not in (2, 3):
        return None
    gen = read(path, channel=channel, keep_bad=True)
    try:
        b = next(gen, None)
    finally:
        gen.close()
    if b is None or not CREATED_RANGE[0] <= b.created < CREATED_RANGE[1]:
        return None
    return b.created, b.t_ms


def info(path: StrPath) -> LogInfo:
    """Format, version, frames per channel and what the read passed over (reads the whole log)."""
    fmt, ver, bs = _read_head(path)
    st = ReadStats()
    per: dict[int, int] = {}
    for b in read(path, channel=None if fmt in (2, 3) else PRIMARY, keep_bad=False, stats=st):
        per[b.channel] = per.get(b.channel, 0) + 1
    return LogInfo(fmt, ver, bs, dict(sorted(per.items())), st)


def decimate(samples: bytes, n: int) -> bytes:
    """Max-pool echo samples to n values (keeps thin strong echoes visible)."""
    m = len(samples)
    return bytes(max(samples[k * m // n:max(k * m // n + 1, (k + 1) * m // n)]) for k in range(n))


class SonarLog:
    """One log file: its header, plus reads that accumulate into `stats`. Holds no open file between reads."""

    def __init__(self, path: StrPath) -> None:
        self.path = path
        self.format, self.version, self.bytes_per_sounding = _read_head(path)
        if self.format not in (1, 2, 3):
            raise ValueError(f"{os.fspath(path)}: format {self.format}, only formats 1, 2 and 3 handled")
        self.stats = ReadStats()

    @property
    def kind(self) -> str:
        return {1: "SLG", 2: "SL2", 3: "SL3"}[self.format]

    def frames(self, channel: int | None = PRIMARY, start: int = 0, keep_bad: bool = False) -> Iterator[Frame]:
        return read(self.path, start=start, channel=channel, keep_bad=keep_bad, stats=self.stats)

    def __iter__(self) -> Iterator[Frame]:
        return self.frames()

    def creation(self, channel: int = PRIMARY) -> tuple[int, int] | None:
        return creation(self.path, channel)

    def info(self) -> LogInfo:
        return info(self.path)


def open_log(path: StrPath) -> SonarLog:
    """Open a log (reads the file header; raises ValueError for a short file or another format)."""
    return SonarLog(path)
