#!/usr/bin/env python3
"""
Sort Teams recordings into per-session folders and name them "Video Lecture N".

Two daily sessions are held with different student groups:
    Session 1  ~12:30 PM IST   (06:5x-07:0x UTC in the filename)
    Session 2  ~3:00 PM IST    (09:3x UTC in the filename)

Files are bucketed by their IST start time, sorted oldest-first, and renamed
"Video Lecture <n> - <YYYY-MM-DD>.mp4" inside "Session 1 - 12 PM" /
"Session 2 - 3 PM".

Recordings shorter than --min-minutes (default 5) are treated as classes that
never took place: they are moved to "Not held" and left out of the numbering.
Nothing is ever deleted. Teams attendance data (who actually joined) is NOT
available - it needs an admin-consented Graph permission - so length is the
stand-in for "did this class happen".

Safe to re-run: already-organised files keep their folder, and everything is
renumbered from scratch so new downloads dropped in the root slot into place.

    python organize_recordings.py "C:/Users/You/Desktop/recordings"
    python organize_recordings.py <dir> --dry-run
    python organize_recordings.py <dir> --min-minutes 10
    python organize_recordings.py <dir> --keep-short      # disable the check
"""

import argparse
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

IST = timedelta(hours=5, minutes=30)
SPLIT_HOUR = 14  # IST: before 2 PM -> session 1, after -> session 2

SESSIONS = {1: "Session 1 - 12 PM", 2: "Session 2 - 3 PM"}
EMPTY_DIR = "Not held"
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3")

RAW = re.compile(r"(\d{8})_(\d{6})\s*UTC")          # ...-20261125_093012UTC-...
DONE = re.compile(r"Video Lecture \d+ - (\d{4}-\d{2}-\d{2})", re.I)


def classify(path: Path):
    """Return (session, date) for a recording, or None if it can't be placed."""
    m = DONE.search(path.name)
    if m:  # already organised: session comes from the folder it sits in
        for num, folder in SESSIONS.items():
            if path.parent.name == folder:
                return num, datetime.strptime(m.group(1), "%Y-%m-%d").date()

    m = RAW.search(path.name)
    if m:
        utc = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        ist = utc + IST
        return (1 if ist.hour < SPLIT_HOUR else 2), ist.date()

    return None


def duration_minutes(path: Path) -> float:
    """Length of a media file in minutes, or -1 if ffprobe can't read it."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=120)
        return float(out.stdout.strip()) / 60
    except (OSError, ValueError, subprocess.SubprocessError):
        return -1.0


def looks_empty(path: Path, min_minutes: float):
    """(True, reason) if this recording is too short to be a real class."""
    mins = duration_minutes(path)
    if mins < 0:
        return False, "unreadable - kept"
    if mins < min_minutes:
        return True, f"{mins:.1f} min - under {min_minutes:g} min"
    return False, f"{mins:.1f} min"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("root", help="Folder holding the recordings")
    p.add_argument("--dry-run", action="store_true", help="Show the plan, change nothing")
    p.add_argument("--min-minutes", type=float, default=5.0,
                   help="Recordings shorter than this are 'not held' (default: 5)")
    p.add_argument("--keep-short", action="store_true",
                   help="Skip the length check entirely")
    args = p.parse_args()

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")

    check = not args.keep_short
    if check and not shutil.which("ffprobe"):
        print("! ffprobe not found - skipping the length check.\n")
        check = False

    buckets, empties, skipped = {1: [], 2: []}, [], []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in VIDEO_EXTS:
            continue
        if f.parent.name == EMPTY_DIR:   # already set aside, leave it alone
            continue
        placed = classify(f)
        if not placed:
            skipped.append(f)
            continue
        session, day = placed
        if check:
            empty, note = looks_empty(f, args.min_minutes)
            print(f"  {f.name}: {note}")
            if empty:
                empties.append((day, f))
                continue
        buckets[session].append((day, f))

    moves = [(src, root / EMPTY_DIR / f"{day:%Y-%m-%d} - no class held{src.suffix.lower()}")
             for day, src in sorted(empties)]

    for session, items in buckets.items():
        items.sort(key=lambda t: (t[0], t[1].name))
        folder = root / SESSIONS[session]
        for n, (day, src) in enumerate(items, start=1):
            dest = folder / f"Video Lecture {n} - {day:%Y-%m-%d}{src.suffix.lower()}"
            if src != dest:
                moves.append((src, dest))

    print()
    if not moves:
        print("Nothing to do - everything is already named and sorted.")
    for src, dest in moves:
        print(f"{src.relative_to(root)}\n  -> {dest.relative_to(root)}")
        if args.dry_run:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            print("  !! skipped, target already exists")
            continue
        src.rename(dest)

    for f in skipped:
        print(f"?? Could not read a date from: {f.relative_to(root)}")

    if not args.dry_run:
        for folder in (*SESSIONS.values(), EMPTY_DIR):
            d = root / folder
            if d.is_dir():
                print(f"\n{folder}:")
                for f in sorted(d.iterdir()):
                    print(f"  {f.name}  ({f.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    main()
