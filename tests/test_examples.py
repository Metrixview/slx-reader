"""examples/ on a SYNTHETIC log (skips without numpy and matplotlib)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import synth_sl2

ROOT = Path(__file__).resolve().parent.parent


def test_echogram_and_track_preview(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("matplotlib")
    log, png, csv, track = (tmp_path / n for n in ("a.sl2", "e.png", "s.csv", "t.png"))
    synth_sl2.write(log, 60, channels=(0, 2))
    run = [sys.executable]
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.run([*run, str(ROOT / "examples" / "echogram.py"), str(log), "--channel", "2", "-o", str(png)],
                   check=True, cwd=ROOT, env=env)
    subprocess.run([*run, "-m", "slx", "csv", str(log), "-o", str(csv)], check=True, cwd=ROOT, env=env)
    subprocess.run([*run, str(ROOT / "examples" / "track_preview.py"), str(csv), "-o", str(track)], check=True, env=env,
                   cwd=ROOT)
    for p in (png, track):
        assert p.read_bytes().startswith(b"\x89PNG")
        assert b"tEXt" not in p.read_bytes()
