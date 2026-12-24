# slx-reader

[![ci](https://github.com/Metrixview/slx-reader/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Metrixview/slx-reader/actions/workflows/ci.yml)

Read the sonar logs your fishfinder or chartplotter records, and turn them into data you can use.

![Echogram of the primary channel, rendered by examples/echogram.py](docs/img/echogram-primary.png)
<sub>Primary channel of `example_sl2_file.sl2` from [sonarlight](https://github.com/KennethTM/sonarlight) (MIT,
Copyright (c) 2023 Kenneth Thorø Martinsen), rendered by `examples/echogram.py`: the bright band is the bottom at
about 3.3 m, the blue line the unit's own depth reading, and the arcs above it are probably fish.</sub>

## Overview

**What the files are.** Lowrance, Simrad and B&G sonar units (all made by Navico) can record what the sonar sees to
an SD card. The recordings are `.slg` files on older units, `.sl2` and `.sl3` files on newer ones ("SLx" here).
They are the same logs that mapping services and log viewers take.

**What is inside.** A log is a long run of *pings*. Each ping carries the time, the water depth the unit measured,
the boat's position, speed, course and the water temperature, and the raw *echo samples*: how strongly sound came
back from each depth, from the surface down to the bottom of the range. Units with several transducers record
several *channels* side by side: the primary (traditional) sonar, downscan, sidescan, and on some units 3D.

**What slx-reader does.** It reads those files in Python with no dependencies beyond the standard library. It
tolerates damaged and cut-off logs (a card pulled out mid-write, a bad sector): it skips the bad bytes, keeps every
good ping, and tells you what it skipped. From the command line it gives a summary, a CSV of soundings, or a GPX
track; from Python you get every field of every ping.

**Why it exists.** It is your data. With it you can make your own depth maps of the waters you fish or paddle, check
a log against a chart, feed research and citizen-science projects, or build your own tools, without uploading your
logs anywhere or being tied to one vendor's software.

**What it does not do.** No sidescan mosaics, bottom-hardness or vegetation analysis, and no chart making (pair it
with a GIS for that). **Not for navigation:** values are decoded as the unit wrote them; nothing is corrected or
certified.

### How it fits

```
  sonar unit        SD card             slx-reader                    you
 ┌──────────┐     ┌─────────┐      ┌──────────────────┐      ┌────────────────────┐
 │ Lowrance │ ──> │ log.sl2 │ ──>  │ python -m slx ...│ ──>  │ CSV  -> GIS, sheet │
 │ Simrad   │     │ log.sl3 │      │   or  import slx │      │ GPX  -> map app    │
 │ B&G      │     │ log.slg │      │  (damage-tolerant│      │ frames -> your code│
 └──────────┘     └─────────┘      │   reader)        │      │ (depth maps,       │
                                   └──────────────────┘      │  echograms, ...)   │
                                                             └────────────────────┘
```

## Features

- **SLG** (format 1, older units), **SL2** (format 2) and **SL3** (format 3).
- Per ping: time, water depth, upper / lower range, keel depth, position (WGS 84 degrees), GPS speed, course over
  ground, water temperature, frequency, flags, and the raw echo samples.
- Channel map (primary, secondary, downscan, sidescan, 3D, debug channels).
- Damage tolerant: corrupt or cut-out bytes are skipped and resynchronised, a truncated last frame is dropped, and
  every skip is counted, never raised.
- Typed (`py.typed`), no dependencies, Python 3.10+.
- A small command line: summary, CSV of soundings, GPX track.

> **Not for navigation.** This is a data tool for analysis, mapping and research. Values are decoded as the unit wrote
> them; nothing is corrected or certified.

## Install

```sh
pip install slx-reader          # once published; until then: pip install .
```

## Command line

```sh
python -m slx info  log.sl2             # format, channels, duration, depth range, damage counts (--json)
python -m slx csv   log.sl2 -o out.csv  # one row per primary-channel sounding (--channel N|all, --keep-bad)
python -m slx gpx   log.sl2 -o out.gpx  # track of fresh fixes, depth as gpxtpx:depth (--time: see below)
```

The `slx` command is installed too (`slx info log.sl2`).

## API

```python
import slx

for f in slx.read("log.sl2"):                 # primary channel; frames with unusable values left out
    print(f.t_ms, f.depth_m, f.lat, f.lon, f.temp_c)

stats = slx.ReadStats()
downscan = list(slx.read("log.sl2", channel=2, stats=stats))
print(stats.resync, stats.skipped_bytes, stats.truncated)

log = slx.open_log("log.sl3")                  # header read; no file held open
print(log.kind, log.version, log.info().channels)   # e.g. SL3 2 {0: 4096, 2: 4096, 5: 4096}
every = list(log.frames(channel=None, keep_bad=True))
print(log.stats.bad)

slx.creation("log.sl2")   # (POSIX seconds, t_ms) on version 2 logs, else None
slx.decimate(f.samples, 256)                   # max-pool an echo to 256 values
```

`Frame` fields: `i` (ping number among kept frames of its channel), `t_ms` (ms since the log started), `depth_m`,
`lower_m` / `upper_m` (depth of the last / first echo sample), `keel_m`, `lat`, `lon`, `speed_kn`, `cog_deg`, `temp_c`
(NaN when the unit marks them invalid), `channel`, `frame` (the file's own frame index), `freq`, `flags`, `offset`,
`bad`, `created`, `samples`. See the docstring of `slx/reader.py` for the byte layouts.

## Pictures from your logs

`examples/` turns a log into pictures. They need numpy and matplotlib, which the core package does not:

```sh
pip install "slx-reader[examples]"
python examples/echogram.py log.sl2 --max-depth 10 -o primary.png          # primary channel
python examples/echogram.py log.sl2 --channel 2 --max-depth 10 -o down.png # downscan
python -m slx csv log.sl2 -o soundings.csv
python examples/track_preview.py soundings.csv -o track.png                # track coloured by depth
```

![Downscan echogram](docs/img/echogram-downscan.png)

![Track preview in metres from the start](docs/img/track-preview.png)

<sub>Both from the same sonarlight example file (MIT, Copyright (c) 2023 Kenneth Thorø Martinsen): the downscan
channel, and the track from `slx csv` drawn in metres east / north of the first sounding. The preview never shows
coordinates, so a picture of your own log does not give away where you were. The images in `docs/img/` are the
only binary files in this repo; no sonar log is included.</sub>

## Limits

- **Time of day:** only version 2 SL2 / SL3 logs record when they started (`creation`), and whether that is UTC or the
  unit's local clock is not known. `gpx --time` treats it as UTC. Older logs only have time since the start.
- **Position:** some units repeat the last fix on most pings and mark only fresh fixes (flag `FLAG_POSITION`). The GPX
  output drops repeats; the CSV keeps every ping.
- SLG: one layout family is mapped (block size 3200 seen); other layouts fall back to a search and are counted in
  `stats.size_scan`. No gain, frequency or sensitivity is recorded in SLG.
- 3D (channel 9) packets are returned raw; there is no sidescan mosaicking or bottom classification.
- Fields not listed in the format notes are left alone.

## Format notes and credits

The layouts come from public documentation and from observing files; no code from other projects is used.

- Herbert Oppmann, *Navico Sonar Log File Format* (2021): offsets, flag bits, channel and frequency tables.
- [python-sllib](https://github.com/opensounder/python-sllib) and [sonarlight](https://github.com/KennethTM/sonarlight)
  (both MIT): independent readers used as references and as optional test oracles (`tests/test_oracle.py` runs
  when they are installed). Neither is a dependency.

Where these sources differ (for example the SL2 frequency byte, or the order of the SL3 range fields), the choice made
here and why is noted in `slx/reader.py`.

## Trademarks

Lowrance, Simrad, B&G and Navico are trademarks of their respective owners and are used here only to describe the
file formats this software reads. This project is **not affiliated with, endorsed by or supported by** Navico,
Lowrance, Simrad or B&G.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Sonar log files never go in the repo: tests use synthetic logs.

## Licence

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).
