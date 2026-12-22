"""The reader on SYNTHETIC logs (tests/synth_sl2.py, tests/synth_slg.py). No real sonar data."""
from __future__ import annotations

import math
import random
import time
from pathlib import Path
from typing import Any

import pytest

import slx
from slx import reader
from tests import synth_sl2, synth_slg

FIELDS = ("channel", "i", "frame", "t_ms", "offset", "upper_m", "lower_m", "depth_m", "keel_m", "freq", "flags",
          "lat", "lon", "speed_kn", "temp_c", "cog_deg", "samples", "created")


def same(a: Any, b: Any) -> bool:
    if isinstance(a, float) and math.isnan(a):
        return isinstance(b, float) and math.isnan(b)
    return bool(a == b)


def check(frames: list[slx.Frame], want: list[dict[str, Any]]) -> None:
    assert len(frames) == len(want)
    for b, w in zip(frames, want, strict=True):
        for k in FIELDS:
            assert same(getattr(b, k), w[k]), (k, b.channel, b.i, getattr(b, k), w[k])


def read_all(p: Path, **kw: Any) -> tuple[list[slx.Frame], slx.ReadStats]:
    st = slx.ReadStats()
    return list(slx.read(p, stats=st, **kw)), st


@pytest.mark.parametrize("fmt,channels", [(2, (0, 2, 5)), (3, (0, 2, 5, 7, 8, 9))])
def test_every_frame_decodes(tmp_path: Path, fmt: int, channels: tuple[int, ...]) -> None:
    p = tmp_path / f"a.sl{fmt}"
    want = synth_sl2.write(p, 60, fmt=fmt, channels=channels)
    got, st = read_all(p, channel=None)
    check(got, want)
    assert st.resync == st.truncated == 0


def test_primary_is_default_and_numbered_per_channel(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    want = synth_sl2.write(p, 40, channels=(2, 0, 1))
    prim = [w for w in want if w["channel"] == 0]
    check(list(slx.read(p)), prim)
    assert [b.i for b in slx.read(p)] == list(range(40))
    check(list(slx.read(p, start=25)), prim[25:])
    check(list(slx.read(p, channel=2)), [w for w in want if w["channel"] == 2])


def test_flags_gate_speed_temp_course(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    synth_sl2.write(p, 30, channels=(0,))
    b = list(slx.read(p))
    assert math.isnan(b[0].speed_kn) and math.isnan(b[0].temp_c) and math.isnan(b[0].cog_deg)   # r = 0: flags 0x10
    assert b[1].speed_kn == pytest.approx(2.5) and b[1].temp_c == pytest.approx(18.25)


def test_sl3_header_size_negative_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: an SL3 read with SL2's header size decodes the wrong echo bytes."""
    p = tmp_path / "a.sl3"
    want = synth_sl2.write(p, 20, fmt=3, channels=(0, 7))
    monkeypatch.setattr(reader, "header_size", lambda fmt, ch: 144)
    with pytest.raises(AssertionError):
        check(list(slx.read(p, channel=None)), want)


def test_garbage_between_frames_is_skipped_and_counted(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    want = synth_sl2.write(p, 50, channels=(0, 2))
    raw = bytearray(p.read_bytes())
    cut = want[41]["offset"]                    # damage frames 41 and 42 (channel 2 of round 20, channel 0 of 21)
    end = want[43]["offset"]
    raw[cut:end] = bytes(range(256)) * ((end - cut) // 256) + bytes((end - cut) % 256)
    p.write_bytes(bytes(raw))
    got, st = read_all(p, channel=None)
    assert st.resync == 1 and st.skipped_bytes == end - cut
    assert [b.offset for b in got] == [w["offset"] for w in want if not cut <= w["offset"] < end]
    assert got[-1].samples == want[-1]["samples"]


def test_truncated_last_frame_dropped_no_exception(tmp_path: Path) -> None:
    p = tmp_path / "a.sl3"
    want = synth_sl2.write(p, 10, fmt=3, channels=(0,))
    raw = p.read_bytes()
    for cut in (len(raw) - 5, want[-1]["offset"] + 60, want[-1]["offset"] + 2):
        p.write_bytes(raw[:cut])
        got, st = read_all(p)
        assert len(got) == 9 and st.truncated == 1 and st.resync == 0, cut


def test_info(tmp_path: Path) -> None:
    p = tmp_path / "a.sl3"
    synth_sl2.write(p, 12, fmt=3, channels=(0, 2, 9))
    i = slx.info(p)
    assert i.format == 3 and i.channels == {0: 12, 2: 12, 9: 12} and i.stats.resync == 0
    assert i.as_dict()["channels"] == {0: 12, 2: 12, 9: 12}


def test_slg_frames_keep_defaults(tmp_path: Path) -> None:
    p = tmp_path / "Sonar0000.slg"
    want = synth_slg.write(p, 40)
    b = list(slx.read(p))
    assert len(b) == 40 and all(x.channel == 0 and x.frame == -1 and x.offset == -1 and x.upper_m == 0.0 for x in b)
    assert [(x.lower_m, x.depth_m) for x in b] == want


def test_slg_alternate_layout_temperature_and_position(tmp_path: Path) -> None:
    p = tmp_path / "a.slg"
    synth_slg.write(p, 40)
    b = list(slx.read(p))
    alt = [x for x in b if x.i % synth_slg.BLOCK_ALT == 5]
    assert alt and all(x.temp_c == pytest.approx(19.5) for x in alt)
    assert all(math.isnan(x.temp_c) for x in b if x.i % synth_slg.BLOCK_ALT != 5)
    for x in b:      # the 0x6d94 layout shifts the position by 8 bytes: a wrong shift would break the track
        assert x.lat == pytest.approx(synth_slg.DEFAULT_LAT + x.i * 1e-6, abs=2e-5)
        assert x.lon == pytest.approx(synth_slg.DEFAULT_LON + x.i * 1e-6, abs=2e-5)
        assert x.t_ms == x.i * 66 and x.speed_kn == pytest.approx(1.5)


def test_unknown_format_raises(tmp_path: Path) -> None:
    p = tmp_path / "x.sl9"
    p.write_bytes(bytes([9, 0, 0, 0, 0, 0, 0, 0, 0, 0]))
    with pytest.raises(ValueError):
        list(slx.read(p))
    with pytest.raises(ValueError):
        slx.open_log(p)


def test_bytes_cut_from_a_header_later_frames_kept(tmp_path: Path) -> None:
    """Bytes deleted from the first header, so every later offset field is off by the same amount. The first frame
    is skipped (counted), the rest decode with the shift."""
    p = tmp_path / "a.sl2"
    want = synth_sl2.write(p, 30, channels=(0, 2))
    raw = bytearray(p.read_bytes())
    del raw[8 + 40:8 + 56]                    # 16 bytes out of frame 0's header
    p.write_bytes(bytes(raw))
    got, st = read_all(p, channel=None)
    assert st.resync == 1 and st.skipped_bytes == want[1]["offset"] - 8 - 16
    assert len(got) == len(want) - 1
    for b, w in zip(got, want[1:], strict=True):
        assert b.offset == w["offset"] - 16 and b.samples == w["samples"] and b.depth_m == w["depth_m"]


@pytest.mark.parametrize("fmt", [2, 3])
def test_damaged_offset_near_eof_costs_one_frame(tmp_path: Path, fmt: int) -> None:
    """The offset field of one frame K frames from the end damaged, echo-like packets: only that frame is lost (a
    resync candidate inside a packet whose size runs past EOF must not anchor, nor a negative shift)."""
    p = tmp_path / f"a.sl{fmt}"
    want = synth_sl2.write(p, 25, fmt=fmt, channels=(0, 2, 5), echo="low")
    raw = p.read_bytes()
    for k in range(1, 31):
        d = bytearray(raw)
        off = want[-k]["offset"]
        d[off:off + 4] = b"\xff\xff\xff\x7f"
        p.write_bytes(bytes(d))
        frames, st = read_all(p, channel=None)
        assert [b.offset for b in frames] == [w["offset"] for w in want if w["offset"] != off], k
        assert st.truncated == 0 and st.resync == 1, (k, st)


@pytest.mark.parametrize("junk", ["zeros", "random"])
def test_50mb_junk_finishes_fast_with_reason(tmp_path: Path, junk: str) -> None:
    """50 MB of junk after a valid frame: done in < 2 s, the frame kept, the stats say why the rest went."""
    p = tmp_path / "a.sl2"
    want = synth_sl2.write(p, 1, channels=(0,))
    n = 50_000_000
    tail = bytes(n) if junk == "zeros" else random.Random(7).randbytes(n)
    with open(p, "ab") as f:
        f.write(tail)
    t0 = time.perf_counter()
    got, st = read_all(p, channel=None)
    dt = time.perf_counter() - t0
    assert dt < 2.0, dt
    assert [b.offset for b in got] == [want[0]["offset"]]
    assert st.gave_up == 1 and st.skipped_bytes == n, st


def test_invalid_values_marked_and_skipped(tmp_path: Path) -> None:
    """Lower limit 0 / NaN / inf, depth NaN, longitude out of range: marked `bad`, counted, skipped by default,
    kept with keep_bad=True."""
    p = tmp_path / "a.sl2"
    bad = {3: {"lower": 0.0}, 5: {"lower": float("nan")}, 7: {"lower": float("inf")}, 9: {"depth": float("nan")},
           11: {"lon": 500.0}}
    want = synth_sl2.write(p, 15, channels=(0,), bad=bad)
    got, st = read_all(p)
    assert [b.offset for b in got] == [w["offset"] for j, w in enumerate(want) if j not in bad]
    assert all(math.isfinite(b.lower_m) and b.lower_m > 0 for b in got)
    assert st.bad == 5
    allb = list(slx.read(p, keep_bad=True))
    assert len(allb) == 15 and [b.bad != "" for b in allb] == [j in bad for j in range(15)]
    assert allb[3].bad == "lower" and allb[9].bad == "depth" and allb[11].bad == "position"


def test_short_file_raises_value_error(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    for size in (0, 3, 9):
        p.write_bytes(bytes([2, 0, 1, 0, 0, 0, 0, 0, 0])[:size])
        with pytest.raises(ValueError):
            list(slx.read(p))
        assert slx.creation(p) is None


def test_partial_iteration_releases_the_file(tmp_path: Path) -> None:
    """Stopping early (close, or dropping the generator) releases the mmap and the handle: the file can be deleted
    on Windows straight after."""
    p = tmp_path / "a.sl3"
    synth_sl2.write(p, 20, fmt=3, channels=(0,))
    g = slx.read(p)
    next(g)
    g.close()
    p.unlink()
    synth_sl2.write(p, 20, fmt=3, channels=(0,))
    next(iter(slx.read(p)))
    p.unlink()
    assert not p.exists()


def test_sonarlog_accumulates_stats(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    bad = {2: {"lower": 0.0}}
    synth_sl2.write(p, 10, channels=(0,), bad=bad)
    log = slx.open_log(p)
    assert (log.kind, log.format, log.version) == ("SL2", 2, 1)
    assert len(list(log)) == 9 and len(list(log.frames(keep_bad=True))) == 10
    assert log.stats.bad == 2
    assert log.info().channels == {0: 9}


# ---- creation time ----
CREATED = 1694593572          # 2023-09-13 08:26:12 UTC (synthetic file here)


@pytest.mark.parametrize("fmt", [2, 3])
def test_creation_time_first_frame_per_channel(tmp_path: Path, fmt: int) -> None:
    """A v2 log's creation time sits in the first frame of each channel (+60 SL2 / +40 SL3); later frames hold a
    counter. creation() = (POSIX, time of that frame)."""
    p = tmp_path / f"a.sl{fmt}"
    want = synth_sl2.write(p, 20, fmt=fmt, channels=(0, 2), version=2, created=CREATED, t0_ms=654)
    check(list(slx.read(p, channel=None)), want)
    assert slx.creation(p) == (CREATED, 654)
    assert slx.creation(p, channel=2) == (CREATED, 654)
    later = [b.created for b in slx.read(p)][1:]
    assert later == [654 + 100 * r for r in range(1, 20)]          # a counter, not a date


@pytest.mark.parametrize("fmt", [2, 3])
def test_no_creation_time_on_v0_v1(tmp_path: Path, fmt: int) -> None:
    p = tmp_path / f"a.sl{fmt}"
    synth_sl2.write(p, 10, fmt=fmt, version=1)                       # -1 in the field
    assert slx.creation(p) is None
    synth_sl2.write(p, 10, fmt=fmt, version=1, created=99791)        # a counter there
    assert slx.creation(p) is None


def test_slg_format1_has_no_creation_time(tmp_path: Path) -> None:
    p = tmp_path / "a.slg"
    synth_slg.write(p, 5)
    assert slx.creation(p) is None


def test_creation_negative_control_sl3_read_at_sl2_offset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading +60 (the SL2 offset) on an SL3 gives a non-POSIX value, so the per-format offset matters."""
    p = tmp_path / "a.sl3"
    synth_sl2.write(p, 10, fmt=3, version=2, created=CREATED)
    assert slx.creation(p) == (CREATED, 0)
    monkeypatch.setitem(reader._CREATED_AT, 3, 60)
    assert slx.creation(p) is None


def test_decimate_keeps_peaks() -> None:
    s = bytes(100)[:50] + b"\xff" + bytes(49)
    d = slx.decimate(s, 10)
    assert len(d) == 10 and d[5] == 255 and sum(d) == 255
