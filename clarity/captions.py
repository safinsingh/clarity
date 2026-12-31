"""Subtitle cues follow source words or the final recorded take, including inserted beats."""

from __future__ import annotations

from itertools import pairwise

from . import pace, pronunciation
from .common import read, write
from .mix import RATE, decode, samples, space_beats
from .phrases import _groups, phrases


def pack(words, start, end, *, balance=False):
    """Make short readable captions. Never extend a cue beyond its thought."""
    cues = []
    held = []
    for i, word in enumerate(words):
        held.append(word)
        text = " ".join(w[0] for w in held)
        last = i + 1 == len(words)
        following = words[i + 1] if not last else ("", end, end)
        punct = text.rstrip().endswith((".", "?", "!", ",", ";", ":", "—"))
        # A long final clause can otherwise leave its last word flashing on its own.
        # Keep short endings together when the next line can carry all three words.
        tail = words[i + 1 :] if balance and len(words) - i == 4 and len(held) >= 4 else []
        split_early = (
            bool(tail)
            and tail[-1][2] - tail[0][1] <= 3.85
            and all(b[1] - a[2] <= 0.42 for a, b in pairwise(tail))
            and len(" ".join(w[0] for w in tail)) <= 64
            and (len(" ".join(w[0] for w in held + tail)) > 64 or tail[-1][2] - held[0][1] > 3.85)
        )
        if not (
            last
            or split_early
            or len(text) + len(following[0]) > 64
            or following[2] - held[0][1] > 3.85
            or following[1] - word[2] > 0.42
            or punct
            and (len(text) > 23 or len(held) >= 5)
        ):
            continue
        a = max(start, min(held[0][1], end))
        b = min(end, max(a + 0.11, word[2] + 0.14), max(a + 0.11, following[1]))
        if b > a + 0.001:
            cues.append({"text": text, "start": round(a, 3), "end": round(b, 3)})
        elif cues:
            cues[-1]["text"] += " " + text
        held = []
    return cues


def original_cues(data, cuts, duration, rows):
    words = [
        w
        for w in data["words"]
        if w.get("type") != "spacing"
        and w.get("text", "").strip()
        and w.get("start") is not None
        and w.get("end") is not None
        and w["start"] < duration
    ]
    for row, items in zip(rows, _groups(words, cuts), strict=True):
        words_in_row = [(w["text"].strip(), w["start"], w["end"]) for w in items]
        row["cues"] = pack(words_in_row, row["start"], row["end"])


def spoken_cues(folder, row, profile_id):
    spec = row["audio"]
    take = folder / "takes" / (spec["take"] + ".mp3")
    info = read(take.with_suffix(".json"))
    if not info or not take.is_file():
        return []
    decoded = decode(take, with_offset=True)
    if decoded is None:
        return []
    x, marks, trim = decoded
    insertions = []
    room = samples(row["end"]) - samples(row["start"])
    space_beats(x, marks, room - spec.get("saved_samples", 0), profile_id, insertions)
    align = info["alignment"]
    # Review and playback use lecture coordinates. Downloads use the actual media clock.
    span = pace.source_span(row)
    scale = span / spec["spoken"]
    end = min(row["end"], row["start"] + span)

    def translate(t):
        pos = max(0, samples(t) - trim)
        pos += sum(count for at, count in insertions if at <= pos)
        return min(end, row["start"] + scale * pos / (RATE * spec["tempo"]))

    raw = "".join(align["characters"])
    starts, ends = align["character_start_times_seconds"], align["character_end_times_seconds"]
    if len(raw) != len(starts) or len(raw) != len(ends):
        return []
    intervals = [
        (word, translate(starts[a]), translate(ends[b]))
        for word, a, b in pronunciation.intervals(
            row.get("text", raw), raw, pronunciation.recorded(folder, row)
        )
    ]
    return pack(intervals, row["start"], end, balance=True)


def add_mix_cues(folder, rows, profile_id):
    for row in rows:
        if row["status"] == "changed":
            row["spokenCues"] = spoken_cues(folder, row, row["audio"].get("profile", profile_id))


def refresh_versions(folder):
    timeline = read(folder / "timeline.json")
    meta = read(folder / "lecture.json")
    original_cues(read(folder / "scribe-v2.json"), timeline["cuts"], meta["duration"], timeline["rows"])
    write(folder / "timeline.json", timeline)
    from .windows import align

    source = phrases(read(folder / "scribe-v2.json"), timeline["cuts"], timeline["views"], meta["duration"])
    for version in meta["versions"]:
        path = folder / (version["id"] + ".json")
        data = read(path)
        for row, (a, b) in zip(data["rows"], align(source, data["rows"]), strict=True):
            row["cues"] = [c for r in timeline["rows"][a : b + 1] for c in r["cues"]]
        add_mix_cues(folder, data["rows"], version["settings"]["profile"])
        write(path, data)


def webvtt(rows):
    def timestamp(seconds):
        total = round(seconds * 1000)
        return (
            f"{total // 3600000:02d}:{total // 60000 % 60:02d}:{total // 1000 % 60:02d}.{total % 1000:03d}"
        )

    clock = pace.Clock(rows)
    lines = ["WEBVTT", ""]
    for row in rows:
        cues = row.get("spokenCues") if row["status"] == "changed" else row.get("cues")
        if not cues:
            cues = [{"start": row["start"], "end": row["end"], "text": row.get("text") or row["original"]}]
        for cue in cues:
            if cue["end"] <= cue["start"]:
                continue
            text = (
                cue["text"]
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\n", " ")
            )
            lines.extend(
                [
                    f"{timestamp(clock.media(cue['start']))} --> {timestamp(clock.media(cue['end']))}",
                    text,
                    "",
                ]
            )
    return "\n".join(lines)
