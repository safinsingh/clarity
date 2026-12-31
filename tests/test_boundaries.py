from dataclasses import replace
from io import BytesIO

import numpy as np
import pytest
from conftest import timed

from clarity import editor, visual
from clarity.common import Problem
from clarity.phrases import phrases
from clarity.style import PROFILES

sentence = "We can store this value in memory."


def segment(words, cuts=()):
    return phrases({"words": words}, cuts, [{"id": 2, "start": 0, "stop": 50}], 50)


def test_split_at_pauses_and_sentence_boundaries():
    start = timed(sentence)
    end = start[-1]["end"]
    for gap in (0.10, 0.52, 0.85):
        parts = segment(start + timed(sentence, end + gap))
        assert [p.original for p in parts] == [sentence, sentence]
        assert parts[0].after == gap == parts[1].before
        assert parts[0].end == end
        assert not any(p.reason for p in parts)
    initial = timed(sentence.rstrip("."))
    assert len(segment(initial + timed(sentence, end + 0.52))) == 2
    assert len(segment(initial + timed(sentence, end + 0.51))) == 1
    assert all(p.slide == 2 for p in parts)


def test_cut_through_word_protects_both_sides():
    text = timed(sentence.rstrip(".") + " and " + sentence)
    items = segment(text, [{"time": 4.86, "end": 5.21}])
    assert len(items) == 2
    assert all(i.reason == "slide" for i in items)
    assert " ".join(i.original for i in items) == " ".join(t["text"] for t in text)


def test_events_uncertainty_and_diarization():
    first = timed(sentence)
    first[-1]["logprob"] = -0.95
    second = timed("How would we do that in this case?", 6, speaker="student")
    event = {
        "type": "audio_event",
        "start": 12.0,
        "end": 12.2,
        "speaker_id": "professor",
        "text": "(applause)",
    }
    parts = segment(first + second + [event] + timed(sentence + " " + sentence, 13))
    assert [p.reason for p in parts] == ["unclear", "speaker", "event", ""]
    assert parts[0].unclear == ("memory.",)
    with pytest.raises(Problem):
        segment([event])
    with pytest.raises(Problem):
        segment([])


def test_never_invent_a_cut_in_continuous_speech():
    original = timed("Keep " + "the same thought going " * 14 + "here.")
    (p,) = segment(original)
    assert p.seconds > 19 and p.reason == "fragment"
    for i, w in enumerate(original):
        if i >= 26:
            w["start"] += 0.2
            w["end"] += 0.2
    parts = segment(original)
    assert len(parts) == 2
    assert parts[0].after == 0.22
    assert all(p.seconds <= 19 for p in parts)


def test_visual_detection_cursor_build_and_cut_cluster():
    dark = np.zeros((visual.H, visual.W), np.uint8)
    cursor = dark.copy()
    cursor[12:15, 23:26] = 200
    dense = dark.copy()
    dense[5:22, 10:120] = 250
    next_slide = np.full_like(dense, 230)
    stream = BytesIO(
        b"".join(f.tobytes() for f in [dark] * 5 + [cursor] * 6 + [dense] + [next_slide] * 7 + [dark])
    )
    cuts = visual.changes(stream, 4)
    assert [(c["time"], c["end"]) for c in cuts] == [(2.2, 2.4), (3.8, 3.8)]
    with pytest.raises(Problem):
        visual.changes(BytesIO(b"x"), 10)


@pytest.mark.parametrize(
    "source,proposal,reason",
    [
        ("Use 32 bytes for the GPU.", "The GPU uses 64 bytes.", "number"),
        ("Use half the original size here.", "Use the original size here.", "number"),
        ("The CPU and GPU share memory.", "The CPU and the TPU share memory.", "meaning"),
        ("Can the GPU do that?", "The GPU can do that.", "meaning"),
        ("The read cannot start yet.", "The read can start now.", "meaning"),
        ("A pair of reads can overlap.", "[pause] The reads can overlap.", "format"),
        ("Let's bring this idea back.", "Let's bring this idea back.", "format"),
        ("We need all those steps.", "All steps.", "timing"),
    ],
)
def test_mechanical_veto(thought, source, proposal, reason):
    assert editor.validate(replace(thought, original=source), proposal, PROFILES["wright"]) == reason


@pytest.mark.parametrize(
    "source,proposal,reason",
    [
        ("Maybe the next value is larger.", "The next value is larger.", "meaning"),
        ("We might get a faster result.", "We get a faster result.", "meaning"),
        ("It costs at most four cycles.", "It costs four cycles.", "meaning"),
        ("and then the result appears.", "The result appears here.", "fragment"),
        ("Because the next step", "Then we do the next step.", "fragment"),
        ("Why? Can we do that?", "Can we do that?", "meaning"),
    ],
)
def test_qualifiers_and_independent_thoughts(thought, source, proposal, reason):
    assert editor.final_guard(replace(thought, original=source), proposal) == reason


@pytest.mark.parametrize("ending", ["...", "…", "...”"])
def test_trailing_ellipsis_keeps_the_speaker_before_paid_review(thought, ending):
    partial = replace(thought, original="We can store this value in" + ending)
    assert editor.final_guard(partial, partial.original) == "fragment"
    assert editor.validate(partial, sentence, PROFILES["wright"]) == "fragment"
    assert editor.validate(thought, partial.original, PROFILES["wright"]) == "fragment"
    pause = replace(thought, original="We can... well, we can store this value in memory.")
    assert not editor.final_guard(pause, sentence)
