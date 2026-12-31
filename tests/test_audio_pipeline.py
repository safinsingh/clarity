"""Offline tests exercise the real encoder and timing path with simple test signals."""

import shutil
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from conftest import timed

from clarity import audit, captions, controls, editor, media, mix, pace, pipeline, prosody, verify
from clarity.common import Problem, read, write

RATE = mix.RATE
ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg"
)


def tone(t=1, f=223):
    return (0.16 * np.sin(2 * np.pi * f * np.arange(mix.samples(t)) / RATE)).astype(np.float32)


def silence(t):
    return np.zeros(mix.samples(t), np.float32)


def test_beats_on_existing_silence_only():
    raw = np.concatenate([tone(1.5), silence(0.12), tone(1.5)])
    assert mix.space_beats(raw, [], len(raw) + RATE, "wright")[1] == 0
    assert mix.space_beats(raw, [RATE], len(raw) + 100, "wright")[1] == 0
    lengths = []
    for profile in ["wright", "hug", "fletcher"]:
        events = []
        result, padding = mix.space_beats(raw, [mix.samples(1.56)], len(raw) + RATE, profile, events)
        assert len(result) == len(raw) + padding and events[0][1] == padding
        assert np.array_equal(result[:RATE], raw[:RATE])
        assert np.array_equal(result[-RATE:], raw[-RATE:])
        lengths.append(padding)
    assert lengths[0] > lengths[2] > lengths[1] > 0


def test_silent_boundary_only_and_level_matching(thought):
    r = replace(thought, start=1.0, end=4.0)
    signal = np.concatenate([silence(1), tone(3), silence(1)])
    pcm = np.repeat((signal * 32767).astype("<i2")[:, None], 2, axis=1)
    before = pcm.copy()
    take = mix.Fit(tone(2.5, 309) / 3, Path("key.mp3"), 1.0, 1.0, 0.0)
    info = mix.replace(pcm, r, take)
    assert abs(info["level"]) < 0.01 and 2.9 < info["gain"] < 3.1
    assert np.array_equal(pcm[:RATE], before[:RATE])
    assert np.array_equal(pcm[4 * RATE :], before[4 * RATE :])
    assert not np.any(pcm[mix.samples(3.6) : 4 * RATE])
    assert not np.array_equal(pcm[RATE : 3 * RATE], before[RATE : 3 * RATE])
    full = np.repeat((tone(5) * 32767).astype("<i2")[:, None], 2, axis=1)
    assert mix.replace(full, r, take) is None
    assert mix.replace(before, r, replace(take, audio=tone(4))) is None
    assert mix.replace(before, r, replace(take, audio=silence(2))) is None


def test_too_long_or_too_short_falls_back(thought, tmp_path, monkeypatch):
    monkeypatch.setattr(mix, "speak", lambda *a: Path("a.mp3"))
    for length in (2, 12):
        monkeypatch.setattr(mix, "decode", lambda *a, t=length: (tone(t), []))
        assert mix.fit(tmp_path, thought, "An alternative", "river", "wright") is None


def test_slide_conflict_and_broken_neighbors(thought):
    r = replace(thought, original="We can use the ROC interface here.")
    assert audit.context_guard([r], 0, {"0": ["Tightly-coupled accelerator with RoCC"]}) == "unclear"
    assert audit.context_guard([r], 0, {"0": ["ROC interface"]}) == ""
    previous = replace(r, original="What we still need is the--")
    assert audit.context_guard([previous, replace(r, id=1)], 1, {}) == "fragment"


def test_final_veto_discards_audio_and_cannot_change_an_unrelated_phrase(tmp_path, thought, monkeypatch):
    monkeypatch.setattr(
        audit,
        "complete",
        lambda *a, **kw: {
            "decisions": [{"id": 0, "decision": "delivery"}, {"id": 20, "decision": "unclear"}]
        },
    )
    results = {0: {"status": "approved", "text": "The cache lets us avoid that wait."}}
    clips = {0: "unreleased"}
    pipeline.audit_takes(tmp_path, pipeline.Settings(), [thought], {}, results, clips)
    assert results == {0: {"status": "protected", "reason": "delivery"}} and clips == {}


def make_source(folder):
    folder.mkdir()
    audio = np.concatenate([silence(1), tone(6.48), silence(1.52), tone(5.98), silence(1.02)])
    wav = folder / "source.wav"
    with wave.open(str(wav), "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", ""))
        f.writeframes((audio * 32767).astype("<i2").tobytes())
    mix.run(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:size=176x98:rate=10:duration=16",
            "-i",
            str(wav),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(folder / "original.mp4"),
        ]
    )
    pipeline.register(folder, "A short test")
    words = timed("We can use the cache to avoid waiting for the next memory read.", 1.0)
    words += timed("We need to wait for that read to complete before we continue.", 9.0)
    write(folder / "scribe-v2.json", {"words": words})
    write(folder / "slide-text.json", {"0": ["A short test"]})


def record_tone(folder, text, *args, **kwargs):
    # A controlled replacement tone with the same metadata shape as a provider take.
    assert isinstance(text, prosody.Reading)
    text = text.text
    first = "cache" in text
    t = 5.95 if "C P U" in text else (5.2 if first else 5.4)
    path = folder / "takes" / ("first.mp3" if first else "second.mp3")
    path.parent.mkdir(exist_ok=True)
    raw = np.concatenate([tone(2.4, 410), silence(0.15), tone(t - 2.55, 410)])
    mix.run(
        ["-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-c:a", "libmp3lame", str(path)],
        data=raw.tobytes(),
    )
    marks = np.linspace(0, t, len(text) + 1)
    alignment = {
        "characters": list(text),
        "character_start_times_seconds": marks[:-1].tolist(),
        "character_end_times_seconds": marks[1:].tolist(),
    }
    write(path.with_suffix(".json"), {"alignment": alignment, "text": text, "model": "eleven_v4"})
    return path


def review_fixture(folder, model, instructions, data, *args, **kwargs):
    if isinstance(data, list):
        return {"terms": [{"token": r["token"], "mode": "letters", "sound": ""} for r in data]}
    if "speech" in data:
        return {"changes": []}
    return {"lines": [{"id": x["id"], "turns": [], "stress": []} for x in data["lines"]]}


def video_hash(path):
    return mix.run(["-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "hash", "-hash", "sha256", "-"])


@ffmpeg
def test_real_media_saved_mix_selection_and_restore(tmp_path, monkeypatch):
    folder = tmp_path / "recording"
    make_source(folder)
    # Mock only remote decisions and recordings. Audio trimming, timing, captions,
    # rendering, de-duplication and restoring the previous mix are the production code.
    monkeypatch.setattr(mix, "speak", record_tone)
    monkeypatch.setattr(prosody.models, "complete", review_fixture)
    first = {
        "status": "approved",
        "reason": "syntax",
        "text": "Using the cache, we can avoid waiting for the next memory read.",
    }
    second = {
        "status": "approved",
        "reason": "syntax",
        "text": "Before we continue, we need to wait for that read to complete.",
    }
    monkeypatch.setattr(editor, "edit_batch", lambda *a, **kw: {0: first.copy()})
    monkeypatch.setattr(audit, "review", lambda *a, **kw: {})
    original = folder / "original.mp4"
    base = pipeline.process(folder, pipeline.Settings())
    old = read(folder / f"{base}.json")
    assert old["summary"]["changes"] == 1
    assert old["rows"][0]["spokenCues"]
    assert old["rows"][1]["status"] == "kept"
    monkeypatch.setattr(controls, "controlled", lambda *a, **kw: {1: second.copy()})
    monkeypatch.setattr(
        controls,
        "notes",
        lambda *a: [{"start": 9, "end": 15, "status": "clear", "heading": "Wait for the read"}],
    )
    chosen = pipeline.Settings(profile="hug", parent=base, ranges=[(9, 15)])
    child = pipeline.process(folder, chosen)
    saved = read(folder / f"{child}.json")
    assert saved["summary"]["changes"] == 2 and saved["summary"]["rangeChanges"] == 1
    assert saved["rows"][0] == old["rows"][0]
    assert saved["rows"][1]["audio"]["profile"] == "hug"
    assert saved["notes"][0]["start"] == 9
    assert read(folder / f"{base}.json") == old
    assert video_hash(original) == video_hash(folder / f"{base}.mp4") == video_hash(folder / f"{child}.mp4")
    assert abs(media.probe(folder / f"{child}.mp4")["duration"] - 16) < 0.03
    for r in saved["rows"]:
        assert r["start"] <= r["spokenCues"][0]["start"] < r["spokenCues"][-1]["end"] <= r["end"]
    vtt = captions.webvtt(saved["rows"])
    assert "Using the cache," in vtt and "Before we continue," in vtt
    pipeline.activate(folder, base)
    assert read(folder / "lecture.json")["current"] == base
    monkeypatch.setattr(
        pipeline, "prepare", lambda *a: pytest.fail("cached mix should not repeat paid work")
    )
    assert pipeline.process(folder, chosen) == child
    assert len(read(folder / "lecture.json")["versions"]) == 2


@ffmpeg
def test_audio_only_import(tmp_path):
    source = tmp_path / "test.mp3"
    mix.run(
        ["-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-c:a", "libmp3lame", str(source)],
        data=tone().tobytes(),
    )
    info = media.normalize(source, tmp_path)
    assert info["audio_codec"] == "aac" and not info["video"]
    assert media.waveform(tmp_path / "original.mp4")
    with pytest.raises(Problem):
        media.probe(tmp_path / "not-found.mp4")


def test_subtitles_keep_hour_clock_and_escape_markup():
    vtt = captions.webvtt(
        [{"status": "kept", "original": "x < y & y > z", "start": 3599.9999, "end": 3602.09}]
    )
    assert "01:00:00.000 --> 01:00:02.090" in vtt
    assert "x &lt; y &amp; y &gt; z" in vtt


def test_stray_context_burst_after_long_silence_is_not_a_final_syllable():
    stray = np.r_[np.arange(140), 205, 206]
    assert mix.last_speech_frame(stray, 1.41) == 139
    assert mix.last_speech_frame(stray, 2.06) == 206
    assert mix.last_speech_frame(stray, None) == 206
    assert mix.last_speech_frame(np.r_[np.arange(140), 151, 152], 1.4) == 152
    assert mix.last_speech_frame(np.r_[np.arange(140), np.arange(170, 196)], 1.4) == 195
    assert mix.speech_level(np.zeros(200, np.float32)) == 0.0


def test_individual_review_cache_survives_different_batch_order(tmp_path, thought, monkeypatch):
    rows = [thought, replace(thought, id=1, start=11, end=20)]
    results = {
        0: {"text": "The cache helps us avoid that wait."},
        1: {"text": "We can avoid waiting by using this cache."},
    }

    def reject(*a, **kw):
        return {"decisions": [{"id": 0, "decision": "meaning"}]}

    monkeypatch.setattr(audit, "complete", reject)
    assert audit.review(tmp_path, rows, [0], {}, results) == {0: "meaning"}
    pending = []

    def approve(folder, model, instructions, data, *a, **kw):
        pending.extend(d["id"] for d in data["candidates"])
        return {"decisions": [{"id": i, "decision": "accept"} for i in pending]}

    monkeypatch.setattr(audit, "complete", approve)
    assert audit.review(tmp_path, rows, [1, 0], {}, results) == {0: "meaning"}
    assert pending == [1]
    assert audit.review(tmp_path, rows, [0, 1], {}, results) == {0: "meaning"}
    assert pending == [1]


@ffmpeg
def test_scene_mix_rebuilds_cues_and_preserves_a_parent_take(tmp_path, monkeypatch):
    """Verify a many-to-one source mapping through a fresh mix and two child edits."""
    from clarity import scenes, verify, windows
    from clarity.phrases import phrases

    folder = tmp_path / "lecture"
    make_source(folder)
    # The two ASR phrases are one sentence, separated by a 0.7 second breath.
    words = timed("We can use the CPU cache", 1, 2.5 / 6)
    words += timed("to avoid waiting for the next memory read.", 4.18, 0.415)
    words += timed("We need to wait for that read to complete before we continue.", 9.0)
    write(folder / "scribe-v2.json", {"words": words})
    offers = [
        "With the CPU cache, we can avoid waiting for that next memory read.",
        "Before we can continue, we have to wait for that read to finish.",
    ]

    def offer(folder, settings, rows, group, *args):
        return {
            r.id: {"status": "approved", "reason": "scene", "text": offers[int(r.start >= 9)]}
            for r in group
        }

    monkeypatch.setattr(scenes, "rewrite", offer)
    monkeypatch.setattr(mix, "speak", record_tone)
    monkeypatch.setattr(prosody.models, "complete", review_fixture)
    monkeypatch.setattr(controls, "notes", lambda *a: [])
    base = pipeline.process(folder, pipeline.Settings(manual=True))
    assert len(read(folder / f"{base}.json")["rows"]) == 3
    s = pipeline.Settings(frequency=70, depth=70, ranges=[(1, 7.48)], parent=base)
    mixed = pipeline.process(folder, s)
    m = read(folder / f"{mixed}.json")
    assert m["summary"]["sceneRevision"] == 1
    assert m["summary"]["rangeChanges"] == 1
    assert len(m["rows"]) == 2 and m["rows"][0]["status"] == "changed"
    assert m["rows"][0]["text"] == offers[0]
    assert " ".join(c["text"] for c in m["rows"][0]["spokenCues"]) == offers[0]
    assert (
        " ".join(c["text"] for c in m["rows"][0]["cues"])
        == "We can use the CPU cache to avoid waiting for the next memory read."
    )
    child = pipeline.process(folder, replace(s, parent=mixed, ranges=[(9, 15)]))
    c = read(folder / f"{child}.json")
    assert c["rows"][0] == m["rows"][0]
    assert c["summary"]["changes"] == 2 and c["summary"]["rangeChanges"] == 1
    assert c["rows"][1]["text"] == offers[1]
    # A highlight crossing the edge of an approved take must not cut it in half.
    last = pipeline.process(folder, pipeline.Settings(frequency=0, ranges=[(4, 12)], parent=child))
    assert read(folder / f"{last}.json")["rows"] == c["rows"]
    captions.refresh_versions(folder)
    assert read(folder / f"{last}.json")["rows"] == c["rows"]
    raw = read(folder / "timeline.json")
    physical = phrases({"words": words}, raw["cuts"], raw["views"], 16)
    assert windows.align(physical, c["rows"]) == [(0, 1), (2, 2)]
    assert verify.verify(folder) == 4


def test_scene_performance_retries_unnatural_wait_in_isolation(tmp_path, thought, monkeypatch):
    calls = []

    def context_sensitive(folder, words, voice, profile, before, after, speed):
        calls.append((before, after, speed))
        return "with" if before or after else "alone"

    def decode(name):
        x = np.r_[tone(3), silence(1.7 if name == "with" else 0.35), tone(4.2 if name == "with" else 5.55)]
        return x, []

    monkeypatch.setattr(mix, "speak", context_sensitive)
    monkeypatch.setattr(mix, "decode", decode)
    take = mix.fit_continuous(
        tmp_path,
        thought,
        "A short thought.",
        "river",
        "wright",
        "The previous line.",
        "The following line.",
    )
    assert take and take.take == "alone"
    assert calls == [("The previous line.", "The following line.", 0.9), ("", "", 0.9)]
    calls.clear()
    monkeypatch.setattr(mix, "decode", lambda name: decode("with"))
    assert (
        mix.fit_continuous(
            tmp_path,
            thought,
            "A short thought.",
            "river",
            "wright",
            "The previous line.",
            "The following line.",
        )
        is None
    )
    assert len(calls) == 2


def test_technical_reading_keeps_caption_offsets():
    from clarity import pronunciation

    text = "An AXI interface uses the AXI terms."
    forms = {"AXI": "Axie"}
    audio = pronunciation.spoken(text, forms)
    assert audio == "An Axie interface uses the Axie terms."
    words = pronunciation.intervals(text, audio, forms)
    assert (
        len([word for word, start, end in words if word == "AXI" and audio[start : end + 1] == "Axie"]) == 2
    )


def test_pace_is_local_bounded_and_only_corrects_legacy_edits(thought):
    text = "We can use the cache to avoid waiting."
    assert pace.target(thought.original, text, 10) == 8
    assert pace.target(thought.original, thought.original, 10) == 10
    assert pace.target(thought.original, text, 2) == 2
    assert pace.target(thought.original, "Yes.", 12) == 12
    assert pace.target(thought.original * 9, "unpredictable computational complexity " * 5, 10) == 10
    assert pace.load("a CPU") > pace.load("a bus")
    row = {
        "start": 0,
        "end": 10,
        "original": thought.original,
        "text": text,
        "status": "changed",
        "audio": {"spoken": 10},
    }
    assert pace.legacy_rate(row) == 1.25
    assert pace.legacy_rate(dict(row, status="kept")) == 1
    for n in (0, 2 * RATE):
        row["audio"].update(saved_samples=n)
        assert pace.legacy_rate(row) == 1


def test_piecewise_clock_preserves_intervening_audio_and_caption_times():
    rows = [
        {
            "start": 1,
            "end": 6,
            "status": "changed",
            "audio": {"saved_samples": RATE, "spoken": 3.9},
            "spokenCues": [{"start": 1.5, "end": 4, "text": "A"}],
        },
        {"start": 6, "end": 7, "status": "kept", "original": "B"},
        {
            "start": 7,
            "end": 12,
            "status": "changed",
            "audio": {"saved_samples": RATE // 2, "spoken": 4.5},
            "spokenCues": [{"start": 7, "end": 12, "text": "C"}],
        },
    ]
    clock = pace.Clock(rows)
    assert clock.points == [(1, 1), (6, 5), (7, 6), (12, 10.5)]
    assert [clock.media(t) for t in (0, 3.5, 6.5, 9.5, 14)] == [0, 3, 5.5, 8.25, 12.5]
    assert pace.source_span(rows[0]) == pytest.approx(4.875)
    vtt = captions.webvtt(rows)
    assert "00:00:01.400 --> 00:00:03.400" in vtt
    assert "00:00:05.000 --> 00:00:06.000" in vtt
    assert "00:00:06.000 --> 00:00:10.500" in vtt
    signal = np.arange(30 * RATE).reshape(-1, 2)
    with pytest.raises(Problem, match="audible"):
        mix._close_gaps(signal, clock)
    keep = np.ones(len(signal), bool)
    for a, b in clock.cuts:
        keep[a:b] = False
        signal[a:b] = 0
    original = signal[keep]
    mix._close_gaps(signal, clock)
    np.testing.assert_array_equal(signal[: -clock.removed], original)
    for bad in (
        {"status": "kept"},
        {"start": 5},
        {"audio": {"saved_samples": -1}},
        {"audio": {"saved_samples": RATE * 2}},
    ):
        with pytest.raises(Problem, match="Inconsistent"):
            pace.Clock([rows[0], dict(rows[2], **bad)])


def test_large_pacing_map_uses_a_file(tmp_path):
    clock = pace.Clock(
        {"start": i * 9, "end": i * 9 + 8, "status": "changed", "audio": {"saved_samples": RATE}}
        for i in range(650)
    )
    option, path = clock.video_filter(tmp_path)
    assert option == "-/bsf:v" and Path(path).read_text().startswith("setts=pts=")
    assert clock.media(9 * 650) == 8 * 650


@ffmpeg
@pytest.mark.parametrize("video", [True, False])
def test_compact_render_preserves_packets_and_source_pauses(tmp_path, monkeypatch, thought, video):
    folder = tmp_path / "fixture"
    make_source(folder)
    source = folder / "original.mp4"
    if not video:
        source = folder / "audio.mp4"
        mix.run(["-i", str(folder / "original.mp4"), "-vn", "-c:a", "copy", str(source)])
    out = folder / "output.mp4"
    text = "The cache saves us a wait."
    row = replace(thought, end=7.48)
    calls = []

    def say(folder, *args):
        calls.append(args[0].marked)
        return record_tone(folder, *args)

    monkeypatch.setattr(mix, "speak", say)
    fit = mix.fit(folder, row, prosody.direct(text, "wright"), "river", "wright")
    assert calls == [text] and fit is not None
    assert fit.saved_samples == pytest.approx(RATE * row.seconds * 0.2, abs=1)
    assert 0.98 <= fit.tempo <= 1.02
    np.testing.assert_array_equal(mix.restore(folder, row, fit.details(), "wright").audio, fit.audio)
    result = {0: {"start": row.start, "end": row.end, "status": "approved", "text": text}}
    assert mix.render(source, out, 16, [row], result, {0: fit}) == 1
    clock = pace.Clock(result.values())
    assert media.probe(out)["duration"] == pytest.approx(clock.media(16), abs=0.035)
    if video:
        verify.verify_paced_video(source, out, clock)
    else:
        assert not media.probe(out)["video"]
    # The second phrase is outside the edit, with its entire original gap intact.
    stream = mix.run(["-i", str(out), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"])
    sound = np.frombuffer(stream, dtype="<f4")

    def level(t):
        a = mix.samples(clock.media(t))
        return np.max(np.abs(sound[a : a + RATE // 5]))

    assert level(8.6) < 0.005 and level(9.1) > 0.1


def test_spoken_captions_avoid_an_isolated_final_word():
    text = "fast enough for the surface to curve away beneath you as you fall."
    words = [(s, i * 0.24, i * 0.24 + 0.21) for i, s in enumerate(text.split())]
    lines = captions.pack(words, 0, 4, balance=True)
    assert lines[-1]["text"] == "as you fall."
    assert " ".join(c["text"] for c in lines) == text
    assert lines[0]["end"] <= lines[-1]["start"]
