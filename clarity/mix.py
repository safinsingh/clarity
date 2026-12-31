"""Fit complete utterances to a sample clock. Do not move the video or retime the source."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from . import pace
from .common import Problem, noop, read
from .eleven import speak
from .prosody import Reading
from .style import PROFILES

RATE = pace.RATE
FRAME = RATE // 100
MAX_TEMPO = 1.075
STANDARD_MIN_TEMPO = 0.92
DIRECTED_MIN_TEMPO = 0.84
MIN_FILL = 0.64


def run(command, *, data=None, timeout=240):
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *command],
            input=data,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        raise Problem(
            "FFmpeg could not process this recording. Check the file and free disk space."
        ) from None
    return result.stdout


def samples(seconds):
    return round(seconds * RATE)


def levels(x):
    # One RMS value every ten milliseconds.
    if len(x) < FRAME:
        return np.zeros(0, dtype=np.float32)
    x = x[: len(x) // FRAME * FRAME]
    return np.sqrt(np.mean(np.square(x.reshape(len(x) // FRAME, -1), dtype=np.float32), axis=1))


def speech_level(x):
    envelope = levels(x)
    if not len(envelope):
        return 0.0
    signal = envelope[envelope > max(1e-5, np.percentile(envelope, 96) * 0.075)]
    return float(np.sqrt(np.mean(signal**2))) if signal.size else 0.0


def last_speech_frame(sound, aligned_end):
    """Ignore an isolated next-context onset *after* the last word.

    Some takes end in a few frames of the next sentence, well after the
    punctuation. Trimming solely by energy includes that syllable. Require
    both a real silence and word alignment before cutting anything.
    """
    gaps = np.flatnonzero(np.diff(sound) >= 17)
    if gaps.size and aligned_end is not None:
        i = int(gaps[-1])
        prior = int(sound[i])
        burst = int(sound[i + 1])
        if (
            sound[-1] - burst < 10
            and burst / 100 >= aligned_end + 0.13
            and abs((prior + 1) / 100 - aligned_end) <= 0.18
        ):
            return prior
    return int(sound[-1])


def decode(take, with_offset=False):
    raw = run(["-i", str(take), "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"])
    x = np.frombuffer(raw, dtype="<f4")
    e = levels(x)
    if not e.size:
        return None
    sound = np.flatnonzero(e > max(0.0006, float(np.percentile(e, 97)) * 0.018))
    if not sound.size or e.max() < 0.002:
        return None
    # Strip service padding only. Keep breath attacks and consonant tails.
    left = max(0, (int(sound[0]) - 3) * FRAME)
    info = read(take.with_suffix(".json"), {})
    align = info.get("alignment") or {}
    transcript = "".join(align.get("characters", []))
    times = align.get("character_end_times_seconds", [])
    if transcript.strip() != info.get("text", "").strip() or len(transcript) != len(times) or not times:
        return None
    if times[-1] > len(x) / RATE + 0.15 or times[-1] < 0.6 * len(x) / RATE:
        return None
    aligned_end = next(
        (times[i] for i in range(len(transcript) - 1, -1, -1) if transcript[i].isalnum()), None
    )
    right = min(len(x), (last_speech_frame(sound, aligned_end) + 7) * FRAME)
    # Preserve the phrasing inside a directed sentence, especially asides and contrasts.
    breaks = ".?!" if info.get("model") == "eleven_v4" else ".,?!—"
    punctuation = [samples(t) - left for char, t in zip(transcript, times) if char in breaks]
    if with_offset:
        return x[left:right], punctuation, left
    return x[left:right], punctuation


def space_beats(x, marks, room, profile_id, insertions=None):
    """Share a little spare time at real clause silences. Never cut into a phoneme."""
    slack = room - len(x)
    if slack < samples(0.20):
        return x, 0
    env = levels(x)
    threshold = max(0.00045, float(np.percentile(env, 95)) * 0.018)
    edges = np.diff(np.r_[False, env < threshold, False].astype(np.int8))
    gaps = []
    for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        mid = int((a + b) * FRAME // 2)
        if (
            7 <= b - a <= 60
            and samples(0.35) < mid < len(x) - samples(0.35)
            and any(abs(mark - mid) < samples(0.33) for mark in marks)
        ):
            gaps.append((mid, (b - a) * FRAME))
    if not gaps:
        return x, 0
    used = 0
    parts = []
    last = 0
    max_extra = {"wright": 0.22, "hug": 0.13, "fletcher": 0.16}[profile_id]
    for mid, width in gaps:
        count = min(int(slack * 0.68 / len(gaps)), samples(max_extra), samples(0.56) - width)
        if count < samples(0.035):
            continue
        left = x[last:mid].copy()
        fade = min(samples(0.003), len(left))
        left[-fade:] *= np.linspace(1, 0, fade)
        right = x[mid : mid + fade].copy() * np.linspace(0, 1, fade, dtype=np.float32)
        parts.extend((left, np.zeros(count, np.float32), right))
        last = mid + fade
        if insertions is not None:
            insertions.append((mid, count))
        used += count
    return np.concatenate(parts + [x[last:]]), used


def atempo(x, amount):
    raw = run(
        [
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-i",
            "-",
            "-af",
            f"atempo={amount:.6f}",
            "-f",
            "f32le",
            "-",
        ],
        data=x.astype("<f4").tobytes(),
    )
    return np.frombuffer(raw, dtype="<f4")


@dataclass
class Fit:
    audio: np.ndarray
    take: Path
    speed: float
    tempo: float
    space: float
    saved_samples: int | None = None

    def details(self):
        return {
            "spoken": round(len(self.audio) / RATE, 3),
            "speed": self.speed,
            "tempo": round(self.tempo, 4),
            "spacing": round(self.space, 3),
            "take": self.take.stem,
            **({"saved_samples": self.saved_samples} if self.saved_samples is not None else {}),
        }


def fit(folder, phrase, text, voice, profile_id, previous="", following="", check=noop):
    if isinstance(text, Reading):
        return fit_continuous(folder, phrase, text, voice, profile_id, check=check)
    room = samples(phrase.end) - samples(phrase.start)
    profile = PROFILES[profile_id]
    speed = profile.rate
    # Prefer natural delivery. One fresh performance can rescue a mismatch.
    for attempt in range(2):
        check()
        track = speak(folder, text, voice, profile_id, previous, following, speed)
        decoded = decode(track)
        if decoded is None:
            return None
        x, marks = decoded
        ratio = len(x) / room
        if not attempt and (ratio > 1.055 or ratio < 0.79):
            new_speed = round(min(1.055, max(0.84, speed * ratio * 1.015)), 2)
            if abs(new_speed - speed) >= 0.025 and 0.50 < ratio < 1.24:
                speed = new_speed
                continue
        x, added = space_beats(x, marks, room, profile_id)
        tempo = 1.0
        if len(x) > room:
            tempo = (len(x) + samples(0.028)) / room
            if tempo > MAX_TEMPO:
                return None
            x = atempo(x, tempo)
        if not MIN_FILL * room <= len(x) <= room or not np.isfinite(x).all():
            return None
        return Fit(x, track, speed, tempo, added / RATE)
    return None


def _long_pause(y):
    envelope = levels(y)
    quiet = envelope < max(0.00045, float(np.percentile(envelope, 95)) * 0.015)
    edges = np.diff(np.r_[False, quiet, False].astype(np.int8))
    return any(b - a > 112 for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def _directed_fit(folder, available, phrase, reading, voice, profile, check):
    """Match spoken density before resorting to a different performance or stretching speech."""
    room = samples(pace.target(phrase.original, reading.text, available / RATE))
    if available - room < max(samples(0.25), 0.03 * available):
        room = available

    def finish(track, y, added, **kwargs):
        # If the natural take needs slightly more time, give it video frames at a gentler rate.
        width = min(available, max(room, samples((len(y) / RATE + 0.03) / 1.055)))
        fit = _finish_directed(track, y, added, width, **kwargs)
        if fit:
            fit.saved_samples = available - width
        return fit

    performance = reading
    shorter = []
    for _ in range(2):
        check()
        track = speak(folder, performance, voice, profile)
        decoded = decode(track)
        if decoded is None:
            return None
        x, marks = decoded
        if len(x) < 0.55 * room or len(x) > 1.34 * available:
            return None
        y, added = space_beats(x, marks, room, profile)
        if len(y) + samples(0.028) > available * MAX_TEMPO:
            performance = reading.paced(1)
            continue
        if len(y) / STANDARD_MIN_TEMPO < room - samples(0.65):
            shorter.append((track, y, added))
            performance = reading.paced(-1)
            continue
        return finish(track, y, added)

    # V4 has no numeric speed control. Keep the more natural of the two
    # performances if a bounded pitch-preserving slowdown will fit it.
    # Leave a small margin rather than slowing every vowel to fill the window.
    for track, y, added in sorted(shorter, key=lambda item: len(item[1]), reverse=True):
        if len(y) / DIRECTED_MIN_TEMPO >= room - samples(0.65):
            result = finish(track, y, added, rescue=True)
            if result is not None:
                return result
    # Only a near miss can benefit from a single short breath at a real
    # sentence boundary. Never add silence after a question or split a clause.
    if shorter and room >= samples(8):
        remaining = room - max(len(y) for _, y, _ in shorter) / DIRECTED_MIN_TEMPO
        if samples(0.65) < remaining <= samples(1.25):
            phrased = reading.paced(-2).sentence_break()
            if phrased:
                check()
                track = speak(folder, phrased, voice, profile)
                decoded = decode(track)
                if decoded is not None:
                    x, marks = decoded
                    y, added = space_beats(x, marks, room, profile)
                    rescue = len(y) / STANDARD_MIN_TEMPO < room - samples(0.65)
                    result = finish(track, y, added, rescue=rescue)
                    if result is not None:
                        return result

    # Final attempt. Keep the speaker and script, strip every direction and
    # use the standard engine's speed control. No more provider calls after this.
    check()
    speed = 0.78 if shorter else 1.055
    track = speak(folder, reading.text, voice, profile, "", "", speed)
    decoded = decode(track)
    if decoded is None:
        return None
    x, marks = decoded
    if len(x) < 0.55 * room or len(x) > 1.34 * available:
        return None
    y, added = space_beats(x, marks, room, profile)
    return finish(track, y, added, speed=speed)


def _finish_directed(track, y, added, room, *, rescue=False, speed=1.0):
    slack = (room - len(y)) / RATE
    tempo = 1.0
    if slack < 0:
        tempo = (len(y) + samples(0.028)) / room
    elif slack > 0.30:
        target = max(room - samples(0.40 if rescue else 0.16), 1)
        floor = DIRECTED_MIN_TEMPO if rescue else STANDARD_MIN_TEMPO
        tempo = max(floor, round(len(y) / target, 4))
    if tempo > MAX_TEMPO:
        return None
    if tempo != 1:
        y = atempo(y, tempo)
    if not 0 <= room - len(y) <= samples(0.70) or len(y) < room * 0.86:
        return None
    if not np.isfinite(y).all() or _long_pause(y):
        return None
    return Fit(y, track, speed, tempo, added / RATE)


def fit_continuous(folder, phrase, text, voice, profile_id, previous="", following="", check=noop):
    """Fill a complete explanation without leaving a long synthetic wait at its end."""
    room = samples(phrase.end) - samples(phrase.start)
    if room <= 0:
        return None
    if isinstance(text, Reading):
        return _directed_fit(folder, room, phrase, text, voice, profile_id, check)
    speed = PROFILES[profile_id].rate
    tried = set()
    for attempt in range(3):
        if speed in tried:
            break
        tried.add(speed)
        check()
        track = speak(folder, text, voice, profile_id, previous, following, speed)
        decoded = decode(track)
        if decoded is None:
            return None
        x, marks = decoded
        ratio = len(x) / room
        if not (0.55 <= ratio <= 1.34):
            return None
        y, added = space_beats(x, marks, room, profile_id)
        slack = (room - len(y)) / RATE
        target = max(room - samples(0.16), 1)
        scale = len(y) / target
        # Re-record at a comfortable rate before attempting a small pitch-preserving fit.
        new_speed = round(min(1.065, max(0.78, speed * scale)), 2)
        if (
            (slack > 0.85 or ratio > 1.035)
            and new_speed not in tried
            and abs(speed - new_speed) >= 0.025
            and attempt < 2
        ):
            speed = new_speed
            continue
        tempo = 1.0
        if len(y) > room:
            tempo = (len(y) + samples(0.028)) / room
        elif slack > 0.30:
            tempo = max(STANDARD_MIN_TEMPO, round(scale, 4))
        if tempo > MAX_TEMPO:
            break
        if tempo != 1:
            y = atempo(y, tempo)
        if 0 <= room - len(y) <= samples(0.70) and len(y) >= room * 0.86 and np.isfinite(y).all():
            if _long_pause(y):
                # Neighbor context can leave a long wait or a stray onset of
                # the next line. Retry the same words in isolation, still
                # within the three-performance limit. Never splice the gap.
                if (previous or following) and attempt < 2:
                    previous = following = ""
                    tried.clear()
                    continue
                return None
            return Fit(y, track, speed, tempo, added / RATE)
        if new_speed in tried:
            break
        speed = new_speed
    return None


def restore(folder, phrase, spec, profile_id):
    """Rebuild an earlier approved performance locally, with the exact original timing."""
    track = folder / "takes" / (spec["take"] + ".mp3")
    decoded = decode(track) if track.is_file() else None
    if decoded is None:
        raise Problem("A saved take is missing. The previous mix is still available.")
    x, marks = decoded
    room = samples(phrase.end) - samples(phrase.start) - spec.get("saved_samples", 0)
    x, added = space_beats(x, marks, room, profile_id)
    tempo = 1.0
    if len(x) > room:
        tempo = (len(x) + samples(0.028)) / room
        x = atempo(x, tempo)
    elif DIRECTED_MIN_TEMPO <= spec.get("tempo", 1.0) < 1.0:
        tempo = spec["tempo"]
        if tempo < STANDARD_MIN_TEMPO and read(track.with_suffix(".json"), {}).get("model") != "eleven_v4":
            raise Problem("The saved timing is outside the limits for this voice model.")
        x = atempo(x, tempo)
    restored = Fit(x, track, spec["speed"], tempo, added / RATE, spec.get("saved_samples"))
    if not all(spec[k] == v for k, v in restored.details().items()):
        raise Problem("A saved take has changed. The previous mix is still available.")
    return restored


def preview_audio(clip):
    """Match perceived speech levels for voice comparisons without touching the saved take."""
    x = clip.audio
    level = speech_level(x)
    if not np.isfinite(x).all() or level < 0.001:
        raise Problem("This preview has no audible speech.")
    x = x * min(0.09 / level, 0.94 / float(np.max(np.abs(x))))
    fade = min(len(x) // 2, samples(0.006))
    x[:fade] *= np.linspace(0, 1, fade)
    x[-fade:] *= np.linspace(1, 0, fade)
    return run(
        [
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-i",
            "-",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            "-f",
            "mp3",
            "-",
        ],
        data=x.astype("<f4").tobytes(),
    )


def boundary(pcm, anchor, allowance, side):
    """Choose a quiet 12ms fade center within the neighboring word-free interval."""
    inner = samples(0.007)
    limit = max(inner, min(samples(0.14), samples(allowance * 0.46)))
    lo, hi = sorted((anchor + side * inner, anchor + side * limit))
    lo = max(0, lo - inner)
    hi = min(len(pcm), hi + inner)
    segment = pcm[lo:hi].astype(np.float32) / 32768
    if len(segment) < inner * 2:
        return anchor, 0
    power = np.mean(segment**2, axis=1)
    rolling = np.r_[0, np.cumsum(power, dtype=np.float64)]
    energies = (rolling[inner * 2 :] - rolling[: -inner * 2]) / (inner * 2)
    best = np.argmin(energies)
    return int(lo + best + inner), float(np.sqrt(max(0, energies[best])))


def replace(pcm, phrase, take, *, dry_run=False):
    a, b = samples(phrase.start), samples(phrase.end)
    if a < 0 or b > len(pcm) or b <= a or len(take.audio) + (take.saved_samples or 0) > b - a:
        return None
    reference = speech_level(pcm[a:b].astype(np.float32) / 32768.0)
    voice = speech_level(take.audio)
    if min(reference, voice) < 0.001:
        return None
    left, lp = boundary(pcm, a, phrase.before, -1)
    right, rp = boundary(pcm, b, phrase.after, 1)
    if max(lp, rp) > reference * 0.34:
        return None
    # Scaling uses active-speech power so additional quiet does not imply louder speech.
    gain = min(reference / voice, 0.95 / max(0.001, np.max(np.abs(take.audio))))
    if gain * voice < reference * 0.62:
        return None
    ramp = samples(0.006)
    lo = max(0, left - ramp)
    hi = min(len(pcm), right + ramp)
    stats = {
        "gain": round(float(gain), 4),
        "level": round(float(20 * np.log10(gain * voice / reference)), 3),
        "fade_start": round(lo / RATE, 4),
        "fade_end": round(hi / RATE, 4),
    }
    if dry_run:
        return stats
    bed = pcm[lo:hi].astype(np.float32)
    # Fade only around the quiet minima. A long linear fade all the way to the
    # ASR timestamp can leave a faint first syllable from the source.
    pre = min(2 * ramp, a - lo)
    post = min(2 * ramp, hi - b)
    bed[:pre] *= np.linspace(1, 0, pre, dtype=np.float32)[:, None]
    if post:
        bed[-post:] *= np.linspace(0, 1, post, dtype=np.float32)[:, None]
    bed[pre : len(bed) - post] = 0
    track = take.audio * gain * 32767.0
    track[:ramp] *= np.linspace(0, 1, ramp)
    track[-ramp:] *= np.linspace(1, 0, ramp)
    bed[a - lo : a - lo + len(track)] = track[:, None]
    pcm[lo:hi] = np.round(bed).clip(-32768, 32767).astype("<i2")
    return stats


def _close_gaps(pcm, clock):
    """Move PCM forward in bounded chunks, preserving the original pauses and fades."""
    offset = 0
    for i, (start, end) in enumerate(clock.cuts):
        if np.any(pcm[start:end]):
            raise Problem("Timing would cut audible speech. The previous mix is safe.")
        offset += end - start
        stop = clock.cuts[i + 1][0] if i + 1 < len(clock.cuts) else len(pcm)
        for left in range(end, stop, RATE * 10):
            right = min(left + RATE * 10, stop)
            pcm[left - offset : right - offset] = pcm[left:right].copy()


def render(source, destination, duration, rows, results, clips, progress=noop, review=None):
    """One muxed file per version, so seeking and speed changes need only one media clock."""
    with TemporaryDirectory(dir=destination.parent) as td:
        raw = Path(td) / "mix.pcm"
        run(
            [
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-vn",
                "-af",
                "aresample=async=1:first_pts=0",
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-f",
                "s16le",
                str(raw),
            ],
            timeout=1800,
        )
        pcm = np.memmap(raw, mode="r+", dtype="<i2").reshape(-1, 2)
        if review:
            # Spend on the final listening review only for viable voice transitions.
            clips = dict(clips)
            for n, clip in list(clips.items()):
                if replace(pcm, rows[n], clip, dry_run=True) is None:
                    results[n] = {"status": "protected", "reason": "boundary"}
                    del clips[n]
            review(clips)
        count = 0
        for n, clip in sorted(clips.items()):
            progress(0.2 + 0.5 * count / max(len(clips), 1))
            stats = replace(pcm, rows[n], clip)
            if stats is None:
                results[n] = {"status": "protected", "reason": "boundary"}
            else:
                results[n].update(status="changed", audio={**clip.details(), **stats})
                count += 1
        clock = pace.Clock(
            {"start": rows[n].start, "end": rows[n].end, **results[n]} for n in sorted(clips)
        )
        _close_gaps(pcm, clock)
        pcm.flush()
        del pcm
        if clock.removed:
            with raw.open("r+b") as f:
                f.truncate(raw.stat().st_size - 4 * clock.removed)
        progress(0.75)
        if count:
            temp = Path(td) / "track.mp4"
            run(
                [
                    "-i",
                    str(source),
                    "-ar",
                    str(RATE),
                    "-ac",
                    "2",
                    "-f",
                    "s16le",
                    "-i",
                    str(raw),
                    "-map",
                    "0:v:0?",
                    "-map",
                    "1:a:0",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    *clock.video_filter(Path(td)),
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    str(duration),
                    "-movflags",
                    "+faststart",
                    str(temp),
                ],
                timeout=3600,
            )
            progress(0.99)
            temp.replace(destination)
        return count
