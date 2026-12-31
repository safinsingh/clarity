<h1 align="center"><img src="ui/brand.svg" alt="" width="36" height="36" align="absmiddle"> Clarity</h1>

<p align="center"><strong>For the part of the lecture you’ve already rewound three times.</strong></p>

Clarity rephrases tricky passages in a teaching style and voice you choose. The new explanation plays over the same video, in sync with the slides. Then your lecturer picks up again.

<p align="center"><strong>Unmute the 90-second demo</strong> to hear the same idea explained two ways.</p>

https://github.com/user-attachments/assets/e8c70203-ad4c-4039-a33e-2fef0b06f883

<p align="center">
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/clarity.mp4">Download demo</a> ·
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/Why%20Satellites%20Stay%20in%20Orbit.mp4">Try the 40-second lesson</a> ·
  <a href="docs/demo/README.md">Transcript</a>
</p>

## Get started

Install [uv](https://docs.astral.sh/uv/) and [FFmpeg](https://ffmpeg.org/), then run these commands in a terminal.

```sh
git clone https://github.com/safinsingh/clarity.git
cd clarity
cp .env.example .env.local
```

Open `.env.local` and add your **ElevenLabs** API key and a key for **OpenAI** or **Anthropic**. If you add both language providers, Claude can take over when OpenAI credits run out. Save the file and start Clarity.

```sh
uv run --frozen python -m clarity
```

## Your first listen

1. Open [Clarity](http://127.0.0.1:8765/) and click **New lecture**. Paste a YouTube link or choose **Local file**. To follow along, use the [satellite lesson](https://github.com/safinsingh/clarity/raw/main/docs/demo/Why%20Satellites%20Stay%20in%20Orbit.mp4).
2. Pick a **teaching style** and **voice**. The demo uses the **John Wright** style with **Alice**. Click **Preview** to hear the voice, then **Prepare lecture**.
3. Press play. Green marks show where Clarity steps in. Want the lecturer’s exact words? Click **Hear original** in the transcript. When the replay ends, you’re right back where you left off.

![Clarity playing the satellite lesson at 0:06. The green passage on the timeline matches the new wording in the transcript, with buttons to hear the original or compare versions.](docs/demo/player.jpg)

<details>
<summary><strong>Only need help with one passage?</strong></summary>

By default, Clarity looks for complete thoughts between pauses and slide changes. To choose a passage yourself, go to **Preferences → Apply to** and select **Only sections I highlight**. Click **Prepare for highlights**, then drag across the waveform or select transcript lines. Click **Generate Clarification** to hear your selection.

</details>

---

Your library stays on your computer. ElevenLabs processes the full audio, and OpenAI or Anthropic processes text. Use recordings you have permission to share. [Privacy](TECHNOLOGY.md#what-leaves-my-computer) · [API costs](TECHNOLOGY.md#what-does-it-cost) · [Troubleshooting](TECHNOLOGY.md#setup-and-troubleshooting)

Open [Developers](http://127.0.0.1:8765/developers) to compare models, estimate costs and apply recommendations. [How the benchmarks work](TECHNOLOGY.md#developers)
