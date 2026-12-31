<h1 align="center"><img src="ui/brand.svg" alt="" width="36" height="36" align="absmiddle"> Clarity</h1>

<p align="center"><strong>For the part of the lecture you’ve already rewound three times.</strong></p>

Clarity gives you a second way to hear an explanation. It rephrases the tricky parts in a teaching style and voice you choose, keeping the narration in sync with the slides. Press <kbd>A</kbd> to hear the lecturer again without losing your place.

https://github.com/user-attachments/assets/a0fe9c19-2ecb-4591-be10-96b2748ffae5

<p align="center">
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/clarity.mp4">Download the one-minute demo</a> ·
  <a href="https://github.com/safinsingh/clarity/raw/main/docs/demo/Why%20Satellites%20Stay%20in%20Orbit.mp4">Try the sample lecture</a> ·
  <a href="docs/demo/README.md">Read the transcript</a>
</p>

## Get started

Install [uv](https://docs.astral.sh/uv/) and [FFmpeg](https://ffmpeg.org/). In a terminal, download Clarity and create your settings file.

```sh
git clone https://github.com/safinsingh/clarity.git
cd clarity
cp .env.example .env.local
```

Add your ElevenLabs and OpenAI API keys to `.env.local`. You can also add an Anthropic key for Claude fallback. Then start Clarity.

```sh
uv run --frozen python -m clarity
```

## Your first listen

1. Open [Clarity](http://127.0.0.1:8765/) and click **New lecture**. Paste a YouTube link or choose **Local file**.
2. Pick a **teaching style** and a **voice**. Try **Preview**, then click **Prepare lecture**.
3. Look for the green marks. Pick a passage and click **Compare** to read and play both versions. Press <kbd>T</kbd> to show or hide the transcript.

Only need help with one passage? Before preparing your lecture, choose **Preferences → Apply to → Only sections I highlight**. Click **Prepare for highlights**, drag across the waveform or select transcript lines, then click **Generate Clarification**.

Your library stays on your computer. ElevenLabs processes the full audio, and OpenAI or Anthropic processes text. Use recordings you have permission to share. [Privacy](TECHNOLOGY.md#what-leaves-my-computer) · [API costs](TECHNOLOGY.md#what-does-it-cost) · [Troubleshooting](TECHNOLOGY.md#setup-and-troubleshooting)

Open [Developers](http://127.0.0.1:8765/developers) to compare models, estimate costs and apply recommendations. [How the benchmarks work](TECHNOLOGY.md#developers)
