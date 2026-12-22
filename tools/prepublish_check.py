"""Pre-publish check: fail if the tree (or, with --history, any commit) holds anything that must not be published.

    python tools/prepublish_check.py [ROOT]            check the files ROOT would publish; exit 1 on any finding
    python tools/prepublish_check.py --history [ROOT]  check every commit: its tree, author, committer, dates, message
    python tools/prepublish_check.py --self-test       plant each kind of finding and show it is caught

Content rules (files, and commit messages in --history):
  - sonar logs (.sl2 / .sl3 / .slg / .slx by name, or a header that reads as one), and any binary file, except
    PNG images under docs/img/ that are valid, under MAX_PNG bytes, and carry no text / EXIF / time chunks;
  - email addresses (in --history, commit metadata and trailers may use only ALLOWED_EMAILS);
  - positions inside the checked region (REGION) in any of these forms: decimal degrees, degrees and decimal
    minutes (or d m s) with hemisphere letters, or integers in 1e-7 degrees; a latitude and a longitude count as a
    pair when they are within PAIR_WINDOW lines of each other anywhere in the file;
  - file system paths: a drive-letter path (letter, colon, slash or backslash), a UNC path (two backslashes,
    host, share), a user profile;
  - denied words and place names (DENY, held base64-encoded so this file does not trip itself).
History rules: author / committer emails in ALLOWED_EMAILS, names not denied, every date at +0000, no session links.

Files: in a git work tree, the tracked files plus untracked ones not ignored (what `git add -A` would take);
otherwise (or with --all) every file under ROOT except .git and tool caches.
"""
from __future__ import annotations

import argparse
import base64
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SONAR_EXT = {".sl2", ".sl3", ".slg", ".slx"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".venv", "venv", "build", "dist"}
IMG_DIR = "docs/img/"
MAX_PNG = 300 * 1024
PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_OK_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"pHYs", b"tRNS", b"gAMA", b"sRGB", b"cHRM", b"bKGD"}
_AT = "@"
METRIXVIEW_EMAIL = "noreply" + _AT + "metrixview.net"
ALLOWED_EMAILS = {METRIXVIEW_EMAIL, "noreply" + _AT + "anthropic.com"}

# Denied words and place names (regexes), base64. Matched case-insensitively from a word start.
_DENY_B64 = (
    "a2F5YWstZGF0YS1wbGF0Zm9ybQ==", "U3RldmU=", "bWV0cml4Y2FyZQ==", "XC5lbnYoPyFcdyk=", "Qy1NQVA=", "a2F5YWs=",
    "QWRlbGFpZGU=", "TXlwb25nYQ==", "R2xlbmVsZw==", "QnJpZ2h0b24=", "V2VzdFxzK0xha2Vz",
    "KD86U3RcLj98U2FpbnQpXHMrVmluY2VudA==", "Sm9vbmRhbHVw", "U291dGhccytBdXN0cmFsaWE=")
DENY = tuple(base64.b64decode(s).decode() for s in _DENY_B64)
_DENY_RE = [re.compile(r"(?i)(?<!\w)" + s) for s in DENY]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PATHS = [
    ("drive-letter path", re.compile(r"(?<![\w])[A-Za-z]:[\\/]")),
    ("UNC path", re.compile(r"\\\\[A-Za-z0-9._$-]+\\[A-Za-z0-9._$-]+")),
    ("user profile path", re.compile(r"(?i)/(?:mnt/[a-z]/|[c]/)?users/[^/\s]+/|/home/[a-z_][\w-]*/")),
]
DEC = re.compile(r"(?<![\w.])-?\d{1,3}\.\d+")
INT7 = re.compile(r"(?<![\w.])-?\d{8,10}(?![\w.])")
DM = re.compile(r"(\d{1,3})\s*[°º]\s*(\d{1,2}(?:\.\d+)?)\s*['′]?\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"″])?\s*([NSEW])\b")
# The checked region: lat -45..-10, lon 110..155.
REGION_LAT, REGION_LON = (-45, -10), (110, 155)
# Synthetic generators' documented defaults (tests/synth_sl2.py, tests/synth_slg.py): open ocean, outside REGION.
ALLOWED_LATS, ALLOWED_LONS = {-0.5, -0.6}, {-25.0, -25.1}
PAIR_WINDOW = 5


def _in(v: float, box: tuple[int, int]) -> bool:
    return box[0] <= v <= box[1]


def _coords(lines: list[str]) -> Iterator[tuple[int, str, float]]:
    """(line, kind 'lat' / 'lon' / 'num', degrees) for every coordinate-like value."""
    for n, line in enumerate(lines, 1):
        for m in DM.finditer(line):
            deg = int(m.group(1)) + float(m.group(2)) / 60 + (float(m.group(3)) / 3600 if m.group(3) else 0)
            h = m.group(4)
            yield n, "lat" if h in "NS" else "lon", -deg if h in "SW" else deg
        text = DM.sub(" ", line)
        for m in DEC.finditer(text):
            yield n, "num", float(m.group())
        for m in INT7.finditer(text):
            yield n, "num", int(m.group()) / 1e7


def positions(lines: list[str]) -> Iterator[tuple[int, float, float]]:
    vals = list(_coords(lines))
    lats = [(n, v) for n, k, v in vals if k in ("lat", "num") and _in(v, REGION_LAT)]
    lons = [(n, v) for n, k, v in vals if k in ("lon", "num") and _in(v, REGION_LON)]
    seen = set()
    for n, la in lats:
        for m, lo in lons:
            if abs(m - n) < PAIR_WINDOW and not (la in ALLOWED_LATS and lo in ALLOWED_LONS) and (n, la) not in seen:
                seen.add((n, la))
                yield n, la, lo


def scan_text(where: str, text: str, emails_ok: set[str] | None = None) -> list[str]:
    found = []
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        for m in EMAIL.finditer(line):
            if not emails_ok or m.group().lower() not in emails_ok:
                found.append(f"{where}:{n}: email address {m.group()!r}")
        for name, rx in PATHS:
            if rx.search(line):
                found.append(f"{where}:{n}: {name}")
        for k, rx in enumerate(_DENY_RE):
            if rx.search(line):
                found.append(f"{where}:{n}: denied word #{k + 1}")
    for n, la, lo in positions(lines):
        found.append(f"{where}:{n}: position {la:.5f}, {lo:.5f} in the checked region")
    return found


def _png_problem(data: bytes) -> str | None:
    if not data.startswith(PNG_SIG):
        return "not a PNG"
    if len(data) > MAX_PNG:
        return f"PNG over {MAX_PNG} bytes"
    i = len(PNG_SIG)
    while i + 8 <= len(data):
        n, typ = struct.unpack(">I4s", data[i:i + 8])
        if typ not in PNG_OK_CHUNKS:
            return f"PNG chunk {typ.decode('latin-1')!r} (metadata)"
        i += 12 + n
        if typ == b"IEND":
            return None if i == len(data) else "data after the PNG end"
    return "PNG cut short"


def _looks_like_sonar(head: bytes) -> bool:
    if len(head) < 12:
        return False
    fmt, _ver, bs = struct.unpack_from("<HHH", head)
    if fmt in (2, 3):
        return struct.unpack_from("<I", head, 8)[0] == 8          # first frame's own offset
    return fmt == 1 and bs in (1200, 3200)


def scan_file(rel: str, data: bytes) -> list[str]:
    if Path(rel).suffix.lower() in SONAR_EXT or _looks_like_sonar(data[:16]):
        return [f"{rel}: sonar log file"]
    if rel.startswith(IMG_DIR) and rel.lower().endswith(".png"):
        bad = _png_problem(data)
        return [f"{rel}: {bad}"] if bad else []
    if b"\0" in data:
        return [f"{rel}: binary file"]
    return scan_text(rel, data.decode("utf-8", errors="replace"))


def _files(root: Path, all_files: bool) -> Iterator[Path]:
    if not all_files and (root / ".git").exists():
        out = _git(root, "ls-files", "-z", "-co", "--exclude-standard")
        for name in out.decode("utf-8").split("\0"):
            if name and (root / name).is_file():
                yield root / name
        return
    for p in sorted(root.rglob("*")):
        if p.is_file() and not SKIP_DIRS.intersection(p.relative_to(root).parts):
            yield p


def check(root: Path, all_files: bool = False) -> list[str]:
    found: list[str] = []
    for p in _files(root, all_files):
        found += scan_file(p.relative_to(root).as_posix(), p.read_bytes())
    return found


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True).stdout


def check_history(root: Path) -> list[str]:
    found: list[str] = []
    sep = "\x1f"
    fmt = sep.join(["%H", "%an", "%ae", "%ad", "%cn", "%ce", "%cd", "%B"]) + "\x1e"
    log = _git(root, "log", "--all", "--date=raw", f"--format={fmt}").decode("utf-8", errors="replace")
    blobs: dict[str, str] = {}
    for rec in log.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, an, ae, ad, cn, ce, cd, msg = rec.split(sep, 7)
        c = sha[:10]
        for who, name, email, date in (("author", an, ae, ad), ("committer", cn, ce, cd)):
            if email.lower() not in ALLOWED_EMAILS:
                found.append(f"commit {c}: {who} email {email!r} not allowed")
            found += [f"commit {c}: {who} name: {f.split(': ', 1)[1]}" for f in scan_text("x", name, ALLOWED_EMAILS)]
            if not date.endswith(" +0000"):
                found.append(f"commit {c}: {who} date {date!r} not at +0000")
        found += scan_text(f"commit {c} message", msg, ALLOWED_EMAILS)
        if re.search(r"(?i)claude-session|claude\.ai/code", msg):
            found.append(f"commit {c} message: session link")
        for line in _git(root, "ls-tree", "-r", "-z", sha).decode("utf-8").split("\0"):
            if line:
                meta, path = line.split("\t", 1)
                blobs.setdefault(meta.split()[2], path)
    for blob, path in blobs.items():
        found += [f"blob {blob[:10]} ({f})" for f in scan_file(path, _git(root, "cat-file", "blob", blob))]
    return found


# ---- negative controls ----

def _png(extra: bytes = b"") -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) + extra
            + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b""))


def _plants() -> dict[str, tuple[str, bytes]]:
    """One planted finding per rule: name -> (file, content). Literals are split so this file stays clean."""
    sl2 = struct.pack("<HHHBB", 2, 1, 3200, 0, 0) + struct.pack("<I", 8) + bytes(200)
    text_chunk = struct.pack(">I", 9) + b"tEXt" + b"Author\0xy" + b"\0\0\0\0"
    p = {
        "sonar by name": ("samples/log.sl2", b"text"),
        "sonar by header": ("data/blob.dat", sl2),
        "binary": ("img.bin", b"\x89PNG\0\0"),
        "png outside docs/img": ("pic.png", _png()),
        "png with tEXt": (IMG_DIR + "a.png", _png(text_chunk)),
        "png too big": (IMG_DIR + "b.png", _png(struct.pack(">I", MAX_PNG) + b"IDAT" + bytes(MAX_PNG) + bytes(4))),
        "email": ("notes.md", ("contact " + "someone" + "@" + "example.org\n").encode()),
        "decimal pair": ("notes.md", ("start at -34" + ".928, 13" + "8.601 today\n").encode()),
        "pair 4 lines apart": ("pos.py", ("LAT = -35" + ".01\n\n\n\nLON = 13" + "8.72\n").encode()),
        "east coast pair": ("notes.md", ("at -33" + ".86, 15" + "1.21\n").encode()),
        "west coast pair": ("notes.md", ("at -31" + ".95, 11" + "5.86\n").encode()),
        "deg-min position": ("notes.md", ("at 34" + "\u00b055.7'S 13" + "8\u00b036.1'E\n").encode()),
        "deg-min-sec position": ("notes.md", ("31\u00b0" + "57'0\"S, 115\u00b0" + "51'36\"E\n").encode()),
        "1e-7 integer pair": ("notes.md", ("lat=-34" + "9280000 lon=13" + "86010000\n").encode()),
        "drive path": ("notes.md", ("see D" + ":" + "\\" + "data" + "\\" + "x\n").encode()),
        "drive path slash": ("notes.md", ("see E" + ":/logs\n").encode()),
        "UNC path": ("notes.md", ("copy from " + "\\" * 2 + "host" + "\\" + "share" + "\\" + "x\n").encode()),
        "user profile path": ("notes.md", ("see /c/" + "Users/someone/x\n").encode()),
    }
    for k, s in enumerate(DENY):
        word = re.sub(r"\\s\+|\\s", " ", s).replace("(?:St\\.?|Saint)", "St").replace("(?!\\w)", "")
        word = word.replace("\\.", ".")
        p[f"denied #{k + 1}"] = ("notes.md", f"text {word} text\n".encode())
    return p


def _commit(repo: Path, msg: str, env: dict[str, str]) -> None:
    import os
    e = {**os.environ, "GIT_AUTHOR_NAME": "Metrixview", "GIT_AUTHOR_EMAIL": METRIXVIEW_EMAIL,
         "GIT_COMMITTER_NAME": "Metrixview", "GIT_COMMITTER_EMAIL": METRIXVIEW_EMAIL,
         "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000", **env}
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", msg],
                   check=True, capture_output=True, env=e)


def _history_plants() -> dict[str, tuple[dict[str, str], str, bool]]:
    """name -> (env overrides, message, plant a denied file then remove it in a later commit)."""
    return {
        "timezone +1030": ({"GIT_AUTHOR_DATE": "2026-01-01T00:00:00+1030"}, "x", False),
        "committer timezone": ({"GIT_COMMITTER_DATE": "2026-01-01T00:00:00-0500"}, "x", False),
        "personal author email": ({"GIT_AUTHOR_EMAIL": "someone" + "@" + "example.org"}, "x", False),
        "personal committer email": ({"GIT_COMMITTER_EMAIL": "someone" + "@" + "example.org"}, "x", False),
        "denied author name": ({"GIT_AUTHOR_NAME": base64.b64decode(_DENY_B64[1]).decode()}, "x", False),
        "email in message": ({}, "x\n\nBy: a <someone" + "@" + "example.org>", False),
        "session link": ({}, "x\n\nClaude-" + "Session: https://claude" + ".ai/code/s_1", False),
        "position in message": ({}, "start -34" + ".93 13" + "8.60", False),
        "file removed later": ({}, "x", True),
    }


def self_test(root: Path) -> int:
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "tree"
        shutil.copytree(root, base, ignore=shutil.ignore_patterns(*SKIP_DIRS))
        clean = check(base, all_files=True)
        print(f"copy of the tree: {'PASS' if not clean else 'FAIL'} ({len(clean)} findings) {clean[:3]}")
        ok &= not clean
        for name, (rel, content) in _plants().items():
            case = Path(tmp) / re.sub(r"\W", "_", name)
            shutil.copytree(base, case)
            (case / rel).parent.mkdir(parents=True, exist_ok=True)
            (case / rel).write_bytes(content)
            got = check(case, all_files=True)
            ok &= bool(got)
            print(f"planted {name:<24}: {'FAIL (caught)' if got else 'PASS (MISSED)'}  {got[0] if got else ''}")
        for name, (env, msg, removed) in _history_plants().items():
            repo = Path(tmp) / ("h_" + re.sub(r"\W", "_", name))
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / "a.txt").write_text("clean\n", encoding="utf-8")
            _commit(repo, "clean start", {})
            assert not check_history(repo)
            if removed:
                (repo / "notes.md").write_bytes(_plants()["decimal pair"][1])
                _commit(repo, "add", {})
                (repo / "notes.md").unlink()
                _commit(repo, "remove", {})
                assert not check(repo), "tree should be clean"
            else:
                _commit(repo, msg, env)
            got = check_history(repo)
            ok &= bool(got)
            print(f"history {name:<24}: {'FAIL (caught)' if got else 'PASS (MISSED)'}  {got[0] if got else ''}")
    print("self-test", "OK: every plant caught" if ok else "FAILED")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("root", nargs="?", type=Path, default=ROOT)
    ap.add_argument("--all", action="store_true", help="every file, not only what git would publish")
    ap.add_argument("--history", action="store_true", help="check every commit (tree and metadata)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test(a.root)
    found = check_history(a.root) if a.history else check(a.root, a.all)
    for f in found:
        print(f)
    print(f"prepublish check{' (history)' if a.history else ''}: {'FAIL' if found else 'PASS'} "
          f"({len(found)} findings)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
