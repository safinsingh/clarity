"""Small, structured requests with a local, durable spending allowance."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from weakref import WeakValueDictionary

import httpx

from . import anthropic
from .common import DATA, Problem, digest, read, secret, write

EDITOR = "gpt-6-luna"
REVIEWER = "gpt-6.1-terra"
SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"
# Nanodollars per token for standard short-context calls. Local estimates only.
PRICES = {EDITOR: (100, 500), REVIEWER: (1000, 5000), SOL: (2000, 10000), ASTRA: (8000, 40000)}
PRICES.update(anthropic.PRICES)
LIMIT = 10 * 10**9


class Exhausted(Problem):
    """A confirmed quota/credit refusal or inability to reserve more local funds."""


class Budget:
    """A failed/abandoned request keeps its reservation unless clearly rejected."""

    def __init__(self, path=None, limit=LIMIT, provider="OpenAI"):
        self.provider = provider
        self.path = path or DATA / "usage.sqlite"
        self.limit = limit

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, date TEXT, model TEXT, "
                    "units INTEGER, input INTEGER, output INTEGER, state TEXT)"
                )
                yield db
        finally:
            db.close()

    def reserve(self, model, input_bound, output_bound, rates=None):
        a, b = rates or PRICES[model]
        # Bound by serialized bytes, leave headroom for wrapping and pricing drift.
        ceiling = 2 * ((input_bound + 2048) * a + output_bound * b)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            spent = db.execute("SELECT COALESCE(SUM(units),0) FROM usage").fetchone()[0]
            if spent + ceiling > self.limit:
                raise Exhausted(
                    f"The local {self.provider} allowance is full. Existing lectures still play."
                )
            return db.execute(
                "INSERT INTO usage(date,model,units,state) VALUES(?,?,?,?)",
                (datetime.now(UTC).isoformat(), model, ceiling, "pending"),
            ).lastrowid

    def finish(self, ticket, usage=None, rejected=False, rates=None):
        if not rejected and (not usage or "input_tokens" not in usage or "output_tokens" not in usage):
            return
        with self.connection() as db:
            model = db.execute("SELECT model FROM usage WHERE id=?", (ticket,)).fetchone()[0]
            a, b = rates or PRICES[model]
            ins, outs = (0, 0) if rejected else (int(usage["input_tokens"]), int(usage["output_tokens"]))
            db.execute(
                "UPDATE usage SET units=?,input=?,output=?,state=? WHERE id=?",
                (ins * a + outs * b, ins, outs, "rejected" if rejected else "billed", ticket),
            )

    def summary(self):
        with self.connection() as db:
            row = db.execute(
                "SELECT COALESCE(SUM(units),0),COUNT(*),COALESCE(SUM(state='pending'),0) "
                "FROM usage WHERE state!='rejected'"
            ).fetchone()
        return {
            "estimated": round(row[0] / 10**9, 6),
            "limit": self.limit / 10**9,
            "calls": row[1],
            "pending": row[2],
        }


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def array(items):
    return {"type": "array", "items": items}


def enum(*values):
    return {"type": "string", "enum": list(values)}


TEXT = {"type": "string"}
INT = {"type": "integer"}


def claude_budget():
    return Budget(DATA / "anthropic-usage.sqlite", 5 * 10**9, "Claude")


# Only production work can fail over. An evaluation never silently measures another model.
_session = ContextVar("model_session", default=None)


@contextmanager
def production(routes, meter=None):
    session = (routes, threading.Event(), meter)
    token = _session.set(session)
    try:
        yield session[1]
    finally:
        _session.reset(token)


def using_fallback():
    """Derived caches must never label Claude's work as a primary-model decision."""
    session = _session.get()
    return session is not None and session[1].is_set()


def complete(
    folder,
    model,
    instructions,
    input_data,
    schema,
    effort="medium",
    maximum=4800,
    *,
    rates=None,
    observe=None,
    role=None,
):
    session = _session.get()
    if session and role in session[0]:
        choice = session[0][role]
        model = choice["model"]
        effort = choice["effort"]
        rates = tuple(choice["rates"])
    if "fable" in model.casefold():
        raise Problem("This model is disabled.")
    if session and session[2] is not None:
        listener = observe

        def observe(usage, cached):
            session[2].record(role, rates or PRICES[model], usage, cached)
            if listener:
                listener(usage, cached)

    if model.startswith("claude-"):
        return _claude(folder, model, instructions, input_data, schema, maximum, rates, observe)
    try:
        return _openai(
            folder, model, instructions, input_data, schema, effort, maximum, rates=rates, observe=observe
        )
    except Exhausted:
        if not session or not secret("ANTHROPIC_API_KEY"):
            raise
        session[1].set()
        model, rates = anthropic.DEFAULT, None
        return _claude(folder, model, instructions, input_data, schema, maximum, rates, observe)


# Mix and benchmark workers share a process. Serialize identical cache misses,
# including the reservation and atomic write, without keeping locks for old jobs.
_requests = WeakValueDictionary()
_registry = threading.Lock()


def _request_lock(cache):
    with _registry:
        return _requests.setdefault(cache, threading.Lock())


def _claude(folder, model, instructions, input_data, schema, maximum, rates, observe):
    ident = digest("messages-v1", model, instructions, input_data, schema, maximum)
    cache = folder / "analysis" / f"{ident}.json"
    with _request_lock(cache):
        receipt = cache.parent / "usage" / cache.name
        if cache.exists():
            if observe:
                observe(read(receipt), True)
            return read(cache)
        key = secret("ANTHROPIC_API_KEY")
        if not key:
            raise Problem("Set ANTHROPIC_API_KEY in .env.local to use Claude.")
        size = len(
            json.dumps(
                [instructions, input_data, schema], ensure_ascii=False, separators=(",", ":")
            ).encode()
        )
        if size > 60000 or maximum > 12000:
            raise Problem("This part of the transcript exceeds the per-request limit.")
        ledger = claude_budget()
        ticket = ledger.reserve(model, size, maximum, rates)
        try:
            result, usage = anthropic.request(model, instructions, input_data, schema, maximum, key)
        except anthropic.Failure as exc:
            ledger.finish(ticket, exc.usage, rejected=exc.rejected, rates=rates)
            raise
        ledger.finish(ticket, usage, rates=rates)
        write(receipt, usage)
        write(cache, result)
        if observe:
            observe(usage, False)
        return result


def _openai(
    folder: Path,
    model,
    instructions,
    input_data,
    schema,
    effort="medium",
    maximum=4800,
    *,
    rates=None,
    observe=None,
):
    payload = {
        "model": model,
        "store": False,
        "instructions": instructions,
        "input": json.dumps(input_data, ensure_ascii=False, separators=(",", ":")),
        "reasoning": {"effort": effort},
        "max_output_tokens": maximum,
        "text": {
            "format": {"type": "json_schema", "name": "lecture_decision", "strict": True, "schema": schema}
        },
    }
    if not effort:
        del payload["reasoning"]
    cache = folder / "analysis" / f"{digest(payload)}.json"
    with _request_lock(cache):
        receipt = cache.parent / "usage" / cache.name
        if cache.exists():
            if observe:
                observe(read(receipt), True)
            return read(cache)
        if using_fallback():
            raise Exhausted("OpenAI credit unavailable for this mix.")
        key = secret("OPENAI_API_KEY")
        if not key:
            raise Exhausted("Set OPENAI_API_KEY in .env.local for this model.")
        wire = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if len(wire) > 60000 or maximum > 12000:
            raise Problem("This part of the transcript exceeds the per-request limit.")
        ledger = Budget()
        ticket = ledger.reserve(model, len(wire), maximum, rates)
        try:
            r = httpx.post(
                "https://api.openai.com/v1/responses",
                content=wire,
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                timeout=httpx.Timeout(180, connect=15),
            )
        except httpx.HTTPError:
            raise Problem("OpenAI could not be reached. Check your connection and retry.") from None
        if not r.is_success:
            if r.status_code in (400, 401, 402, 403, 404, 422, 429):
                ledger.finish(ticket, rejected=True, rates=rates)
            try:
                info = r.json()["error"]
                code = info.get("code", "")
            except (ValueError, TypeError, KeyError, AttributeError):
                code = ""
            message = {
                401: "The OpenAI key may have expired. Update .env.local and retry.",
                403: "This project cannot use the selected model.",
                429: "OpenAI has reached a rate or billing limit. Check project credits and try again.",
                400: "OpenAI rejected the editing request.",
            }.get(r.status_code, "Please retry in a moment.")
            if r.status_code == 402 or code == "credit_balance_exhausted":
                raise Exhausted("No OpenAI API credits remain. Check the organization’s billing balance.")
            if code == "insufficient_quota":
                raise Exhausted("The project has insufficient API credits. Check its billing balance.")
            raise Problem(f"OpenAI returned {r.status_code}. {message}")
        data = r.json()
        usage = data.get("usage")
        ledger.finish(ticket, usage, rates=rates)
        receipt_data = {k: usage[k] for k in ("input_tokens", "output_tokens") if usage and k in usage}
        write(receipt, receipt_data)
        if observe:
            observe(receipt_data, False)
        if data.get("status") != "completed":
            raise Problem("OpenAI did not complete its review. Retry this lecture.")
        try:
            result = json.loads(
                "".join(
                    part["text"]
                    for item in data["output"]
                    if item.get("type") == "message"
                    for part in item.get("content", [])
                    if part.get("type") == "output_text"
                )
            )
            if not isinstance(result, dict):
                raise TypeError
        except (KeyError, TypeError, ValueError):
            raise Problem("No valid review was returned. The original audio is safe.") from None
        write(cache, result)
        return result
