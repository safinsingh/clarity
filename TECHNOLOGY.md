# How Clarity works

Clarity runs on your computer. The player keeps the original recording and a synchronized mix. You can switch tracks in the middle of a sentence or download a mix and its timed captions.

## What can I adjust?

**Teaching style** shapes phrasing and cadence. John Wright is measured and conversational, Josh Hug is warm and quick, and Chris Fletcher is precise and expressive. Pick the narrator separately under **Voice**.

**Edit style** lets you change the writing directions and the voice cues for an opening, continuation, contrast, key point, aside or ending. For example, try `[slows slightly]` on a key point. Clarity can mark up to two changes inside a thought. Cues guide the performance and stay out of captions. **Preview** uses a short fixed script. **Save style** remembers the preset in this browser. **Restore preset** resets the editor. Each saved mix keeps its own settings.

Under **Preferences** you can change three things.

- **Overlay frequency** controls how often Clarity replaces the original. Zero keeps the original throughout.
- **Rewrite depth** controls how far the wording can change. At 65 and above, Clarity can rebuild a whole thought between visual changes and pauses. Both sliders start at 70.
- **Apply to** covers the entire lecture by default. Try a five-minute sample or prepare the transcript first and highlight just the sections you want to clarify.

During playback, **A** switches tracks, **T** toggles the transcript and **/** opens search. Press **H** to highlight a range and **I** or **O** to set its start or end. Optional **Auto-skip** can advance through unused time before a visual change. Press **?** for all shortcuts.

## Can I use a custom voice?

With the speaker’s permission, set up and verify the voice in ElevenLabs. Give your key Voices read access, then click **Sync ElevenLabs voices** and select it. Clarity skips unverified voices for generation. It never creates a voice from an uploaded lecture.

## What leaves my computer?

Only use recordings you have permission to process with these services.

- Clarity downloads YouTube sources with yt-dlp. A local file skips this step.
- ElevenLabs receives the **full audio** for transcription on first import, even for a five-minute sample or highlights. It also receives the text and delivery cues for speech synthesis. Previews can use credits.
- OpenAI or Anthropic receives text for terminology checks, editing, review and delivery planning. This can include transcript excerpts, word durations, slide text and your style directions. The video stays local.
- The Python server reads `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `ELEVENLABS_API_KEY` from the environment or `.env.local`. It listens on `127.0.0.1` for one local user. Keep the server private.
- Recordings, transcripts, generated audio, synced voice metadata and cached responses live under `.clarity/`. Keep this folder, your keys and any exports out of shared copies.

## How does Clarity learn technical terms?

Before rewriting, Clarity compares the transcript with the slide visible at that moment and repeated phrases elsewhere in the lecture. Terra proposes corrections for individual passages. Local checks require supporting evidence and reject conflicting spellings, number changes and changes to negation. A reference to an earlier activity can use a short quote from that example. Reviewers see the original wording too. The source transcript and word times stay intact.

With Luna, Clarity also checks likely omissions against the original utterance, slide spelling and repeated uses. It groups related candidates in batches of six and leaves uncertain readings alone. No recording goes to the language model.

### How does pronunciation work?

Clarity handles straightforward notation locally. When a numbered label on a slide has a single consistent reading supported by repeated examples, Clarity skips the model call for that label. For ambiguous labels in approved scripts, Astra uses slide text, transcript variants and the speaker’s word durations to choose a spoken form. No extra audio upload is needed. The spelling stays in the captions. A saved mix remembers its own pronunciations.

These checks run automatically for new narration. Transcript-only imports skip them. Creating a new mix leaves older recordings available in the library. Without readable slides, Clarity has less evidence and can miss names or abbreviations.

## What does it cost?

Clarity reserves estimated costs before each language request and settles them from returned token counts. Local limits start at $10 for OpenAI and $5 for Claude across the installation. These are cumulative estimates, separate from your provider balances. Interrupted requests can leave reservations. Keep `.clarity/usage.sqlite` and `.clarity/anthropic-usage.sqlite` when moving the library. ElevenLabs tracks voice and transcription usage separately.

With `ANTHROPIC_API_KEY` set, new mixes can use Claude Haiku when the OpenAI key is absent, the local OpenAI allowance cannot cover a request or OpenAI reports exhausted credits or quota. For the rest of that mix, uncached OpenAI work goes to Claude. Later mixes check OpenAI again. Ordinary throttling, timeouts and invalid keys do not trigger a switch. A candidate in a benchmark never falls back to another model. Fresh reference analysis uses OpenAI.

## How does the mix stay in sync?

FFmpeg and ffprobe prepare the media. Clarity combines word timestamps, pauses, speaker changes and visual transitions to find safe edit windows. On macOS it can also read slide text locally using Vision when the Swift compiler is available.

The editor aims to keep technical claims, qualifications and the lecturer’s interaction style intact. Review and timing checks can reject an edit. Expressive delivery runs automatically with Eleven v4. If the reading cannot fit, Clarity can try Multilingual v2 or keep the original. Check the original for anything important. Transcripts and rewrites can contain mistakes.

Clarity estimates speaking pace from the words in each passage and its rewrite. When a shorter reading would otherwise sound stretched, it plays the same frames over less time, up to 1.25× for that passage. It preserves the pauses between edits. If a reading needs more time than the passage allows, the original stays in place.

The player, transcript, highlights and track switch all use the **original lecture timestamps**. A downloaded mix can be shorter. Its WebVTT captions use the exported media clock. Older mixes get a bounded playback adjustment in Clarity while the saved files stay untouched. The speed control applies to both tracks.

## Setup and troubleshooting

- Use Python 3.11–3.13 through uv. Make sure both `ffmpeg` and `ffprobe` are on your path. The current editing prompts target English lectures.
- If a YouTube import fails, try a local copy you’re authorized to use. If a key is missing, fill in `.env.local` beside `pyproject.toml` and refresh the page.
- If port 8765 is busy, set `CLARITY_PORT` in the shell before starting the server and open the address it prints.
- On macOS, `Clarity.command` opens the player. Optionally run `scripts/build-app` with the Swift tools installed to build a local launcher. Keep it beside the source.

## Developers

Open **Developers** in the navigation bar. At the top, choose the model and reasoning level for each function and click **Save changes**. **Reset to defaults** restores the built-in choices. Settings are saved locally for future mixes. Running jobs and existing audio keep their original settings.

To evaluate models, choose **New benchmark**, select up to five minutes of a prepared lecture and add candidates. OpenAI models must support structured Responses API requests. Claude model IDs start with `claude-` and use the Messages API with default reasoning. For an unlisted model, enter input and output rates per million tokens. The reference stays fixed even when you change the candidate list.

**Apply recommendations** saves the lowest-cost qualifying model for each active function. The estimate uses the same input and output volumes for all candidates. At equal projected cost, higher scores win, then lower clip cost. Without a usage profile, Clarity ranks qualifying models by clip cost. Functions without a recommendation keep their current model. Changing the minimum score regrades results locally.

**Green** marks a perfect score. **Blue** marks the highest score in a row when nobody reached 100%. All ties are shown. A check identifies the recommended model. Select a function to review examples. Empty rows explain which evidence was missing.

| Function | What the benchmark measures |
| --- | --- |
| Terminology | Agreement with corrected occurrences. Extra substitutions count as disagreements. |
| Short rewrites | First drafts that pass the fixed reviewer and local checks on up to ten single phrases at 70/50. |
| Scene rewrites | First drafts that pass the same timing, meaning and interaction checks when given a fixed outline. |
| Short verification | Acceptance of valid short readings and rejection of altered claims. A missed verdict or accepted alteration disqualifies the verifier. |
| Pronunciation | Agreement with reference readings from slides, speech and word durations. Listening judgments override the spelling estimate. |

The default 70/70 analysis uses the John Wright teaching style. An extra review filters doubtful passages. A rewrite must change at least 60% as much wording as the approved reference, capped at 20% of the source. Recommendations require two examples, two distinct heard forms for terminology or two verification pairs. The initial threshold is 90%. Ties on cost favor higher scores. A small sample and reference errors can affect the result.

The five choices control the corresponding production steps. Scene planning, independent scene review, final audio checks and delivery direction retain dedicated models. The reference is cached by clip, transcript, slide evidence and baseline version. Candidate requests have a separate cache so a default model never gets its reference answer as its trial. The short rewrite reviewer sees the surrounding context and checks only scored drafts. Identical concurrent requests to the same cache share one call. Costs beneath scores cover the candidate requests alone. Voice previews use ElevenLabs. Exports can contain private lecture excerpts.

### Sharing benchmarks

Select **Shared** in the saved benchmarks list to explore the included clip results or the combined comparison. You can change the score threshold, estimate costs and apply recommendations without running models. Shared results use the contributor’s function split.

**Test new models** appears when the identical video is prepared locally and the benchmark revision matches. Clarity checks the SHA-256 of the video bytes, so a different encode counts as a different source. Enter just the models you want to test. Clarity reruns the saved time ranges independently, reuses local references and cached requests when available, and combines the scored cases. A fresh reference or an uncached request uses API credits. Listening ratings stay local and can affect pronunciation scores.

1. Run a benchmark and review it. Each run adds an entry to `benchmarks/results.local.json`, which Git ignores. Ratings update that entry.
2. Choose **Merge into shared results** on the run. Confirm to update [`benchmarks/results.json`](benchmarks/results.json) locally. This action does not commit or upload anything.
3. Review `git diff -- benchmarks/results.json` and include only that file in your results PR. Check that any custom model IDs are safe to publish.

Matching video, clips, revision, reference and workload let new models join the same comparison. Exact duplicates are skipped. Different references or conflicting measurements stay separate. The shared file contains video size and hash, clip times, a reference fingerprint, model IDs, prices and aggregate counts. A hash can identify a video to someone with a copy. Private reports, transcripts, judgments, prompts, audio and provider messages stay out. **Save JSON** on a private report can include excerpts and is unsuitable for a PR.

### What does a lecture cost?

Set **Lecture length** to compare the current or edited configuration with the suggested mix. The bottom row estimates each model across all active configurable functions, regardless of whether it qualified. Both estimates include fixed stages. Open **Function split and costs** to edit call counts for the reference length. Edits to the split reset when you switch reports.

Clarity records request counts, input and output tokens, and estimated costs by function for full mixes. It prefers the selected full mix, then the latest measured one. A reconstructed profile uses historical analysis and token receipts. Exact request cache hits count toward fresh-run volume. Stages skipped entirely by an earlier cache do not generate receipts. Missing token counts are marked incomplete. For an unused function, a benchmark of its default model can supply a per-call estimate if you increase the count.

A depth of 65 or above uses scene writing and a dedicated scene reviewer. Short rewrites and short verification are inactive on that path. Fixed stages stay out of the candidate table because these tests do not evaluate outline completeness, proposed repairs, final checks or vocal delivery.

Projected cost scales with duration at the same calls per minute and tokens per call. Model behavior, reasoning tokens, retries, slide density and caching can change the bill. Projections exclude transcription, voice synthesis and the benchmark itself.

## Development

Run the offline tests from the project directory. The browser logic tests also use Node.js.

```sh
uv run --frozen pytest -q tests
node --test tests/*.mjs
```

To verify the files and timing of a saved lecture, run `uv run --frozen python -m clarity.verify LECTURE_ID` with the ID after `#watch/` in the player URL.

Run `uv run --frozen python scripts/package.py` to build `dist/clarity.zip` from an explicit list of source files.
