from dataclasses import replace

import pytest
from conftest import timed

from clarity import controls, editor, mix, pipeline
from clarity.common import Problem, noop, write
from clarity.pipeline import Settings
from clarity.style import PROFILES

BASE = "1c42a995ff00bce4"
EDIT = "So, we can use the cache to avoid that wait."


def test_mix_keys_and_resume_compatibility():
    assert Settings().version_id() == BASE
    assert Settings(frequency=30, depth=50, ranges=[]).version_id() == BASE
    assert Settings(profile="hug", start=255, stop=555).version_id() == "d746b1b082294610"
    ids = {
        Settings(**kw).version_id()
        for kw in [
            {},
            {"profile": "hug"},
            {"style_notes": "Start with the consequence."},
            {"voice": "alice"},
            {"frequency": 65},
            {"depth": 60},
            {"start": 30},
            {"stop": 100},
        ]
    }
    assert len(ids) == 8
    a = Settings(parent=BASE, ranges=[(11, 15), (1, 5), (3, 6), (6, 7)])
    b = Settings(parent=BASE, ranges=((1.0, 7.0), (11.0, 15.0)))
    assert a.ranges == b.ranges == ((1, 7), (11, 15))
    assert a.version_id() == b.version_id()
    assert a.version_id() != replace(b, parent="f" * 16).version_id()


@pytest.mark.parametrize(
    "bad",
    [
        {"frequency": -1},
        {"depth": 101},
        {"profile": "unknown"},
        {"voice": "unknown"},
        {"ranges": [(-1, 2)], "parent": BASE},
        {"ranges": [(1, 2)]},
        {"parent": BASE},
        {"ranges": [(2, 2)], "parent": BASE},
        {"ranges": [(10, 1)], "parent": BASE},
        {"ranges": [(0, 10)], "parent": "../../private"},
        {"start": float("nan")},
        {"stop": 15, "ranges": [(2, 7)], "parent": BASE},
        {"stop": -1},
    ],
)
def test_bad_settings(bad):
    with pytest.raises(Problem):
        Settings(**bad)


def test_decisions_only_for_whole_phrases(monkeypatch, tmp_path, thought):
    rows = [replace(thought, id=i, start=i * 12 + 1, end=i * 12 + 10) for i in range(4)]
    seen = []

    def controlled(folder, records, ids, ocr, settings, check):
        seen.extend(ids)
        return {n: {"reason": "syntax", "status": "approved", "text": EDIT} for n in range(4)}

    monkeypatch.setattr(controls, "controlled", controlled)
    config = Settings(parent=BASE, ranges=[(1, 10), (13, 21.99), (25.001, 34), (36, 47)])
    result = pipeline.decisions(tmp_path, config, rows, {})
    assert seen == [0, 3] and set(result) == {0, 3}
    assert not pipeline.decisions(tmp_path, replace(config, frequency=0), rows, {})
    assert seen == [0, 3]


def test_guard_follows_audience_even_if_editor_approves(monkeypatch, tmp_path, thought):
    audience = replace(thought, reason="speaker")
    current = replace(thought, id=1, start=10.8, end=19.8)
    monkeypatch.setattr(
        controls, "controlled", lambda *a: {1: {"status": "approved", "reason": "restart", "text": EDIT}}
    )
    assert pipeline.decisions(tmp_path, Settings(frequency=95), [audience, current], {})[1] == {
        "status": "protected",
        "reason": "speaker",
    }


@pytest.mark.parametrize(
    "response",
    [
        [],
        [{"id": 0, "decision": "accept"}, {"id": 0, "decision": "accept"}],
        [{"id": 1, "decision": "accept"}],
        [{"id": 0, "decision": "meaning"}],
    ],
)
def test_independent_review_fails_closed(response, thought, monkeypatch, tmp_path):
    monkeypatch.setattr(editor, "complete", lambda *a, **kw: {"decisions": response})
    edits = {"edits": [{"id": 0, "text": EDIT, "reason": "restart"}]}
    data = editor.evaluate(
        tmp_path,
        [thought],
        {0: thought},
        edits,
        {"slides": {}},
        PROFILES["wright"],
        "test",
        noop,
    )
    assert data[0]["status"] == "protected"
    assert "text" not in data[0]


def test_rewrites_never_insert_reasoning_steps(thought, tmp_path):
    edits = {"edits": [{"id": 0, "text": EDIT, "reason": "connection"}]}
    result = editor.evaluate(
        tmp_path, [thought], {0: thought}, edits, {"slides": {}}, PROFILES["wright"], "test", noop
    )
    assert result[0] == {"status": "protected", "reason": "meaning"}


def test_notes_are_scoped_and_verified(monkeypatch, tmp_path):
    words = timed("Before. We just read the previous result. After.", 0, 1)
    settings = Settings(parent=BASE, ranges=[(1, 7), (7.5, 9)])
    calls = []

    def complete(folder, model, instruction, data, schema, **kw):
        calls.append(data)
        if schema == controls.NOTE:
            return {"status": "clear", "heading": "New detail", "explanation": "A guess."}
        return {"status": "uncertain"}

    monkeypatch.setattr(controls, "complete", complete)
    notes = controls.notes(tmp_path, {"words": words}, settings, noop)
    assert len(calls) == 2 and all(c["selection"] == "We just read the previous result." for c in calls)
    assert len(notes) == 2 and all(n["status"] == "uncertain" and not n["explanation"] for n in notes)


def test_depth_has_a_hard_limit_on_rewriting_at_low_end(tmp_path, thought, monkeypatch):
    def propose(*args, **kwargs):
        return {
            "edits": [{"id": 0, "reason": "syntax", "text": "A cached result lets us avoid the delay."}]
        }

    monkeypatch.setattr(controls, "complete", propose)
    monkeypatch.setattr(
        editor, "complete", lambda *a, **kw: {"decisions": [{"id": 0, "decision": "accept"}]}
    )

    def run(depth):
        return controls.controlled(tmp_path, [thought], [0], {}, Settings(frequency=100, depth=depth), noop)

    assert run(0)[0] == {"reason": "depth", "status": "protected"}
    assert run(80)[0]["status"] == "approved"


def test_high_intensity_can_use_verified_matching_take_only(tmp_path, thought, monkeypatch):
    old = {**thought.row(), "status": "changed", "reason": "restart", "text": EDIT, "audio": {}}
    meta = {"versions": [{"id": BASE}]}
    write(tmp_path / (BASE + ".json"), {"rows": [old]})
    monkeypatch.setattr(mix, "restore", lambda *args: "saved")

    def recover(reason="timing", **kwargs):
        clips = {}
        results = {0: {"status": "protected", "reason": reason}}
        pipeline.reuse_verified(
            tmp_path, meta, Settings(frequency=70, **kwargs), [thought], results, clips, noop
        )
        return clips

    assert recover() == {0: "saved"}
    assert not recover("unclear")
    assert not recover(depth=5)
    assert not recover(start=2)
    assert not recover(profile="fletcher")
    assert not recover(voice="alice")
    assert not recover(style_notes="Short clauses.")
    assert not recover(voice_cues={"opening": "briskly"})
    assert not recover(ranges=[(1, 10)], parent=BASE)


def test_highlights_only_does_not_edit_or_reuse_whole_lecture(tmp_path, thought, monkeypatch):
    config = Settings(manual=True, frequency=100, depth=70)
    assert config.version_id() != Settings(frequency=100, depth=70).version_id()
    assert pipeline.decisions(tmp_path, config, [thought], {}) == {}
    clips = {}
    pipeline.reuse_verified(tmp_path, {}, config, [thought], {}, clips, noop)
    assert not clips
    with pytest.raises(Problem):
        replace(config, stop=10)
    with pytest.raises(Problem):
        replace(config, parent=BASE, ranges=[(1, 10)])
