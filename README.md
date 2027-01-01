<h1><img src="ui/brand.svg" alt="" width="32" height="32" align="absmiddle"> Clarity</h1>

Clarity rewords selected explanations in a recorded lecture and plays the new narration over the same video. Everywhere else, you hear the original lecturer.

## Features

- **Highlight a passage** on the waveform or in the transcript, try the first five minutes, or process a full lecture.
- **Overlay frequency** controls how often Clarity replaces the lecturer’s audio. **Rewrite depth** controls how much the wording changes.
- **Teaching style** shapes phrasing, pacing, and emphasis. Edit the John Wright, Josh Hug, or Chris Fletcher presets and choose an ElevenLabs voice separately.
- **Slide changes and pauses** guide where each edit starts and ends. If the new narration won’t fit, Clarity keeps the original audio.
- **Technical terms** are checked against repeated phrases and available slide text for spelling and pronunciation.
- **Switch audio tracks** at any point. In the searchable transcript, compare both wordings or replay the original passage without losing your place.
- **Export the lecture** as an MP4 with matching WebVTT captions.

<details>
<summary>Player screenshot</summary>

![The green section from 0:04 to 0:18 marks the only rewritten passage. The transcript shows its new wording alongside Hear original and Compare controls.](docs/demo/player.jpg)

</details>

## Get started

Install [uv](https://docs.astral.sh/uv/) and [FFmpeg](https://ffmpeg.org/), then clone the repository and copy the key template.

```sh
git clone https://github.com/safinsingh/clarity.git
cd clarity
cp .env.example .env.local
```

Set `ELEVENLABS_API_KEY` and either `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in `.env.local`, then start Clarity.

```sh
uv run --frozen python -m clarity
```

Open [Clarity](http://127.0.0.1:8765/), click **New lecture**, and paste a YouTube link or select a local video. Choose a teaching style and voice, then click **Prepare lecture**.

The video stays on your computer. ElevenLabs receives the full audio even for highlights. OpenAI or Anthropic receives text. [Privacy](TECHNOLOGY.md#what-leaves-my-computer) · [Costs](TECHNOLOGY.md#what-does-it-cost) · [Troubleshooting](TECHNOLOGY.md#setup-and-troubleshooting)

The [Developers page](TECHNOLOGY.md#developers) lets you benchmark models, estimate lecture costs, and choose a model for each task.
