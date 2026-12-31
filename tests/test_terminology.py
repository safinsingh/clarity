"""Use other subjects as well as the regression cases. No API keys or recordings required."""

from dataclasses import replace

import pytest
from conftest import timed
from test_audio_pipeline import ffmpeg, make_source, record_tone, review_fixture, video_hash

from clarity import (
    adaptive,
    captions,
    listening,
    mix,
    models,
    pipeline,
    pronunciation,
    scenes,
    terminology,
    verify,
)
from clarity.common import noop, read, write
from clarity.phrases import Phrase


def phrases(*values):
    return [Phrase(i, i * 10.0, i * 10.0 + 8, text, i, 0.5, 0.5, "", ()) for i, text in enumerate(values)]


def guess(heard, written, *ids):
    return {"heard": heard, "written": written, "rows": list(ids)}


def interpret(rows, ocr, *guesses):
    batch = next(terminology.packets(rows, ocr))
    return terminology.validate(rows, ocr, [(batch, guesses)])


def test_spellings_remain_local_and_cannot_correct_the_speaker():
    rows = phrases(
        "The rock interface connects the accelerator.",
        "Here is a rock sample from the lake.",
        "Plot the ROC curve for the test images.",
        "The lecture number is 152.",
        "In this case we cannot copy data.",
    )
    ocr = {
        "0": ["RoCC interface"],
        "1": ["Sedimentary rock"],
        "2": ["ROC curve"],
        "3": ["125"],
        "4": ["can"],
    }
    assert interpret(
        rows,
        ocr,
        guess("rock", "RoCC", 0, 1),
        guess("ROC", "RoCC", 2),
        guess("152", "125", 3),
        guess("cannot", "can", 4),
        guess("data", "[pause]", 4),
        guess("rock", "RoCC", 400),
    ) == {0: {"rock": "RoCC"}}
    assert not interpret(rows, ocr, guess("ock", "RoCC", 0))


def test_no_unanchored_changes_or_ambiguous_proposals():
    rows = phrases("We use the Coda tables in this step.")
    assert not interpret(rows, {}, guess("Coda", "Koda", 0))
    assert not interpret(rows, {"0": ["Koda and Codo"]}, guess("Coda", "Koda", 0), guess("Coda", "Codo", 0))
    assert not interpret(rows, {"0": ["Coda Koda"]}, guess("Coda", "Koda", 0))
    assert not interpret(rows, {"0": ["Koda"]}, guess("Coda", "new text", 0))
    assert not interpret(
        [replace(rows[0], reason="speaker"), replace(rows[0], id=1)],
        {"0": ["Koda"]},
        guess("Coda", "Koda", 0),
    )


def test_task_reference_and_inflection_require_a_separate_witness():
    rows = phrases(
        "Today we start by training",
        "a classifier.",
        "Remember training classifier earlier?",
        "First we need to ping the pages in memory.",
        "We use pinning to keep the pages in memory.",
    )
    assert interpret(rows, {}, guess("ping", "pin", 3)) == {
        2: {"training classifier": "training a classifier"},
        3: {"ping": "pin"},
    }
    assert not interpret(rows[2:4], {}, guess("ping", "pin", 3))
    assert not interpret(phrases("We are training classifier weights."), {})
    assert not interpret(
        phrases("Start by training a classifier.", "Earlier, training classifier weights took time."), {}
    )


def test_merged_windows_and_highlights_keep_occurrences_separate():
    rows = phrases("We share a data base across all devices.", "The data base is a separate example.")
    fixes = {0: {"data base": "DataBase"}}
    source = {"words": timed(rows[0].original, start=0) + timed(rows[1].original, start=10)}
    selection = terminology.normalized_speech(source, rows, fixes)
    assert (
        " ".join(w["text"] for w in selection["words"])
        == "We share a DataBase across all devices. " + rows[1].original
    )
    assert selection["words"][3]["end"] == source["words"][4]["end"]
    merged = replace(rows[0], original=" ".join(r.original for r in rows))
    changed = terminology.working_copy([merged], [(0, 1)], rows, fixes)[0]
    assert changed.original.count("DataBase") == 1 and changed.original.endswith(rows[1].original)
    assert changed.heard == merged.original and rows[0].original in merged.original


def test_scoped_model_inputs_and_independent_evidence(tmp_path, monkeypatch):
    rows = phrases("We evaluate the cost here.", "The CUDA kernel runs here.", "A student asks a question.")
    rows[-1] = replace(rows[-1], reason="speaker")
    ocr = {"0": ["Cost"], "1": ["CUDA kernel"]}

    def find(folder, model, prompt, data, *args, **kw):
        assert (model, kw["effort"]) == (models.REVIEWER, "medium")
        assert [x[0] for x in data["speech"]] == [1]
        return {"changes": [guess("cost", "Cost", 0)]}

    monkeypatch.setattr(models, "complete", find)
    assert terminology.discover(tmp_path, rows, ocr, pipeline.Settings(start=9), noop) == {}


def test_acronyms_and_homophones_do_not_become_a_global_dictionary(tmp_path, monkeypatch):
    rows = phrases("Use the cue da kernel from the parallel library.")

    def analyze(folder, model, prompt, data, *args, **kw):
        assert (model, kw["effort"]) == (models.ASTRA, "high")
        assert len(data) == 1 and data[0]["token"] == "CUDA" and data[0]["variants"] == ["cue da"]
        assert "CUDA kernel" in data[0]["slide"]
        return {"terms": [{"token": "CUDA", "mode": "word", "sound": "cooda"}]}

    monkeypatch.setattr(models, "complete", analyze)
    forms = pronunciation.plan(
        tmp_path,
        ["The CUDA-based kernel."],
        rows,
        {"0": ["CUDA kernel"]},
        {0: {"cue da": "CUDA"}},
        {"words": []},
        noop,
    )
    assert pronunciation.spoken("A CUDA-based kernel.", forms) == "A cooda-based kernel."
    assert pronunciation.spoken("A CUDA-based kernel.", {}) == "A CUDA-based kernel."


def test_approved_spelling_is_distinct_from_audio_and_control_tags():
    def word(term, sound):
        return {"token": term, "mode": "word", "sound": sound}

    forms = pronunciation.resolve(
        ["AXI", "IOP", "RISC-V", "bad7", "CPU", "IDs", "DMA"],
        [
            word("AXI", "ack-see"),
            word("IOP", "[slowly]"),
            word("bad7", "bad six"),
            word("RISC-V", "risk four"),
            word("CPU", "CPU is fast"),
            {"token": "ID", "mode": "letters", "sound": ""},
            word("DMA", "dma"),
            word("DMA", "dema"),
        ],
    )
    assert forms == {"AXI": "ack-see", "IDs": "I D's"}
    label = "AXI-based IDs, AXI."
    spoken = pronunciation.spoken(label, forms)
    spans = pronunciation.intervals(label, spoken, forms)
    assert [spoken[a : b + 1] for _, a, b in spans] == ["ack-see-based", "I D's,", "ack-see."]
    assert not pronunciation.intervals(label, spoken + " extra", forms)
    assert not pronunciation.candidates(["The result is -C."], {}, [])
    assert "-C" in pronunciation.candidates(["The suffix is -C."], {"1": "TL-C"}, [])


def test_duration_evidence_excludes_other_speakers():
    words = timed("CPU CPU CPU CPU GPU IP") + timed("CPU RAM", start=20, speaker="audience")
    index = listening.examples({"words": words})
    assert "RAM" not in index
    assert len(index["CPU"]) == 4 and all(a < 20 for a, b in index["CPU"])


@ffmpeg
@pytest.mark.parametrize("use_context", [False, True])
def test_local_alias_round_trip_from_ocr_to_muxed_captions(tmp_path, monkeypatch, use_context):
    folder = tmp_path / "copy"
    make_source(folder)
    words = timed("We can use the rock cache to avoid waiting for another memory read.", 1.0)
    second = "We need to wait for that read to complete before we continue."
    if use_context:
        second = "We need to check the rock cache again before we can continue."
    words += timed(second, 9.0)
    write(folder / "scribe-v2.json", {"words": words})
    write(folder / "slide-text.json", {"0": ["RoCC cache"]})

    def responses(folder, model, prompt, data, *args, **kwargs):
        if prompt == terminology.FIND:
            assert model == (models.EDITOR if use_context else models.REVIEWER)
            return {"changes": [guess("rock", "RoCC", 1 if use_context else 0)]}
        if prompt == adaptive.JUDGE:
            assert data["tests"][0]["candidate"] == "RoCC"
            return {"verdicts": [{"id": 0, "decision": "correct"}]}
        if model == models.ASTRA:
            return {"terms": [{"token": "RoCC", "mode": "word", "sound": "rock"}]}
        return review_fixture(folder, model, prompt, data)

    def rephrase(folder, settings, rows, part, *a):
        assert "RoCC" in rows[0].original and "rock" in rows[0].heard
        return {
            r.id: {
                "status": "approved",
                "reason": "scene",
                "text": "The RoCC cache lets us avoid waiting for another read.",
            }
            for r in part
            if r.id == 0
        }

    def say(folder, text, *args, **kwargs):
        assert text.text.startswith("The rock cache")
        return record_tone(folder, text, *args, **kwargs)

    monkeypatch.setattr(models, "complete", responses)
    monkeypatch.setattr(scenes, "rewrite", rephrase)
    monkeypatch.setattr(mix, "speak", say)
    routes = (
        {"terms": {"model": models.EDITOR, "effort": "low", "rates": [100, 500]}} if use_context else {}
    )
    key = pipeline.process(folder, pipeline.Settings(frequency=70, depth=70, routes=routes))
    version = read(folder / f"{key}.json")
    row = version["rows"][0]
    assert row["status"] == "changed" and row["pronunciations"] == {"RoCC": "rock"}
    assert "rock" in row["original"] and "RoCC" in row["interpreted"]
    assert "RoCC" in captions.webvtt(version["rows"])
    assert read(folder / "scribe-v2.json")["words"] == words
    assert video_hash(folder / "original.mp4") == video_hash(folder / f"{key}.mp4")
    assert verify.verify(folder) == 1


def test_prior_task_is_shown_to_reviewers_and_survives_rewording(tmp_path):
    from clarity import editor
    from clarity.style import PROFILES

    rows = phrases(
        "The task for today is training",
        "a classifier.",
        "The training classifier we saw earlier takes a while.",
    )
    fixes = interpret(rows, {})
    working = terminology.working_copy(rows, [(0, 0), (1, 1), (2, 2)], rows, fixes)
    row = working[2]
    assert row.original == "The example of training a classifier we saw earlier takes a while."
    assert row.activities == ("training a classifier",)
    beat = scenes.material(working, [row], {}, tmp_path, "wright")["beats"][0]
    assert beat["earlier_verbatim_examples"] == ("The task for today is training a classifier",)
    assert beat["required_activity"] == row.activities
    wrong = "The earlier classifier takes a while."
    assert scenes.guard(row, wrong, False, "wright") == "meaning"
    assert editor.validate(row, wrong, PROFILES["wright"]) == "meaning"
    assert not scenes.guard(row, "In our example, training a classifier takes a while.", False, "wright")
    separated = [replace(rows[0], after=4), *rows[1:]]
    assert not interpret(separated, {})


def test_numbered_labels_need_repeated_evidence_on_the_relevant_slide():
    rows = phrases("Read coun three and coun seven.", "Count seven and count seven.")
    names = {"count3", "count7", "count9"}
    assert pronunciation.numbered_forms(names, rows, {"0": "Fields count3 and count7"}) == {
        "count3": "coun three",
        "count7": "coun seven",
    }
    assert not pronunciation.numbered_forms(names, rows, {"2": "Fields count3 and count7"})
    assert not pronunciation.numbered_forms({"count7"}, rows, {"0": "count3", "1": "count7"})


def test_compound_product_reuses_an_attested_reading(tmp_path, monkeypatch):
    def answer(folder, data, model, effort):
        assert [item["token"] for item in data] == ["CUDA"]
        return [{"token": "CUDA", "mode": "word", "sound": "cooda"}]

    monkeypatch.setattr(pronunciation, "suggest", answer)
    forms = pronunciation.plan(
        tmp_path,
        ["Use the CUDALite-based compiler."],
        phrases("The CUDA library has several versions."),
        {},
        {},
        {"words": []},
        noop,
    )
    assert pronunciation.spoken("CUDALite-based", forms) == "cooda Lite-based"
    assert pronunciation.for_text("CUDALite-based", forms) == {"CUDALite": "cooda Lite"}


def test_solved_fields_never_consume_model_tokens(tmp_path, monkeypatch):
    calls = []

    def answer(folder, data, model, effort):
        calls.append([item["token"] for item in data])
        return [{"token": "CPU", "mode": "letters", "sound": ""}]

    monkeypatch.setattr(pronunciation, "suggest", answer)
    rows = phrases("Read coun three and coun seven.")
    ocr = {"0": ["Fields count3 and count7"]}
    args = (rows, ocr, {}, {"words": []}, noop)
    fixed = pronunciation.plan(tmp_path, ["Use count3 and count7."], *args)
    assert fixed == {"count3": "coun three", "count7": "coun seven"} and not calls
    mixed = pronunciation.plan(tmp_path, ["Use count3 and count7 with a CPU."], *args)
    assert calls == [["CPU"]] and mixed == {**fixed, "CPU": "C P U"}
