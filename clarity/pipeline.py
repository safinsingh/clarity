"""Incremental lecture processing. Expensive stages keep immutable intermediate results."""

from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import (
    audit,
    captions,
    controls,
    editor,
    eleven,
    media,
    mix,
    models,
    pronunciation,
    prosody,
    scenes,
    terminology,
    visual,
    windows,
    workload,
)
from .common import Problem, digest, noop, read, write
from .phrases import Phrase, phrases
from .style import PROFILES

REVISION = 2
TERMINOLOGY_REVISION = 1
SCENE_QUALITY = 5  # Review terminology against the original speech and prior examples.


@dataclass(frozen=True)
class Settings:
    profile: str = "wright"
    voice: str = "river"
    start: float = 0
    stop: float = 0
    frequency: int = controls.DEFAULT_FREQUENCY
    depth: int = controls.DEFAULT_DEPTH
    ranges: tuple[tuple[float, float], ...] = ()
    parent: str = ""
    manual: bool = False
    style_notes: str = ""
    voice_cues: dict[str, str] = field(default_factory=dict)
    routes: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.profile not in PROFILES:
            raise Problem("Choose an available teaching style.")
        eleven.resolve_voice(self.voice)
        if (
            not isinstance(self.style_notes, str)
            or len(self.style_notes) > 1200
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", self.style_notes)
        ):
            raise Problem("Keep teaching notes under 1,200 characters of plain text.")
        notes = self.style_notes.strip()
        if " ".join(notes.split()) == " ".join(PROFILES[self.profile].direction.split()):
            notes = ""
        object.__setattr__(self, "style_notes", notes)
        object.__setattr__(self, "voice_cues", prosody.overrides(self.profile, self.voice_cues))
        if not (0 <= self.start <= 36000 and (self.stop == 0 or self.start < self.stop <= 36000)):
            raise Problem("Choose the whole lecture or a valid time interval.")
        if not (0 <= self.frequency <= 100 and 0 <= self.depth <= 100):
            raise Problem("Set both narration sliders between 0 and 100.")
        if self.manual or not self.frequency:
            object.__setattr__(self, "routes", {})
        if self.manual and (self.start or self.stop or self.ranges):
            raise Problem("Start with a transcript or choose a section of an existing mix.")
        if (self.ranges or self.parent) and (
            not (self.ranges and re.fullmatch("[0-9a-f]{16}", self.parent)) or self.start or self.stop
        ):
            raise Problem("Highlight a range on a saved version of the lecture.")
        object.__setattr__(self, "ranges", controls.normalize_ranges(self.ranges, 36000))

    @property
    def by_scene(self):
        return self.depth >= 65 and self.frequency > 0 and not self.manual

    @property
    def custom(self):
        return (
            bool(self.ranges)
            or self.frequency != controls.DEFAULT_FREQUENCY
            or self.depth != controls.DEFAULT_DEPTH
        )

    def metadata(self):
        """Maintain the cache keys of earlier directed mixes, including saved previews."""
        fields = dict(asdict(self), expressive=True, explicit=False)
        fields.pop("routes")
        if self.routes:
            fields["model_config_id"] = model_config_id(self.routes)
        for name in ("voice_cues", "style_notes"):
            if not fields[name]:
                del fields[name]
        return fields

    def version_id(self):
        fields = self.metadata()
        # A fresh narration must not reuse or overwrite a mix made with fixed aliases.
        if not self.manual and self.frequency:
            fields["terminologyRevision"] = TERMINOLOGY_REVISION
            fields["paceRevision"] = 1
        if self.by_scene:
            fields["sceneRevision"] = 1
        if not self.manual:
            del fields["manual"]
        # Retain cache identity for the original conservative preset.
        if not self.custom:
            for name in ("frequency", "depth", "ranges", "parent"):
                del fields[name]
        for name in ("start", "stop"):
            fields[name] = float(fields[name]) if fields[name] else 0
        return digest(REVISION, fields)[:16]


def model_config_id(routes):
    # Price changes alone do not invalidate saved audio.
    return digest({k: (v["model"], v["effort"]) for k, v in routes.items()})[:16] if routes else ""


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def register(folder: Path, title, kind="file", info=None):
    info = info or media.probe(folder / "original.mp4")
    title = re.sub(r"[\x00-\x1f]+", " ", title).strip()[:220] or "Untitled lecture"
    meta = {
        "id": folder.name,
        "title": title,
        "kind": kind,
        "duration": info["duration"],
        "video": info["video"],
        "created": now(),
        "versions": [],
        "current": None,
    }
    write(folder / "lecture.json", meta)
    return meta


def prepare(folder, report=noop, check=noop):
    path = folder / "original.mp4"
    meta = read(folder / "lecture.json")
    length = meta["duration"]
    report(0.12, "Reading the recording", "Preparing a speech track")
    speech = media.extract(path)
    check()
    report(0.15, "Listening for speech", "Matching words to the lecture clock")
    data = eleven.scribe(speech)
    check()
    changed, views, ocr = [], [], {}
    if meta["video"]:
        report(0.24, "Finding slide changes", "Protecting the visual timeline")
        changed = visual.scan(
            path, length, lambda f: report(0.24 + 0.08 * f, "Finding slide changes", f"{f:.0%} scanned")
        )
        views = visual.stills(
            path,
            changed,
            length,
            lambda f: report(0.32 + 0.04 * f, "Reading the slides", "Capturing stable frames"),
        )
        ocr = visual.read_slides(
            path,
            views,
            lambda f: report(0.36 + 0.03 * f, "Reading the slides", "Checking technical terms locally"),
        )
    rows = phrases(data, changed, views, length)
    for v in views:
        lines = ocr.get(str(v["id"]), [])
        title = next(
            (
                s.strip(" •")
                for s in lines[:5]
                if 4 <= len(s.strip()) < 95 and not re.search(r"www\.|https?://|\.edu/", s)
            ),
            None,
        )
        v["title"] = title or ""
    records = [r.row() for r in rows]
    captions.original_cues(data, changed, length, records)
    write(
        folder / "timeline.json",
        {"cuts": changed, "views": views, "wave": media.waveform(path), "rows": records},
    )
    if views:
        meta["cover"] = next((v["id"] for v in views if v["stop"] - v["start"] > 5), views[0]["id"])
        write(folder / "lecture.json", meta)
    check()
    return rows, ocr


def _parallel(items, workers, process, check):
    # Limit active external calls. A cancellation never submits new paid work.
    def wrapped(item):
        check()
        return item, process(item)

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="clarity") as pool:
        futures = [pool.submit(copy_context().run, wrapped, item) for item in items]
        try:
            for done in as_completed(futures):
                yield done.result()
        finally:
            for pending in futures:
                pending.cancel()


def _count(n, item):
    return f"{n} {item}" if n == 1 else f"{n} {item}s"


def decisions(folder, settings, rows, ocr, report=noop, check=noop):
    results = {}
    if settings.by_scene:
        parts = list(windows.groups(rows, settings))

        def rethink(part):
            return scenes.rewrite(folder, settings, rows, part, ocr, check)

        report(0.4, "Rewording complete explanations", "Planning each passage on its original slide")
        for i, (_, items) in enumerate(_parallel(parts, 3, rethink, check), 1):
            for n, decision in items.items():
                if decision["status"] == "approved" and windows.fragment(rows, n):
                    decision = {"status": "protected", "reason": "fragment"}
                results[n] = decision
            report(
                0.40 + 0.29 * i / len(parts),
                "Checking each explanation",
                f"{i} of {_count(len(parts), 'section')} reviewed",
            )
        return results
    wanted = {
        r.id
        for r in rows
        if not r.reason
        and r.start >= settings.start
        and (not settings.stop or r.end <= settings.stop)
        and (not settings.ranges or controls.included(r, settings.ranges))
    }
    if settings.manual or not settings.frequency or not wanted:
        return {}
    groups = sorted({i // 32 * 32 for i in wanted})
    if settings.custom:
        independent = sorted(n for n in wanted if not editor.final_guard(rows[n], rows[n].original))
        groups = [independent[i : i + 10] for i in range(0, len(independent), 10)]

    def draft(start):
        if settings.custom:
            return controls.controlled(folder, rows, start, ocr, settings, check)
        return editor.edit_batch(
            folder, rows, rows[start : start + 32], ocr, settings.profile, settings.style_notes, check=check
        )

    report(0.4, "Editing for the ear", "Checking meaning against the source")
    for i, (_, items) in enumerate(_parallel(groups, 3, draft, check), 1):
        results.update((n, d) for n, d in items.items() if n in wanted)
        report(
            0.40 + 0.29 * i / len(groups),
            "Editing for the ear",
            f"{i} of {_count(len(groups), 'section')} reviewed",
        )
    # Revisit only complete, tangled thoughts the inexpensive pass left unclassified.
    extra = [
        r.id
        for r in rows
        if not settings.custom
        and r.id in wanted
        and results.get(r.id, {}).get("reason") in (None, "meaning")
        and editor.effortful(r)
    ]

    def refine(i):
        return editor.second_look(
            folder, rows, extra[i : i + 9], ocr, settings.profile, settings.style_notes, check
        )

    for _, changes in _parallel(range(0, len(extra), 9), 3, refine, check):
        results.update(changes)
        report(0.695, "Checking difficult passages", "Reviewing precision and cadence")
    for n, d in list(results.items()):
        if d["status"] == "approved":
            reason = editor.final_guard(rows[n], d["text"])
            if n and rows[n - 1].reason == "speaker" and rows[n].before < 1.25:
                reason = "speaker"
            if reason:
                results[n] = {"status": "protected", "reason": reason}
    return results


def perform(folder, settings, rows, results, report=noop, check=noop):
    targets = [i for i, res in sorted(results.items()) if res["status"] == "approved"]
    lines = {i: results[i]["text"] for i in targets}
    clips = {}
    issues = []
    readings = {n: pronunciation.spoken(t, results[n].get("pronunciations")) for n, t in lines.items()}
    if targets:
        # Keep literal brackets out of the audio tag interpreter.
        for n, text in list(readings.items()):
            if "[" in text or "]" in text:
                results[n] = {"status": "protected", "reason": "format"}
                del readings[n]
        targets = list(readings)
        report(0.70, "Directing the narration", "Choosing where to change pace and emphasis")
        for i in range(0, len(targets), 10):
            check()
            batch = {n: readings[n] for n in targets[i : i + 10]}
            readings.update(
                prosody.plan(folder, batch, settings.profile, settings.style_notes, settings.voice_cues)
            )

    def speak_one(n):
        try:
            fit = mix.fit_continuous if settings.by_scene else mix.fit

            return fit(
                folder,
                rows[n],
                readings[n],
                settings.voice,
                settings.profile,
                "",
                "",
                check,
            )
        except Problem as e:
            return e

    report(0.70, "Recording changes", f"{_count(len(targets), 'passage')} approved")
    for i, (n, clip) in enumerate(_parallel(targets, 2, speak_one, check), 1):
        if isinstance(clip, Problem):
            results[n] = {"status": "protected", "reason": "unavailable"}
            issues.append(str(clip))
            if len(issues) >= 3 and not clips:
                raise Problem(issues[-1])
        elif clip is None:
            results[n] = {"status": "protected", "reason": "timing"}
        else:
            clips[n] = clip
        report(
            0.70 + 0.18 * i / len(targets),
            "Recording changes",
            f"{i} of {_count(len(targets), 'passage')} checked for timing",
        )
    if issues and not clips:
        raise Problem(issues[-1])
    return clips, issues


def preview_line(folder, version, n, settings):
    """Audition a saved edit in its original time window, without starting a new mix."""
    rows = version["rows"]
    if not 0 <= n < len(rows) or rows[n]["status"] != "changed" or rows[n]["id"] != n:
        raise Problem("Choose a saved narration change to preview.")
    row = rows[n]
    phrase = Phrase(n, row["start"], row["end"], row["original"], row.get("slide"), 0, 0, "", ())
    spec = row["audio"]
    old = version["summary"]["settings"]
    if (
        settings.voice == spec.get("voice", old["voice"])
        and settings.profile == spec.get("profile", old["profile"])
        and "model" in spec
        and settings.style_notes == old.get("style_notes", "")
        and settings.voice_cues == old.get("voice_cues", {})
    ):
        return mix.restore(folder, phrase, spec, settings.profile)
    scene = row["reason"] == "scene"
    text = pronunciation.spoken(row["text"], pronunciation.recorded(folder, row))
    if "[" in text or "]" in text:
        raise Problem("Choose an edit without brackets for the voice preview.")
    with models.production(settings.routes):
        text = prosody.plan(folder, {n: text}, settings.profile, settings.style_notes, settings.voice_cues)[
            n
        ]
    fit = mix.fit_continuous if scene else mix.fit
    clip = fit(folder, phrase, text, settings.voice, settings.profile)
    if clip is None:
        raise Problem("This reading didn’t fit the passage. Try another voice or use Preview.")
    return clip


def activate(folder, key):
    meta = read(folder / "lecture.json")
    if not any(v["id"] == key for v in meta["versions"]):
        raise Problem("This mix is unavailable.")
    meta["current"] = key
    write(folder / "lecture.json", meta)


def parent_mix(folder, meta, settings):
    if not settings.ranges:
        return None
    controls.normalize_ranges(settings.ranges, meta["duration"])
    if not any(v["id"] == settings.parent for v in meta["versions"]):
        raise Problem("Open the saved version you want to clarify.")
    parent = read(folder / f"{settings.parent}.json")
    if not parent:
        raise Problem("That version is unavailable. Try another saved mix.")
    return parent


def reuse_verified(folder, meta, settings, rows, results, clips, check):
    """A stronger edit may fail. Keep an already approved natural take when compatible.

    This is a local cache lookup, never a second paid pass. The listener's explicit
    selection, requested light touch and any doubt about the source take priority.
    """
    if (
        settings.manual
        or settings.by_scene
        or settings.ranges
        or settings.frequency < 45
        or settings.depth < 40
    ):
        return
    for start, stop in dict.fromkeys([(settings.start, settings.stop), (0, 0)]):
        base = Settings(
            profile=settings.profile,
            voice=settings.voice,
            style_notes=settings.style_notes,
            voice_cues=settings.voice_cues,
            routes=settings.routes,
            start=start,
            stop=stop,
        ).version_id()
        if not any(v["id"] == base for v in meta["versions"]):
            continue
        old = read(folder / f"{base}.json")
        if not old or len(old["rows"]) != len(rows):
            continue
        for row, previous in zip(rows, old["rows"]):
            n = row.id
            if (
                n in clips
                or row.reason
                or previous["status"] != "changed"
                or row.start < settings.start
                or (settings.stop and row.end > settings.stop)
                or results.get(n, {}).get("reason") in ("unclear", "fragment", "speaker", "unavailable")
                or (row.start, row.end, row.original)
                != (previous["start"], previous["end"], previous["original"])
                or editor.validate(row, previous["text"], PROFILES[settings.profile])
                or editor.final_guard(row, previous["text"])
            ):
                continue
            check()
            try:
                clips[n] = mix.restore(folder, row, previous["audio"], settings.profile)
            except Problem:
                continue
            results[n] = {
                "status": "approved",
                "reason": previous["reason"],
                "text": previous["text"],
                "pronunciations": pronunciation.recorded(folder, previous),
            }


def inherit(folder, parent, spans, rows, results, clips, check):
    """Preserve preceding edits outside the selection without re-synthesizing their audio."""
    if not parent:
        return {}
    previous = {(r["start"], r["end"]): r for r in parent["rows"]}
    kept = {}
    for row in rows:
        if controls.included(row, spans):
            continue
        check()
        old = previous.get((row.start, row.end))
        if not old or old["original"] != row.original:
            raise Problem("The transcript has changed. Make a fresh mix before clarifying a section.")
        old = {**old, "id": row.id}
        kept[row.id] = old
        if old["status"] == "changed":
            spec = old["audio"]
            for key in ("profile", "voice"):
                spec.setdefault(key, parent["summary"]["settings"][key])
            clips[row.id] = mix.restore(folder, row, spec, spec["profile"])
            results[row.id] = {"status": "approved", "reason": old["reason"], "text": old["text"]}
    return kept


def audit_takes(folder, settings, rows, ocr, results, clips, report=noop, check=noop):
    ids = sorted(clips)

    def examine(i):
        return audit.review(folder, rows, ids[i : i + 6], ocr, results, check)

    groups = range(0, len(ids), 6)
    if not groups:
        return
    report(0.88, "Checking final readings", "Reviewing technical terms and voice transitions")
    for i, (_, rejected) in enumerate(_parallel(groups, 3, examine, check), 1):
        for n, reason in rejected.items():
            results[n] = {"status": "protected", "reason": reason}
            clips.pop(n)
        report(
            0.88 + 0.01 * i / len(groups),
            "Checking final readings",
            f"{i} of {_count(len(groups), 'section')} checked",
        )


def process(folder: Path, settings: Settings, report=noop, check=noop):
    meter = workload.Meter()
    with models.production(settings.routes, meter) as fallback:
        key = _process(folder, settings, report, check, fallback)
    meter.save(folder, key, settings)
    return key


def _process(folder, settings, report, check, fallback):
    key = settings.version_id()
    source = folder / "original.mp4"
    meta = read(folder / "lecture.json")
    manifest = folder / f"{key}.json"
    track = folder / f"{key}.mp4"
    match = next((v for v in meta["versions"] if v["id"] == key), None)
    quality = SCENE_QUALITY if settings.by_scene else audit.QUALITY
    if (
        match
        and match.get("quality") == quality
        and manifest.is_file()
        and (not match["changes"] or track.is_file())
        and not match.get("warnings")
    ):
        activate(folder, key)
        return key
    if settings.start >= meta["duration"]:
        raise Problem("The sample starts after the lecture ends.")
    parent = parent_mix(folder, meta, settings)
    original_rows, ocr = prepare(folder, report, check)
    rows, parts = windows.layout(original_rows, settings, parent)
    speech = read(folder / "scribe-v2.json")
    changes = {}
    # A transcript-only import does not require a language model or another audio pass.
    if not settings.manual and settings.frequency:
        detail = "Comparing speech with slides and repeated examples"
        if settings.routes.get("terms", {}).get("model") == models.EDITOR:
            detail = "Rechecking missed names against the slides and nearby speech"
        report(0.395, "Checking terminology", detail)
        changes = terminology.discover(folder, original_rows, ocr, settings, check)
    evidence = None
    if settings.routes.get("terms", {}).get("model") == models.EDITOR:
        evidence = [r for r in original_rows if windows.in_scope(r, settings)]
    working = terminology.working_copy(rows, parts, original_rows, changes, evidence=evidence)
    notes = []
    if parent:
        report(0.398, "Clarifying the selection", "Checking the explanation against the highlighted words")
        notes = controls.notes(
            folder, terminology.normalized_speech(speech, original_rows, changes), settings, check
        )
        notes.extend(
            n
            for n in parent.get("notes", [])
            if not any(start < n["end"] and n["start"] < stop for start, stop in settings.ranges)
        )
        notes.sort(key=lambda n: n["start"])
    results = decisions(folder, settings, working, ocr, report, check)
    check()
    scripts = [r["text"] for r in results.values() if r["status"] == "approved"]
    if scripts:
        report(0.695, "Checking pronunciation", "Matching names and abbreviations to the speaker")
        forms = pronunciation.plan(folder, scripts, original_rows, ocr, changes, speech, check)
        for result in results.values():
            if result["status"] == "approved":
                result["pronunciations"] = pronunciation.for_text(result["text"], forms)
    check()
    if any(r["status"] == "approved" for r in results.values()) or (
        parent and parent["summary"]["changes"]
    ):
        media.check_space(source, meta["duration"])
    clips, issues = perform(folder, settings, rows, results, report, check)
    check()
    reuse_verified(folder, meta, settings, working, results, clips, check)
    kept = inherit(folder, parent, settings.ranges, rows, results, clips, check)

    def review(viable):
        chosen = {n: clip for n, clip in viable.items() if n not in kept}
        if not settings.by_scene:
            audit_takes(folder, settings, working, ocr, results, chosen, report, check)
        # Scene scripts passed independent review against the unabridged source
        # and their adjacent lines before synthesis. No text changes after that.
        for n in list(viable):
            if n not in chosen and n not in kept:
                del viable[n]

    count = 0
    if clips:
        media.check_space(source, meta["duration"])
        report(0.88, "Finding quiet transitions", "Matching the narrator’s volume to the lecturer")
        count = mix.render(
            source,
            track,
            meta["duration"],
            rows,
            results,
            clips,
            lambda f: report(0.89 + 0.10 * f, "Mixing the track", "Aligning each slide with the narration"),
            review=review,
        )
    check()
    manifest_rows = []
    for row in rows:
        data = {**row.row(), **results.get(row.id, {})}
        if working[row.id].heard:
            data["interpreted"] = working[row.id].original
        if data["status"] == "approved":
            raise Problem("A recording was not checked. The previous version is still available.")
        if row.id in kept:
            old = kept[row.id]
            if old["status"] == "changed" and (
                data["status"] != "changed"
                or any(old["audio"].get(k) != v for k, v in data["audio"].items())
            ):
                raise Problem(
                    "Could not preserve a previous edit. Your earlier version is still available."
                )
            data = old
        elif data["status"] == "changed":
            data["audio"].update(profile=settings.profile, voice=settings.voice)
            take = read(clips[row.id].take.with_suffix(".json"))
            data["audio"]["model"] = take.get("model", "eleven_multilingual_v2")
        manifest_rows.append(data)
    summary = {
        "id": key,
        "quality": quality,
        "created": now(),
        "settings": settings.metadata(),
        "changes": count,
        "protected": dict(Counter(d["reason"] for d in manifest_rows if d["status"] == "protected")),
        "changedSeconds": round(
            sum(r["end"] - r["start"] for r in manifest_rows if r["status"] == "changed"), 2
        ),
        "warnings": len(issues),
    }
    if fallback.is_set():
        summary["fallback_model"] = models.anthropic.DEFAULT
    summary["directed"] = sum(r.get("audio", {}).get("model") == "eleven_v4" for r in manifest_rows)
    if not settings.manual and settings.frequency:
        summary["terminologyRevision"] = TERMINOLOGY_REVISION
        summary["paceRevision"] = 1
    if settings.by_scene:
        summary["sceneRevision"] = 1
    if settings.ranges:
        summary["rangeChanges"] = sum(
            d["status"] == "changed" and d["id"] not in kept for d in manifest_rows
        )
    timeline = read(folder / "timeline.json")
    for r, (a, b) in zip(manifest_rows, parts, strict=True):
        r["cues"] = [cue for row in timeline["rows"][a : b + 1] for cue in row["cues"]]
    captions.add_mix_cues(folder, [r for r in manifest_rows if r["id"] not in kept], settings.profile)
    for entry in manifest_rows:
        if (
            entry["status"] == "changed"
            and " ".join(c["text"] for c in entry.get("spokenCues", [])) != entry["text"]
        ):
            raise Problem("A recording could not be matched to its captions. The previous mix is safe.")
    meta = read(folder / "lecture.json")
    write(manifest, {"summary": summary, "rows": manifest_rows, "notes": notes, "terminology": changes})
    meta["versions"] = [summary] + [v for v in meta["versions"] if v["id"] != key]
    meta["current"] = key
    write(folder / "lecture.json", meta)
    report(1, "Ready", f"{_count(count, 'passage')} clarified")
    return key


def import_source(folder: Path, kind, title="", report=noop, check=noop):
    meta = read(folder / "lecture.json")
    if meta and (folder / "original.mp4").is_file():
        return meta
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if kind == "youtube":
        report(0.01, "Importing from YouTube", "Getting the recording")
        src, title = media.download(
            folder.name,
            folder,
            lambda f: report(0.01 + 0.07 * f, "Importing from YouTube", "Getting the recording"),
        )
    else:
        src = folder / "upload"
        if not src.is_file():
            raise Problem("Choose the local recording again to finish importing.")
    check()
    report(0.09, "Preparing the player", "Checking video and sound")
    info = media.normalize(src, folder)
    meta = register(folder, title, kind, info)
    src.unlink(missing_ok=True)
    return meta
