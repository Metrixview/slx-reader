"""Render an echogram (ping x depth) of one channel of a sonar log, with the unit's depth line on top.

    pip install "slx-reader[examples]"
    python examples/echogram.py log.sl2 -o echogram.png                 # primary channel
    python examples/echogram.py log.sl2 --channel 2 -o downscan.png     # downscan

Each ping's samples run from its upper to its lower range; they are resampled onto one depth grid so pings with
different ranges line up. The PNG is written in indexed colour without text metadata.
"""
from __future__ import annotations

import argparse
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import slx  # noqa: E402


def echogram(frames: list[slx.Frame], rows: int = 600, max_depth: float | None = None) -> tuple[np.ndarray, float]:
    """(rows x pings array of echo strength 0-255 on a common 0..bottom depth grid, bottom m). bottom = the deepest
    range, or max_depth if smaller."""
    bottom = max(f.lower_m for f in frames)
    if max_depth:
        bottom = min(bottom, max_depth)
    grid = np.linspace(0.0, bottom, rows)
    img = np.full((rows, len(frames)), np.nan)
    for k, f in enumerate(frames):
        s = np.frombuffer(f.samples, dtype=np.uint8)
        if not len(s) or f.lower_m <= f.upper_m:
            continue
        depth_of_sample = f.upper_m + (np.arange(len(s)) + 0.5) * (f.lower_m - f.upper_m) / len(s)
        inside = (grid >= f.upper_m) & (grid <= f.lower_m)
        img[inside, k] = np.interp(grid[inside], depth_of_sample, s)
    return img, bottom


def save_png(fig: plt.Figure, path: str, colours: int = 128) -> None:
    """Save as an indexed-colour PNG (a fraction of the size for noisy echograms) with no text metadata."""
    from PIL import Image  # Pillow comes with matplotlib

    fig.canvas.draw()
    rgba = np.asarray(fig.canvas.buffer_rgba())
    Image.fromarray(rgba[..., :3]).quantize(colours).save(path, optimize=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("file")
    ap.add_argument("--channel", type=int, default=slx.PRIMARY)
    ap.add_argument("--max-pings", type=int, default=1500, help="keep at most this many pings (evenly spaced)")
    ap.add_argument("--max-depth", type=float, default=None, help="crop the depth axis (m)")
    ap.add_argument("--title", default=None)
    ap.add_argument("-o", "--output", default="echogram.png")
    a = ap.parse_args()

    frames = list(slx.read(a.file, channel=a.channel))
    if not frames:
        raise SystemExit(f"no frames on channel {a.channel}")
    step = max(1, math.ceil(len(frames) / a.max_pings))
    frames = frames[::step]
    img, bottom = echogram(frames, max_depth=a.max_depth)
    t = np.array([(f.t_ms - frames[0].t_ms) / 1000 for f in frames])
    depth = np.array([f.depth_m if f.depth_m > 0 else np.nan for f in frames])

    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=100)
    ax.imshow(img, aspect="auto", cmap="inferno", vmin=0, vmax=255, interpolation="antialiased",
              extent=(float(t[0]), float(t[-1]), bottom, 0.0))
    ax.plot(t, depth, color="#4fc3f7", lw=1.0, label="unit's depth")
    ax.set_xlabel("time since start (s)")
    ax.set_ylabel("depth (m)")
    name = slx.CHANNELS.get(a.channel, f"channel {a.channel}")
    ax.set_title(a.title or f"{name} echogram")
    ax.legend(loc="lower right", fontsize=8)
    fig.tight_layout()
    save_png(fig, a.output)
    print(f"{a.output}: {len(frames)} pings, 0-{bottom:.1f} m")


if __name__ == "__main__":
    main()
