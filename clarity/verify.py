"""Offline checks for completed mixes, including each encoded video packet and timestamp."""

from __future__ import annotations

import argparse
import hashlib
import itertools
from dataclasses import replace
from fractions import Fraction

from . import captions, editor, media, mix, pace, pronunciation, qualifications, scenes, windows
from .common import LIBRARY, read
from .phrases import phrases
from .style import PROFILES


def framehash(path):
    # With stream copy, framehash contains each compressed packet's timestamps,
    # duration, size and SHA-256, together with the stream time base.
    return mix.run(
        ["-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "framehash", "-hash", "sha256", "-"],
        timeout=1200,
    )


def video_identity(path):
    payload = framehash(path)
    return hashlib.sha256(payload).hexdigest(), sum(line.startswith(b"0,") for line in payload.splitlines())


def verify_paced_video(source, output, clock):
    def packets(file):
        for line in framehash(file).splitlines():
            if line.startswith(b"#tb 0: "):
                tick = float(Fraction(line.split()[-1].decode()))
            if line.startswith(b"0,"):
                _, dts, pts, _, size, digest = line.split(b",", 5)
                yield int(dts) * tick, int(pts) * tick, int(size), digest.strip(), tick

    for before, after in zip(packets(source), packets(output), strict=True):
        assert before[2:4] == after[2:4], "An encoded frame changed"
        for ts in (0, 1):
            assert abs(clock.media(before[ts]) - after[ts]) <= max(before[4], after[4]) + 1e-6, (
                "Frame timing mismatch"
            )


def verify(folder, version=None):
    source = folder / "original.mp4"
    meta = read(folder / "lecture.json")
    timeline = read(folder / "timeline.json")
    speech = read(folder / "scribe-v2.json")
    rows = phrases(speech, timeline["cuts"], timeline["views"], meta["duration"])
    identity = video_identity(source) if meta["video"] else None
    if identity:
        print(f"{identity[1]:,} packets · video and timestamp digest {identity[0][:16]}")
    checked = 0
    for summary in meta["versions"]:
        key = summary["id"]
        if version and key != version:
            continue
        manifest = read(folder / (key + ".json"))
        assert manifest["summary"] == summary, "Saved version differs from library index"
        data = manifest["rows"]
        track = folder / (key + ".mp4") if summary["changes"] else source
        track_info = media.probe(track)
        clock = pace.Clock(data)
        assert abs(track_info["duration"] - clock.media(meta["duration"])) <= 0.04, (
            "Media duration mismatch"
        )
        if identity and clock.points:
            verify_paced_video(source, track, clock)
        elif identity:
            assert video_identity(track) == identity, "Picture content or timing changed"
        edits = directed = 0
        last_fade = 0.0
        parts = windows.align(rows, data)
        originals = [windows.join(rows, a, b, i) for i, (a, b) in enumerate(parts)]
        for r, entry in zip(originals, data, strict=True):
            a_index, b_index = parts[r.id]
            expected = [c for record in timeline["rows"][a_index : b_index + 1] for c in record["cues"]]
            assert entry["cues"] == expected, "Original captions no longer match the audio"
            assert (r.id, r.start, r.end, r.original) == (
                entry["id"],
                entry["start"],
                entry["end"],
                entry["original"],
            )
            assert entry["status"] in ("kept", "changed", "protected")
            if entry["status"] != "changed":
                assert not entry.get("audio")
                continue
            if entry.get("interpreted"):
                r = replace(r, original=entry["interpreted"], heard=r.original)
            edits += 1
            assert not r.reason, f"Protected passage {r.id}"
            a = entry["audio"]
            info = read(folder / "takes" / (a["take"] + ".json"))
            assert info["text"] == pronunciation.spoken(
                entry["text"], pronunciation.recorded(folder, entry)
            )
            model = info.get("model", "eleven_multilingual_v2")
            assert a.get("model", "eleven_multilingual_v2") == model, "Mislabeled voice rendering"
            if model == "eleven_v4":
                directed += 1
                assert "".join(info["alignment"]["characters"]) == info["text"], "Cue leaked to captions"
                assert "[" not in info["text"] and "]" not in info["text"]
                assert a["speed"] == 1.0 and a["tempo"] >= mix.DIRECTED_MIN_TEMPO
            else:
                assert a["tempo"] >= mix.STANDARD_MIN_TEMPO
            profile = a.get("profile", summary["settings"]["profile"])
            if entry["reason"] == "scene":
                assert windows.allowed(rows, a_index, b_index), "Crossed a protected passage"
                assert not windows.fragment(originals, r.id), "Unfinished speech at a voice switch"
                assert not scenes.guard(r, entry["text"], "?" in entry["text"], profile)
                if summary.get("quality", 0) >= 4:
                    assert not qualifications.missing(r.original, entry["text"]), (
                        "Lost spoken qualification"
                    )
                assert -0.001 <= r.seconds - pace.saved(entry) - a["spoken"] <= 0.701

                assert not any(r.start < c["time"] < r.end for c in timeline["cuts"])
            else:
                assert not editor.validate(r, entry["text"], PROFILES[profile])
                assert not editor.final_guard(r, entry["text"])
            assert 0 < a["spoken"] <= r.seconds - pace.saved(entry) + 0.001 and a["tempo"] <= mix.MAX_TEMPO
            assert -4.2 <= a["level"] <= 0.1
            assert last_fade <= a["fade_start"] <= r.start and a["fade_end"] >= r.end, (
                f"Overlapping splice {r.id}"
            )
            last_fade = a["fade_end"]
            cues = entry.get("spokenCues", [])
            assert cues, f"Missing timed captions {r.id}"
            assert " ".join(c["text"] for c in cues) == entry["text"], f"Caption wording {r.id}"
            assert all(
                r.start - 0.001 <= c["start"] < c["end"] <= r.start + pace.source_span(entry) + 0.001
                for c in cues
            )
            assert all(c["end"] <= d["start"] + 0.001 for c, d in itertools.pairwise(cues))
        assert edits == summary["changes"]
        if summary["settings"].get("expressive"):
            assert directed == summary["directed"], "Incorrect count of directed readings"
        assert captions.webvtt(data).startswith("WEBVTT\n")
        changes = "1 change" if edits == 1 else f"{edits} changes"
        print(f"{key} · {changes} · {track_info['duration']:.3f}s · verified", flush=True)
        checked += 1
    if not checked:
        raise ValueError("No saved mix matches this selection.")
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lecture", help="Lecture ID from the local player URL")
    parser.add_argument("--version", help="Verify one saved mix only")
    options = parser.parse_args()
    if not __debug__:
        parser.error("Run with Python assertions enabled.")
    folder = LIBRARY / options.lecture
    if folder.parent != LIBRARY or not (folder / "lecture.json").is_file() or folder.is_symlink():
        parser.error("Choose a saved lecture ID.")
    verify(folder, options.version)


if __name__ == "__main__":
    main()
