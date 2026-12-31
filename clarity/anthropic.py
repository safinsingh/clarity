"""Claude Messages adapter for Clarity's structured text requests."""

import json

import httpx

from .common import Problem

DEFAULT = "claude-haiku-5-5"
# Standard input and output rates in nanodollars per token. The wire limit
# keeps requests below Haiku's 100,000-token long-context threshold.
PRICES = {DEFAULT: (100, 500), "claude-sonnet-5-6": (2000, 10000), "claude-opus-5-6": (4000, 20000)}


class Failure(Problem):
    """Settle the reservation only for a known rejection or reported usage."""

    def __init__(self, message, *, rejected=False, usage=None):
        super().__init__(message)
        self.rejected = rejected
        self.usage = usage


def _valid(value, schema):
    """Check the small schema subset used by Clarity before caching a response."""
    match schema["type"]:
        case "object":
            fields = schema["properties"]
            return (
                isinstance(value, dict)
                and value.keys() == fields.keys()
                and all(_valid(value[k], v) for k, v in fields.items())
            )
        case "array":
            return isinstance(value, list) and all(_valid(v, schema["items"]) for v in value)
        case "integer":
            return type(value) is int
        case "string":
            return isinstance(value, str) and ("enum" not in schema or value in schema["enum"])
        case _:
            return False


def request(model, instructions, input_data, schema, maximum, key):
    if not model.startswith("claude-") or "fable" in model.lower():
        raise Failure("Choose a supported Claude model.", rejected=True)
    if not key:
        raise Failure("Set ANTHROPIC_API_KEY in .env.local to use Claude.", rejected=True)
    payload = {
        "model": model,
        "system": instructions,
        "messages": [
            {"role": "user", "content": json.dumps(input_data, ensure_ascii=False, separators=(",", ":"))}
        ],
        "max_tokens": maximum,
        "output_config": {"format": {"type": "json_schema", "schema": schema}},
    }
    wire = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(wire) > 60000 or not 0 < maximum <= 12000:
        raise Failure("This part of the transcript exceeds the per-request limit.", rejected=True)
    try:
        response = httpx.post(
            "https://api.anthropic.com/v1/messages",
            content=wire,
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(180, connect=15),
        )
    except httpx.HTTPError:
        raise Failure("Claude could not be reached. Check your connection and retry.") from None
    if not response.is_success:
        status = response.status_code
        message = {
            400: "Check your request and Anthropic API credit balance.",
            401: "Check ANTHROPIC_API_KEY in .env.local.",
            402: "Check your Anthropic API credit balance.",
            403: "This project cannot use the selected Claude model.",
            404: "Check the Claude model ID and its availability.",
            429: "Check your Anthropic rate limits and spending allowance.",
        }.get(status, "Please retry in a moment.")
        raise Failure(
            f"Claude returned {status}. {message}",
            rejected=status in (400, 401, 402, 403, 404, 413, 422, 429),
        )
    usage = None
    try:
        data = response.json()
        counts = {k: data["usage"][k] for k in ("input_tokens", "output_tokens")}
        if not all(type(n) is int and n >= 0 for n in counts.values()):
            raise ValueError
        usage = counts
        if data["stop_reason"] != "end_turn":
            raise Failure("Claude did not complete the review. The original audio is safe.", usage=usage)
        text = "".join(part["text"] for part in data["content"] if part["type"] == "text")
        result = json.loads(text)
        if not _valid(result, schema):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise Failure(
            "Claude returned an invalid review. The original audio is safe.", usage=usage
        ) from None
    return result, usage
