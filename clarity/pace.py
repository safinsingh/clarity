"""Keep lecture coordinates stable when a shorter reading needs fewer seconds of film."""

from __future__ import annotations

import os
import re
from bisect import bisect_right

from .common import Problem

RATE = 44100
MAX_SAVED = 0.20  # A frame may play at most 1.25 times as fast.
MAX_UNITS = 5.4  # Limit how fast a dense technical explanation can be delivered.


def load(text):
    """Approximate spoken length in English. A long technical word costs more than a filler."""
    parts = re.findall(r"[a-zA-Z]+(?:['’][a-zA-Z]+)?|\d+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text))
    units = 0.0
    for word in parts:
        if word.isdigit() or (
            word.isupper() and len(word) <= 5 and (len(word) <= 3 or not re.search("[AEIOU]", word))
        ):
            units += min(6, len(word))
        else:
            stem = re.sub(r"(?<=[^aeiouyl])e(?:s|d)?$", "", word.lower())
            syllables = max(1, len(re.findall("[aeiouy]+", stem)))
            units += 0.7 * syllables + 0.45
    return units


def target(original, reading, duration):
    """Estimate the listener's time budget at the local lecturer's pace, without chasing stumbles."""
    before, after = load(original), load(reading)
    if min(before, after) < 5 or duration < 3:
        return duration
    natural = max(duration * after / before, after / MAX_UNITS)
    return min(duration, max((1 - MAX_SAVED) * duration, natural))


def legacy_rate(row):
    """Older synchronized files already contain time-stretched narration."""
    audio = row.get("audio") or {}
    if row.get("status") != "changed" or not audio.get("spoken") or "saved_samples" in audio:
        return 1.0
    duration = row["end"] - row["start"]
    if duration < 3:
        return 1.0
    budget = target(row["original"], row["text"], duration)
    ratio = audio["spoken"] / budget
    return round(min(1 / (1 - MAX_SAVED), ratio), 3) if ratio > 1.03 else 1.0


def saved(row):
    return (row.get("audio") or {}).get("saved_samples", 0) / RATE


def source_span(row):
    """Length of the synthesized sound expressed on the original scrubber."""
    width = row["end"] - row["start"]
    return row["audio"]["spoken"] * width / (width - saved(row))


class Clock:
    """Piecewise linear mapping. Between edits the offset is constant, preserving every pause."""

    def __init__(self, rows):
        self.points = []
        self.cuts = []
        total = 0
        for row in rows:
            n = (row.get("audio") or {}).get("saved_samples", 0)
            if not n:
                continue
            a, b = row["start"], row["end"]
            if (
                row["status"] != "changed"
                or not isinstance(n, int)
                or not 0 < n <= round(RATE * (b - a) * MAX_SAVED) + 1
                or self.points
                and a < self.points[-1][0]
            ):
                raise Problem("Inconsistent timing in this mix.")
            self.points.append((a, a - total / RATE))
            total += n
            self.points.append((b, b - total / RATE))
            # Audio is already in place. Remove only the freshly vacated, silent tail.
            end = round(b * RATE)
            self.cuts.append((end - n, end))
        self.removed = total

    def media(self, t):
        i = bisect_right(self.points, (t, float("inf")))
        if not i:
            return t
        a, x = self.points[i - 1]
        if i % 2 == 0:
            return x + (t - a)
        b, y = self.points[i]
        return x + (t - a) * (y - x) / (b - a)

    def video_filter(self, directory):
        """Remap compressed packet timestamps, including B-frame decode order, without re-encoding."""
        if not self.points:
            return []

        # Use a balanced lookup to keep FFmpeg expression depth logarithmic even on a long lecture.
        def expression(symbol):
            def tree(lo, hi):
                if lo == hi:
                    return f"{self.points[lo - 1][0] - self.points[lo - 1][1]:.9f}" if lo else "0"
                mid = ((lo + hi) // 4) * 2
                a, x = self.points[mid]
                b, y = self.points[mid + 1]
                offset = f"{a - x:.9f}+({symbol}*TB-{a:.9f})*{1 - (y - x) / (b - a):.12f}"
                return (
                    f"if(lt({symbol}*TB,{a:.9f}),{tree(lo, mid)},"
                    f"if(lt({symbol}*TB,{b:.9f}),{offset},{tree(mid + 2, hi)}))"
                )

            return f"round({symbol}-({tree(0, len(self.points))})/TB)"

        rule = f"setts=pts='{expression('PTS')}':dts='{expression('DTS')}'"
        # Length limits apply to a single command argument on Linux and the command line on Windows.
        if len(rule) > (24000 if os.name == "nt" else 120000):
            path = directory / "timeline.txt"
            path.write_text(rule, encoding="ascii")
            return ["-/bsf:v", str(path)]
        return ["-bsf:v", rule]
