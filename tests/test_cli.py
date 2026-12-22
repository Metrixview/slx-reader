"""The command line on SYNTHETIC logs."""
from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from slx.cli import CSV_FIELDS, main
from tests import synth_sl2, synth_slg


def run(capsys: pytest.CaptureFixture[str], *args: str) -> str:
    assert main(list(args)) == 0
    return capsys.readouterr().out


def test_info_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.sl2"
    synth_sl2.write(p, 30, channels=(0, 2), version=2, created=1694593572)
    d = json.loads(run(capsys, "info", str(p), "--json"))
    assert d["kind"] == "SL2" and d["channels"] == {"0": {"name": "primary", "frames": 30},
                                                    "2": {"name": "downscan", "frames": 30}}
    assert d["duration_s"] == 2.9 and d["created_posix"] == 1694593572 and d["resync"] == 0


def test_info_text_slg(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.slg"
    synth_slg.write(p, 20)
    out = run(capsys, "info", str(p))
    assert out.startswith("SLG (format 1") and "20 frames" in out


def test_csv_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.sl3"
    want = synth_sl2.write(p, 12, fmt=3, channels=(0, 2))
    rows = list(csv.DictReader(io.StringIO(run(capsys, "csv", str(p)))))
    assert len(rows) == 12 and tuple(rows[0]) == CSV_FIELDS
    prim = [w for w in want if w["channel"] == 0]
    assert [float(r["depth_m"]) for r in rows] == [w["depth_m"] for w in prim]
    assert rows[0]["speed_kn"] == "" and float(rows[1]["speed_kn"]) == pytest.approx(2.5)
    allrows = list(csv.DictReader(io.StringIO(run(capsys, "csv", str(p), "--channel", "all"))))
    assert len(allrows) == 24


def test_gpx_track_drops_repeated_fixes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.sl2"
    out_file = tmp_path / "t.gpx"
    synth_sl2.write(p, 40, channels=(0,), fix_every=4)
    assert main(["gpx", str(p), "-o", str(out_file)]) == 0
    ns = {"g": "http://www.topografix.com/GPX/1/1"}
    pts = ET.parse(out_file).getroot().findall(".//g:trkpt", ns)
    assert len(pts) == 10                           # one per fresh fix
    assert float(pts[1].get("lat", "nan")) == pytest.approx(synth_sl2.DEFAULT_LAT + 4e-5, abs=2e-5)
    assert pts[0].find("g:time", ns) is None


def test_gpx_time_from_creation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.sl2"
    synth_sl2.write(p, 3, channels=(0,), version=2, created=1694593572)
    root = ET.fromstring(run(capsys, "gpx", str(p), "--time"))
    times = [t.text for t in root.iter("{http://www.topografix.com/GPX/1/1}time")]
    assert times == ["2023-09-13T08:26:12.000Z", "2023-09-13T08:26:12.100Z", "2023-09-13T08:26:12.200Z"]


def test_bad_file_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "x.bin"
    p.write_bytes(b"\x09\x00" + bytes(8))
    assert main(["info", str(p)]) == 2
    assert "format 9" in capsys.readouterr().err


def test_python_m_slx(tmp_path: Path) -> None:
    p = tmp_path / "a.sl2"
    synth_sl2.write(p, 5, channels=(0,))
    r = subprocess.run([sys.executable, "-m", "slx", "info", str(p)], capture_output=True, text=True, check=True)
    assert "SL2 (format 2" in r.stdout
