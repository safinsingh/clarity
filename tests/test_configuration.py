"""Settings are frozen per job, while comparison models remain independent."""

import json
from dataclasses import replace

import httpx
import pytest
from test_services import request

from clarity import anthropic, benchmark, models, pipeline, web
from clarity.common import Problem, noop


def save(routes):
    return request("POST", "/api/configuration", headers={"X-Clarity": "1"}, json={"configuration": routes})


def test_persistent_choices_snapshotted_for_jobs_and_restorable():
    first = web.Choices().settings()
    catalog = request("GET", "/api/benchmarks").json()
    q = catalog["configuration"]
    assert set(q) == set(benchmark.DEFAULTS)
    assert request("POST", "/api/configuration", json={}).status_code == 403
    assert save({"bad": {}}).status_code == 400
    q["blocks"] = {"model": models.SOL, "effort": "low"}
    assert save(q).status_code == 200
    changed = web.Choices().settings()
    assert changed.version_id() != first.version_id()
    assert changed.metadata()["model_config_id"] == request("GET", "/api/status").json()["model_config_id"]
    assert changed.routes["blocks"]["rates"] == list(models.PRICES[models.SOL])
    assert save({}).json()["configuration"] == benchmark.configuration({})
    assert web.Choices().settings().version_id() == first.version_id()
    assert changed.routes["blocks"]["effort"] == "low"
    for opts in [{"manual": True}, {"frequency": 0}]:
        assert replace(changed, **opts).version_id() == replace(first, **opts).version_id()


def test_provider_validation(monkeypatch):
    q = benchmark.configuration({})
    q["terms"] = {"model": anthropic.DEFAULT, "effort": ""}
    assert save(q).status_code == 400
    monkeypatch.setattr(web, "secret", lambda _: "private")
    assert save(q).status_code == 200
    for name in ("claude-FaBlE", "sk-ant-test", "../../"):
        q["terms"]["model"] = name
        assert save(q).status_code == 400
    assert web.active_routes()["terms"]["model"] == anthropic.DEFAULT


def success(model):
    return httpx.Response(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 20, "output_tokens": 10},
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps({"name": model})}],
                }
            ],
        },
    )


def test_parallel_routes_and_cache_isolation(tmp_path, monkeypatch):
    seen = []

    def reply(url, content, **kwargs):
        payload = json.loads(content)
        seen.append((payload["model"], payload["reasoning"]["effort"]))
        return success(payload["model"])

    monkeypatch.setattr(models, "secret", lambda _: "private")
    monkeypatch.setattr(models.httpx, "post", reply)
    q = benchmark.configuration({})
    for role in q:
        q[role] = {"model": models.SOL, "effort": "low"}

    def run(role):
        return models.complete(tmp_path, models.EDITOR, role, {}, models.obj(name=models.TEXT), role=role)[
            "name"
        ]

    with models.production(benchmark.routes(q)):
        assert dict(pipeline._parallel(list(q), 3, run, noop)) == dict.fromkeys(q, models.SOL)
    assert seen == [(models.SOL, "low")] * 5
    assert run("terms") == models.EDITOR
    assert seen[-1] == (models.EDITOR, "medium")


@pytest.mark.parametrize(
    "status,code", [(429, "insufficient_quota"), (429, "credit_balance_exhausted"), (402, "")]
)
def test_confirmed_exhaustion_changes_provider_for_mix_only(tmp_path, monkeypatch, status, code):
    calls = []

    def reply(url, content, headers, **kwargs):
        calls.append(url)
        if "openai.com" in url:
            assert "x-api-key" not in headers
            return httpx.Response(status, json={"error": {"code": code}})
        assert json.loads(content)["model"] == anthropic.DEFAULT
        assert "Authorization" not in headers
        return httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 100, "output_tokens": 20},
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": '{"name":"Claude"}'}],
            },
        )

    monkeypatch.setattr(models, "secret", lambda _: "key")
    monkeypatch.setattr(models.httpx, "post", reply)

    def run(i):
        return models.complete(tmp_path, models.EDITOR, "edit", {"id": i}, models.obj(name=models.TEXT))

    with models.production({}) as fallback:
        assert run(1) == run(2) == run(1) == {"name": "Claude"}
        assert fallback.is_set()
    assert len(calls) == 3
    assert models.claude_budget().summary()["calls"] == 2
    assert models.Budget().summary()["estimated"] == 0
    with pytest.raises(models.Exhausted):
        run(1)
    assert len(calls) == 4


def test_ordinary_rate_limit_never_switches_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "secret", lambda _: "key")

    def refuse(url, **kw):
        assert "openai.com" in url
        return httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}})

    monkeypatch.setattr(models.httpx, "post", refuse)
    with models.production({}) as fallback, pytest.raises(Problem, match="429"):
        models.complete(tmp_path, models.EDITOR, "test", {}, models.obj(name=models.TEXT))
    assert not fallback.is_set()


@pytest.mark.parametrize("model", [models.EDITOR, anthropic.DEFAULT])
def test_parallel_identical_requests_have_one_charge(tmp_path, monkeypatch, model):
    from threading import Barrier
    from time import sleep

    start = Barrier(4)
    calls, receipts = [], []

    def reply(url, **kwargs):
        calls.append(url)
        sleep(0.05)
        if model == models.EDITOR:
            return success(model)
        return httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 20, "output_tokens": 10},
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": json.dumps({"name": model})}],
            },
        )

    monkeypatch.setattr(models, "secret", lambda _: "private")
    monkeypatch.setattr(models.httpx, "post", reply)

    def run(_):
        start.wait(timeout=5)
        return models.complete(
            tmp_path,
            model,
            "same",
            {},
            models.obj(name=models.TEXT),
            observe=lambda usage, cached: receipts.append(cached),
        )["name"]

    assert dict(pipeline._parallel(range(4), 4, run, noop)) == dict.fromkeys(range(4), model)
    assert len(calls) == 1 and sorted(receipts) == [False, True, True, True]
    ledger = models.Budget() if model == models.EDITOR else models.claude_budget()
    assert ledger.summary()["calls"] == 1 and not ledger.summary()["pending"]


def test_fallback_cannot_supply_primary_per_line_caches(tmp_path, thought, monkeypatch):
    from clarity import audit, prosody

    result = {0: {"text": "The cache can save us that wait."}}
    calls = []

    def review(*args, **kwargs):
        calls.append("review")
        return {"decisions": [{"id": 0, "decision": "accept"}]}

    def direct(*args, **kwargs):
        calls.append("delivery")
        return {"lines": [{"id": 0, "turns": [], "stress": []}]}

    monkeypatch.setattr(audit, "complete", review)
    monkeypatch.setattr(models, "complete", direct)
    for switch in [True, False, False]:
        with models.production({}) as fallback:
            if switch:
                fallback.set()
            assert audit.review(tmp_path, [thought], [0], {}, result) == {}
            prosody.plan(tmp_path, {0: result[0]["text"]}, "wright")
    assert calls == ["review", "delivery"] * 2
