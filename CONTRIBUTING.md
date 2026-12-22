# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Ground rules

- **No sonar log files in the repo, ever.** Logs hold positions and some public samples carry no licence. Tests use
  synthetic logs written by `tests/synth_sl2.py` and `tests/synth_slg.py`. If a real log shows a bug, describe the
  bytes (offsets, values) in the issue, or extend the generator to reproduce it.
- **No code from other readers.** Format knowledge comes from public notes and from observing files; other readers
  are used only as optional test oracles (`tests/test_oracle.py`).
- Standard library only at runtime. Python 3.10 or newer. `examples/` may use numpy and matplotlib (the
  `examples` extra).
- The only binary files allowed are small PNGs in `docs/img/` with no text metadata, rendered from sample data
  whose licence allows it (credited in `NOTICE`). Pictures of tracks show metres from the start, never coordinates.
- New field or behaviour: say where the layout comes from (a published note, or what was observed on which kind of
  file) in the `slx/reader.py` docstring, and add a synthetic test. A test that checks a decoder should be shown to
  fail when the decoder is wrong (see the negative-control tests).

## Checks

```sh
python -m pip install pytest ruff mypy
python -m pytest -q
ruff check .
mypy
python tools/prepublish_check.py          # what would be published: no logs, emails, personal paths, positions
```

The optional oracle tests run when `sllib` and `sonarlight` are installed (`pip install sllib sonarlight`).

## Licence

By contributing you agree that your contribution is licensed under the Apache License 2.0 (see `LICENSE`).
