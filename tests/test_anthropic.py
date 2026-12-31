"""Claude's wire format, error redaction and billing outcomes, without network access."""

import json

import httpx
import pytest

from clarity import anthropic, models

SCHEMA = models.obj(decisions=models.array(models.obj(id=models.INT, decision=models.enum("yes", "no"))))
ANSWER = {"decisions": [{"id": 4, "decision": "yes"}]}
USAGE = {"input_tokens": 100, "output_tokens": 20}


def request(**changes):
    args = {
        "model": anthropic.DEFAULT,
        "instructions": "Check the passage.",
        "input_data": [{"id": 4, "source": "café"}],
        "schema": SCHEMA,
        "maximum": 128,
        "key": "test-secret",
    }
    return anthropic.request(**{**args, **changes})


def response(**changes):
    data = {
        "usage": {**USAGE, "service_tier": "standard"},
        "stop_reason": "end_turn",
        "content": [
            {"type": "thinking", "thinking": "Ignored"},
            {"type": "text", "text": json.dumps(ANSWER)},
        ],
    }
    return httpx.Response(200, json={**data, **changes})


@pytest.mark.parametrize("model", list(anthropic.PRICES))
def test_structured_output(monkeypatch, model):
    def post(url, *, content, headers, timeout):
        assert url == "https://api.anthropic.com/v1/messages"
        assert headers["x-api-key"] == "test-secret"
        assert headers["anthropic-version"] == "2023-06-01"
        assert b"test-secret" not in content
        assert json.loads(content) == {
            "model": model,
            "system": "Check the passage.",
            "messages": [{"role": "user", "content": '[{"id":4,"source":"café"}]'}],
            "max_tokens": 128,
            "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
        }
        return response()

    monkeypatch.setattr(models.httpx, "post", post)
    assert request(model=model) == (ANSWER, USAGE)


@pytest.mark.parametrize(
    "args",
    [
        {"model": "claude-FABLE-test"},
        {"model": "other-provider"},
        {"key": ""},
        {"maximum": 12001},
        {"input_data": "é" * 30000},
    ],
)
def test_local_rejection_never_contacts_provider(args):
    with pytest.raises(anthropic.Failure) as raised:
        request(**args)
    assert raised.value.rejected and raised.value.usage is None


@pytest.mark.parametrize(
    "status,rejected", [(400, True), (401, True), (402, True), (429, True), (500, False), (529, False)]
)
def test_errors_never_echo_server_body(monkeypatch, status, rejected):
    monkeypatch.setattr(models.httpx, "post", lambda *a, **k: httpx.Response(status, text="test-secret"))
    with pytest.raises(anthropic.Failure) as raised:
        request()
    assert raised.value.rejected == rejected and raised.value.usage is None
    assert "test-secret" not in str(raised.value)


@pytest.mark.parametrize(
    "changes",
    [
        {"stop_reason": "refusal"},
        {"stop_reason": "max_tokens"},
        {"content": []},
        {"content": [{"type": "text", "text": "test-secret"}]},
        {"content": [{"type": "text", "text": '{"decisions":[{"decision":"maybe","id":4}]}'}]},
        {"content": [{"type": "text", "text": '{"decisions":[{"decision":"yes","id":true}]}'}]},
        {"content": [{"type": "text", "text": '{"decisions":[{}]}'}]},
    ],
)
def test_incomplete_or_invalid_answer_retains_billed_usage(monkeypatch, changes):
    monkeypatch.setattr(models.httpx, "post", lambda *a, **k: response(**changes))
    with pytest.raises(anthropic.Failure) as raised:
        request()
    assert not raised.value.rejected and raised.value.usage == USAGE
    assert "test-secret" not in str(raised.value)


def test_transport_failure_does_not_release_reservation(monkeypatch):
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("test-secret")

    monkeypatch.setattr(models.httpx, "post", timeout)
    with pytest.raises(anthropic.Failure) as raised:
        request()
    assert not raised.value.rejected and raised.value.usage is None
    assert "test-secret" not in str(raised.value)
