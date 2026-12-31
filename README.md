# Clarity

Give a lecture a clearer voiceover that stays in sync with the slides. Press **A** to hear the original at any time.

1. Install [uv](https://docs.astral.sh/uv/) and [FFmpeg](https://ffmpeg.org/).
2. Copy `.env.example` to `.env.local` and add your ElevenLabs and OpenAI keys. Add an Anthropic key for Claude fallback.
3. Run `uv run --frozen python -m clarity`.

Open [Clarity](http://127.0.0.1:8765/), paste a YouTube link or choose a file, pick a teaching style and voice, then click **Prepare lecture**.

Open [Developers](http://127.0.0.1:8765/developers) to use the included benchmarks, estimate costs and apply recommendations. New runs stay local until you [merge results for a PR](TECHNOLOGY.md#sharing-benchmarks).

[Preferences, privacy, costs and troubleshooting](TECHNOLOGY.md)
