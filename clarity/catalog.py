"""Portable benchmark counts. The only path from a private report into a release."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator

from . import benchmark as b
from .common import ROOT, Problem, digest, read, write

SHARED = ROOT / "benchmarks" / "results.json"
LOCAL = SHARED.with_name("results.local.json")
Key = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Role = Literal["terms", "blocks", "scenes", "verify", "context"]
Stage = Literal["planning", "review", "delivery", "audit", "refine", "other"]
Percent = Annotated[int, Field(ge=0, le=100)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Span(Record):
    start: float = Field(ge=0)
    stop: float = Field(gt=0)


class Reference(Record):
    key: Key
    phrases: NonNegativeInt
    slides: NonNegativeInt
    fixes: NonNegativeInt
    short: NonNegativeInt
    scenes: NonNegativeInt
    pairs: NonNegativeInt
    labels: NonNegativeInt
    excluded: NonNegativeInt
    warning: bool


class Usage(Record):
    calls: int = Field(gt=0)
    input_tokens: NonNegativeInt
    output_tokens: NonNegativeInt
    cost: float = Field(ge=0)
    missing: NonNegativeInt


class Workload(Record):
    seconds: float = Field(gt=0)
    kind: Literal["recorded", "reconstructed"]
    frequency: Percent
    depth: Percent
    rows: dict[Role | Stage, Usage]


class Score(Record):
    hits: NonNegativeInt
    total: NonNegativeInt
    evidence: NonNegativeInt
    unsafe: NonNegativeInt
    incomplete: bool
    failed: bool
    calls: NonNegativeInt
    input_tokens: NonNegativeInt | None
    output_tokens: NonNegativeInt | None
    cost: float | None = Field(ge=0)

    @model_validator(mode="after")
    def check_counts(self):
        if max(self.hits, self.evidence, self.unsafe) > self.total:
            raise ValueError("Invalid benchmark counts.")
        if self.cost is not None and (not self.calls or None in (self.input_tokens, self.output_tokens)):
            raise ValueError("Missing usage data.")
        return self


class Measurement(Record):
    candidate: b.Candidate
    listening_votes: NonNegativeInt
    scores: dict[Role, Score]

    @property
    def identity(self):
        return self.candidate.model, self.candidate.effort


class Snapshot(Record):
    video_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    video_bytes: int = Field(gt=0)
    revision: int = Field(gt=0)
    clips: list[Span] = Field(min_length=1)
    threshold: Percent
    reference: Reference
    workload: Workload | None
    measurements: list[Measurement] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_series(self):
        end = 0
        for span in self.clips:
            if span.start < end or not 0 < span.stop - span.start <= 300:
                raise ValueError("Invalid or overlapping clips.")
            end = span.stop
        if len({r.identity for r in self.measurements}) != len(self.measurements):
            raise ValueError("Duplicate candidate.")
        if any(set(r.scores) != set(b.ROLES) for r in self.measurements):
            raise ValueError("Incomplete comparison.")
        return self

    @property
    def token(self):
        return "shared-" + digest(self.model_dump())

    def describe(self):
        spans = [s.model_dump() for s in self.clips]
        return {
            "id": self.token,
            "shared": True,
            "video_sha256": self.video_sha256,
            "title": f"Shared · {self.video_sha256[:12]}",
            "settings": {
                "start": spans[0]["start"],
                "stop": spans[-1]["stop"],
                **({"spans": spans} if len(spans) > 1 else {}),
                "threshold": self.threshold,
                "candidates": [m.candidate.model_dump() for m in self.measurements],
            },
        }

    def report(self):
        result = {
            **self.describe(),
            "revision": self.revision,
            "roles": list(b.ROLES),
            "reference": {
                **self.reference.model_dump(),
                "warning": "The reference had exclusions or warnings." if self.reference.warning else "",
            },
            "workload": self.workload.model_dump() if self.workload else None,
            "judgments": {},
            "listening_votes": sum(m.listening_votes for m in self.measurements),
            "runs": [
                {
                    k: {**t.model_dump(), "error": "Unavailable" if t.failed else ""}
                    for k, t in m.scores.items()
                }
                for m in self.measurements
            ],
        }
        return b.recommend(result, self.threshold)


class Archive(Record):
    schema_version: Literal[1] = 1
    results: list[Snapshot] = Field(default_factory=list)

    def merge(self, incoming):
        """Extend comparable rows only. Retain independent snapshots on conflicting measurements."""
        for old in self.results:
            if old.model_dump(exclude={"measurements", "threshold"}) != incoming.model_dump(
                exclude={"measurements", "threshold"}
            ):
                continue
            index = {m.identity: m for m in old.measurements}
            if any(m.identity in index and m != index[m.identity] for m in incoming.measurements):
                continue
            new = [m for m in incoming.measurements if m.identity not in index]
            old.measurements.extend(new)
            return old, bool(new)
        self.results.append(incoming)
        return incoming, True


class Notebook(Record):
    schema_version: Literal[1] = 1
    results: dict[Key, Snapshot] = Field(default_factory=dict)


def load(path, cls):
    if path.resolve() != path:
        raise Problem("Benchmark files must be regular files inside benchmarks/.")
    try:
        if not path.exists():
            return cls()
        data = read(path)
        if not isinstance(data, dict) or set(data) != {"schema_version", "results"}:
            raise ValueError("Incomplete results file.")
        return cls.model_validate(data)
    except (OSError, ValueError):
        raise Problem(f"Check the format of benchmarks/{path.name}. No results were overwritten.") from None


def shared(token):
    for item in load(SHARED, Archive).results:
        if item.token == token:
            return item
    raise Problem("This comparison changed. Refresh the list of benchmarks.")


def merge(token):
    item = load(LOCAL, Notebook).results.get(token)
    if not item:
        raise Problem("Select a completed local benchmark to merge.")
    archive = load(SHARED, Archive)
    result, changed = archive.merge(item)
    if changed:
        write(SHARED, archive.model_dump(), pretty=True)
    return {"id": result.token, "changed": changed}


@lru_cache(maxsize=128)
def _sha256(video, stamp):
    with video.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def identify(folder):
    video = folder / "original.mp4"
    if video.is_symlink() or not video.is_file():
        raise Problem("The original lecture is unavailable.")
    stat = video.stat()
    return {
        "video_sha256": _sha256(video, (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)),
        "video_bytes": stat.st_size,
    }


def matches(folder, snapshot):
    video = folder / "original.mp4"
    return (
        video.is_file()
        and not video.is_symlink()
        and video.stat().st_size == snapshot.video_bytes
        and identify(folder)["video_sha256"] == snapshot.video_sha256
    )


def project(report):
    """Build from explicit fields only. No title, source IDs, cases, paths or provider messages."""
    settings = report["settings"]
    profile = report["workload"]
    if profile:
        profile = Workload(
            **{key: profile[key] for key in ("seconds", "kind", "depth", "frequency")},
            rows={
                k: Usage(**{f: row[f] for f in Usage.model_fields}) for k, row in profile["rows"].items()
            },
        )
    reference = report["reference"]
    measurements = []
    for spec, run in zip(settings["candidates"], report["runs"], strict=True):
        candidate = b.Candidate.model_validate(spec)
        a, z = candidate.rates
        measurements.append(
            Measurement(
                candidate=candidate.model_copy(update={"input_price": a / 1000, "output_price": z / 1000}),
                listening_votes=sum(c.get("heard") is not None for c in run["context"]["cases"]),
                scores={
                    role: Score(
                        failed=bool(row["error"]),
                        **{k: row[k] for k in Score.model_fields if k != "failed"},
                    )
                    for role, row in run.items()
                },
            )
        )
    return Snapshot(
        video_sha256=report["video_sha256"],
        video_bytes=report["video_bytes"],
        revision=report["revision"],
        clips=settings.get("spans") or [{"start": settings["start"], "stop": settings["stop"]}],
        threshold=settings["threshold"],
        reference=Reference(
            **{k: reference[k] for k in Reference.model_fields if k != "warning"},
            warning=bool(reference.get("warning")),
        ),
        workload=profile,
        measurements=measurements,
    )


def record(report):
    notebook = load(LOCAL, Notebook)
    notebook.results[report["id"]] = project(report)
    write(LOCAL, notebook.model_dump(), pretty=True)


class Replay(Record):
    repeat: str = Field(pattern=r"^shared-[a-f0-9]{32}$")
    candidates: list[b.Candidate] = Field(min_length=1)
    threshold: Percent

    def studies(self, folder):
        snapshot = shared(self.repeat)
        if snapshot.revision != b.REVISION or not matches(folder, snapshot):
            raise Problem(
                "Repeating this benchmark requires the same original video and benchmark revision."
            )
        return snapshot, [
            b.Study(**span.model_dump(), candidates=self.candidates, threshold=self.threshold)
            for span in snapshot.clips
        ]
