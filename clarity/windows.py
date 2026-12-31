"""Build complete spoken thoughts from breath-sized transcript rows on a single slide."""

from __future__ import annotations

import itertools
import re
from dataclasses import replace

from .common import Problem
from .controls import included
from .interaction import INTERACTION
from .phrases import END

MIN_SECONDS = 5.0
MAX_SECONDS = 27.0
PAUSE = 0.95


def in_scope(row, settings):
    return (
        row.start >= settings.start
        and (not settings.stop or row.end <= settings.stop)
        and (not settings.ranges or included(row, settings.ranges))
    )


def permits(rows, i):
    r = rows[i]
    if r.reason not in ("", "fragment") or r.before < 0.055 or r.after < 0.055:
        return False
    if INTERACTION.search(r.original) or len(r.unclear) > 3 or r.seconds > MAX_SECONDS:
        return False
    if i and rows[i - 1].reason == "speaker" and r.before < 1.25:
        return False
    return not (i + 1 < len(rows) and rows[i + 1].reason == "speaker" and r.after < 1.25)


def joinable(a, b):
    return a.slide == b.slide and 0.055 <= b.before < PAUSE and 0 <= round(b.start - a.end, 4) < PAUSE


def allowed(rows, a, b):
    return (
        rows[b].end - rows[a].start <= MAX_SECONDS
        and all(permits(rows, i) for i in range(a, b + 1))
        and all(joinable(u, v) for u, v in itertools.pairwise(rows[a : b + 1]))
    )


def join(rows, a, b, index):
    if a == b:
        return replace(rows[a], id=index)
    if not allowed(rows, a, b):
        raise Problem("A saved passage no longer matches the slide and pause boundaries.")
    return replace(
        rows[a],
        id=index,
        end=rows[b].end,
        after=rows[b].after,
        reason="",
        original=" ".join(r.original for r in rows[a : b + 1]),
        unclear=tuple(w for r in rows[a : b + 1] for w in r.unclear),
    )


def align(rows, saved):
    """Map each version back to a lossless partition of the immutable word timeline."""
    n = 0
    out = []
    for i, item in enumerate(saved):
        a = n
        while n < len(rows) and rows[n].end < item["end"]:
            n += 1
        if n >= len(rows) or item["id"] != i:
            raise Problem("The saved transcript no longer matches the recording.")
        r = join(rows, a, n, i)
        if (r.start, r.end, r.original, r.slide) != (
            item["start"],
            item["end"],
            item["original"],
            item["slide"],
        ):
            raise Problem("The saved transcript no longer matches the recording.")
        out.append((a, n))
        n += 1
    if n != len(rows):
        raise Problem("The saved transcript is incomplete.")
    return out


def partition(rows, first, stop):
    """Prefer sentence ends and pauses. Spend short gaps freely inside a single thought."""
    scores = {stop: (0, [])}
    for a in range(stop - 1, first - 1, -1):
        best = (float("inf"), [])
        for b in range(a, stop):
            duration = round(rows[b].end - rows[a].start, 3)
            if duration > MAX_SECONDS:
                break
            r = rows[b]
            cost = 1.3 + ((duration - 18.0) / 9) ** 2
            if duration < MIN_SECONDS:
                cost += 4.0
            if b + 1 < stop:
                nxt = rows[b + 1]
                if not END.search(r.original):
                    cost += 4.2 if r.original.endswith((",", ":", ";")) else 7
                if r.original.lower().endswith(("right?", "okay?")):
                    cost += 0.35
                if not nxt.original[0].isupper():
                    cost += 1.3
                if re.match(
                    r"^(?:U[hHmM],? )?(?:but instead|how |now |then |next |the second )",
                    nxt.original,
                    re.IGNORECASE,
                ):
                    cost -= 1.4
                elif nxt.original.startswith(("And ", "So ")):
                    cost -= 0.35
                if re.match(
                    r"^(So )?(those |it |that['’]s |this |they |there could |to |but for example)",
                    nxt.original,
                    re.IGNORECASE,
                ):
                    cost += 0.95
                cost -= min(1.1, max(0.0, r.after - 0.15) * 1.8)
            total = cost + scores[b + 1][0]
            if total < best[0]:
                best = total, [(a, b)] + scores[b + 1][1]
        scores[a] = best
    return scores[first][1]


def same_selection(settings, a, b):
    return not settings.ranges or any(x <= a.start and b.end <= y for x, y in settings.ranges)


def layout(rows, settings, parent=None):
    """Outside a highlight, existing takes are indivisible. Never crop a prior sentence."""
    locked = {}
    if parent:
        for (a, b), old in zip(align(rows, parent["rows"]), parent["rows"], strict=True):
            if not any(start <= old["start"] and old["end"] <= end for start, end in settings.ranges):
                locked[a] = b

    def usable(i):
        return i not in locked and settings.by_scene and in_scope(rows[i], settings) and permits(rows, i)

    parts = []
    i = 0
    while i < len(rows):
        if not usable(i):
            b = locked.get(i, i)
            parts.append((i, b))
            i = b + 1
            continue
        a = i
        i += 1
        while (
            i < len(rows)
            and usable(i)
            and joinable(rows[i - 1], rows[i])
            and same_selection(settings, rows[i - 1], rows[i])
        ):
            i += 1
        parts.extend(partition(rows, a, i))
    return [join(rows, a, b, n) for n, (a, b) in enumerate(parts)], parts


def groups(rows, settings):
    """Return adjacent timing beats, with bounded model context and independent voice anchors."""
    group = []
    for i, r in enumerate(rows):
        wanted = in_scope(r, settings) and permits(rows, i) and not r.reason and r.seconds >= MIN_SECONDS
        if group and (
            not wanted
            or not joinable(group[-1], r)
            or not same_selection(settings, group[-1], r)
            or len(group) >= 7
            or r.end - group[0].start > 128
        ):
            yield group
            group = []
        if wanted:
            group.append(r)
    if group:
        yield group


def fragment(rows, i):
    """Never place a new voice across an unresolved grammatical boundary."""
    r = rows[i]

    def finishes(t):
        return END.search(t) and not t.endswith(("...", "…"))

    if not r.original[:1].isupper() or not finishes(r.original):
        return True
    # A cut-off acknowledgement of uncertainty can sound certain if the model
    # completes it. In particular keep unfinished answers to audience questions.
    if re.search(
        r"\b(?:don['’]t know|not sure|can['’]t tell)\b[^.!?]*(?:\.{3}|…)", r.original, re.IGNORECASE
    ):
        return True
    if i and r.before < PAUSE and not finishes(rows[i - 1].original):
        return True
    return bool(i + 1 < len(rows) and r.after < PAUSE and rows[i + 1].original[:1].islower())
