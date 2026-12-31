"""Import lecture media into a private file library. Never pass client-supplied URLs to ffmpeg."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from .common import Problem, noop
from .mix import run

YOUTUBE = re.compile(r"[\w-]{11}", re.ASCII)
INPUTS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,aac,ogg,flac,aiff,avi,mpeg,mpegts,asf"
RESTRICT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", INPUTS]


def youtube_id(url):
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.port:
            return None
        if host == "youtu.be":
            code = parts.path.strip("/")
        elif host in ("www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com"):
            if parts.path == "/watch":
                code = parse_qs(parts.query).get("v", [""])[0]
            elif parts.path.startswith(("/live/", "/embed/", "/shorts/")):
                code = parts.path.split("/")[2]
            else:
                return None
        else:
            return None
        return code if YOUTUBE.fullmatch(code) else None
    except (ValueError, IndexError):
        return None


def youtube_url(code):
    if not YOUTUBE.fullmatch(code):
        raise Problem("Use a YouTube video link or a recording from your device.")
    return "https://www.youtube.com/watch?v=" + code


def probe(path):
    try:
        raw = subprocess.run(
            [
                "ffprobe",
                "-loglevel",
                "error",
                *RESTRICT,
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,pix_fmt,duration,channels,start_time:stream_disposition=attached_pic",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=45,
            check=True,
        )
        data = json.loads(raw.stdout)
        duration = float(data["format"]["duration"])
        streams = data["streams"]
        a = next(s for s in streams if s["codec_type"] == "audio")
        v = next(
            (
                s
                for s in streams
                if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
            ),
            None,
        )
        if not math.isfinite(duration) or duration < 0.05:
            raise ValueError
    except (subprocess.SubprocessError, ValueError, KeyError, OSError, StopIteration):
        raise Problem("Choose a video or audio recording with a readable sound track.") from None
    if duration > 36000:
        raise Problem("Scribe accepts recordings up to ten hours. Use a shorter file.")
    return {
        "duration": duration,
        "video": bool(v),
        "video_codec": v and v.get("codec_name"),
        "pixels": v and v.get("pix_fmt"),
        "audio_codec": a.get("codec_name"),
    }


def normalize(src, folder):
    dest = folder / "original.mp4"
    tmp = folder / "preparing.mp4"
    info = probe(src)
    video = info["video_codec"] == "h264" and info["pixels"] == "yuv420p"
    args = [*RESTRICT, "-i", str(src), "-map_metadata", "-1", "-map_chapters", "-1"]
    if info["video"]:
        args += ["-map", "0:V:0"]
        args += (
            ["-c:v", "copy"]
            if video
            else [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-pix_fmt",
                "yuv420p",
            ]
        )
    args += ["-map", "0:a:0"]
    args += ["-c:a", "copy"] if info["audio_codec"] == "aac" else ["-c:a", "aac", "-b:a", "192k"]
    run([*args, "-movflags", "+faststart", str(tmp)], timeout=7200)
    info = probe(tmp)
    tmp.replace(dest)
    return info


def download(code, folder, progress=noop):
    src = folder / "download.mp4"
    title = folder / "title.txt"
    if src.exists() and title.exists():
        return src, title.read_text().splitlines()[-1][:220]
    # Public, individually selected video only. Do not load accounts, browser cookies or user config.
    formats = [
        "bv[ext=mp4][vcodec^=avc1][protocol=https]+ba[ext=m4a]/b[ext=mp4][protocol=https]",
        "bv[protocol*=m3u8][vcodec^=avc1]+ba[protocol*=m3u8]/b[ext=mp4]",
    ]
    for fmt in formats:
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-playlist",
            "--no-cache-dir",
            "--no-warnings",
            "--no-simulate",
            "--newline",
            "--no-colors",
            "--part",
            "--progress-template",
            "download:progress:%(progress._percent_str)s",
            "--print-to-file",
            "after_move:%(title)s",
            str(title),
            "--concurrent-fragments",
            "4",
            "--retries",
            "2",
            "--fragment-retries",
            "2",
            "--socket-timeout",
            "20",
            "--match-filter",
            "!is_live",
            "--abort-on-unavailable-fragments",
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "-o",
            str(folder / "download.%(ext)s"),
            youtube_url(code),
        ]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
            try:
                for line in proc.stdout:
                    match = re.match(r"progress:\s*(\d+(?:\.\d+)?)%", line)
                    if match:
                        progress(min(1.0, float(match[1]) / 100))
                if not proc.wait() and src.is_file() and title.is_file():
                    return src, title.read_text().splitlines()[-1][:220]
            finally:
                if proc.poll() is None:
                    proc.terminate()
    raise Problem("This link could not be imported. Choose a recording you can access as a local file.")


def extract(path):
    target = path.parent / "speech.mp3"
    if target.is_file():
        return target
    temp = path.parent / "speech.tmp.mp3"
    run(
        [
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            "aresample=async=1:first_pts=0",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-b:a",
            "80k",
            str(temp),
        ],
        timeout=3600,
    )
    temp.replace(target)
    return target


def check_space(path, seconds):
    # Temporary stereo PCM, copied video and alternate AAC track.
    required = seconds * 208000 + path.stat().st_size + 200_000_000
    if shutil.disk_usage(path.parent).free < required:
        raise Problem(f"Free about {required / 1e9:.1f} GB to mix this lecture locally.")


def waveform(path):
    """A compact amplitude overview for the scrubber. Derive it locally from the original."""
    import numpy as np

    from .common import read, write

    dest = path.parent / "wave.json"
    if dest.exists():
        return read(dest)
    # Bucket first, then normalize for display, using at most 20 minutes of samples per read.
    audio = run(
        ["-i", str(path), "-map", "0:a:0", "-vn", "-ar", "2000", "-ac", "1", "-f", "s16le", "-"],
        timeout=900,
    )
    raw = np.frombuffer(audio, dtype="<i2")
    width = max(1, len(raw) // 2000)
    bins = raw[: len(raw) // width * width].reshape(-1, width)
    signal = np.concatenate(
        [np.mean(chunk.astype(np.float32) ** 2, axis=1) for chunk in np.array_split(bins, 50)]
    )
    peaks = (np.clip(signal / max(1, np.percentile(signal, 98)), 0, 1) ** 0.28 * 100).astype(int).tolist()
    write(dest, peaks)
    return peaks
