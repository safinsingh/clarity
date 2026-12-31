"""Control the reading without changing approved speech, caption offsets or saved mixes."""

import base64
from dataclasses import replace

import httpx
import numpy as np
import pytest
from test_audio_pipeline import ffmpeg, tone
from test_services import request

from clarity import eleven, mix, pipeline, pronunciation, prosody, web
from clarity.common import Problem, read, write

HEADER = {"X-Clarity": "1"}
FIRST = "example-voice-first"
SECOND = "example-voice-second"


def sync(monkeypatch, pages):
    def response(url, headers, params, timeout):
        assert url == eleven.BASE + "/v2/voices"
        assert headers == {"xi-api-key": "private-key"}
        assert params["voice_type"] == "non-default"
        assert params.get("next_page_token", "start") in pages
        page = pages[params.get("next_page_token", "start")]
        if isinstance(page, Exception):
            raise page
        return httpx.Response(200, request=httpx.Request("GET", url), json=page)

    monkeypatch.setattr(eleven, "secret", lambda _: "private-key")
    monkeypatch.setattr(eleven.httpx, "get", response)
    return request("POST", "/api/voices/sync", headers=HEADER, json={})


def test_only_workspace_voices_and_no_provider_data(monkeypatch, tmp_path):
    assert request("POST", "/api/voices/sync", json={}).status_code == 403
    pages = {
        "start": {
            "voices": [
                {"voice_id": "a-foreign-stock-id", "category": "premade"},
                {"voice_id": "../unsafe", "category": "cloned"},
                {"voice_id": FIRST, "name": " Teacher   A ", "category": "cloned", "preview_url": "secret"},
            ],
            "has_more": True,
            "next_page_token": "cursor",
        },
        "cursor": {
            "voices": [
                {
                    "voice_id": SECOND,
                    "name": "Teacher B",
                    "category": "cloned",
                    "voice_verification": {"requires_verification": True, "is_verified": False},
                },
            ],
            "has_more": False,
        },
    }
    resp = sync(monkeypatch, pages)
    assert resp.status_code == 200
    a, b = [v for v in resp.json() if v.get("custom")]
    assert a["ready"] and a["name"] == "Teacher A" and not b["ready"]
    assert eleven.resolve_voice(a["id"]) == FIRST
    for code in [FIRST, SECOND, b["id"], "saved-wrong", "../../", ""]:
        with pytest.raises(Problem):
            pipeline.Settings(voice=code)
    assert pipeline.Settings(voice=a["id"]).profile == "wright"
    assert (tmp_path / "voices.json").stat().st_mode & 0o077 == 0
    for result in [resp, request("GET", "/api/status")]:
        assert all(s not in result.text for s in [FIRST, SECOND, "private-key", "preview_url"])
    pages["cursor"] = httpx.ReadError("secret")
    assert sync(monkeypatch, pages).status_code == 400
    assert eleven.resolve_voice(a["id"]) == FIRST
    sync(monkeypatch, {"start": {"voices": [], "has_more": False}})
    with pytest.raises(Problem):
        eleven.resolve_voice(a["id"])


def test_identical_text_new_performance_separate_cache():
    assert pipeline.Settings().version_id() != "8a8de25f4099a920"  # Fixed-alias mix
    classic = pipeline.Settings(frequency=70, depth=70)
    assert classic.version_id() != "a0febb0e873a8b89"
    assert classic.version_id() != "28602a748e72155d"  # Fixed-duration mix
    assert classic.version_id() == "305ccd3b85c2f657"
    assert classic.version_id() != replace(classic, voice_cues={"opening": "softly"}).version_id()
    assert web.Choices().settings() == classic


def alignment(text):
    return {
        "characters": list(text),
        "character_start_times_seconds": [i / 10 for i in range(len(text))],
        "character_end_times_seconds": [(i + 1) / 10 for i in range(len(text))],
    }


def test_untrusted_directions_cannot_change_content_or_address_the_listener():
    source = "The cache holds more data, but the bus moves it just as fast. The cache stays full."
    r = prosody.direct(
        source,
        "wright",
        [
            {"anchor": "but the bus", "delivery": "pivot"},
            {"anchor": "The cache", "delivery": "aside"},
            {"anchor": "The cache stays", "delivery": "[wait for an answer]"},
            {"anchor": "bus moves it", "delivery": "land"},
            {"anchor": "invent text", "delivery": "carry"},
        ],
        ["cache", "a phrase", "data", "fast", "full"],
    )
    assert r.marked.count("[") == 1 and r.marked.startswith("The cache")
    assert "DATA" in r.marked and "FAST" in r.marked and "CACHE" not in r.marked
    assert "wait" not in r.marked and "invent" not in r.marked
    for pace in [-2, -1, 0, 1, 2]:
        shifted = r.paced(pace)
        result = shifted.align(alignment(shifted.marked))
        assert "".join(result["characters"]) == source
        assert (
            result["character_start_times_seconds"][source.index("but")] == shifted.marked.index("but") / 10
        )
    with pytest.raises(Problem):
        prosody.direct("Say [wait] here.", "hug")
    with pytest.raises(Problem):
        r.align(alignment(source))
    malformed = alignment(r.marked)
    malformed["character_start_times_seconds"][-1] = 0
    with pytest.raises(Problem):
        r.align(malformed)


def test_spoken_terms_align_across_cues():
    caption = "An IP uses RoCC to control the accelerator. The CPU can initiate work."
    forms = {"IP": "I P", "RoCC": "rock", "CPU": "C P U"}
    t = pronunciation.spoken(caption, forms)
    r = prosody.direct(t, "wright", [{"anchor": "The C P U", "delivery": "settle"}], ["work"])
    al = r.align(alignment(r.marked))
    raw = "".join(al["characters"])
    words = pronunciation.intervals(caption, raw, forms)
    assert " ".join(w for w, *_ in words) == caption
    assert [raw[a : b + 1] for w, a, b in words if w in ("IP", "CPU", "RoCC")] == ["I P", "rock", "C P U"]


def test_directed_preview_uses_approved_text_no_unspoken_cues_in_sidecar(monkeypatch, tmp_path):
    calls = []

    def say(endpoint, params, json):
        calls.append(json)
        assert endpoint.endswith("/with-timestamps")
        audio = b"ID3" + b"x" * 1030
        return httpx.Response(
            200,
            json={"audio_base64": base64.b64encode(audio).decode(), "alignment": alignment(json["text"])},
        )

    monkeypatch.setattr(eleven, "call", say)
    for cues in [{}, {"land": "softly"}, {}, {"land": "softly"}]:
        res = request("POST", "/api/sample", headers=HEADER, json={"profile": "wright", "voice_cues": cues})
        assert res.status_code == 200 and res.content.startswith(b"ID3")
    assert len(calls) == 2 and calls[0]["model_id"] == "eleven_v4"
    assert "[softly]" in calls[1]["text"]
    assert not calls[0]["text"].startswith("[")
    assert calls[1]["model_id"] == "eleven_v4" and "speed" not in calls[1]["voice_settings"]
    assert "[slows slightly]" in calls[0]["text"] and "WHEN" in calls[1]["text"]
    reading = prosody.sample(eleven.SAMPLES["wright"], "wright", {"opening": "softly"})
    for level in (0, -1, 0, -1):
        eleven.speak(tmp_path, reading.paced(level), "river", "wright")
    assert len(calls) == 4  # Both takes are cached separately.
    assert calls[2]["text"] == calls[3]["text"] == reading.marked
    assert reading.marked.startswith("[softly] ")
    assert calls[2]["seed"] != calls[3]["seed"]
    for f in (tmp_path / "takes").glob("*.json"):
        record = read(f)
        assert record["text"] == eleven.SAMPLES["wright"] == "".join(record["alignment"]["characters"])


def test_direction_plan_cannot_reassign_another_line(monkeypatch, tmp_path):
    monkeypatch.setattr(prosody.models, "complete", lambda *a, **k: {"lines": [{"id": 1}]})
    with pytest.raises(Problem):
        prosody.plan(tmp_path, {9: "One complete thought."}, "wright")


def test_contained_readings_and_timing_retries(monkeypatch, tmp_path, thought):
    tags = []

    def mock_speak(folder, reading, voice, profile):
        tags.append(reading.marked)
        assert reading.text == thought.original
        return tmp_path / "take.mp3"

    monkeypatch.setattr(mix, "speak", mock_speak)
    reader = prosody.direct(thought.original, "wright")
    monkeypatch.setattr(
        mix,
        "decode",
        lambda *_: (np.full(mix.samples(7 if len(tags) == 1 else 8.91), 0.2, dtype=np.float32), []),
    )
    fit = mix.fit_continuous(tmp_path, thought, reader, "river", "wright")
    assert fit and 0 <= thought.seconds - fit.details()["spoken"] <= 0.70
    assert len(set(tags)) == 2
    assert fit.speed == 1.0
    assert fit.tempo == 1.0


def test_last_resort_keeps_voice_and_removes_all_tags(monkeypatch, tmp_path, thought):
    calls = []

    def mock_speak(folder, text, voice, profile, before="", after="", speed=None):
        calls.append((voice, text, speed))
        return tmp_path / "take.mp3"

    monkeypatch.setattr(mix, "speak", mock_speak)
    reader = prosody.direct(thought.original, "wright", stress=["cache"])

    def decode(_):
        length = 6 if len(calls) < 3 else 8.93
        return np.full(mix.samples(length), 0.2, dtype=np.float32), []

    monkeypatch.setattr(mix, "decode", decode)
    result = mix.fit_continuous(tmp_path, thought, reader, "river", "wright")
    assert result and result.speed == 0.78
    assert calls[-1] == ("river", thought.original, 0.78)
    assert len(calls) == 3
    assert all(v == "river" for v, _, _ in calls)
    assert all(isinstance(t, prosody.Reading) for _, t, _ in calls[:2])
    calls.clear()
    monkeypatch.setattr(mix, "decode", lambda _: (np.full(mix.samples(6), 0.2, dtype=np.float32), []))
    assert mix.fit_continuous(tmp_path, thought, reader, "river", "wright") is None
    assert len(calls) == 3


def test_only_direct_accepted_words_and_protect_brackets(monkeypatch, tmp_path, thought):
    results = {
        0: {"status": "approved", "text": "The system measures how fast data can move."},
        1: {"status": "approved", "text": "[pause] this cannot be delivered."},
        2: {"status": "protected", "reason": "interaction"},
    }
    rows = [replace(thought, id=i) for i in range(3)]

    def plan(folder, lines, profile, notes, cues):
        assert list(lines) == [0]
        return {0: prosody.direct(lines[0], profile, stress=["fast"])}

    monkeypatch.setattr(prosody, "plan", plan)

    def fit(folder, row, reading, voice, profile, before, after, check):
        assert row.id == 0 and before == after == ""
        assert reading.text == results[0]["text"] and "FAST" in reading.marked
        return "delivered"

    monkeypatch.setattr(mix, "fit_continuous", fit)
    clips, issues = pipeline.perform(tmp_path, pipeline.Settings(depth=70), rows, results)
    assert not issues and clips == {0: "delivered"}
    assert results[1]["reason"] == "format" and results[2]["reason"] == "interaction"


def test_direction_cache_keys_exact_spoken_text_and_profile(monkeypatch, tmp_path):
    calls = []

    def answer(folder, model, prompt, data, *args, **kwargs):
        calls.append(data["lines"])
        return {"lines": [{"id": item["id"], "turns": [], "stress": ["fast"]} for item in data["lines"]]}

    monkeypatch.setattr(prosody.models, "complete", answer)
    t = "We care how fast the data moves."
    first = prosody.plan(tmp_path, {9: t, 10: "This one is longer."}, "wright")
    second = prosody.plan(tmp_path, {3: t, 4: t + " And how often."}, "wright")
    assert first[9] == second[3]
    assert "FAST" in second[3].marked
    assert calls[-1] == [{"id": 4, "text": t + " And how often."}]
    assert prosody.plan(tmp_path, {1: t}, "wright")[1] == first[9]
    assert len(calls) == 2
    assert prosody.plan(tmp_path, {3: t}, "fletcher")[3] != second[3]
    assert len(calls) == 3


def saved_line(tmp_path):
    key = "a" * 16
    name = "abcd_E-2345"
    folder = tmp_path / "library" / name
    summary = {"id": key, "settings": {"profile": "wright", "voice": "river"}}
    write(folder / "lecture.json", {"current": key, "versions": [summary]})
    row = {
        "id": 1,
        "start": 21.5,
        "end": 26.5,
        "status": "changed",
        "reason": "scene",
        "text": "An IP needs memory.",
        "original": "So, an IP, uh, needs memory.",
        "pronunciations": {"IP": "I P"},
        "audio": {"take": "cached", "model": "eleven_v4"},
    }
    version = {"summary": summary, "rows": [{"id": 0, "status": "protected"}, row]}
    write(folder / (key + ".json"), version)
    return folder, version, f"/api/lectures/{name}/sample/{key}/"


@ffmpeg
def test_saved_line_preview_uses_only_approved_rows(monkeypatch, tmp_path):
    folder, version, path = saved_line(tmp_path)
    assert request("POST", path + "1", json={}).status_code == 403
    for row in ["-1", "0", "2"]:
        assert request("POST", path + row, headers=HEADER, json={}).status_code == 400
    assert request("POST", path + "1", headers=HEADER, json={"text": "new script"}).status_code == 422
    old = read(folder / "lecture.json")
    restored = []

    def restore(folder, phrase, spec, profile):
        restored.append((phrase.start, phrase.end, spec["take"], profile))
        path = folder / "takes" / (spec["take"] + ".mp3")
        write(path.with_suffix(".json"), {"text": "An I P needs memory.", "model": "eleven_v4"})
        return mix.Fit(np.full(12000, 0.05, dtype=np.float32), path, 0.9, 1, 0)

    monkeypatch.setattr(mix, "restore", restore)
    response = request("POST", path + "1", headers=HEADER, json={})
    assert response.status_code == 200
    assert response.headers["x-clarity-model"] == "eleven_v4"
    assert response.headers["content-type"] == "audio/mpeg"
    assert len(response.content) > 2000
    assert restored == [(21.5, 26.5, "cached", "wright")]
    assert read(folder / "lecture.json") == old
    assert read(folder / (old["current"] + ".json")) == version
    assert web.worker.get() is None


@ffmpeg
def test_preview_line_reuses_spoken_words_and_time_window(monkeypatch, tmp_path):
    folder, version, path = saved_line(tmp_path)

    def plan(folder, lines, profile, notes, cues):
        assert lines == {1: "An I P needs memory."}
        return {1: prosody.direct(lines[1], profile)}

    def speak(folder, phrase, reading, voice, profile):
        assert phrase.seconds == 5.0 and voice == "alice" and profile == "hug"
        assert reading.text == "An I P needs memory."
        result = folder / "takes" / "clip.mp3"
        write(result.with_suffix(".json"), {"model": "eleven_v4"})
        return mix.Fit(np.full(12000, 0.05, dtype=np.float32), result, 1, 1, 0)

    monkeypatch.setattr(prosody, "plan", plan)
    monkeypatch.setattr(mix, "fit_continuous", speak)
    opts = {"profile": "hug", "voice": "alice", "depth": 15}
    response = request("POST", path + "1", headers=HEADER, json=opts)
    assert response.status_code == 200 and response.headers["x-clarity-model"] == "eleven_v4"
    monkeypatch.setattr(mix, "fit_continuous", lambda *args: None)
    response = request("POST", path + "1", headers=HEADER, json=opts)
    assert response.status_code == 400 and "didn’t fit" in response.json()["error"]
    version["rows"][1]["text"] = "[pause] answer me"
    with pytest.raises(Problem, match="brackets"):
        pipeline.preview_line(folder, version, 1, pipeline.Settings(**opts))


@ffmpeg
@pytest.mark.parametrize("order", [(7.45, 7.25), (7.25, 7.45)])
def test_prefer_less_stretched_direct_performance_and_pitch_stays_stable(
    monkeypatch, tmp_path, thought, order
):
    recordings = []

    def make(folder, reading, voice, profile):
        assert isinstance(reading, prosody.Reading)
        file = folder / "takes" / f"{len(recordings)}.mp3"
        write(file.with_suffix(".json"), {"model": "eleven_v4"})
        file.touch()
        recordings.append(file)
        return file

    monkeypatch.setattr(mix, "speak", make)
    monkeypatch.setattr(mix, "decode", lambda f: (tone(order[recordings.index(f)], 250), []))
    fit = mix.fit_continuous(
        tmp_path, thought, prosody.direct(thought.original, "wright"), "river", "wright"
    )
    assert len(recordings) == 2 and fit.take == recordings[order.index(max(order))]
    assert mix.DIRECTED_MIN_TEMPO <= fit.tempo < mix.STANDARD_MIN_TEMPO and fit.speed == 1
    assert 0 <= thought.seconds - len(fit.audio) / mix.RATE <= 0.70
    window = fit.audio[mix.RATE : 2 * mix.RATE]
    fundamental = np.argmax(np.abs(np.fft.rfft(window)))
    assert abs(fundamental - 250) <= 1
    restored = mix.restore(tmp_path, thought, fit.details(), "wright")
    np.testing.assert_array_equal(fit.audio, restored.audio)
    write(fit.take.with_suffix(".json"), {"text": thought.original})
    with pytest.raises(Problem, match="outside the limits"):
        mix.restore(tmp_path, thought, fit.details(), "wright")


@ffmpeg
def test_directed_reading_still_rejects_an_extended_wait(tmp_path, thought):
    signal = np.concatenate((tone(3.23), np.zeros(mix.samples(1.04), dtype=np.float32), tone(3.30)))
    assert (
        mix._finish_directed(tmp_path / "trial", signal, 0, mix.samples(thought.seconds), rescue=True)
        is None
    )


def test_sentence_break_only_between_complete_statements():
    a = "The first device reads from shared memory."
    b = "Another device can write to that address."
    plain = a + " " + b
    s = prosody.direct(
        plain, "wright", [{"anchor": "Another device", "delivery": "pivot"}], ["shared", "write"]
    )
    breath = s.paced(-2).sentence_break()
    assert breath.marked.count("[short pause]") == 1
    assert "memory. [short pause] [slight lift in pitch] Another" in breath.marked
    assert "".join(breath.align(alignment(breath.marked))["characters"]) == plain
    for opening in [
        "I think of it as a queue.",
        "A write has to finish first.",
        "I’ll use a cache for this example.",
    ]:
        line = a + " " + opening
        reading = prosody.direct(line, "wright").sentence_break()
        assert reading.marked.endswith("memory. [short pause] " + opening)
        assert "".join(reading.align(alignment(reading.marked))["characters"]) == line
    for text in [
        a + " What if a different device is writing?",
        "Is it the memory? " + a + " " + b,
        a + " Right.",
        "The number is 3.14 in the example on the slide.",
        "An example of a variable is N. Another term is the logarithm of this number.",
        "We have a matrix of size m. Then we multiply by the number of iterations.",
        "The document was written in the U.S. Another copy appeared on the board last week.",
    ]:
        assert prosody.direct(text, "wright").sentence_break() is None


@ffmpeg
def test_timing_retry_uses_one_short_breath_only_for_near_misses(tmp_path, thought, monkeypatch):
    t = "The first device reads from shared memory. Another device can write to that address."
    calls = []

    def say(folder, reading, voice, profile, *args):
        calls.append(reading)
        return tmp_path / f"track-{len(calls)}.mp3"

    monkeypatch.setattr(mix, "speak", say)
    monkeypatch.setattr(mix, "decode", lambda f: (tone(6.85 if len(calls) < 3 else 7.6), []))
    fit = mix.fit_continuous(tmp_path, thought, prosody.direct(t, "wright"), "river", "wright")
    assert fit is not None and len(calls) == 3
    assert all(r.text == t for r in calls)
    assert all("[short pause]" not in r.marked for r in calls[:2])
    assert calls[-1].marked.count("[short pause]") == 1
    assert mix.DIRECTED_MIN_TEMPO <= fit.tempo < 1
    calls.clear()
    monkeypatch.setattr(mix, "decode", lambda f: (tone(6.85 if len(calls) < 4 else 8.9), []))
    fit = mix.fit_continuous(tmp_path, thought, prosody.direct(t, "wright"), "river", "wright")
    assert fit is not None and len(calls) == 4 and calls[-1] == t
    assert fit.speed == 0.78
    calls.clear()
    question = t[:-1] + "?"
    monkeypatch.setattr(mix, "decode", lambda f: (tone(6.85 if len(calls) < 3 else 8.9), []))
    fit = mix.fit_continuous(tmp_path, thought, prosody.direct(question, "wright"), "river", "wright")
    assert fit is not None and calls[-1] == question and len(calls) == 3


def test_custom_style_reuses_beats_but_remaps_their_cues(tmp_path, monkeypatch):
    text = "We can keep the old result, but the input must match."
    calls = []

    def respond(folder, model, prompt, data, *args, **kwargs):
        calls.append(data["style"])
        return {
            "lines": [{"id": 0, "turns": [{"anchor": "but the input", "delivery": "pivot"}], "stress": []}]
        }

    monkeypatch.setattr(prosody.models, "complete", respond)
    normal = prosody.plan(tmp_path, {0: text}, "wright")[0]
    custom = {"opening": "softly", "pivot": "briskly"}
    reading = prosody.plan(tmp_path, {0: text}, "wright", cues=custom)[0]
    assert len(calls) == 1 and normal.marked != reading.marked
    assert reading.marked == "[softly] We can keep the old result, [briskly] but the input must match."
    assert "".join(reading.marked[i] for i in reading.offsets) == reading.text == text
    assert reading.custom_opening
    prosody.plan(tmp_path, {0: text}, "wright", "Underline the condition.", custom)
    assert len(calls) == 2 and "Underline the condition." in calls[1]
