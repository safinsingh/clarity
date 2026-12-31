"""Find changes on a projected screen, tolerating small webcam and cursor movement."""

import subprocess
from collections import deque
from pathlib import Path

import numpy as np

from .common import Problem, noop, read, write

FPS = 5
W, H = 192, 108


def changes(stream, duration, progress=noop):
    found = []
    previous = None
    recent = deque(maxlen=FPS * 3)
    index = 0
    while raw := stream.read(W * H):
        if len(raw) != W * H:
            raise Problem("An incomplete video frame was decoded.")
        frame = np.frombuffer(raw, dtype=np.uint8).reshape(H, W).astype(np.int16)
        if previous is not None:
            # Count changed pixels and their spatial extent. A cursor in one tile
            # should not prevent a thought being voiced. A reveal across the page can.
            diff = np.abs(frame - previous)
            changed = diff > 28
            ratio = float(changed.mean())
            tiles = int((changed.reshape(9, 12, 16, 12).sum((1, 3)) >= 5).sum())
            background = sorted(recent)[len(recent) // 2] if recent else 0
            t = index / FPS
            if (ratio > max(0.006, background * 4.5) and tiles >= 5) or ratio > max(0.20, background * 2):
                if not found or t - found[-1]["time"] > 0.55:
                    found.append({"time": t, "end": t, "change": round(ratio, 4)})
                else:
                    found[-1]["end"] = t
                    found[-1]["change"] = max(found[-1]["change"], round(ratio, 4))
            recent.append(ratio)
        previous = frame
        index += 1
        if index % (30 * FPS) == 0:
            progress(min(1, index / FPS / duration))
    if not index:
        raise Problem("No video frames could be decoded.")
    return found


def scan(path: Path, duration, progress=noop):
    dest = path.parent / "slides-v1.json"
    if dest.exists():
        return read(dest)
    with subprocess.Popen(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-an",
            "-vf",
            f"fps={FPS},scale={W}:{H},format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            found = changes(proc.stdout, duration, progress)
        finally:
            proc.stdout.close()
        if proc.wait():
            raise Problem("Could not read slide transitions from the video.")
    write(dest, found)
    return found


def stills(path, slides, duration, progress=noop):
    """Cache only stable slide views. Rapid cuts still protect speech boundaries."""
    frames = path.parent / "frames"
    frames.mkdir(mode=0o700, exist_ok=True)
    windows = [{"time": 0.0, "end": 0.0}] + slides
    views = []
    for i, cut in enumerate(windows):
        stop = windows[i + 1]["time"] if i + 1 < len(windows) else duration
        remaining = stop - cut["end"]
        if remaining < 2.0 and len(windows) > 1:
            continue
        views.append((i, cut["time"], cut["end"] + min(2.0, remaining / 2), stop))
    # Dense camera footage should not lead to thousands of OCR requests.
    window = max(1, (len(views) + 159) // 160)
    views = views[::window]
    out = []
    for j, (i, t, capture, stop) in enumerate(views):
        filename = frames / f"{i}.jpg"
        if not filename.exists():
            temp = frames / f"{i}.tmp.jpg"
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-y",
                    "-ss",
                    str(capture),
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=min(1440\\,iw):-2",
                    "-q:v",
                    "3",
                    str(temp),
                ],
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
            if result.returncode or not temp.exists():
                continue
            temp.replace(filename)
        out.append({"id": i, "start": t, "stop": stop})
        progress((j + 1) / len(views))
    return out


def read_slides(path, views, progress=noop):
    import json
    import shutil

    from .common import DATA, ROOT

    cache = path.parent / "slide-text.json"
    if cache.exists():
        return read(cache)
    exe = DATA / "build" / "slides"
    src = ROOT / "scripts" / "slides.swift"
    if not views or not shutil.which("swiftc"):
        return {}
    exe.parent.mkdir(exist_ok=True, parents=True)
    try:
        if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
            subprocess.run(
                ["swiftc", "-module-cache-path", str(exe.parent / "modules"), str(src), "-o", str(exe)],
                check=True,
                capture_output=True,
                timeout=90,
            )
        result = {}
        for offset in range(0, len(views), 10):
            targets = views[offset : offset + 10]
            files = [str(path.parent / "frames" / f"{v['id']}.jpg") for v in targets]
            proc = subprocess.run(
                [str(exe), *files], capture_output=True, text=True, timeout=90, check=True
            )
            lines = proc.stdout.splitlines()
            if len(lines) != len(files):
                return result
            for view, line in zip(targets, lines):
                result[str(view["id"])] = json.loads(line)
            progress(min(1, (offset + len(files)) / len(views)))
        if any(result.values()):
            write(cache, result)
        return result
    except (subprocess.SubprocessError, OSError, ValueError):
        # Core ML can be unavailable in restricted environments.
        return {}
