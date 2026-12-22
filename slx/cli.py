"""Command line: python -m slx info|csv|gpx <file>."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import sys
from collections.abc import Iterable
from typing import TextIO
from xml.sax.saxutils import escape

from slx import __version__
from slx.reader import CHANNELS, PRIMARY, Frame, ReadStats, SonarLog, read

CSV_FIELDS = ("channel", "i", "frame", "t_ms", "offset", "lat", "lon", "depth_m", "lower_m", "upper_m", "keel_m",
              "speed_kn", "cog_deg", "temp_c", "freq", "flags", "bad")


def _num(v: float | int | str) -> str:
    if isinstance(v, float):
        return "" if math.isnan(v) else repr(v)
    return str(v)


def _channel(s: str) -> int | None:
    return None if s == "all" else int(s)


def cmd_info(log: SonarLog, out: TextIO, as_json: bool) -> None:
    st = ReadStats()
    per: dict[int, int] = {}
    t0 = t1 = None
    dmin, dmax = math.inf, -math.inf
    for f in read(log.path, channel=None if log.format in (2, 3) else PRIMARY, keep_bad=True, stats=st):
        per[f.channel] = per.get(f.channel, 0) + 1
        if f.channel == PRIMARY and not f.bad:
            t0 = f.t_ms if t0 is None else t0
            t1 = f.t_ms
            if f.depth_m > 0:
                dmin, dmax = min(dmin, f.depth_m), max(dmax, f.depth_m)
    created = log.creation()
    d = {"kind": log.kind, "format": log.format, "version": log.version,
         "bytes_per_sounding": log.bytes_per_sounding,
         "channels": {str(k): {"name": CHANNELS.get(k, "?"), "frames": v} for k, v in sorted(per.items())},
         "duration_s": None if t0 is None or t1 is None else (t1 - t0) / 1000,
         "depth_m": None if dmin > dmax else [round(dmin, 3), round(dmax, 3)],
         "created_posix": None if created is None else created[0], **st.as_dict()}
    if as_json:
        json.dump(d, out, indent=2)
        out.write("\n")
        return
    out.write(f"{log.kind} (format {log.format}, version {log.version})\n")
    for k, v in sorted(per.items()):
        out.write(f"  channel {k:>2} {CHANNELS.get(k, '?'):<20} {v} frames\n")
    if d["duration_s"] is not None:
        out.write(f"  primary duration {d['duration_s']:.1f} s\n")
    if d["depth_m"] is not None:
        out.write(f"  depth {dmin:.2f} - {dmax:.2f} m\n")
    if created is not None:
        when = dt.datetime.fromtimestamp(created[0], dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        out.write(f"  created {when} (clock of the unit; UTC or local not known)\n")
    out.write("  " + ", ".join(f"{k} {v}" for k, v in st.as_dict().items()) + "\n")


def cmd_csv(log: SonarLog, out: TextIO, channel: int | None, keep_bad: bool) -> None:
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_FIELDS)
    for f in log.frames(channel=channel, keep_bad=keep_bad):
        w.writerow([_num(getattr(f, k)) for k in CSV_FIELDS])


def track(frames: Iterable[Frame]) -> Iterable[Frame]:
    """Frames with a usable position, consecutive repeats of the same fix dropped."""
    last = None
    for f in frames:
        if f.bad or not (-90 <= f.lat <= 90 and -180 <= f.lon <= 180) or (f.lat == 0 and f.lon == 0):
            continue
        if last != (f.lat, f.lon):
            last = (f.lat, f.lon)
            yield f


def cmd_gpx(log: SonarLog, out: TextIO, with_time: bool) -> None:
    created = log.creation() if with_time else None
    if with_time and created is None:
        print("slx: no creation time in this log; writing the track without times", file=sys.stderr)
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<gpx version="1.1" creator="slx ' + __version__ + '" xmlns="http://www.topografix.com/GPX/1/1"'
              ' xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v2">\n'
              f"<trk><name>{escape(str(log.path))}</name><trkseg>\n")
    for f in track(log.frames()):
        t = ""
        if created is not None:
            ts = dt.datetime.fromtimestamp(created[0] + (f.t_ms - created[1]) / 1000, dt.timezone.utc)
            t = f"<time>{ts.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]}Z</time>"
        ext = f"<gpxtpx:depth>{f.depth_m:.3f}</gpxtpx:depth>"
        if not math.isnan(f.temp_c):
            ext = f"<gpxtpx:wtemp>{f.temp_c:.2f}</gpxtpx:wtemp>" + ext
        out.write(f'<trkpt lat="{f.lat:.7f}" lon="{f.lon:.7f}">{t}'
                  f"<extensions><gpxtpx:TrackPointExtension>{ext}</gpxtpx:TrackPointExtension></extensions>"
                  "</trkpt>\n")
    out.write("</trkseg></trk>\n</gpx>\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="slx", description="Read Navico sonar logs (SLG, SL2, SL3).")
    ap.add_argument("--version", action="version", version=f"slx {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info", help="summary: format, channels, duration, depth range, damage counts")
    p.add_argument("file")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("csv", help="one row per sounding")
    p.add_argument("file")
    p.add_argument("--channel", type=_channel, default=PRIMARY, help="channel number or 'all' (default 0)")
    p.add_argument("--keep-bad", action="store_true", help="include frames with unusable values")
    p.add_argument("-o", "--output")
    p = sub.add_parser("gpx", help="GPX track of the primary channel (depth in Garmin TrackPointExtension)")
    p.add_argument("file")
    p.add_argument("--time", action="store_true",
                   help="add times from the log's creation time (v2 logs; treated as UTC, which is not verified)")
    p.add_argument("-o", "--output")
    a = ap.parse_args(argv)
    try:
        log = SonarLog(a.file)
    except (OSError, ValueError) as e:
        print(f"slx: {e}", file=sys.stderr)
        return 2
    out = open(a.output, "w", encoding="utf-8", newline="") if getattr(a, "output", None) else sys.stdout
    try:
        if a.cmd == "info":
            cmd_info(log, out, a.json)
        elif a.cmd == "csv":
            cmd_csv(log, out, a.channel, a.keep_bad)
        else:
            cmd_gpx(log, out, a.time)
    finally:
        if out is not sys.stdout:
            out.close()
    return 0


__all__ = ["main", "track", "CSV_FIELDS"]
