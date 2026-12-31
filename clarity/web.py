"""Single-user loopback server. All service calls and all credentials stay on the server side."""

from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import benchmark, captions, catalog, eleven, media, mix, pace, pipeline, prosody, workload
from .common import DATA, LIBRARY, ROOT, Problem, Stopped, digest, read, secret, write
from .models import Budget, claude_budget
from .style import PROFILES

PORT = int(os.getenv("CLARITY_PORT", "8765"))
app = FastAPI(title="Clarity", docs_url=None, redoc_url=None, openapi_url=None)
ID = re.compile(r"(?:[A-Za-z0-9_-]{11}|local-[a-f0-9]{32})")
VERSION = re.compile("[0-9a-f]{16}")
UI = ROOT / "ui"


@app.middleware("http")
async def local(request: Request, call_next):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if (
        host not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        or origin
        and origin != "http://" + host
        or request.headers.get("sec-fetch-site") == "cross-site"
        and request.url.path.startswith("/api/")
        or request.method not in ("GET", "HEAD")
        and request.headers.get("x-clarity") != "1"
    ):
        return PlainTextResponse("Local requests only.", 403)
    response = await call_next(request)
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            "Cache-Control": "private, no-store" if request.url.path.startswith("/api/") else "no-cache",
        }
    )
    return response


@app.exception_handler(Problem)
async def expected_error(request, exc):
    return JSONResponse({"error": str(exc)}, status_code=400)


def folder_for(code):
    if not ID.fullmatch(code) or (LIBRARY / code).is_symlink():
        raise Problem("Invalid lecture.")
    return LIBRARY / code


def lecture(code):
    path = folder_for(code)
    meta = read(path / "lecture.json")
    if not meta:
        raise Problem("The recording is still being prepared or is unavailable.")
    return path, meta


class Choices(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    profile: str = "wright"
    voice: str = "river"
    style_notes: str = Field(default="", max_length=1200)
    voice_cues: dict[str, str] = Field(default_factory=dict)
    manual: bool = False
    start: float = Field(default=0, ge=0)
    stop: float = Field(default=0, ge=0)
    frequency: int = Field(default=70, ge=0, le=100)
    depth: int = Field(default=70, ge=0, le=100)
    ranges: list[tuple[float, float]] = Field(default_factory=list)
    parent: str = ""

    def settings(self):
        return pipeline.Settings(**self.model_dump(), routes=active_routes())


class Link(BaseModel):
    url: str = Field(max_length=2048)
    settings: Choices = Choices()


class Worker:
    """Only one lecture is active at once. Progress survives a page reload."""

    def __init__(self):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.job = None
        self.path = DATA / "last-job.json"

    def get(self):
        with self.lock:
            if self.job is None:
                old = read(self.path)
                if old and old["state"] in ("working", "stopping"):
                    old.update(
                        state="interrupted", label="Interrupted", detail="You can resume using saved work."
                    )
                    self.job = old
            return dict(self.job) if self.job else None

    def begin(self, code, kind, config, title=""):
        folder = folder_for(code)
        with self.lock:
            if self.job and self.job["state"] in ("working", "stopping"):
                raise Problem("Another lecture is being prepared. Wait or stop it first.")
            self.stop.clear()
            self.job = {
                "code": code,
                "kind": kind,
                "title": title,
                "settings": config.model_dump() if isinstance(config, BaseModel) else vars(config),
                "state": "working",
                "fraction": 0,
                "label": "Starting",
                "detail": "Preparing the benchmark" if kind == "benchmark" else "Preparing your lecture",
                "token": uuid.uuid4().hex,
            }
            write(self.path, self.job)
            thread = threading.Thread(
                target=self.execute, args=(folder, kind, config, title), name="lecture-worker", daemon=True
            )
            thread.start()
            return dict(self.job)

    def check(self):
        if self.stop.is_set():
            raise Stopped

    def report(self, fraction, label, detail):
        self.check()
        with self.lock:
            self.job.update(
                fraction=round(max(self.job["fraction"], fraction), 4), label=label, detail=detail
            )

    def produce(self, folder, kind, config, title):
        meta = pipeline.import_source(folder, kind, title, self.report, self.check)
        with self.lock:
            self.job.update(title=meta["title"])
        return {"version": pipeline.process(folder, config, self.report, self.check)}

    def execute(self, folder, kind, config, title):
        try:
            item = self.produce(folder, kind, config, title)
            result = {"state": "ready", "fraction": 1, "label": "Ready", "detail": "", **item}
        except Stopped:
            result = {
                "state": "stopped",
                "label": "Stopped",
                "detail": "Finished steps are saved locally.",
            }
        except Problem as e:
            result = {
                "state": "error",
                "label": "Benchmark stopped" if kind == "benchmark" else "Couldn’t finish this mix",
                "detail": str(e),
            }
        except Exception as e:  # noqa: BLE001  worker must turn unexpected failures into a resumable state
            # No request body, transcript or service response in logs.
            print("Clarity worker error:", type(e).__name__, flush=True)
            result = {
                "state": "error",
                "label": "Benchmark stopped" if kind == "benchmark" else "Couldn’t finish this mix",
                "detail": "A processing step failed. Try again to reuse the steps already saved.",
            }
        with self.lock:
            self.job.update(result)
            write(self.path, self.job)

    def cancel(self, token):
        with self.lock:
            if self.job and self.job["token"] == token and self.job["state"] == "working":
                self.job.update(state="stopping", label="Stopping", detail="Waiting for the current step")
                self.stop.set()
            return self.get()


worker = Worker()


class BenchmarkWorker(Worker):
    """Keep developer jobs separate from the player's interrupted-lecture recovery."""

    def __init__(self):
        super().__init__()
        self.path = DATA / "benchmark-job.json"

    def produce(self, folder, kind, config, title):
        video = catalog.identify(folder)
        if isinstance(config, catalog.Replay):
            snapshot, studies = config.studies(folder)
            result = benchmark.compare_clips(folder, studies, self.report, self.check)
            result["repeat"] = config.repeat
            result["workload"] = snapshot.workload.model_dump() if snapshot.workload else None
            if result["reference"]["key"] != snapshot.reference.key:
                result["reference"]["warning"] = (
                    "The rebuilt reference differs. This run will stay separate."
                )
        else:
            result = benchmark.execute(folder, config, self.report, self.check)
        result.update(id=self.job["token"], revision=benchmark.REVISION, **video)
        with self.lock:
            self.check()
            result["judgments"] = listening_feedback(result)
            benchmark.recommend(result, config.threshold)
            write(benchmark_path(result["id"]), result)
            catalog.record(result)
        return {"report": result["id"]}


def benchmark_path(token):
    if not re.fullmatch("[a-f0-9]{32}", token):
        raise Problem("Invalid benchmark.")
    return DATA / "benchmarks" / (token + ".json")


def feedback_path(result):
    # Feedback is scoped to the frozen reference, never to a term across lectures.
    return (
        DATA / "benchmarks" / "listening" / (digest(result["code"], result["reference"]["key"]) + ".json")
    )


def listening_feedback(result):
    # Carry each clip's ratings into its own namespace before applying pooled overrides.
    feedback = {}
    for span, key in zip(result["settings"].get("spans", []), result.get("clip_keys", [])):
        single = {"code": result["code"], "reference": {"key": key}}
        for case, heard in read(feedback_path(single), {}).items():
            feedback[digest(span["start"], case)] = heard
    feedback.update(read(feedback_path(result), {}))
    return feedback


def matching_lecture(snapshot):
    if snapshot.revision == benchmark.REVISION:
        for folder in LIBRARY.glob("*"):
            if (
                ID.fullmatch(folder.name)
                and not folder.is_symlink()
                and read(folder / "lecture.json", {}).get("current")
                and catalog.matches(folder, snapshot)
            ):
                return folder.name


def saved_report(token):
    if token.startswith("shared-"):
        snapshot = catalog.shared(token)
        result = snapshot.report()
        result["can_repeat"] = bool(matching_lecture(snapshot))
        return result
    result = read(benchmark_path(token))
    if not result:
        raise Problem("This benchmark is unavailable.")
    # Reprice old comparisons against the latest selected mix without running models.
    if ID.fullmatch(result["code"]) and not result.get("repeat"):
        result["workload"] = workload.load(LIBRARY / result["code"])
    benchmark.recommend(result, result["settings"]["threshold"])
    return result


bench = BenchmarkWorker()


@app.get("/developers")
def developers():
    return FileResponse(UI / "developers.html", media_type="text/html")


def active_routes():
    return read(DATA / "model-configuration.json", {})


@app.post("/api/configuration")
def configure(request: dict):
    if set(request) != {"configuration"} or not isinstance(request["configuration"], dict):
        raise Problem("Supply a model configuration.")
    try:
        choices = benchmark.routes(request["configuration"])
    except ValidationError as exc:
        raise Problem(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None
    if any(q["model"].startswith("claude-") for q in choices.values()) and not secret("ANTHROPIC_API_KEY"):
        raise Problem("Set ANTHROPIC_API_KEY in .env.local before selecting Claude.")
    write(DATA / "model-configuration.json", choices)
    return {"configuration": benchmark.configuration(choices)}


@app.get("/api/benchmarks")
def studies():
    reports = []
    for path in (DATA / "benchmarks").glob("*.json"):
        if re.fullmatch("[a-f0-9]{32}", path.stem) and not path.is_symlink():
            item = read(path)
            reports.append({k: item[k] for k in ("id", "title", "created", "code", "settings")})
    return {
        "configuration": benchmark.configuration(active_routes()),
        "claude_budget": claude_budget().summary(),
        "models": [
            {
                "model": m,
                "effort": ""
                if m.startswith("claude-")
                else "high"
                if m == benchmark.models.ASTRA
                else "medium",
                "input_price": a / 1000,
                "output_price": b / 1000,
            }
            for m, (a, b) in benchmark.models.PRICES.items()
        ],
        "roles": benchmark.ROLES,
        "defaults": benchmark.DEFAULTS,
        "reports": sorted(reports, key=lambda r: r["created"], reverse=True)
        + [item.describe() for item in catalog.load(catalog.SHARED, catalog.Archive).results],
        "job": bench.get(),
    }


@app.get("/api/benchmarks/job")
def benchmark_job():
    return bench.get()


@app.post("/api/benchmarks/job/{token}/stop")
def stop_benchmark(token: str):
    return bench.cancel(token)


@app.post("/api/benchmarks/{token}/repeat")
def repeat_benchmark(token: str, request: dict):
    code = matching_lecture(catalog.shared(token))
    if not code:
        raise Problem("Prepare the matching video with this benchmark revision first.")
    return begin_benchmark(code, {**request, "repeat": token})


@app.post("/api/lectures/{code}/benchmark")
def begin_benchmark(code: str, request: dict):
    folder, meta = lecture(code)
    try:
        if "repeat" in request:
            study = catalog.Replay.model_validate(request)
            _, studies = study.studies(folder)
        else:
            study = benchmark.Study.model_validate(request)
            studies = [study]
    except ValidationError as exc:
        raise Problem(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None
    # Detect a damaged local file before spending credits on a new comparison.
    catalog.load(catalog.LOCAL, catalog.Notebook)
    for clip in studies:
        benchmark.clip(folder, clip)
    return bench.begin(code, "benchmark", study, meta["title"])


@app.get("/api/benchmarks/{token}")
def benchmark_result(token: str):
    result = saved_report(token)
    if not result.get("shared") and not result.get("video_sha256"):
        for snapshot in catalog.load(catalog.SHARED, catalog.Archive).results:
            if (
                snapshot.reference.key == result["reference"]["key"]
                and snapshot.revision == benchmark.REVISION
                and catalog.matches(folder_for(result["code"]), snapshot)
            ):
                result["shared_id"] = snapshot.token
                break
    return result


@app.post("/api/benchmarks/{token}/merge")
def merge_benchmark(token: str):
    with bench.lock:
        benchmark_path(token)
        return catalog.merge(token)


class Grade(BaseModel):
    threshold: int = Field(ge=0, le=100)
    key: str = ""
    heard: bool | None = None


@app.post("/api/benchmarks/{token}/grade")
def grade(token: str, grade: Grade):
    with bench.lock:
        result = saved_report(token)
        if result.get("shared"):
            if grade.key:
                raise Problem("Listening review requires a private report.")
            return benchmark.recommend(result, grade.threshold)
        if grade.key:
            if not any(
                c.get("key") == grade.key
                for run in result["runs"]
                for row in run.values()
                for c in row["cases"]
            ):
                raise Problem("Unknown reading.")
            shared = read(feedback_path(result), {})
            for judgments in (result["judgments"], shared):
                if grade.heard is None:
                    judgments.pop(grade.key, None)
                else:
                    judgments[grade.key] = grade.heard
            write(feedback_path(result), shared)
        benchmark.recommend(result, grade.threshold)
        write(benchmark_path(token), result)
        if result.get("video_sha256"):
            catalog.record(result)
        return result


class Audition(BaseModel):
    key: str
    voice: str = Field(default="river", max_length=100)
    reference: bool = False


@app.post("/api/benchmarks/{token}/listen")
def listen_to_trial(token: str, query: Audition):
    result = saved_report(token)
    if result.get("shared"):
        raise Problem("Listening review requires a private report.")
    case = next(
        (
            c
            for run in result["runs"]
            for row in run.values()
            for c in row["cases"]
            if c.get("key") == query.key
        ),
        None,
    )
    if not case:
        raise Problem("Unknown reading.")
    sound = case["reference" if query.reference else "output"]
    line = prosody.direct(f"The label here is {sound}.", "wright")
    with sample_lock:
        audio = eleven.speak(DATA / "benchmarks", line, query.voice, "wright")
    return FileResponse(audio, media_type="audio/mpeg")


@app.get("/api/status")
def status():
    entries = []
    for folder in LIBRARY.glob("*"):
        if not ID.fullmatch(folder.name) or folder.is_symlink():
            continue
        meta = read(folder / "lecture.json")
        if meta:
            entries.append(meta)
    return {
        "library": sorted(entries, key=lambda x: x["created"], reverse=True),
        "job": worker.get(),
        "budget": Budget().summary(),
        "claude_budget": claude_budget().summary(),
        "model_config_id": pipeline.model_config_id(active_routes()),
        "connected": {
            name: bool(secret(name))
            for name in ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY"]
        },
        "profiles": [
            {
                "id": k,
                "name": v.name,
                "detail": v.subtitle,
                "notes": " ".join(v.direction.split()),
                "cues": prosody.defaults(k),
            }
            for k, v in PROFILES.items()
        ],
        "cueOptions": prosody.CUE_OPTIONS,
        "cueLabels": prosody.CUE_LABELS,
        "voices": eleven.catalog(),
    }


@app.post("/api/voices/sync")
def sync_voices():
    return eleven.sync_voices()


@app.get("/api/job")
def job():
    return worker.get()


@app.post("/api/job/{token}/stop")
def stop(token: str):
    return worker.cancel(token)


@app.post("/api/job/{token}/resume")
def retry(token: str):
    item = worker.get()
    if not item or item["token"] != token or item["state"] not in ("error", "stopped", "interrupted"):
        raise Problem("Select the lecture again.")
    saved = {
        k: v
        for k, v in item["settings"].items()
        if k not in ("explicit", "expressive", "adaptive_terms", "model_config_id")
    }
    return worker.begin(item["code"], item["kind"], pipeline.Settings(**saved), item["title"])


@app.post("/api/link")
def link(item: Link):
    code = media.youtube_id(item.url)
    if not code:
        raise Problem("Paste a link to an individual YouTube video.")
    if item.settings.ranges:
        raise Problem("Open the lecture before highlighting a range.")
    return worker.begin(code, "youtube", item.settings.settings())


@app.post("/api/file")
async def upload(request: Request):
    # Uploads stream directly to disk. Keep private teaching notes out of the URL.
    raw = request.headers.get("x-clarity-settings")
    try:
        settings = (
            Choices.model_validate_json(unquote(raw))
            if raw
            else Choices.model_validate(dict(request.query_params))
        )
    except ValidationError:
        raise Problem("Check the lecture settings and try again.") from None
    if settings.ranges or settings.parent:
        raise Problem("Open the lecture before highlighting a range.")
    config = settings.settings()
    name = Path(unquote(request.headers.get("x-filename", "Lecture"))).stem
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = DATA / (uuid.uuid4().hex + ".upload")
    h = hashlib.sha256()
    try:
        with temp.open("xb") as file:
            async for chunk in request.stream():
                file.write(chunk)
                h.update(chunk)
        if not temp.stat().st_size:
            raise Problem("The file is empty.")
        code = "local-" + h.hexdigest()[:32]
        folder = folder_for(code)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with worker.lock:
            if worker.job and worker.job["state"] in ("working", "stopping"):
                raise Problem("Wait for the active lecture to finish before importing another.")
            if not (folder / "original.mp4").is_file():
                temp.replace(folder / "upload")
            return worker.begin(code, "file", config, name)
    finally:
        temp.unlink(missing_ok=True)


@app.post("/api/lectures/{code}/mix")
def remix(code: str, choices: Choices):
    folder, meta = lecture(code)
    settings = choices.settings()
    pipeline.parent_mix(folder, meta, settings)
    return worker.begin(code, meta["kind"], settings, meta["title"])


def version_path(folder, meta, key):
    if not VERSION.fullmatch(key) or not any(v["id"] == key for v in meta["versions"]):
        raise Problem("This mix is unavailable.")
    return folder / key


@app.get("/api/lectures/{code}")
def get_lecture(code: str, version: str = ""):
    folder, meta = lecture(code)
    key = version or meta["current"]
    timeline = read(folder / "timeline.json", {"rows": [], "views": [], "cuts": []})
    if key:
        manifest = read(version_path(folder, meta, key).with_suffix(".json"))
        if manifest:
            timeline.update(manifest)
    timeline["sync"] = pace.Clock(timeline["rows"]).points
    for row in timeline["rows"]:
        if row.get("status") == "changed" and row.get("audio", {}).get("spoken"):
            row["speechEnd"] = min(row["end"], row["start"] + pace.source_span(row))
            row["legacyRate"] = pace.legacy_rate(row)
    return {**meta, **timeline, "selected": key}


@app.api_route("/api/lectures/{code}/media/{key}", methods=["GET", "HEAD"])
def play(code: str, key: str, download: bool = False):
    folder, meta = lecture(code)
    target = folder / "original.mp4"
    if key != "original":
        alt = version_path(folder, meta, key).with_suffix(".mp4")
        changes = next(v for v in meta["versions"] if v["id"] == key)["changes"]
        if changes and alt.exists():
            target = alt
        elif changes:
            raise Problem("The mix is missing. Play the original or rebuild the mix.")
    filename = (
        (
            meta["title"].replace("/", "–")
            + " · "
            + ("Original" if key == "original" else "Clarity")
            + (".mp4" if meta["video"] else ".m4a")
        )
        if download
        else None
    )
    return FileResponse(target, filename=filename, media_type="video/mp4" if meta["video"] else "audio/mp4")


@app.get("/api/lectures/{code}/frames/{number}.jpg")
def frame(code: str, number: int):
    folder, _ = lecture(code)
    target = folder / "frames" / f"{number}.jpg"
    if not target.is_file():
        raise Problem("Slide unavailable.")
    return FileResponse(target, media_type="image/jpeg")


@app.get("/api/lectures/{code}/transcript/{version}")
def transcript(code: str, version: str):
    folder, meta = lecture(code)
    manifest = read(version_path(folder, meta, version).with_suffix(".json"))
    return PlainTextResponse(
        captions.webvtt(manifest["rows"]),
        media_type="text/vtt",
        headers={"Content-Disposition": 'attachment; filename="Clarity.vtt"'},
    )


sample_lock = threading.Lock()


@app.post("/api/sample")
def sample(choices: Choices):
    c = choices.settings()
    with sample_lock:
        text = prosody.sample(eleven.SAMPLES[c.profile], c.profile, c.voice_cues)
        track = eleven.speak(DATA, text, c.voice, c.profile)
    return FileResponse(track, media_type="audio/mpeg")


@app.post("/api/lectures/{code}/sample/{key}/{row}")
def sample_line(code: str, key: str, row: int, choices: Choices):
    folder, meta = lecture(code)
    path = version_path(folder, meta, key).with_suffix(".json")
    version = read(path)
    if not version:
        raise Problem("This mix is unavailable.")
    settings = choices.settings()
    with sample_lock:
        clip = pipeline.preview_line(folder, version, row, settings)
        model = read(clip.take.with_suffix(".json")).get("model", "eleven_multilingual_v2")
        audio = mix.preview_audio(clip)
    rate = pace.legacy_rate(version["rows"][row]) if getattr(clip, "saved_samples", None) is None else 1
    return Response(
        audio, media_type="audio/mpeg", headers={"X-Clarity-Model": model, "X-Clarity-Rate": str(rate)}
    )


@app.get("/")
def home():
    return FileResponse(UI / "index.html", media_type="text/html")


app.mount("/assets", StaticFiles(directory=UI), name="assets")


@app.post("/api/lectures/{code}/use/{version}")
def use_mix(code: str, version: str):
    folder, meta = lecture(code)
    version_path(folder, meta, version)
    with worker.lock:
        if worker.job and worker.job["state"] in ("working", "stopping") and worker.job["code"] == code:
            raise Problem("Wait for this lecture to finish before changing its saved version.")
        pipeline.activate(folder, version)
    return {"selected": version}


@app.get("/api/health")
def health():
    return {
        "app": "clarity-lectures",
        "busy": bool(worker.get() and worker.get()["state"] in ("working", "stopping")),
    }
