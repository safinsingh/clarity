"""Measure a single mix and reprice a reference workload without calling a provider."""

from dataclasses import replace

import pytest
from test_configuration import success

from clarity import anthropic, benchmark, models, pipeline, workload
from clarity.common import noop, write


def test_one_full_mix_collects_concurrent_and_reused_receipts(tmp_path, monkeypatch):
    meter = workload.Meter()
    monkeypatch.setattr(models, "secret", lambda _: "key")
    monkeypatch.setattr(models.httpx, "post", lambda *a, **kw: success("example"))

    def call(n):
        return models.complete(
            tmp_path, models.SOL, str(n), {}, models.obj(name=models.TEXT), role="planning"
        )

    with models.production({}, meter):
        list(pipeline._parallel(list(range(8)), 3, call, noop))
        call(0)
    row = meter.rows["planning"]
    assert (row["calls"], row["cached"], row["input_tokens"], row["output_tokens"]) == (9, 1, 180, 90)
    assert row["cost"] == pytest.approx(workload.cost(row, models.PRICES[models.SOL]))
    key = "1" * 16
    write(tmp_path / "lecture.json", {"current": key, "versions": [{"id": key}], "duration": 120})
    s = pipeline.Settings()
    meter.save(tmp_path, key, replace(s, stop=90))
    assert workload.load(tmp_path) is None
    meter.save(tmp_path, key, s)
    workload.Meter().save(tmp_path, key, s)
    assert workload.load(tmp_path)["rows"] == meter.rows


def test_fallback_is_priced_by_the_provider_that_answered(tmp_path, monkeypatch):
    meter = workload.Meter()
    monkeypatch.setattr(models, "secret", lambda k: "key" if k == "ANTHROPIC_API_KEY" else "")
    monkeypatch.setattr(
        anthropic, "request", lambda *a: ({"name": "example"}, {"input_tokens": 10, "output_tokens": 5})
    )
    with models.production({}, meter):
        models.complete(tmp_path, models.SOL, "task", {}, models.obj(name=models.TEXT), role="planning")
    row = meter.rows["planning"]
    assert row["cost"] == workload.cost(row, anthropic.PRICES[anthropic.DEFAULT])
    meter.record("planning", models.PRICES[models.SOL], None, True)
    assert workload.cost(row, models.PRICES[models.SOL]) is None


def test_recommendations_use_lecture_rates_skip_idle_work_and_preserve_thresholds():
    candidates = [
        {"model": "mostly-input", "effort": "", "input_price": 1, "output_price": 9},
        {"model": "mostly-output", "effort": "", "input_price": 4, "output_price": 1},
    ]

    def trial(price):
        return {"cases": [{"ok": True}, {"ok": True}], "error": "", "cost": price}

    runs = [{"blocks": trial(x), "scenes": trial(x)} for x in [0.008, 0.002]]
    r = {
        "settings": {"candidates": candidates},
        "roles": ["blocks", "scenes"],
        "judgments": {},
        "runs": runs,
    }
    assert benchmark.recommend(r, 90)["choices"] == {"blocks": 1, "scenes": 1}
    r["workload"] = {"rows": {"scenes": {"input_tokens": 10000, "output_tokens": 10, "calls": 4}}}
    assert benchmark.recommend(r, 90)["choices"] == {"blocks": None, "scenes": 0}
    runs[0]["scenes"]["cases"][0]["ok"] = False
    assert benchmark.recommend(r, 90)["choices"]["scenes"] == 1
    r["workload"]["rows"]["scenes"].update(input_tokens=10, output_tokens=10000)
    assert benchmark.recommend(r, 50)["choices"]["scenes"] == 1


def test_same_label_does_not_leak_listening_grades_between_clips():
    cases = [{"label": "CPU", "output": "C P U", "clip": i, "ok": True} for i in [0, 360]]
    t = {"cases": cases, "error": "", "cost": 0.001}
    benchmark.tally("context", t, 90, {})
    benchmark.tally("context", t, 90, {cases[0]["key"]: False})
    assert t["hits"] == 1 and cases[1]["heard"] is None
