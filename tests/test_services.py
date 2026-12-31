import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from clarity import eleven, media, models, pipeline, web
from clarity.common import Problem, Stopped, write


def request(method, endpoint, **kwargs):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=web.app), base_url=f"http://127.0.0.1:{web.PORT}"
        ) as c:
            return await c.request(method, endpoint, **kwargs)

    return asyncio.run(send())


def test_allowance_limits_simultaneous_requests(tmp_path):
    # Exactly two requests fit. Threads racing for the same balance must serialize.
    budget = models.Budget(tmp_path / "usage.sqlite", limit=2 * 2 * ((100 + 2048) * 100 + 500 * 500))

    def reserve(_):
        try:
            return budget.reserve(models.EDITOR, 100, 500)
        except Problem:
            return None

    with ThreadPoolExecutor(8) as pool:
        ids = list(filter(None, pool.map(reserve, range(12))))
    assert len(ids) == 2
    assert budget.summary()["pending"] == 2
    budget.finish(ids[0], rejected=True)
    budget.finish(ids[1], {"input_tokens": 200, "output_tokens": 40})
    assert budget.summary()["pending"] == 0
    assert budget.summary()["estimated"] == 0.00004
    assert budget.summary()["calls"] == 1
    assert budget.reserve(models.EDITOR, 100, 500) > 0
    assert models.Budget(budget.path).summary()["pending"] == 1


def test_cache_does_not_need_key_and_keeps_private_data_out_of_filename(tmp_path, monkeypatch):
    calls = []

    def reply(url, content, headers, timeout):
        p = json.loads(content)
        assert p["store"] is False
        assert p["text"]["format"]["strict"] is True
        calls.append(url)
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": '{"a":"listening"}'}]}
                ],
            },
        )

    monkeypatch.setattr(models.httpx, "post", reply)
    monkeypatch.setattr(models, "secret", lambda k: "test-private-key")
    args = (tmp_path, models.EDITOR, "edit", {"words": "private text"}, models.obj(a=models.TEXT))
    assert models.complete(*args) == {"a": "listening"}
    monkeypatch.setattr(models, "secret", lambda _: "")
    assert models.complete(*args) == {"a": "listening"}
    assert len(calls) == 1
    saved = next((tmp_path / "analysis").glob("*.json"))
    assert "private" not in saved.name + saved.read_text()


def test_provider_errors_hide_details_and_hold_unknown_spend(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "secret", lambda _: "key")
    monkeypatch.setattr(eleven, "secret", lambda _: "key")
    monkeypatch.setattr(models.httpx, "post", lambda *a, **kw: httpx.Response(401, text="private details"))
    args = (tmp_path, models.EDITOR, "edit", {"a": "input"}, models.obj(a=models.TEXT))
    for fn in (lambda: models.complete(*args), lambda: eleven.call("/v1/speech-to-text")):
        with pytest.raises(Problem) as exc:
            fn()
        assert "private details" not in str(exc.value)
    assert models.Budget().summary()["estimated"] == 0

    monkeypatch.setattr(
        models.httpx,
        "post",
        lambda *a, **kw: httpx.Response(429, json={"error": {"code": "credit_balance_exhausted"}}),
    )
    with pytest.raises(Problem, match="billing balance"):
        models.complete(*args)
    assert models.Budget().summary()["pending"] == 0

    def timeout(*a, **kw):
        raise httpx.ReadTimeout("private details")

    monkeypatch.setattr(models.httpx, "post", timeout)
    with pytest.raises(Problem):
        models.complete(*args)
    assert models.Budget().summary()["pending"] == 1


def test_loopback_access_and_no_credential_leaks(monkeypatch):
    monkeypatch.setattr(web, "secret", lambda k: "test-secret")
    r = request("GET", "/api/status")
    assert r.status_code == 200
    assert all(r.json()["connected"].values())
    assert "test-secret" not in r.text
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "private, no-store"
    for headers in [
        {"Host": "example.net"},
        {"Origin": "https://example.net"},
        {"Sec-Fetch-Site": "cross-site"},
    ]:
        assert request("GET", "/api/status", headers=headers).status_code == 403
    assert request("POST", "/api/link", json={"url": "no"}).status_code == 403
    assert request("GET", "/.env.local").status_code == 404
    assert request("GET", "/api/lectures/invalid").status_code == 400
    assert request("GET", "/api/health").json() == {"app": "clarity-lectures", "busy": False}


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=abcDE_fg123&list=abc&index=8",
        "https://youtu.be/abcDE_fg123?t=32",
        "https://m.youtube.com/shorts/abcDE_fg123",
        "https://www.youtube.com/embed/abcDE_fg123",
    ],
)
def test_single_youtube_import(url):
    assert media.youtube_id(url) == "abcDE_fg123"


@pytest.mark.parametrize(
    "url",
    [
        "file:///video",
        "https://youtube.com.example.org/watch?v=abcDE_fg123",
        "https://www.youtube.com@localhost/watch?v=abcDE_fg123",
        "https://127.0.0.1:8765/api/status",
        "https://www.youtube.com/playlist?list=abcDE_fg123",
        "javascript:alert(1)",
        "https://youtu.be/a/b",
        "https://www.youtube.com:8080/watch?v=abcDE_fg123",
    ],
)
def test_bad_links(url):
    assert media.youtube_id(url) is None
    response = request("POST", "/api/link", json={"url": url}, headers={"X-Clarity": "1"})
    assert response.status_code == 400


def test_version_access_range_stream_and_saved_restore(tmp_path):
    code = "abcDE_fg123"
    folder = web.LIBRARY / code
    folder.mkdir(parents=True)
    (folder / "original.mp4").write_bytes(b"original")
    header = {"X-Clarity": "1"}
    version = pipeline.Settings().version_id()
    write(
        folder / "lecture.json",
        {
            "id": code,
            "current": version,
            "versions": [{"id": version, "changes": 1}],
            "title": "Lecture",
            "duration": 60,
            "video": True,
            "kind": "youtube",
        },
    )
    write(
        folder / f"{version}.json",
        {"rows": [{"start": 2, "end": 5, "original": "Watch the slide.", "status": "kept"}]},
    )
    base = f"/api/lectures/{code}"
    assert request("GET", base + "/media/" + version).status_code == 400
    (folder / f"{version}.mp4").write_bytes(b"new track")
    assert request("GET", base + "/media/original").content == b"original"
    r = request("GET", base + "/media/" + version, headers={"range": "bytes=2-5"})
    assert r.status_code == 206 and r.content == b"w tr"
    assert request("GET", base + "/transcript/" + version).text.startswith("WEBVTT")
    assert request("POST", base + "/use/" + version, headers=header, json={}).json() == {
        "selected": version
    }
    assert request("POST", base + "/use/" + "f" * 16, headers=header, json={}).status_code == 400
    for params in (
        {"parent": version, "ranges": [[10, 110]]},
        {"parent": "bad", "ranges": [[1, 2]]},
        {"parent": "f" * 16, "ranges": [[20, 30]]},
        {"depth": 200},
        {"unknown": "x"},
    ):
        assert request("POST", base + "/mix", headers=header, json=params).status_code in (400, 422)


def test_resume_on_restart_and_cancel_before_external_call(tmp_path, monkeypatch):
    w = web.Worker()
    item = {"state": "working", "token": "task", "settings": {}, "code": "abcDE_fg123"}
    write(w.path, item)
    assert w.get()["state"] == "interrupted"
    w.job = item
    assert w.cancel("other")["state"] == "working"
    assert w.cancel("task")["state"] == "stopping"
    touched = []
    with pytest.raises(Stopped):
        list(pipeline._parallel([1, 2, 3], 2, lambda i: touched.append(i), w.check))
    assert not touched
    with pytest.raises(Problem):
        w.begin(item["code"], "file", pipeline.Settings())


def test_new_library_setup_and_style_defaults():
    data = request("GET", "/api/status").json()
    assert data["library"] == [] and not any(data["connected"].values())
    assert [s["name"] for s in data["profiles"]] == ["John Wright", "Josh Hug", "Chris Fletcher"]
    assert not any(v.get("custom") for v in data["voices"])
    for profile in data["profiles"]:
        assert profile["notes"]
        assert set(profile["cues"]) == set(data["cueLabels"])
        assert set(profile["cues"].values()) <= set(data["cueOptions"])
        original = web.Choices(profile=profile["id"]).settings()
        restored = web.Choices(
            profile=profile["id"], style_notes=profile["notes"], voice_cues=profile["cues"]
        ).settings()
        assert original == restored
        assert original.by_scene and (original.frequency, original.depth) == (70, 70)
        assert original.metadata()["expressive"] and not original.metadata()["explicit"]
        assert original.version_id() == restored.version_id()
    for path in ["/assets/study/delivery.html", "/assets/.env.local", "/assets/.clarity/voices.json"]:
        assert request("GET", path).status_code == 404


@pytest.mark.parametrize("endpoint", ["file", "link"])
def test_both_import_paths_preserve_the_same_edited_style(endpoint, monkeypatch):
    from urllib.parse import quote

    received = []

    def capture(code, kind, settings, title=""):
        received.append(settings)
        return {"kind": kind}

    monkeypatch.setattr(web.worker, "begin", capture)
    settings = {
        "profile": "hug",
        "voice": "alice",
        "style_notes": "Take a breath — then carry on.",
        "voice_cues": {"opening": "softly", "pivot": "briskly"},
    }
    headers = {"X-Clarity": "1"}
    if endpoint == "file":
        headers["X-Clarity-Settings"] = quote(json.dumps(settings, ensure_ascii=False))
        r = request("POST", "/api/file", headers=headers, content=b"fixture")
    else:
        r = request(
            "POST",
            "/api/link",
            headers=headers,
            json={"url": "https://youtu.be/abcDE_fg123", "settings": settings},
        )
    assert r.status_code == 200
    assert received == [web.Choices(**settings).settings()]
    assert received[0].version_id() != web.Choices(profile="hug", voice="alice").settings().version_id()
    assert received[0].metadata()["voice_cues"] == settings["voice_cues"]


@pytest.mark.parametrize(
    "options",
    [
        {"expressive": False},
        {"explicit": True},
        {"style_notes": "x" * 1201},
        {"voice_cues": {"opening": "[new directions]"}},
        {"voice_cues": {"other": "softly"}},
    ],
)
def test_bad_settings_never_start_an_import(tmp_path, options):
    r = request(
        "POST",
        "/api/file",
        headers={"X-Clarity": "1", "X-Clarity-Settings": json.dumps(options)},
        content=b"fixture",
    )
    assert r.status_code == 400
    assert not (tmp_path / "library").exists()
    assert web.worker.get() is None
