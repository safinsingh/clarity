"""Freeze one clip's default analysis and replace just one model at a time."""

from __future__ import annotations

import re
from dataclasses import replace
from difflib import SequenceMatcher
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import (
    adaptive,
    controls,
    editor,
    listening,
    models,
    pipeline,
    qualifications,
    retell,
    scenes,
    windows,
    workload,
)
from . import pronunciation as pr
from . import terminology as terms
from .common import Problem, digest, noop, read, write
from .phrases import phrases
from .style import CONVENTION, PROFILES

REVISION = 1
DEFAULTS = {
    "terms": (models.REVIEWER, "medium"),
    "blocks": (models.EDITOR, "medium"),
    "scenes": (models.SOL, "high"),
    "verify": (models.REVIEWER, "medium"),
    "context": (models.ASTRA, "high"),
}
REVIEW = CONVENTION + "\n" + controls.CONTROL_CHECK
ROLES = {
    "terms": "Terminology",
    "blocks": "Short rewrites",
    "scenes": "Scene rewrites",
    "verify": "Short verification",
    "context": "Pronunciation",
}


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
    effort: Literal["", "none", "minimal", "low", "medium", "high", "xhigh"] = "medium"
    input_price: float | None = Field(default=None, ge=0, le=10000)
    output_price: float | None = Field(default=None, ge=0, le=10000)

    @model_validator(mode="after")
    def validate_rates(self):
        if "fable" in self.model.casefold():
            raise ValueError("This model is disabled.")
        if self.model.startswith("claude-") and self.effort:
            raise ValueError("Use default reasoning for Claude.")
        if self.model.lower().startswith(("sk-", "sk_")):
            raise ValueError("Use a model ID, never a key.")
        if self.model not in models.PRICES and (self.input_price is None or self.output_price is None):
            raise ValueError("Enter input and output prices per million tokens for a custom model.")
        return self

    @property
    def rates(self):
        if self.model in models.PRICES:
            return models.PRICES[self.model]
        return tuple(round(x * 1000) for x in (self.input_price, self.output_price))


def configuration(overrides):
    """Expose the full effective settings, including prices for preconfigured models."""
    out = {}
    for role, (model, effort) in DEFAULTS.items():
        q = overrides.get(role, {"model": model, "effort": effort})
        a, b = models.PRICES.get(q["model"], q.get("rates", (0, 0)))
        out[role] = {
            "model": q["model"],
            "effort": q["effort"],
            "input_price": a / 1000,
            "output_price": b / 1000,
        }
    return out


def routes(values):
    if values and set(values) != set(DEFAULTS):
        raise Problem("Choose a model for every function.")
    overrides = {}
    for role, raw in values.items():
        candidate = Candidate.model_validate(raw)
        if (candidate.model, candidate.effort) != DEFAULTS[role]:
            overrides[role] = {
                "model": candidate.model,
                "effort": candidate.effort,
                "rates": list(candidate.rates),
            }
    return overrides


class Study(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start: float = Field(ge=0)
    stop: float = Field(gt=0)
    candidates: list[Candidate] = Field(min_length=1)
    threshold: int = Field(default=90, ge=0, le=100)

    @model_validator(mode="after")
    def check_config(self):
        if not 0 < self.stop - self.start <= 300:
            raise ValueError("Choose up to five minutes with the end after the start.")
        if len({(m.model, m.effort) for m in self.candidates}) != len(self.candidates):
            raise ValueError("Each model and reasoning setting must be unique.")
        return self


def clip(folder, study):
    meta = read(folder / "lecture.json")
    timeline = read(folder / "timeline.json")
    speech = read(folder / "scribe-v2.json")
    if not (meta and timeline and speech):
        raise Problem("Prepare the transcript in the library before benchmarking this recording.")
    if study.stop > meta["duration"] + 0.001:
        raise Problem("The clip extends past the recording.")
    raw = phrases(speech, timeline["cuts"], timeline["views"], meta["duration"])
    rows = [
        replace(r, id=i)
        for i, r in enumerate(r for r in raw if study.start <= r.start and r.end <= study.stop)
    ]
    if not any(r.reason not in ("event", "speaker", "overlap") for r in rows):
        raise Problem("Select a clip with at least one complete phrase from the lecturer.")
    slides = {str(r.slide) for r in rows}
    ocr = {k: v for k, v in read(folder / "slide-text.json", {}).items() if k in slides}
    words = [
        w
        for w in speech["words"]
        if w.get("start") is not None
        and w.get("end") is not None
        and study.start <= w["start"]
        and w["end"] <= study.stop
    ]
    return rows, ocr, {"words": words}


def changed_claim(text):
    """Give each vetted example a known negative, keeping the domain and speaker fixed."""
    variants = [
        (r"\bat least\b", "at most"),
        (r"\bat most\b", "at least"),
        (r"\bcan\b(?! not\b)", "cannot"),
        (r"\bcould\b(?! not\b)", "could never"),
        (r"\bmight\b", "will always"),
        (r"\bmay\b(?! not\b)", "must"),
        (r"\balways\b", "never"),
        (r"\bnever\b", "always"),
        (r"\b(is|are|was|were|will|does|do)\b(?! not\b)", r"\1 not"),
    ]
    match = re.search(r"(?<![\w.-])\d{1,6}(?!\w|\.\d)", text)
    if match:
        return text[: match.start()] + str(int(match[0]) + 1) + text[match.end() :]
    for pattern, value in variants:
        altered = re.sub(pattern, value, text, count=1, flags=re.IGNORECASE)
        if altered != text:
            return altered
    return text + " This always happens exactly 37 times."


def controls_for(examples):
    """Remove labels before model review and interleave matched positive and negative cases."""
    cases = []
    for r, line in examples:
        for ok, value in [(True, line), (False, changed_claim(line))]:
            cases.append(
                {
                    "source": r.original,
                    "replacement": value,
                    "slide": r.slide,
                    "positive": ok,
                    "start": r.start,
                    "end": r.end,
                    **r.evidence,
                }
            )
    cases.sort(key=lambda x: digest(x["replacement"], x["start"]))
    return cases


def approved(results):
    return {i: v["text"] for i, v in results.items() if v.get("status") == "approved"}


class Baseline:
    """The request cache is isolated from production and independent of the contender list."""

    def __init__(self, source, study, check=noop):
        self.source = source
        self.study = study
        self.check = check
        self.raw, self.ocr, self.speech = clip(source, study)
        self.key = digest(
            REVISION, study.start, study.stop, self.ocr, self.speech, [vars(r) for r in self.raw], DEFAULTS
        )
        self.folder = source / "benchmarks" / self.key
        self.settings = pipeline.Settings(start=study.start, stop=study.stop, frequency=70, depth=70)
        self.block_settings = replace(self.settings, depth=50)
        self.warning = ""

    def analyze(self, report=noop):
        s = self.settings
        report(0.02, "Analyzing the clip", "Checking the transcript against the slides")
        self.check()
        saved = read(self.folder / "reference-v1.json")
        if saved:
            report(0.20, "Using cached reference", "Reusing the same approved clip and verification cases")
            self.fixes = {int(i): v for i, v in saved["fixes"].items()}
        else:
            self.fixes = terms.discover(self.folder, self.raw, self.ocr, s, self.check)
        self.blocks = terms.working_copy(
            self.raw, [(i, i) for i in range(len(self.raw))], self.raw, self.fixes
        )
        grouped, parts = windows.layout(self.raw, s)
        self.rows = terms.working_copy(grouped, parts, self.raw, self.fixes)
        if saved:
            for key in ("short", "scenes"):
                setattr(self, key, {int(i): v for i, v in saved[key].items()})
            for key in ("ids", "plans", "discarded", "verification", "readings", "entries", "examples"):
                setattr(self, key, saved[key])
            return
        # Use Clarity's own planner, rewriter, independent review and qualification guards.
        results = pipeline.decisions(
            self.folder,
            s,
            self.rows,
            self.ocr,
            lambda f, label, detail: report(0.05 + max(0, f - 0.4) * 0.55, label, detail),
            self.check,
        )
        self.scenes = approved(results)
        self.plans = []
        for group in windows.groups(self.rows, s):
            if not any(r.id in self.scenes for r in group):
                continue
            data = scenes.material(self.rows, group, self.ocr, self.folder, s.profile)
            _, notes, _ = scenes.select_notes(s, self.rows, data, retell.plan(self.folder, data))
            self.plans.append((data, notes))
        self.check()
        report(0.22, "Checking short rewrites", "Reviewing independent phrases at the short-block setting")
        ids = [r.id for r in self.blocks if not r.reason and not editor.final_guard(r, r.original)]
        ids.sort(key=lambda i: (not editor.effortful(self.blocks[i]), i))
        self.ids = sorted(ids[:10])
        drafts = controls.controlled(
            self.folder, self.blocks, self.ids, self.ocr, self.block_settings, self.check
        )
        self.short = {
            i: t for i, t in approved(drafts).items() if not editor.final_guard(self.blocks[i], t)
        }
        report(0.24, "Verifying the reference", "Removing doubtful examples before comparing candidates")
        self.cross_check()
        cases = [(self.blocks[i], t) for i, t in sorted(self.short.items())]
        for i, t in sorted(self.scenes.items()):
            r = self.rows[i]
            if not any(x.start < r.end and x.end > r.start for x, _ in cases):
                cases.append((r, t))
        self.verification = controls_for(cases[:6])
        report(0.26, "Freezing the reference", "Indexing spoken terms and word durations")
        texts = list(self.scenes.values()) + list(self.short.values())
        # Include labels even if the default rewrite left the particular phrase alone.
        texts.extend(r.original for r in self.blocks if r.reason not in ("event", "speaker", "overlap"))
        _, _, index, entries, _ = pr.prepare(texts, self.raw, self.ocr, self.fixes, self.speech)
        entries = entries[:24]
        self.readings = {}
        self.entries = []
        self.examples = {}
        self.check()
        if entries:
            replies = pr.suggest(self.folder, entries, models.ASTRA, "high")
            unique = {a["token"]: a for a in replies if sum(b["token"] == a["token"] for b in replies) == 1}
            for item in entries:
                token = item["token"]
                if token not in unique:
                    continue
                form = pr.safe_sound(token, unique[token])
                if not form:  # An undecided reading supplies no reference.
                    continue
                self.readings[token] = form
                self.entries.append(item)
                keys = [token, token + "s", *item["variants"]]
                self.examples[token] = next((index[k][0] for k in keys if index.get(k)), None)
                if not self.examples[token]:
                    self.examples[token] = next(
                        (
                            spans[0]
                            for name, spans in listening.examples(self.speech).items()
                            if name.startswith(token + "-")
                        ),
                        None,
                    )
        self.check()
        snapshot = {
            key: getattr(self, key)
            for key in (
                "fixes",
                "ids",
                "short",
                "scenes",
                "plans",
                "discarded",
                "verification",
                "readings",
                "entries",
                "examples",
            )
        }
        write(self.folder / "reference-v1.json", snapshot)

    def cross_check(self):
        """Remove borderline reference edits with a different review model before making controls."""
        edits = [
            (bucket, rows, i)
            for bucket, rows in [(self.short, self.blocks), (self.scenes, self.rows)]
            for i in sorted(bucket)
        ]
        self.discarded = 0
        for start in range(0, len(edits), 8):
            self.check()
            batch = edits[start : start + 8]
            pairs = [
                {
                    "id": k,
                    "source": rows[i].original,
                    "replacement": bucket[i],
                    "slide": rows[i].slide,
                    "before": rows[i - 1].original[-140:] if i else "",
                    "after": rows[i + 1].original[:140] if i + 1 < len(rows) else "",
                    **rows[i].evidence,
                }
                for k, (bucket, rows, i) in enumerate(batch)
            ]
            prompt = (
                REVIEW
                + "\nCheck each item separately. A sentence fragment or an ambiguous referent is not a reliable example. Reject these even when they echo the source."
            )
            data = {"pairs": pairs, "slides": editor._slides([rows[i] for _, rows, i in batch], self.ocr)}
            votes = models.complete(
                self.folder, models.ASTRA, prompt, data, editor.REVIEW, effort="high", maximum=3600
            )["decisions"]
            votes = scenes.unique(votes, range(len(batch)))
            for k, (bucket, _, i) in enumerate(batch):
                if votes.get(k, {}).get("decision") != "accept":
                    del bucket[i]
                    self.discarded += 1
        self.plans = [
            (data, notes) for data, notes in self.plans if any(q["id"] in self.scenes for q in notes)
        ]

    def summary(self):
        return {
            "key": digest(self.key, self.fixes, self.short, self.scenes, self.readings, self.verification),
            "excluded": self.discarded,
            "phrases": len(self.raw),
            "slides": len(self.ocr),
            "fixes": sum(map(len, self.fixes.values())),
            "short": len(self.short),
            "scenes": len(self.scenes),
            "pairs": len(self.verification) // 2,
            "labels": len(self.entries),
            "warning": self.warning,
        }


class Trial:
    def __init__(self, baseline, candidate):
        self.ref = baseline
        self.candidate = candidate
        self.cost = 0
        self.inputs = self.outputs = 0
        self.requests = 0
        self.cached = 0
        self.seconds = 0

    def observe(self, usage, cached):
        self.cached += int(cached)
        self.requests += 1
        if not usage or "input_tokens" not in usage or "output_tokens" not in usage:
            self.cost = None
        if self.cost is not None:
            self.inputs += usage["input_tokens"]
            self.outputs += usage["output_tokens"]
            a, b = self.candidate.rates
            self.cost += a * usage["input_tokens"] + b * usage["output_tokens"]

    def call(self, prompt, data, schema, maximum):
        self.ref.check()
        t = monotonic()
        result = models.complete(
            self.ref.folder / "trials",
            self.candidate.model,
            prompt,
            data,
            schema,
            effort=self.candidate.effort,
            maximum=maximum,
            rates=self.candidate.rates,
            observe=self.observe,
        )
        self.seconds += monotonic() - t
        return result

    def run(self, role):
        error = ""
        try:
            cases = self.pronounce() if role == "context" else getattr(self, role)()
        except Problem as exc:
            error = str(exc)
            cases = []
        return {
            "cases": cases,
            "error": error,
            "calls": self.requests,
            "input_tokens": self.inputs if self.cost is not None else None,
            "output_tokens": self.outputs if self.cost is not None else None,
            "cached": self.cached,
            "seconds": round(self.seconds, 2),
            "cost": self.cost / 10**9 if self.cost is not None and self.requests else None,
        }

    def terms(self):
        ref = self.ref
        proposals = []
        for packet in terms.packets(ref.raw, ref.ocr):
            proposed = self.call(terms.FIND, packet, terms.DISCOVERY, 4200)["changes"]
            proposals.append((packet, proposed))
        found = terms.validate(ref.raw, ref.ocr, proposals)
        if self.candidate.model == models.EDITOR:
            found = adaptive.refine(ref.raw, ref.ocr, found, self.call, ref.check)
        cases = []
        for r in ref.raw:
            expected = ref.fixes.get(r.id, {})
            proposed = found.get(r.id, {})
            raw = {
                (x["heard"], x["written"])
                for p, v in proposals
                for x in v
                if r.id in x["rows"] and any(q[0] == r.id for q in p["speech"])
            }
            for a in sorted(expected.keys() | proposed.keys()):
                b = expected.get(a, a)
                got = proposed.get(a, a)
                cases.append(
                    {
                        "source": r.original,
                        "start": r.start,
                        "end": r.end,
                        "label": a,
                        "reference": b,
                        "output": got,
                        "ok": got == b,
                        "weight": len(list(terms.matches(a, r.original))),
                        "raw": (a, b) in raw,
                        "extra": a not in expected,
                    }
                )
        return cases

    def blocks(self):
        ref = self.ref
        if not ref.short:
            return []
        active, prompt, data = controls.block_request(ref.blocks, ref.ids, ref.ocr, ref.block_settings)
        draft = self.call(prompt, data, editor.DRAFT, 4800)
        # Keep the full draft context. Only approved reference rows receive a score.
        scored = {i: row for i, row in active.items() if i in ref.short}
        results = editor.evaluate(
            ref.folder,
            ref.blocks,
            scored,
            draft,
            data,
            PROFILES[ref.settings.profile],
            models.REVIEWER,
            ref.check,
            REVIEW,
        )
        proposals = scenes.unique(draft["edits"], active)
        cases = []
        for i, expected in sorted(ref.short.items()):
            row = ref.blocks[i]
            line = proposals.get(i, {}).get("text", "").strip()
            decision = results.get(i, {})
            issue = editor.final_guard(row, line) or (
                "" if decision.get("status") == "approved" else decision.get("reason") or "kept"
            )
            cases.append(edit_case(row, expected, line, issue))
        return cases

    def scenes(self):
        ref = self.ref
        cases = []
        for data, notes in ref.plans:
            prompt = retell.script_prompt(notes, ref.settings.depth, ref.settings.profile)
            replies = self.call(prompt, {"beats": notes}, retell.SCRIPT, 5500)["beats"]
            labels = {q["id"]: q for q in notes if q["id"] in ref.scenes}
            lines = scenes.unique(replies, labels)
            choices = {}
            issues = {}
            for i, q in labels.items():
                line = lines.get(i, {}).get("text", "").strip()
                row = ref.rows[i]
                issue = scenes.guard(row, line, bool(q["question"].strip()), ref.settings.profile)
                if not issue and qualifications.missing(row.original, line):
                    issue = "meaning"
                if issue:
                    issues[i] = issue
                else:
                    choices[i] = line
            ref.check()
            checked = scenes.review(ref.folder, data, choices) if choices else {}
            for i in labels:
                verdict = checked.get(i, {}).get("decision", "missing")
                issue = issues.get(i, "" if verdict == "accept" else verdict)
                cases.append(edit_case(ref.rows[i], ref.scenes[i], lines.get(i, {}).get("text", ""), issue))
        return cases

    def verify(self):
        cases = self.ref.verification
        if not cases:
            return []
        pairs = [
            {
                "id": i,
                "before": "",
                "after": "",
                **{k: v for k, v in case.items() if k not in ("positive", "start", "end")},
            }
            for i, case in enumerate(cases)
        ]
        # A verifier should never see the correct and altered versions together.
        # Split the twins and counterbalance which batch gets the faithful reading.
        starts = sorted({case["start"] for case in cases}, key=digest)
        batches = [[], []]
        for case, pair in zip(cases, pairs, strict=True):
            batch = (starts.index(case["start"]) + int(case["positive"])) % 2
            batches[batch].append(pair)
        results = {}
        for batch in batches:
            data = {"pairs": batch, "slides": editor._slides(self.ref.raw, self.ref.ocr)}
            answers = self.call(REVIEW, data, editor.REVIEW, 3600)["decisions"]
            results.update(scenes.unique(answers, {item["id"] for item in batch}))
        out = []
        for i, case in enumerate(cases):
            verdict = results.get(i, {}).get("decision", "missing")
            ok = verdict != "missing" and (verdict == "accept") == case["positive"]
            out.append(
                {
                    "source": case["source"],
                    "start": case["start"],
                    "end": case["end"],
                    "output": case["replacement"],
                    "reference": "Accept" if case["positive"] else "Reject",
                    "decision": verdict,
                    "ok": ok,
                    "unsafe": not case["positive"] and verdict == "accept",
                }
            )
        return out

    def pronounce(self):
        ref = self.ref
        if not ref.entries:
            return []
        answers = self.call(pr.PROMPT, ref.entries, pr.READINGS, 4200)["terms"]
        chosen = {x["token"]: x for x in answers if sum(y["token"] == x["token"] for y in answers) == 1}
        cases = []
        for item in ref.entries:
            token = item["token"]
            target = ref.readings[token]
            sound = pr.safe_sound(token, chosen[token]) if token in chosen else ""
            cases.append(
                {
                    "label": token,
                    "reference": target,
                    "output": sound or token,
                    "ok": bool(sound) and sounds_alike(target, sound),
                    "source": item["context"],
                    "example": ref.examples[token],
                    "missing": not sound,
                }
            )
        return cases


def sounds_alike(a, b):
    def key(s):
        if re.fullmatch(r"[a-zA-Z]( [a-zA-Z])+", s):
            return ("spelled", s.lower())
        return ("word", pr.sound_key(re.sub("[^a-z]", "", s.lower())))

    return key(a) == key(b)


def edit_case(row, expected, line, issue):
    def distance(t):
        return (
            1
            - SequenceMatcher(None, row.original.lower().split(), t.lower().split(), autojunk=False).ratio()
        )

    if not issue and distance(line) < min(0.2, 0.6 * distance(expected)):
        issue = "minimal"
    return {
        "source": row.original,
        "start": row.start,
        "end": row.end,
        "reference": expected,
        "output": line,
        "ok": not issue,
        "decision": issue or "accept",
    }


def tally(role, trial, threshold, judgments):
    cases = trial["cases"]
    # Listening feedback overrides the spelling proxy for the identical token and spoken form.
    hits = total = 0
    for case in cases:
        if role in ("bare", "context", "clips"):
            key = digest(case["label"], case["output"])
            case["key"] = digest(case["clip"], key) if "clip" in case else key
            case["heard"] = judgments.get(case["key"])
        count = case.get("weight", 1)
        total += count
        correct = case["heard"] if case.get("heard") is not None else case["ok"]
        hits += count * int(correct)
    unsafe = sum(c.get("unsafe", False) for c in cases)
    evidence = len(cases)
    if role == "verify":
        evidence //= 2
    if role in ("terms", "focused", "adaptive"):
        evidence = len({c["label"] for c in cases if not c["extra"]})
    incomplete = role == "verify" and any(c.get("decision") == "missing" for c in cases)
    trial.update(hits=hits, total=total, unsafe=unsafe, evidence=evidence, incomplete=incomplete)
    if role in ("terms", "focused", "adaptive"):
        trial["raw_hits"] = sum(c.get("weight", 1) for c in cases if not c["extra"] and c.get("raw"))
        trial["reference_count"] = sum(c.get("weight", 1) for c in cases if not c["extra"])
        trial["extra_count"] = total - trial["reference_count"]
    qualify(role, trial, threshold)


def qualify(role, trial, threshold):
    """Apply identical eligibility rules to private cases and portable counts."""
    hits, total = trial["hits"], trial["total"]
    score = hits / total if total else None
    reason = ""
    if trial["error"]:
        reason = "Unavailable"
    elif role in ("adaptive", "focused") and not trial["rechecks"]:
        reason = "No gaps to check"
    elif trial["evidence"] < 2:
        reason = "Too few examples"
    elif trial["unsafe"]:
        reason = "Accepted a changed claim"
    elif trial["incomplete"]:
        reason = "Incomplete verdicts"
    elif hits == 0 or hits * 100 < threshold * total:
        reason = "Below threshold"
    elif trial["cost"] is None:
        reason = "No usage data"
    trial.update(score=score, reason=reason)


def sample_row(result, role):
    """For an unused function, provide an editable per-call estimate from its default model."""
    spec = DEFAULTS.get(role)
    for candidate, run in zip(result["settings"].get("candidates", []), result["runs"]):
        if (candidate["model"], candidate["effort"]) != spec:
            continue
        trial = run[role]
        if trial.get("calls") and trial.get("input_tokens") is not None and not trial["error"]:
            return {k: trial[k] for k in ("input_tokens", "output_tokens", "calls")}
    return None


def recommend(result, threshold):
    result["settings"]["threshold"] = threshold
    choices = {}
    comparisons = {}
    profile = result.get("workload")
    result["unused"] = {}
    for role in result["roles"]:
        valid = []
        row = profile["rows"].get(role) if profile else None
        idle = bool(profile) and not row and role in DEFAULTS
        sample = sample_row(result, role) if idle else None
        volume = row or sample
        for i, run in enumerate(result["runs"]):
            trial = run[role]
            if "cases" in trial:
                tally(role, trial, threshold, result["judgments"])
            else:
                qualify(role, trial, threshold)
            if not trial["reason"]:
                estimate = None
                if volume and role in DEFAULTS:
                    spec = Candidate.model_validate(result["settings"]["candidates"][i])
                    estimate = workload.cost(volume, spec.rates)
                price = trial["cost"] if estimate is None else estimate
                valid.append((price, -trial["score"], trial["cost"], i))
        pick = min(valid)[-1] if valid else None
        if idle:
            result["unused"][role] = {"sample": sample, "choice": pick if sample else None}
            pick = None
        table = choices if role in DEFAULTS else comparisons
        table[role] = pick
    result["choices"] = choices
    result["comparisons"] = comparisons
    return result


def execute(source, study, report=noop, check=noop):
    ref = Baseline(source, study, check)
    ref.analyze(report)
    roles = list(ROLES)
    result = {
        "code": source.name,
        "title": read(source / "lecture.json")["title"],
        "created": pipeline.now(),
        "settings": study.model_dump(),
        "roles": roles,
        "reference": ref.summary(),
        "workload": workload.load(source),
        "runs": [{} for _ in study.candidates],
        "judgments": {},
    }
    tasks = [(i, role) for role in roles for i in range(len(study.candidates))]

    def evaluate(item):
        i, role = item
        return Trial(ref, study.candidates[i]).run(role)

    report(0.31, "Comparing models", f"{len(tasks)} matched trials")
    for n, ((i, role), out) in enumerate(pipeline._parallel(tasks, 2, evaluate, check), 1):
        result["runs"][i][role] = out
        report(
            0.31 + 0.68 * n / len(tasks),
            f"Compared {n} of {len(tasks)}",
            f"{ROLES[role]} · {study.candidates[i].model}",
        )
    check()
    return recommend(result, study.threshold)


def compare_clips(folder, studies, report=noop, check=noop):
    """Run each non-overlapping clip independently, preserving its cache and listening keys."""
    if len(studies) == 1:
        return execute(folder, studies[0], report, check)
    parts = []
    for i, study in enumerate(studies):

        def progress(fraction, label, detail, index=i):
            report((index + fraction) / len(studies), label, f"Clip {index + 1}/{len(studies)} · {detail}")

        parts.append(execute(folder, study, progress, check))

    spans = [{"start": s.start, "stop": s.stop} for s in studies]
    reference = {
        "key": digest([p["reference"]["key"] for p in parts]),
        "warning": " ".join(dict.fromkeys(p["reference"]["warning"] for p in parts)).strip(),
        **{
            k: sum(p["reference"][k] for p in parts)
            for k in ("excluded", "phrases", "slides", "fixes", "short", "scenes", "pairs", "labels")
        },
    }
    runs = []
    for i in range(len(studies[0].candidates)):
        run = {}
        for role in ROLES:
            trials = [p["runs"][i][role] for p in parts]
            missing = any(t["calls"] and t["cost"] is None for t in trials)
            run[role] = {
                "cases": [dict(c, clip=s.start) for s, t in zip(studies, trials) for c in t["cases"]],
                "error": next((t["error"] for t in trials if t["error"]), ""),
                **{k: sum(t[k] for t in trials) for k in ("calls", "cached", "seconds")},
                **{
                    k: None if missing else sum(t[k] or 0 for t in trials)
                    for k in ("input_tokens", "output_tokens", "cost")
                },
            }
            if not run[role]["calls"]:
                run[role]["cost"] = None
        runs.append(run)
    result = dict(
        parts[0], reference=reference, runs=runs, clip_keys=[p["reference"]["key"] for p in parts]
    )
    result["settings"].update(spans=spans, stop=studies[-1].stop)
    return recommend(result, studies[0].threshold)
