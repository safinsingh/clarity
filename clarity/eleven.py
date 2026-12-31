"""The voice service is only contacted by the Python worker."""

import re
from pathlib import Path

import httpx

from .common import DATA, Problem, digest, read, secret, write

BASE = "https://api.elevenlabs.io"
VOICES = {
    "river": ("SAz9YHcvj6GT2YYXdXww", "River", "Relaxed, neutral"),
    "chris": ("iP95p4xoKVk53GoZ742B", "Chris", "Conversational, grounded"),
    "alice": ("Xb7hH8MSUJpSbSDYk0k2", "Alice", "Clear, engaging"),
    "eric": ("cjVigY5qzO86Huf0OWal", "Eric", "Warm, smooth"),
    "sarah": ("EXAVITQu4vr4xnSDxMaL", "Sarah", "Reassuring, confident"),
    "roger": ("CwhRBWXzGAHq8TQ4Fs17", "Roger", "Casual, resonant"),
}


def catalog():
    """The browser sees local aliases only. Playback does not depend on the service."""
    voices = [{"id": k, "name": v[1], "detail": v[2]} for k, v in VOICES.items()]
    for alias, record in read(DATA / "voices.json", {}).items():
        voices.append({"id": alias, "custom": True, **{k: record[k] for k in ("name", "detail", "ready")}})
    return voices


def resolve_voice(alias):
    if alias in VOICES:
        return VOICES[alias][0]
    found = read(DATA / "voices.json", {}).get(alias)
    if not found or not re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", found["provider"]):
        raise Problem("Choose an available voice or sync your ElevenLabs voices.")
    if not found["ready"]:
        raise Problem("Finish verifying this voice in ElevenLabs, then sync voices again.")
    return found["provider"]


def sync_voices():
    """Refresh on request. Only replace the old list after all pages have succeeded."""
    key = secret("ELEVENLABS_API_KEY")
    if not key:
        raise Problem("Add an ElevenLabs key to .env.local to sync voices.")
    kinds = {"cloned": "Instant clone", "professional": "Professional voice", "generated": "Designed voice"}
    params = {"voice_type": "non-default", "page_size": 100}
    records, seen = {}, set()
    try:
        while True:
            res = httpx.get(
                BASE + "/v2/voices", headers={"xi-api-key": key}, params=dict(params), timeout=12
            )
            if res.status_code in (401, 403):
                raise Problem("Check that the ElevenLabs key has Voices read access.")
            res.raise_for_status()
            data = res.json()
            if not isinstance(data["voices"], list):
                raise TypeError
            for v in data["voices"]:
                vid, kind = v["voice_id"], v["category"]
                if kind not in kinds or not re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", vid):
                    continue
                check = v.get("voice_verification") or {}
                pending = check.get("requires_verification") and not check.get("is_verified")
                name = " ".join((v.get("name") or "").split())[:70] or "Unnamed voice"
                records["saved-" + digest(vid)[:16]] = {
                    "name": name,
                    "detail": "Verify in ElevenLabs" if pending else kinds[kind],
                    "ready": not pending,
                    "provider": vid,
                }
            if not data.get("has_more"):
                break
            token = data["next_page_token"]
            if not token or token in seen or len(seen) >= 100:
                raise ValueError
            seen.add(token)
            params["next_page_token"] = token
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        raise Problem("Couldn’t sync ElevenLabs voices. The previous list is still available.") from None
    write(DATA / "voices.json", records)
    return catalog()


def call(endpoint, **kwargs):
    key = secret("ELEVENLABS_API_KEY")
    if not key:
        raise Problem("Add an ElevenLabs key to .env.local to use speech services.")
    try:
        res = httpx.post(
            BASE + endpoint,
            headers={"xi-api-key": key},
            timeout=httpx.Timeout(600, connect=15, write=180),
            **kwargs,
        )
    except httpx.HTTPError:
        raise Problem("Could not reach ElevenLabs. Check the connection and try again.") from None
    if not res.is_success:
        status = {
            401: "check the key, permissions and remaining credits",
            402: "check your available credits",
            403: "check the key permissions",
            429: "too many requests, try again shortly",
        }.get(res.status_code, "please try again")
        raise Problem(f"ElevenLabs returned {res.status_code} · {status}.")
    return res


def scribe(speech: Path):
    cache = speech.parent / "scribe-v2.json"
    if cache.exists():
        return read(cache)
    with speech.open("rb") as audio:
        res = call(
            "/v1/speech-to-text",
            files={"file": ("speech.mp3", audio, "audio/mpeg")},
            data={
                "model_id": "scribe_v2",
                "language_code": "eng",
                "diarize": "true",
                "tag_audio_events": "true",
                "timestamps_granularity": "word",
                "no_verbatim": "false",
            },
        )
    result = res.json()
    if not result.get("words"):
        raise Problem("No speech was detected. Check that the recording has a voice track.")
    write(cache, result)
    return result


# Original samples express the same idea in three listening styles.
SAMPLES = {
    "wright": "So we can do the work now, or we can wait a bit. Either way, we still have to do it. All we've changed is when.",
    "hug": "Okay, we can put that work off for a bit. We're still on the hook for it. We just get to do it later.",
    "fletcher": "Now, suppose we defer that work. The important distinction here is that we're changing when we do it. The work itself still has to happen.",
}


def speak(folder, text, voice, profile_id, previous="", following="", speed=None):
    """Cache one complete utterance. Context steers the pickup and ending only."""
    import base64
    import binascii
    import threading

    from .prosody import Reading
    from .style import PROFILES

    profile = PROFILES[profile_id]
    direction = text if isinstance(text, Reading) else None
    if direction:
        text = direction.text
    voice_id = resolve_voice(voice)
    body = {
        "model_id": "eleven_multilingual_v2",
        "text": text,
        "seed": int(digest(text, profile_id)[:8], 16),
        "voice_settings": {
            "speed": speed or profile.rate,
            "similarity_boost": 0.72,
            "stability": profile.stability,
            "style": profile.style,
            "use_speaker_boost": True,
        },
    }
    if previous:
        body["previous_text"] = previous[-175:]
    if following:
        body["next_text"] = following[:175]
    if direction:
        # Give v4 the complete thought and no unapproved surrounding speech.
        body = {
            "model_id": "eleven_v4",
            "text": direction.marked,
            "seed": body["seed"] ^ int(direction.alternate),
            "voice_settings": {"stability": 0.5},
        }
    hash_id = digest(voice_id, body)
    cache = folder / "takes"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    track = cache / (hash_id + ".mp3")
    sidecar = track.with_suffix(".json")
    if track.is_file() and sidecar.is_file():
        return track
    res = call(
        f"/v1/text-to-speech/{voice_id}/with-timestamps",
        params={"output_format": "mp3_44100_128"},
        json=body,
    )
    try:
        data = res.json()
        audio = base64.b64decode(data["audio_base64"], validate=True)
        if len(audio) < 1024 or not audio.startswith((b"ID3", b"\xff")):
            raise ValueError
        info = {
            "characters": int(res.headers.get("character-cost") or len(text)),
            "alignment": data.get("alignment"),
            "text": text,
        }
    except (KeyError, ValueError, binascii.Error, TypeError):
        raise Problem("ElevenLabs returned an incomplete recording.") from None
    if direction:
        info.update(
            model=body["model_id"], direction=direction.marked, alignment=direction.align(info["alignment"])
        )
    temp = track.with_suffix(f".{threading.get_ident()}.tmp")
    temp.write_bytes(audio)
    temp.replace(track)
    write(sidecar, info)
    return track
