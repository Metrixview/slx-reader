"""slx: read Navico sonar logs (SLG, SL2, SL3) with the Python standard library only.

    import slx
    for f in slx.read("log.sl2"):            # primary channel, damaged parts skipped
        print(f.t_ms, f.depth_m, f.lat, f.lon)

See `slx.reader` for the format notes.
"""
from slx.reader import (
    CHANNELS,
    CREATED_RANGE,
    FLAG_ALTITUDE,
    FLAG_COURSE,
    FLAG_HEADING,
    FLAG_POSITION,
    FLAG_SPEED,
    FLAG_TEMP,
    FLAG_WATER_SPEED,
    FREQUENCIES,
    PRIMARY,
    Frame,
    LogInfo,
    ReadStats,
    SonarLog,
    creation,
    decimate,
    header_size,
    info,
    open_log,
    read,
)

__version__ = "0.1.0"

__all__ = [
    "CHANNELS", "CREATED_RANGE", "FLAG_ALTITUDE", "FLAG_COURSE", "FLAG_HEADING", "FLAG_POSITION", "FLAG_SPEED",
    "FLAG_TEMP", "FLAG_WATER_SPEED", "FREQUENCIES", "PRIMARY", "Frame", "LogInfo", "ReadStats", "SonarLog",
    "creation", "decimate", "header_size", "info", "open_log", "read", "__version__",
]
