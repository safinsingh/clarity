"""A scene spans breaths. It must never span a speaker, visual change or real pause."""

import dataclasses

import numpy as np
import pytest

from clarity import mix, pronunciation, retell, scenes, windows
from clarity.common import Problem
from clarity.pipeline import Settings

SCENE = Settings(frequency=70, depth=70)
OLD = "0123456789abcdef"


def pair(phrase, gap=0.7):
    return [
        dataclasses.replace(phrase, id=0, start=1.0, end=6.0, after=gap, original="How can we guarantee"),
        dataclasses.replace(
            phrase,
            id=1,
            start=6.0 + gap,
            end=12.0 + gap,
            before=gap,
            original="the reader sees the new value?",
        ),
    ]


def test_merge_short_mid_clause_and_keep_original(thought):
    rows = pair(thought)
    merged, parts = windows.layout(rows, SCENE)
    assert parts == [(0, 1)]
    assert merged[0].original == "How can we guarantee the reader sees the new value?"
    assert merged[0].end == rows[-1].end
    assert merged[0].before == rows[0].before and merged[0].after == rows[-1].after
    assert list(windows.groups(merged, SCENE)) == [merged]
    assert windows.align(rows, [r.row() for r in merged]) == parts
    assert SCENE.by_scene and SCENE.version_id() != OLD
    for settings in (
        Settings(),
        Settings(depth=60),
        Settings(depth=90, frequency=0),
        Settings(depth=90, manual=True),
    ):
        assert not settings.by_scene
        assert windows.layout(rows, settings)[0] == rows


@pytest.mark.parametrize(
    "change",
    [
        {"slide": 1},
        {"reason": "slide"},
        {"reason": "unclear"},
        {"reason": "tight"},
        {"reason": "speaker"},
        {"reason": "event"},
        {"reason": "overlap"},
        {"original": "Does that make sense?"},
        {"original": "Any guesses?"},
        {"original": "Before going on, any questions?"},
        {"original": "And your name is?"},
        {"original": "Can you tell me how it works?"},
    ],
)
def test_protected_speech_never_joined(thought, change):
    rows = pair(thought)
    rows[1] = dataclasses.replace(rows[1], **change)
    assert windows.layout(rows, SCENE)[1] == [(0, 0), (1, 1)]
    with pytest.raises(Problem):
        windows.join(rows, 0, 1, 0)


def test_preserve_long_pause_and_range_edges(thought):
    rows = pair(thought, 0.95)
    assert windows.layout(rows, SCENE)[1] == [(0, 0), (1, 1)]
    rows = pair(thought, 0.2)
    split = dataclasses.replace(SCENE, parent=OLD, ranges=[(1, 6), (6.2, 13)])
    selected, parts = windows.layout(rows, split)
    assert parts == [(0, 0), (1, 1)]
    assert len(list(windows.groups(selected, split))) == 2
    sample = dataclasses.replace(SCENE, start=1.0, stop=11.0)
    assert windows.layout(rows, sample)[1] == [(0, 0), (1, 1)]
    assert list(windows.groups(rows, sample)) == [[rows[0]]]


def test_parent_take_is_atomic(thought):
    rows = pair(thought)
    merged, parts = windows.layout(rows, SCENE)
    saved = {"rows": [merged[0].row()]}
    partial = Settings(parent=OLD, ranges=[(1.0, 6.0)])
    kept, spans = windows.layout(rows, partial, saved)
    assert kept == merged and spans == parts
    selected = dataclasses.replace(partial, ranges=[(1.0, 13.0)])
    assert windows.layout(rows, selected, saved)[0] == rows
    saved["rows"][0]["original"] = "Different source."
    with pytest.raises(Problem):
        windows.layout(rows, partial, saved)


def test_frequency_and_depth_are_distinct():
    for n in range(0, 101, 5):
        assert not scenes.eligible("interaction", n, True)
        assert not scenes.eligible("uncertain", n, True)
    assert not scenes.eligible("clear", 70, False)
    assert scenes.eligible("loose", 70, False)
    assert scenes.eligible("clear", 70, True)
    assert scenes.eligible("clear", 90, False)
    assert not scenes.eligible("hard", 15, False)


def test_no_invented_question_even_when_source_contains_a_filler_tag(thought):
    r = dataclasses.replace(thought, original="We can read the value, right?")
    assert scenes.guard(r, "Which value do we read?", False, "wright") == "interaction"
    assert scenes.guard(r, "The value is available to read.", False, "wright") == ""
    assert scenes.guard(r, "Can you tell us which one?", True, "wright") == "interaction"
    assert scenes.guard(r, "The value is available to read.", True, "wright") == "interaction"
    assert scenes.guard(r, "We can read 8 values.", False, "wright") == "number"


def test_speech_spelling_keeps_source_subtitles():
    label = "The RISC-V core uses funct3 and the CPU’s SRAM."
    spoken = "The risk five core uses func three and the C P U’s S-RAM."
    forms = {"RISC-V": "risk five", "funct3": "func three", "CPU": "C P U", "SRAM": "S-RAM"}
    assert pronunciation.spoken(label, forms) == spoken
    intervals = pronunciation.intervals(label, spoken, forms)
    assert " ".join(word for word, _, _ in intervals) == label
    assert all(pronunciation.spoken(word, forms) == spoken[a : b + 1] for word, a, b in intervals)
    assert not pronunciation.intervals("Unrelated.", spoken)
    assert pronunciation.intervals("IP blocks", "IP blocks") == [("IP", 0, 1), ("blocks", 3, 8)]


def test_rewrite_uses_distinct_planning_writing_and_review(tmp_path, monkeypatch, thought):
    heard = thought.original.replace("cache", "cash")
    rows = [dataclasses.replace(thought, heard=heard)]
    calls = []

    def outline(folder, data):
        assert data["listening_corrections"] == {"0": heard}
        assert data["beats"][0]["speech"] == thought.original
        calls.append("plan")
        return [
            {
                "id": 0,
                "need": "hard",
                "facts": "cache -> avoid wait",
                "turn": "pair action with benefit",
                "question": "",
            }
        ]

    def draft(folder, notes, *args):
        assert "speech" not in notes[0]
        calls.append("write")
        return [{"id": 0, "text": "The cache means we never have to wait."}]

    def review(folder, data, choices):
        assert data["beats"][0]["speech"] == thought.original
        calls.append("check")
        if len(calls) == 3:
            return {0: {"decision": "meaning", "repair": "We can use the cache to avoid that wait."}}
        assert "never" not in choices[0]
        return {0: {"decision": "accept", "repair": ""}}

    monkeypatch.setattr(retell, "plan", outline)
    monkeypatch.setattr(retell, "script", draft)
    monkeypatch.setattr(scenes, "review", review)
    assert (
        scenes.rewrite(tmp_path, SCENE, rows, rows, {})[0]["text"]
        == "We can use the cache to avoid that wait."
    )
    assert calls == ["plan", "write", "check", "check"]
    monkeypatch.setattr(scenes, "review", lambda *a: {})
    assert scenes.rewrite(tmp_path, SCENE, rows, rows, {})[0] == {
        "status": "protected",
        "reason": "unclear",
    }
    monkeypatch.setattr(retell, "plan", lambda *a: [{"id": 0}, {"id": 0}])
    assert scenes.rewrite(tmp_path, SCENE, rows, rows, {})[0]["reason"] == "unclear"


def test_continuous_delivery_does_not_leave_long_or_internal_wait(monkeypatch, tmp_path, thought):
    monkeypatch.setattr(mix, "speak", lambda *a: tmp_path / "take.mp3")

    def tone(seconds):
        return np.full(mix.samples(seconds), 0.25, dtype=np.float32)

    monkeypatch.setattr(mix, "decode", lambda *a: (tone(4), []))
    assert mix.fit_continuous(tmp_path, thought, "sample", "river", "wright") is None
    gap = np.r_[tone(3), np.zeros(mix.samples(1.7), np.float32), tone(4.3)]
    monkeypatch.setattr(mix, "decode", lambda *a: (gap, []))
    assert mix.fit_continuous(tmp_path, thought, "sample", "river", "wright") is None
    monkeypatch.setattr(mix, "decode", lambda *a: (tone(8.85), []))
    take = mix.fit_continuous(tmp_path, thought, "sample", "river", "wright")
    assert take and 0 <= thought.seconds - take.details()["spoken"] <= 0.7


def test_spoken_protocol_suffix_preserves_technical_notation():
    text = "The -C and TL-UL protocols have different properties."
    forms = pronunciation.resolve({"-C"}, [])
    assert pronunciation.spoken(text, forms) == "The dash C and TL-UL protocols have different properties."
    assert pronunciation.intervals(text, pronunciation.spoken(text, forms), forms)[1] == ("-C", 4, 9)


@pytest.mark.parametrize(
    "before,source,after",
    [
        ("The value is held,", "We send the value back.", "And the pipeline resumes."),
        ("We send a value.", "And it goes into...", "So that takes time."),
        ("Earlier.", "and we send it back.", "The next read can begin."),
        ("Earlier.", "We have to send it back.", "when the memory is ready."),
    ],
)
def test_dangling_voice_switch_cannot_be_approved(monkeypatch, thought, tmp_path, before, source, after):
    from clarity import pipeline

    rows = [
        dataclasses.replace(
            thought, id=i, start=1 + i * 9.6, end=10 + i * 9.6, original=t, before=0.6, after=0.6
        )
        for i, t in enumerate([before, source, after])
    ]
    monkeypatch.setattr(
        scenes,
        "rewrite",
        lambda *args: {1: {"status": "approved", "reason": "scene", "text": "Return a value."}},
    )
    assert windows.fragment(rows, 1)
    assert pipeline.decisions(tmp_path, SCENE, rows, {})[1] == {"status": "protected", "reason": "fragment"}
