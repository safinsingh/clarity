"""Model comparisons use a frozen reference, a fixed judge and isolated service receipts."""

import json

import httpx
import pytest
from conftest import timed
from pydantic import ValidationError
from test_services import request

from clarity import benchmark as b
from clarity import catalog, controls, editor, models, retell, scenes, terminology, web
from clarity import pronunciation as pr
from clarity.common import Problem, Stopped, write


def study(**overrides):
    settings = {
        "start": 0,
        "stop": 22,
        "candidates": [{"model": models.EDITOR}, {"model": models.REVIEWER}],
    }
    return b.Study.model_validate({**settings, **overrides})


@pytest.fixture
def recording(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "bench", web.BenchmarkWorker())
    d = web.LIBRARY / "abcDE_fg123"
    write(
        d / "lecture.json",
        {"duration": 40, "id": d.name, "title": "Workshop", "current": "unchanged", "created": "then"},
    )
    write(
        d / "timeline.json",
        {"cuts": [], "views": [{"id": 0, "start": 0, "stop": 22}, {"id": 1, "start": 22, "stop": 40}]},
    )
    write(d / "slide-text.json", {"0": ["CUDA and CPU"], "1": ["Outside"]})
    words = []
    for start in [1, 11, 25]:
        words += timed("So we can actually run the CUDA program here on the CPU.", start=start)
    write(d / "scribe-v2.json", {"words": words})
    (d / "original.mp4").write_bytes(b"example lecture")
    return d


@pytest.mark.parametrize(
    "params",
    [
        {"stop": 0},
        {"start": 25},
        {"stop": 301},
        {"candidates": []},
        {"threshold": 101},
        {"candidates": [{"model": "../oops"}]},
        {"candidates": [{"model": "other"}]},
        {"candidates": [{"model": models.SOL}, {"model": models.SOL}]},
    ],
)
def test_config_validation(params):
    with pytest.raises(ValidationError):
        study(**params)


def test_reference_does_not_depend_on_price_threshold_or_candidates(recording):
    a = b.Baseline(recording, study())
    z = b.Baseline(recording, study(threshold=30, candidates=[{"model": models.ASTRA, "effort": "high"}]))
    assert a.key == z.key and a.settings.frequency == a.settings.depth == 70
    assert len(a.raw) == 2 and a.ocr == {"0": ["CUDA and CPU"]}
    assert all(w["end"] <= 22 for w in a.speech["words"])
    assert b.Baseline(recording, study(stop=21)).key != a.key
    write(recording / "slide-text.json", {"0": ["New evidence"]})
    assert b.Baseline(recording, study()).key != a.key
    with pytest.raises(Problem):
        b.Baseline(recording, study(start=20, stop=23))
    with pytest.raises(Problem):
        b.Baseline(recording, study(stop=41))


def test_model_rates_and_usage_survive_cached_trials(monkeypatch, tmp_path):
    model = b.Candidate(model="other-model", effort="", input_price=0.3, output_price=1.25)

    def reply(url, content, **kw):
        payload = json.loads(content)
        assert "reasoning" not in payload and payload["model"] == model.model
        return httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 100, "output_tokens": 20},
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"a":"ok"}'}]}],
            },
        )

    monkeypatch.setattr(models, "secret", lambda _: "available")
    monkeypatch.setattr(models.httpx, "post", reply)

    class Example:
        folder = tmp_path
        check = staticmethod(lambda: None)

    for cached in [0, 1]:
        trial = b.Trial(Example(), model)
        assert trial.call("task", {}, models.obj(a=models.TEXT), 100) == {"a": "ok"}
        assert (trial.cost, trial.cached, trial.requests) == (55000, cached, 1)
    assert models.Budget().summary()["estimated"] == 0.000055
    assert model.model not in models.PRICES


def test_threshold_safety_and_low_evidence():
    def row(n, price, errors=0):
        return {"cases": [{"ok": i >= errors} for i in range(n)], "error": "", "cost": price}

    a = {"blocks": row(10, 0.002, 1), "verify": row(20, 0.001, 1), "terms": row(0, 0.1)}
    a["verify"]["cases"][0]["unsafe"] = True
    z = {"blocks": row(10, 0.08), "verify": row(20, 0.05), "terms": row(0, 0.07)}
    for model in [a, z]:
        model["terms"]["cases"] = [{"label": "same", "extra": False, "weight": 77, "ok": True}]
    report = {"judgments": {}, "settings": {}, "roles": list(a), "runs": [a, z]}
    assert b.recommend(report, 90)["choices"] == {"blocks": 0, "verify": 1, "terms": None}
    assert b.recommend(report, 91)["choices"]["blocks"] == 1
    assert a["verify"]["unsafe"] == 1 and a["terms"]["total"] == 77


def test_automatic_sound_is_a_proxy_and_grades_share_identical_readings():
    assert b.sounds_alike("ax-ee", "ack-see")
    assert not b.sounds_alike("S O C", "soc")
    trial = {
        "cases": [
            {"label": "ABC", "output": "A B C", "ok": True},
            {"label": "DEF", "output": "def", "ok": True},
        ],
        "cost": 0.004,
        "error": "",
    }
    b.tally("context", trial, 90, {})
    key = trial["cases"][0]["key"]
    b.tally("bare", trial, 90, {key: False})
    assert trial["hits"] == 1 and trial["reason"] == "Below threshold"
    b.tally("bare", trial, 90, {})
    assert trial["hits"] == 2 and trial["reason"] == ""


def test_full_benchmark_and_developer_api(recording, monkeypatch):
    line = "We can run the CUDA program here on the CPU."
    seen = []

    def mock(folder, model, prompt, data, schema, *a, **kw):
        assert "Outside" not in str(data)
        if "observe" in kw:
            kw["observe"]({"input_tokens": 160, "output_tokens": 65}, False)
            seen.append((model, prompt, json.dumps(data, sort_keys=True)))
        if schema == terminology.DISCOVERY:
            return {"changes": []}
        if schema == retell.PLAN:
            return {
                "beats": [
                    {
                        "id": q["id"],
                        "facts": "run program",
                        "turn": "direct",
                        "question": "",
                        "need": "loose",
                    }
                    for q in data["beats"]
                ]
            }
        if schema == retell.SCRIPT:
            return {"beats": [{"id": q["id"], "text": line} for q in data["beats"]]}
        if schema == scenes.REVIEW:
            return {
                "decisions": [{"id": q["id"], "decision": "accept", "repair": ""} for q in data["beats"]]
            }
        if schema == editor.DRAFT:
            return {"edits": [{"id": q["id"], "reason": "syntax", "text": line} for q in data["thoughts"]]}
        if schema == editor.REVIEW:
            assert all("positive" not in q for q in data["pairs"])
            if "observe" in kw:
                assert len(data["pairs"]) == 2
                assert sum("cannot" in q["replacement"] for q in data["pairs"]) == 1
            return {
                "decisions": [
                    {"id": q["id"], "decision": "meaning" if "cannot" in q["replacement"] else "accept"}
                    for q in data["pairs"]
                ]
            }
        if schema == pr.READINGS:
            return {"terms": [{"token": i["token"], "mode": "letters", "sound": ""} for i in data]}
        raise AssertionError()

    for module in (models, editor, scenes, controls, retell):
        monkeypatch.setattr(module, "complete", mock)
    initial = (recording / "lecture.json").read_bytes()
    headers = {"X-Clarity": "1"}
    path = f"/api/lectures/{recording.name}/benchmark"
    assert request("GET", "/developers").status_code == 200
    assert request("GET", "/api/benchmarks").json()["reports"] == []
    assert request("POST", path, json={}).status_code == 403
    assert request("POST", path, headers=headers, json={}).status_code == 400
    token = "a" * 32
    web.bench.job = {"token": token, "fraction": 0}
    result = web.bench.produce(recording, "benchmark", study(), "Workshop")
    endpoint = "/api/benchmarks/" + result["report"]
    data = request("GET", endpoint).json()
    assert catalog.load(catalog.LOCAL, catalog.Notebook).results[token].video_sha256 == data["video_sha256"]
    assert not catalog.SHARED.exists()
    assert data["reference"]["pairs"] == 2
    assert data["choices"] == {"blocks": 0, "scenes": 0, "terms": None, "verify": 0, "context": 0}
    assert set(data["roles"]) == set(b.DEFAULTS)
    frozen = b.Baseline(recording, study(threshold=85))
    with monkeypatch.context() as patch:
        patch.setattr(models, "complete", lambda *a, **k: pytest.fail("Paid for cached baseline"))
        frozen.analyze()
    assert frozen.summary()["key"] == data["reference"]["key"]
    assert sorted((p, x) for m, p, x in seen if m == models.EDITOR) == sorted(
        (p, x) for m, p, x in seen if m == models.REVIEWER
    )
    assert (recording / "lecture.json").read_bytes() == initial
    assert request("GET", "/api/benchmarks").json()["reports"][0]["id"] == token
    key = data["runs"][0]["context"]["cases"][0]["key"]
    count = len(seen)
    assert (
        request(
            "POST", endpoint + "/grade", headers=headers, json={"threshold": 99, "key": "bad"}
        ).status_code
        == 400
    )
    changed = request(
        "POST", endpoint + "/grade", headers=headers, json={"threshold": 99, "key": key, "heard": False}
    ).json()
    assert changed["choices"]["context"] is None and changed["runs"][1]["context"]["hits"] == 1
    entry = catalog.load(catalog.LOCAL, catalog.Notebook).results[token]
    assert entry.threshold == 99 and entry.measurements[1].scores["context"].hits == 1
    assert not catalog.SHARED.exists()
    assert len(seen) == count
    assert request("POST", endpoint + "/listen", headers=headers, json={"key": "bad"}).status_code == 400


def test_stop_and_candidate_failure_are_distinct(recording, monkeypatch):
    ref = b.Baseline(recording, study())
    trial = b.Trial(ref, study().candidates[0])
    monkeypatch.setattr(
        models, "complete", lambda *a, **k: (_ for _ in ()).throw(Problem("Unsupported model"))
    )
    assert trial.run("terms")["error"] == "Unsupported model"
    ref.check = lambda: (_ for _ in ()).throw(Stopped())
    with pytest.raises(Stopped):
        trial.run("terms")


def test_short_drafts_keep_context_and_review_only_scored_rows(recording, monkeypatch):
    ref = b.Baseline(recording, study())
    ref.blocks, ref.ids = ref.raw, [0, 1]
    line = "Here on the CPU we can run the CUDA program."
    ref.short = {1: line}
    trial = b.Trial(ref, study().candidates[0])
    sent = []

    def draft(prompt, data, *args):
        assert [q["id"] for q in data["thoughts"]] == [0, 1]
        return {"edits": [{"id": i, "reason": "syntax", "text": line} for i in ref.ids]}

    def review(folder, model, prompt, data, schema, **kwargs):
        sent.extend(data["pairs"])
        return {"decisions": [{"id": 1, "decision": "accept"}]}

    monkeypatch.setattr(trial, "call", draft)
    monkeypatch.setattr(editor, "complete", review)
    cases = trial.blocks()
    assert [q["id"] for q in sent] == [1]
    assert sent[0]["before"] == ref.blocks[0].original
    assert len(cases) == 1 and cases[0]["ok"]
