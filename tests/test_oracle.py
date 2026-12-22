"""Optional cross-check against independent readers (python-sllib, sonarlight) on SYNTHETIC logs.

Neither is a dependency: each test skips when its package is not installed. To run them:
    pip install sllib sonarlight
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

import slx
from slx.reader import FT
from tests import synth_sl2


@pytest.mark.parametrize("fmt,channels", [(2, (0, 2, 5)), (3, (0, 2, 5, 9))])
def test_matches_sllib(tmp_path: Path, fmt: int, channels: tuple[int, ...]) -> None:
    sllib = pytest.importorskip("sllib")
    p = tmp_path / f"a.sl{fmt}"
    synth_sl2.write(p, 30, fmt=fmt, channels=channels)
    ours = list(slx.read(p, channel=None))
    with open(p, "rb") as f:
        theirs = list(sllib.Reader(f))
    assert len(ours) == len(theirs) == 30 * len(channels)
    for b, s in zip(ours, theirs, strict=True):
        up, lo = (s.upper_limit, s.lower_limit) if fmt == 2 else (s.lower_limit, s.upper_limit)   # sllib SL3 names
        assert (b.channel, b.frame, b.t_ms) == (s.channel, s.frame_index, s.time1)
        assert b.depth_m == pytest.approx(s.water_depth * FT, abs=1e-9)
        assert abs(b.lat - s.latitude) <= 1e-7 and abs(b.lon - s.longitude) <= 1e-7
        assert b.upper_m == pytest.approx(up * FT, abs=1e-9) and b.lower_m == pytest.approx(lo * FT, abs=1e-9)
        assert bytes(b.samples) == bytes(s.packet)


@pytest.mark.parametrize("fmt", [2, 3])
def test_matches_sonarlight(tmp_path: Path, fmt: int) -> None:
    sonarlight = pytest.importorskip("sonarlight")
    p = tmp_path / f"a.sl{fmt}"
    synth_sl2.write(p, 30, fmt=fmt, channels=(0, 2))
    ours = list(slx.read(p, channel=None))
    df = sonarlight.Sonar(str(p), clean=False).df        # sonarlight leaves out the file's last frame
    assert len(df) >= len(ours) - 1
    for b, (_, r) in zip(ours, df.iterrows(), strict=False):
        assert b.channel == r.survey_type and b.t_ms == round(r.seconds * 1000)
        assert abs(b.depth_m - r.water_depth) < 1e-4 and abs(b.lower_m - r.max_range) < 1e-4
        assert abs(b.lat - r.latitude) <= 1e-7 and abs(b.lon - r.longitude) <= 1e-7
        assert b.freq == (int(r.frequency_type) & 0xFF) or math.isnan(r.frequency_type)
