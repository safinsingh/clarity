"""Focused checks are bounded and cannot replace the source as evidence."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_terminology import guess, phrases

from clarity import adaptive, benchmark, models, pipeline, terminology
from clarity.common import Problem, Stopped, noop


def sample(n=32):
    rows = phrases(*(f"Step {i} describes an ordinary search." for i in range(n)))
    for i in [0, 1, n - 1]:
        rows[i] = replace(rows[i], original=f"Use the coda library here at step {i}.")
    return rows, {str(i): ["Koda library"] for i in range(n)}, {0: {"coda": "Koda"}}


def answer(data, decisions):
    assert len(data["tests"]) == len(decisions)
    return {"verdicts": [{"id": i, "decision": v} for i, v in enumerate(decisions)]}


ROUTES = {"terms": {"model": models.EDITOR, "effort": "low", "rates": [100, 500]}}


def test_limits_and_missing_verdict():
    rows, ocr, known = sample(100)
    rows = [replace(r, original="Search the coda library.") for r in rows]
    checks = []

    def call(prompt, data, schema, maximum):
        assert len(data["tests"]) <= adaptive.BATCH
        checks.extend(data["tests"])
        return answer(data, ["uncertain"] * len(data["tests"]))

    assert adaptive.refine(rows, ocr, known, call, noop) == known
    assert len(checks) == adaptive.MAX_TESTS

    def duplicate(*args):
        return {"verdicts": [{"id": 0, "decision": "correct"}] * 2 + [{"id": 999, "decision": "correct"}]}

    assert adaptive.refine(rows, ocr, known, duplicate, noop) == known


def test_no_guesses_without_evidence_or_over_existing_edits():
    rows, ocr, known = sample()
    known[1] = {"coda library": "Koda Library"}
    rows[-1] = replace(rows[-1], reason="speaker")
    fail = lambda *a: pytest.fail("No work expected")
    assert adaptive.refine(rows, ocr, known, fail, noop) == known
    rows[-1] = replace(rows[-1], reason="")
    assert adaptive.refine(rows, {}, known, fail, noop) == known
    known[2] = {"coda": "Codo"}
    assert adaptive.refine(rows, ocr, known, fail, noop) == known


def test_unrecognized_proper_name_requires_two_independent_observations():
    rows = phrases("Choose the Merlin scheduler.", "Use Merlin to schedule the next job.")
    ocr = {"0": ["Marlin scheduler"], "1": ["Marlin scheduling"]}

    def call(prompt, data, schema, maximum):
        assert "summaries" not in data
        assert {q["candidate"] for q in data["tests"]} == {"Marlin"}
        return answer(data, ["correct", "keep"])

    assert adaptive.refine(rows, ocr, {}, call, noop) == {0: {"Merlin": "Marlin"}}
    fail = lambda *a: pytest.fail("A one-off similarity cannot trigger correction")
    assert not adaptive.refine(rows[:1], ocr, {}, fail, noop)
    assert not adaptive.refine(rows, {"0": ocr["0"]}, {}, fail, noop)
    assert not adaptive.refine(rows, {k: [*v, "Merrin"] for k, v in ocr.items()}, {}, fail, noop)


def test_direction_conflict_and_independent_inflection():
    rows = phrases("We are trucking packages.", "We were tracking packages.", "We truck packages.")

    def approve(prompt, data, schema, maximum):
        assert all("other_usage" in q for q in data["tests"])
        return answer(data, ["correct"] * len(data["tests"]))

    def run(count, known):
        return adaptive.refine(rows[:count], {}, known, approve, noop)

    assert run(2, {}) == {}
    assert run(2, {0: {"trucking": "tracking"}}) == {0: {"trucking": "tracking"}}
    assert run(3, {}) == {0: {"trucking": "tracking"}, 2: {"truck": "track"}}


def test_scoped_pipeline_and_failure_fallback(tmp_path, monkeypatch):
    rows, ocr, known = sample()
    rows[1] = replace(rows[1], original="Use Coda here.")
    rows[2] = replace(rows[2], original="Excluded student", reason="speaker")
    rows[-1] = replace(rows[-1], original="Excluded passage")
    ocr["31"] = ["Excluded label"]
    settings = pipeline.Settings(routes=ROUTES, stop=35)

    def call(folder, model, prompt, data, schema, **kwargs):
        assert model == models.EDITOR and kwargs["effort"] == "low"
        assert "Excluded" not in str(data)
        if schema == terminology.DISCOVERY:
            return {"changes": [guess("coda", "Koda", 0)]}
        assert data["tests"][0]["heard"] == "Coda"
        return answer(data, ["correct"])

    monkeypatch.setattr(models, "complete", call)
    assert terminology.discover(tmp_path, rows, ocr, settings, noop) == {**known, 1: {"Coda": "Koda"}}

    def unavailable(*args):
        raise Problem("Recheck unavailable")

    monkeypatch.setattr(adaptive, "judge", unavailable)
    assert terminology.discover(tmp_path, rows, ocr, settings, noop) == known

    def cancel(*args):
        raise Stopped()

    monkeypatch.setattr(adaptive, "judge", cancel)
    with pytest.raises(Stopped):
        terminology.discover(tmp_path, rows, ocr, settings, noop)


def test_new_mix_ids_only_when_terminology_runs():
    default = pipeline.Settings()
    assert "model_config_id" not in default.metadata()
    assert replace(default, routes=ROUTES).version_id() != default.version_id()
    for s in [replace(default, manual=True), replace(default, frequency=0)]:
        assert replace(s, routes=ROUTES).version_id() == s.version_id()


def test_benchmark_fixes_first_pass_and_scores_extra_changes(tmp_path, monkeypatch):
    raw, ocr, first = sample()
    clip = SimpleNamespace(
        raw=raw, ocr=ocr, fixes={**first, 31: {"coda": "Koda"}}, folder=tmp_path, check=noop
    )

    def call(folder, model, prompt, data, schema, **kwargs):
        assert (model, kwargs["effort"]) == (models.EDITOR, "low")
        kwargs["observe"]({"input_tokens": 50, "output_tokens": 35}, False)
        if schema == terminology.DISCOVERY:
            return {"changes": [guess("coda", "Koda", 0)]}
        return answer(data, ["correct", "correct"])

    monkeypatch.setattr(models, "complete", call)
    q = benchmark.Trial(clip, benchmark.Candidate(model=models.EDITOR, effort="low")).run("terms")
    benchmark.tally("terms", q, 90, {})
    assert (q["hits"], q["total"], q["calls"], q["extra_count"]) == (2, 3, 2, 1)


def test_noncontiguous_highlights_do_not_join_speech():
    rows = phrases(
        "We are training", "outside the selection", "a classifier.", "Recall training classifier earlier."
    )
    assert not terminology.references([rows[0], *rows[2:]])
