<h1 align="center"><img src="ui/brand.svg" alt="" width="36" height="36" align="absmiddle"> Clarity</h1>

<p align="center"><strong>For the part of the lecture you’ve already rewound three times.</strong></p>

Clarity gives you a second way to hear an explanation. It rephrases the tricky parts in a teaching style and voice you choose, keeping the narration in sync with the slides. Press <kbd>A</kbd> to hear the lecturer again without losing your place.

<p align="center"><strong>Unmute the one-minute demo</strong> to hear the same idea explained two ways.</p>

https://github.com/user-attachments/assets/a0fe9c19-2ecb-4591-be10-96b2748ffae5

<p align="center">
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/clarity.mp4">Save demo</a> ·
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/Why%20Satellites%20Stay%20in%20Orbit.mp4">Try this lesson</a> ·
  <a href="docs/demo/README.md">Transcript</a>
</p>

## Get started

Install [uv](https://docs.astral.sh/uv/) and [FFmpeg](https://ffmpeg.org/). In a terminal, download Clarity and create your settings file.

```sh
git clone https://github.com/safinsingh/clarity.git
cd clarity
cp .env.example .env.local
```

In `.env.local`, add your ElevenLabs API key and a key for OpenAI or Anthropic. If you add both language providers, Claude can take over when OpenAI credits run out. Then start Clarity.

```sh
uv run --frozen python -m clarity
```

## Your first listen

1. Open [Clarity](http://127.0.0.1:8765/). In **New lecture**, paste a YouTube link or choose **Local file**.
2. Pick a **teaching style** and a **voice**. The demo uses the **John Wright** style with **Alice** as narrator. Try **Preview**, then click **Prepare lecture**.
3. Look for the green marks. Pick a passage and click **Compare** to read and play both versions. Press <kbd>T</kbd> to show or hide the transcript.

![Clarity playing the satellite lesson at 0:06. The green passage on the timeline matches the new wording in the transcript, with buttons to hear the original or compare versions.](docs/demo/player.jpg)

<details>
<summary><strong>Only need help with one passage?</strong></summary>

Under **Preferences → Apply to**, choose **Only sections I highlight**. Click **Prepare for highlights**, then drag across the waveform or select transcript lines. Click **Generate Clarification** to hear your selection.

</details>

---

Your library stays on your computer. ElevenLabs processes the full audio, and OpenAI or Anthropic processes text. Use recordings you have permission to share. [Privacy](TECHNOLOGY.md#what-leaves-my-computer) · [API costs](TECHNOLOGY.md#what-does-it-cost) · [Troubleshooting](TECHNOLOGY.md#setup-and-troubleshooting)

Open [Developers](http://127.0.0.1:8765/developers) to compare models, estimate costs and apply recommendations. [How the benchmarks work](TECHNOLOGY.md#developers)
