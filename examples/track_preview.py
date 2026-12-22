"""Plot the track from `slx csv` output, coloured by depth, in metres from the start (no coordinates shown).

    python -m slx csv log.sl2 -o soundings.csv
    python examples/track_preview.py soundings.csv -o track.png

Positions are turned into east / north metres relative to the first sounding (a local flat-earth approximation,
fine over a few km), so the image does not reveal where the log was recorded. The PNG has no text metadata.
"""
from __future__ import annotations

import argparse
import csv
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

R = 6371008.8   # mean earth radius (m)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("csv")
    ap.add_argument("--title", default="track, coloured by depth")
    ap.add_argument("-o", "--output", default="track.png")
    a = ap.parse_args()

    pts = []
    with open(a.csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["bad"] or not r["depth_m"] or float(r["depth_m"]) <= 0:
                continue
            pts.append((float(r["lat"]), float(r["lon"]), float(r["depth_m"])))
    if not pts:
        raise SystemExit("no soundings with a depth")
    lat0, lon0 = pts[0][0], pts[0][1]
    k = math.cos(math.radians(lat0))
    east = [math.radians(lo - lon0) * R * k for _, lo, _ in pts]
    north = [math.radians(la - lat0) * R for la, _, _ in pts]
    depth = [d for _, _, d in pts]

    fig, ax = plt.subplots(figsize=(6, 5), dpi=100)
    sc = ax.scatter(east, north, c=depth, cmap="viridis_r", s=6)
    ax.plot(east[0], north[0], "k^", ms=7, label="start")
    fig.colorbar(sc, ax=ax, label="depth (m)")
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xlabel("east of start (m)")
    ax.set_ylabel("north of start (m)")
    ax.set_title(a.title)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    fig.savefig(a.output, metadata={"Software": None})
    print(f"{a.output}: {len(pts)} soundings, {min(depth):.2f}-{max(depth):.2f} m")


if __name__ == "__main__":
    main()
