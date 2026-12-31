"""The test suite runs without network access, personal recordings or provider keys."""

import pytest

from clarity import catalog, common, eleven, models, web
from clarity.phrases import Phrase


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def no_request(*_, **__):
        pytest.fail("Unit tests may not contact a live provider")

    for module in [common, web, eleven, models]:
        monkeypatch.setattr(module, "secret", lambda _: "")
        if hasattr(module, "DATA"):
            monkeypatch.setattr(module, "DATA", tmp_path)
        if hasattr(module, "LIBRARY"):
            monkeypatch.setattr(module, "LIBRARY", tmp_path / "library")
    monkeypatch.setattr(models.httpx, "post", no_request)
    monkeypatch.setattr(eleven.httpx, "get", no_request)
    monkeypatch.setattr(web, "worker", web.Worker())
    monkeypatch.setattr(catalog, "SHARED", tmp_path / "benchmarks" / "results.json")
    monkeypatch.setattr(catalog, "LOCAL", tmp_path / "benchmarks" / "results.local.json")


@pytest.fixture
def thought():
    return Phrase(
        0, 1.0, 10.0, "So, we actually, uh, we can use the cache to avoid that wait.", 0, 0.8, 0.9, "", ()
    )


def timed(words, start=1, step=0.5, speaker="professor"):
    return [
        {
            "type": "word",
            "speaker_id": speaker,
            "start": round(start + step * i, 4),
            "end": round(start + step * (i + 1) - 0.02, 4),
            "text": t,
            "logprob": -0.01,
        }
        for i, t in enumerate(words.split())
    ]
