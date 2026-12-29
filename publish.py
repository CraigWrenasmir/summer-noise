#!/usr/bin/env python3
"""Publish finished songs to the CRT Sunshower page.

Looks through the music folder for any folder with "Final" in its name,
turns each song in it into an MP3 for streaming, and rebuilds tracks.json.
Then commits and pushes so the page picks up the change.

    python3 publish.py            scan, build, commit and push
    python3 publish.py --local    scan and build only (no git)

Needs only the Python that ships with macOS, plus ffmpeg.
"""

import argparse
import array
import colorsys
import datetime
import hashlib
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

SITE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get("SUMMER_NOISE_SOURCE", "~/Trash-Noise-Ambience")).expanduser()
ALBUM = "CRT Sunshower"
ARTIST = "Wrenasmir"

FINAL = re.compile(r"(?<![a-z])finals?(?![a-z])", re.I)
VERSION = re.compile(r"^(mix|master(ed)?|version|take|edit|v)\s*\d*", re.I)
MASTER = re.compile(r"^master(ed)?\b", re.I)
LOSSLESS = (".wav", ".aif", ".aiff", ".flac")
LOSSY = (".mp3", ".m4a")
SKIP_DIRS = {"env", "venv", "node_modules", "archive", "session", "stems", "__pycache__"}
PLAIN_FOLDERS = {"claude", "codex"}   # working folders, not shown as a label
SETTLE_SECONDS = 20          # leave files alone while they are still being written
PEAKS = 600                  # loudness points stored per song
STATE = SITE / ".publish-state.json"


def tool(name):
    for folder in ("/opt/homebrew/bin", "/usr/local/bin"):
        candidate = Path(folder) / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} was not found. Install it with: brew install ffmpeg")
    return found


def log(*parts):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(stamp, *parts, flush=True)


def natural(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "song"


def finished_cover(title):
    """A cover saved by hand in covers/, named after the song (covers/movement-i.jpg),
    is used in place of the drawn tile, whichever mix or master is on the page."""
    for ending in (".jpg", ".png"):
        name = f"covers/{slugify(title)}{ending}"
        if (SITE / name).exists():
            return name
    return None


# ---------------------------------------------------------------- finding songs

def find_songs():
    """One entry per song name in each Final folder. A WAV wins over an MP3 of the same name."""
    songs, waiting = [], False
    now = time.time()
    for root, dirs, files in os.walk(SOURCE):
        here = Path(root)
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".") and d.lower() not in SKIP_DIRS and (here / d) != SITE
        )
        if not FINAL.search(here.name):
            continue
        dirs[:] = []                      # songs sit directly in the Final folder
        by_stem = {}
        for name in files:
            path = here / name
            ext = path.suffix.lower()
            if name.startswith(".") or ext not in LOSSLESS + LOSSY:
                continue
            best = by_stem.get(path.stem)
            if best is None or (ext in LOSSLESS and best.suffix.lower() not in LOSSLESS):
                by_stem[path.stem] = path
        for stem, path in by_stem.items():
            info = path.stat()
            if info.st_size == 0 or now - info.st_mtime < SETTLE_SECONDS:
                waiting = True
                continue
            group = here.parent.name if here.parent != SOURCE else ""
            if group.lower() in PLAIN_FOLDERS:
                group = ""
            songs.append({
                "stem": stem,
                "path": path,
                "group": group,
                "signature": f"{path.relative_to(SOURCE)}|{info.st_size}|{info.st_mtime_ns}",
                "made": info.st_mtime,
            })
    return songs, waiting


def split_title(stem):
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+", stem) if p.strip()]
    if len(parts) > 1 and VERSION.match(parts[-1]):
        return " - ".join(parts[:-1]), parts[-1]
    return stem, ""


def masters_only(songs):
    """Once a song has a master, its earlier mixes come off the page."""
    mastered = {split_title(s["stem"])[0].lower() for s in songs
                if MASTER.match(split_title(s["stem"])[1])}
    return [s for s in songs
            if split_title(s["stem"])[0].lower() not in mastered
            or MASTER.match(split_title(s["stem"])[1])]


# ---------------------------------------------------------------- audio

def measure(path):
    """Duration in seconds and a loudness outline, read from the source file."""
    rate = 8000
    raw = subprocess.run(
        [tool("ffmpeg"), "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", str(rate), "-f", "s16le", "-"],
        check=True, capture_output=True).stdout
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    total = len(samples)
    if total == 0:
        raise ValueError("no audio in file")
    window = max(1, math.ceil(total / PEAKS))
    levels = []
    for start in range(0, total, window):
        chunk = samples[start:start + window]
        levels.append(math.sqrt(sum(s * s for s in chunk) / len(chunk)))
    top = max(levels) or 1.0
    return round(total / rate, 2), [round(255 * level / top) for level in levels]


def encode(song, title, version, target):
    path = song["path"]
    if path.suffix.lower() == ".mp3":
        shutil.copyfile(path, target)
        return
    shown = f"{title} ({version})" if version else title
    subprocess.run(
        [tool("ffmpeg"), "-v", "error", "-y", "-i", str(path), "-vn",
         "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "320k",
         "-id3v2_version", "3",
         "-metadata", f"title={shown}", "-metadata", f"artist={ARTIST}",
         "-metadata", f"album={ALBUM}", str(target)],
        check=True)


# ---------------------------------------------------------------- cover art

HYPER = [(255, 46, 147), (255, 122, 26), (255, 233, 74), (23, 224, 200),
         (25, 179, 255), (106, 44, 255)]


def write_png(path, pixels, size, scale):
    rows = bytearray()
    for y in range(size):
        line = bytearray()
        for x in range(size):
            line += bytes(pixels[y][x]) * scale
        rows += (b"\x00" + bytes(line)) * scale
    full = size * scale

    def block(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    Path(path).write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + block(b"IHDR", struct.pack(">IIBBBBB", full, full, 8, 2, 0, 0, 0))
        + block(b"IDAT", zlib.compress(bytes(rows), 9))
        + block(b"IEND", b""))


def draw_cover(seed_text, path, size=64, scale=8):
    """A small pixel picture: banded sky, a sun or moon, the city edge and the harbour."""
    rnd = random.Random(seed_text)
    start = rnd.randrange(len(HYPER))
    step = rnd.choice((1, 1, 2, -1))
    sky = [HYPER[(start + step * i) % len(HYPER)] for i in range(3)]
    night = rnd.random() < 0.45
    if night:
        sky = [(11, 6, 48), (52, 18, 128), sky[1]]
    horizon = int(size * rnd.uniform(0.56, 0.68))
    bayer = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
    bands = 7

    def mix(a, b, t):
        return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))

    def ramp(t):
        t = min(1.0, max(0.0, t))
        return mix(sky[0], sky[1], t * 2) if t < 0.5 else mix(sky[1], sky[2], t * 2 - 1)

    px = [[(0, 0, 0)] * size for _ in range(size)]
    for y in range(horizon):
        for x in range(size):
            b = y / horizon * (bands - 1)
            low = int(b)
            if b - low > (bayer[(x & 3) + (y & 3) * 4] + 0.5) / 16:
                low += 1
            px[y][x] = ramp(low / (bands - 1))

    # sun or moon
    cx, cy, r = rnd.randrange(14, size - 14), rnd.randrange(12, horizon - 8), rnd.randrange(6, 10)
    disc = (240, 246, 255) if night else rnd.choice([(255, 233, 74), (255, 255, 255), (255, 46, 147)])
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            if 0 <= y < horizon and 0 <= x < size and (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                if not (night and (x - cx - r // 2) ** 2 + (y - cy + 1) ** 2 <= (r - 1) ** 2):
                    px[y][x] = disc

    # city edge
    ink = (14, 6, 44) if night else mix(sky[0], (20, 8, 70), 0.78)
    x = 0
    while x < size:
        w, h = rnd.randrange(2, 7), rnd.randrange(1, 9)
        for yy in range(horizon - h, horizon):
            for xx in range(x, min(size, x + w)):
                px[yy][xx] = ink
                if night and rnd.random() < 0.14:
                    px[yy][xx] = rnd.choice(HYPER[:4])
        x += w
    tower = rnd.randrange(8, size - 12)
    for yy in range(horizon - 15, horizon):
        for xx in range(tower, tower + 4):
            px[yy][xx] = ink
    px[horizon - 16][tower + 1] = px[horizon - 16][tower + 2] = HYPER[2]

    # harbour: the sky again, upside down and darker, broken into dashes
    for y in range(horizon, size):
        depth = (y - horizon) / max(1, size - horizon)
        for x in range(size):
            base = mix(ramp(1 - depth * 0.9), (10, 4, 50) if night else (16, 60, 150), 0.35 + 0.4 * depth)
            if rnd.random() < 0.16:
                base = mix(base, sky[2] if night else disc, 0.7)
            px[y][x] = base

    # the noise: shifted rows and swapped colour blocks
    for _ in range(rnd.randrange(5, 10)):
        y0, h, dx = rnd.randrange(size), rnd.randrange(1, 5), rnd.randrange(-14, 15)
        for y in range(y0, min(size, y0 + h)):
            px[y] = px[y][-dx:] + px[y][:-dx] if dx else px[y]
    for _ in range(rnd.randrange(2, 5)):
        x0, y0 = rnd.randrange(size - 8), rnd.randrange(size - 4)
        w, h = rnd.randrange(6, 26), rnd.randrange(2, 7)
        turn = rnd.uniform(0.2, 0.8)
        for y in range(y0, min(size, y0 + h)):
            for x in range(x0, min(size, x0 + w)):
                hue, light, sat = colorsys.rgb_to_hls(*(c / 255 for c in px[y][x]))
                r_, g_, b_ = colorsys.hls_to_rgb((hue + turn) % 1, min(0.7, light + 0.15), 1.0)
                px[y][x] = (int(r_ * 255), int(g_ * 255), int(b_ * 255))
    write_png(path, px, size, scale)


# ---------------------------------------------------------------- build

def load_json(path, fallback):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return fallback


def build():
    songs, waiting = find_songs()
    songs = masters_only(songs)
    state = load_json(STATE, {})
    old_tracks = {t["id"]: t for t in load_json(SITE / "tracks.json", {}).get("tracks", [])}
    (SITE / "audio").mkdir(exist_ok=True)
    (SITE / "art").mkdir(exist_ok=True)

    tracks, new_state, notes, used_ids = [], {}, [], set()
    for song in sorted(songs, key=lambda s: natural(s["stem"])):
        title, version = split_title(song["stem"])
        track_id = slugify(song["stem"])
        while track_id in used_ids:
            track_id += "-2"
        used_ids.add(track_id)

        known = state.get(track_id)
        previous = old_tracks.get(track_id)
        if (known and previous and known.get("signature") == song["signature"]
                and (SITE / previous["file"]).exists() and (SITE / previous["art"]).exists()):
            previous.update(title=title, version=version, group=song["group"])
            wanted = finished_cover(title) or f"art/{track_id}.png"
            if previous["art"] != wanted:
                if wanted.startswith("art/"):
                    draw_cover(track_id, SITE / wanted)
                previous["art"] = wanted
            tracks.append(previous)
            new_state[track_id] = known
            continue

        try:
            duration, peaks = measure(song["path"])
            scratch = SITE / "audio" / f".{track_id}.part.mp3"
            encode(song, title, version, scratch)
        except (subprocess.CalledProcessError, ValueError) as problem:
            log(f"Could not read {song['path'].name}: {problem}")
            if previous:
                tracks.append(previous)
                if known:
                    new_state[track_id] = known
            continue
        digest = hashlib.sha1(scratch.read_bytes()).hexdigest()[:8]
        audio_file = f"audio/{track_id}-{digest}.mp3"
        scratch.replace(SITE / audio_file)
        art_file = finished_cover(title)
        if not art_file:
            art_file = f"art/{track_id}.png"
            draw_cover(track_id, SITE / art_file)

        added = (previous or {}).get("added") or datetime.datetime.fromtimestamp(
            song["made"]).astimezone().isoformat(timespec="seconds")
        tracks.append({
            "id": track_id, "title": title, "version": version, "group": song["group"],
            "file": audio_file, "art": art_file, "duration": duration,
            "added": added, "peaks": peaks,
        })
        new_state[track_id] = {"signature": song["signature"]}
        notes.append(("Update " if previous else "Add ") + song["stem"])
        log(notes[-1])

    for gone in sorted(set(old_tracks) - used_ids):
        notes.append("Remove " + (old_tracks[gone].get("title") or gone))
        log(notes[-1])

    keep = {t["file"] for t in tracks} | {t["art"] for t in tracks}
    for folder in ("audio", "art"):
        for leftover in (SITE / folder).iterdir():
            if f"{folder}/{leftover.name}" not in keep and leftover.name != ".gitkeep":
                leftover.unlink()

    listing = {"album": ALBUM, "artist": ARTIST, "tracks": tracks}
    before = load_json(SITE / "tracks.json", None)
    if before is None or {k: before.get(k) for k in listing} != listing:
        listing["updated"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        (SITE / "tracks.json").write_text(json.dumps(listing, separators=(",", ":")) + "\n")
    STATE.write_text(json.dumps(new_state, indent=1) + "\n")
    return notes, waiting


def git(*args, check=True):
    return subprocess.run(["git", "-C", str(SITE), *args], check=check,
                          capture_output=True, text=True)


def push(notes):
    # Only the generated files are committed here. Edits to the page itself
    # are left for you to commit when they are ready.
    git("add", "-A", "--", "tracks.json", "audio", "art", "covers")
    if git("diff", "--cached", "--quiet", check=False).returncode != 0:
        message = "; ".join(notes) if notes else "Update site"
        git("commit", "-m", message[:200])
    ahead = git("rev-list", "--count", "@{u}..HEAD", check=False)
    if ahead.returncode == 0 and ahead.stdout.strip() == "0":
        return
    git("pull", "--rebase", "--autostash", check=False)
    result = git("push", check=False)
    if result.returncode != 0:
        log("Push failed, will try again next time:", result.stderr.strip()[-300:])
    else:
        log("Pushed to GitHub.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--local", action="store_true", help="build only, no git")
    args = parser.parse_args()
    if not SOURCE.is_dir():
        sys.exit(f"Music folder not found: {SOURCE}")
    notes, waiting = build()
    if waiting:
        log("A song is still being written. It will be picked up on the next pass.")
    if not args.local:
        push(notes)


if __name__ == "__main__":
    main()
