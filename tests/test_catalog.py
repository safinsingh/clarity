"""Portable benchmark results must keep their meaning without retaining lecture content."""

import hashlib
import json
from copy import deepcopy

import pytest
from test_services import request

from clarity import benchmark as b
from clarity import catalog, web
from clarity.common import ROOT, Problem, digest, read, write

HEADERS = {"X-Clarity": "1"}


@pytest.fixture
def report():
    folder = web.LIBRARY / "abcDE_fg123"
    folder.mkdir(parents=True)
    (folder / "original.mp4").write_bytes(b"first")
    write(folder / "lecture.json", {"current": "private-version"})
    ref = {k: 2 for k in catalog.Reference.model_fields}
    ref.update(key=digest("reference"), warning="private reference message")
    usage = {
        "calls": 1,
        "input_tokens": 400,
        "output_tokens": 20,
        "cost": 0.0005,
        "missing": 0,
        "private": True,
        "cached": 0,
        "seconds": 1,
    }
    result = {
        "id": "c" * 32,
        "code": folder.name,
        "title": "private lecture",
        "created": "private date",
        "revision": b.REVISION,
        **catalog.identify(folder),
        "roles": list(b.ROLES),
        "reference": ref,
        "settings": b.Study(
            start=3, stop=15, candidates=[b.Candidate(model="future", input_price=1, output_price=5)]
        ).model_dump(),
        "judgments": {digest("private word", "private pronunciation"): True},
        "workload": {
            "seconds": 60,
            "kind": "recorded",
            "frequency": 70,
            "depth": 70,
            "rows": {"context": usage},
            "version": "private-version",
        },
    }
    case = {"ok": True, "label": "private word", "extra": False, "output": "private pronunciation"}
    run = {role: {**usage, "error": "", "cases": [dict(case) for _ in range(4)]} for role in b.ROLES}
    run["context"]["cases"][-1].update(ok=False, label="private missed word")
    run["verify"]["cases"][0]["decision"] = "missing"
    run["scenes"]["error"] = "private provider error"
    run["blocks"]["cases"][1]["unsafe"] = True
    result["runs"] = [run]
    return b.recommend(result, 75)


def test_checked_in_scores_are_valid_and_readable_without_a_library():
    archive = catalog.load(ROOT / "benchmarks" / "results.json", catalog.Archive)
    assert archive.results
    for item in archive.results:
        data = item.report()
        assert set(data["choices"]) == set(b.ROLES)
        assert len(data["runs"]) == len(data["settings"]["candidates"])
        assert "cases" not in json.dumps(data)


def test_selected_merge_is_redacted_idempotent_and_regrades_offline(report):
    catalog.record(report)
    second = deepcopy(report)
    second["id"] = "d" * 32
    second["settings"]["candidates"][0]["model"] = "next-model"
    catalog.record(second)
    assert len(read(catalog.LOCAL)["results"]) == 2
    assert not catalog.SHARED.exists()
    url = "/api/benchmarks/" + report["id"] + "/merge"
    assert request("POST", url, json={}).status_code == 403
    merged = request("POST", url, headers=HEADERS, json={}).json()
    assert merged["changed"]
    public = catalog.SHARED.read_text()
    assert all(
        s not in public
        for s in ["next-model", "private", report["code"], report["id"], "cases", "judgments"]
    )
    assert catalog.merge(report["id"]) == {"id": merged["id"], "changed": False}
    assert catalog.SHARED.read_text() == public
    path = "/api/benchmarks/" + merged["id"]
    data = request("GET", path).json()
    assert data["can_repeat"] and "code" not in data
    assert data["video_sha256"] == hashlib.sha256(b"first").hexdigest()
    assert data["choices"] == report["choices"] and data["choices"]["context"] == 0
    assert data["listening_votes"] == 3
    for k in b.ROLES:
        for field in ["hits", "total", "reason", "score", "cost"]:
            assert data["runs"][0][k][field] == report["runs"][0][k][field]
    assert (
        request("POST", path + "/grade", headers=HEADERS, json={"threshold": 76}).json()["choices"][
            "context"
        ]
        is None
    )
    assert (
        request("POST", path + "/grade", headers=HEADERS, json={"threshold": 0, "key": "x"}).status_code
        == 400
    )
    assert request("POST", path + "/listen", headers=HEADERS, json={"key": "x"}).status_code == 400
    assert catalog.SHARED.read_text() == public
    updated = catalog.merge(second["id"])
    assert updated["changed"] and len(catalog.shared(updated["id"]).measurements) == 2
    assert not catalog.merge(report["id"])["changed"]
    assert len(web.studies()["reports"]) == 1


def test_conflicting_evidence_or_scores_are_kept_separate(report):
    archive = catalog.Archive()
    snapshot = catalog.project(report)
    archive.merge(snapshot)
    for path, value in [
        ("video_sha256", "f" * 64),
        ("revision", 99),
        ("reference.key", "1" * 32),
        ("workload.seconds", 61),
        ("measurements.0.scores.context.hits", 2),
    ]:
        other = snapshot.model_dump()
        target = other
        *fields, key = path.split(".")
        for f in fields:
            target = target[int(f) if f.isdigit() else f]
        target[key] = value
        changed = catalog.Snapshot.model_validate(other)
        assert archive.merge(changed)[1]
        assert not archive.merge(changed)[1]
    assert len(archive.results) == 6 and archive.results[0].report()["choices"]["context"] == 0


def test_repeat_checks_contents_and_uses_only_requested_models(report):
    catalog.record(report)
    token = catalog.merge(report["id"])["id"]
    folder = web.LIBRARY / report["code"]
    replay = catalog.Replay(repeat=token, candidates=[b.Candidate(model=b.models.EDITOR)], threshold=80)
    _, studies = replay.studies(folder)
    assert [(s.start, s.stop, s.threshold, s.candidates) for s in studies] == [
        (3, 15, 80, replay.candidates)
    ]
    (folder / "original.mp4").write_bytes(b"other")
    assert not web.saved_report(token)["can_repeat"]
    with pytest.raises(Problem):
        replay.studies(folder)
    assert (
        request("POST", "/api/benchmarks/" + token + "/repeat", headers=HEADERS, json={}).status_code == 400
    )


def test_pooled_feedback_stays_scoped_to_the_right_clip(report, monkeypatch):
    folder = web.LIBRARY / report["code"]
    studies = [b.Study(**dict(report["settings"], start=i, stop=i + 12)) for i in [3, 20]]

    def part(folder, study, *args):
        r = deepcopy(report)
        r["reference"]["key"] = digest(study.start)
        r["settings"] = study.model_dump()
        write(web.feedback_path(r), {digest("private word", "private pronunciation"): study.start == 3})
        return r

    monkeypatch.setattr(b, "execute", part)
    pooled = b.compare_clips(folder, studies)
    pooled["judgments"] = web.listening_feedback(pooled)
    b.recommend(pooled, 75)
    assert pooled["runs"][0]["context"]["hits"] == 3
    assert pooled["runs"][0]["terms"]["evidence"] == 1
    combined = catalog.project(pooled)
    assert combined.measurements[0].listening_votes == 6
    assert len(combined.clips) == 2 and combined.measurements[0].scores["context"].calls == 2


def test_bad_or_linked_files_cannot_be_merged(report, tmp_path):
    catalog.record(report)
    write(catalog.SHARED, {"schema_version": 2, "results": []})
    with pytest.raises(Problem):
        catalog.merge(report["id"])
    assert read(catalog.SHARED)["schema_version"] == 2
    catalog.SHARED.unlink()
    catalog.SHARED.symlink_to(tmp_path / "outside")
    with pytest.raises(Problem):
        catalog.merge(report["id"])
    assert not (tmp_path / "outside").exists()
    catalog.SHARED.unlink()
    raw = read(catalog.LOCAL)
    raw["results"][report["id"]]["reference"]["transcript"] = "private"
    write(catalog.LOCAL, raw)
    with pytest.raises(Problem):
        catalog.merge(report["id"])
    assert not catalog.SHARED.exists()
