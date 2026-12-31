# VideoLingo: Connecting the World, Frame by Frame

## 🌟 Overview ([Try VideoLingo Now!](https://videolingo.io))

VideoLingo is an open-source video localization tool that combines speech recognition, subtitle translation, segmentation and optional dubbing in a Streamlit interface. It produces subtitle files and can export subtitled or dubbed videos. Quality depends on the source audio, languages and selected models.

Key features:

- YouTube video download via yt-dlp, plus local video and audio uploads.
- Word-level recognition and alignment with Qwen3-ASR and ForcedAligner by default, with optional local and cloud ASR.
- NLP- and LLM-based subtitle segmentation, terminology extraction and contextual translation.
- Direct translation with optional reflection and natural rewriting.
- Configurable subtitle length, bilingual subtitle styling, dubbing and background audio volume.
- Multiple TTS methods, voice cloning and a local HTTP API.
- Multilingual interface, detailed logs, and pause, resume and stop controls.

## 🎥 Demo

<table>
<tr>
<td width="50%">

### Russian Translation
---
https://github.com/user-attachments/assets/25264b5b-6931-4d39-948c-5a1e4ce42fa7

</td>
<td width="50%">

### GPT-SoVITS Dubbing
---
https://github.com/user-attachments/assets/47d965b2-b4ab-4a0b-9d08-b49a7bf3508c

</td>
</tr>
</table>

### Language support

The default local Qwen3-ASR model supports 30 languages. Select a recognition language or use automatic detection. Actual language coverage depends on the chosen ASR, translation model and TTS backend; mixed-language audio has recognition and alignment limitations.

## Installation

VideoLingo supports Windows, macOS (Apple Silicon / Intel), and Linux.

### Ask your local AI agent 🤖

If your AI agent can operate your computer, tell it:

> Install and launch GitHub's Huanshere/VideoLingo on my computer.

### Windows: double-click to install 🎉

1. Download **Source code (zip)** from the [latest Release](https://github.com/Huanshere/VideoLingo/releases/latest), extract it to your Desktop or another folder, and open the folder.
2. Double-click `OneKeyStart.bat` and keep the window open. On the first run, it automatically installs uv, Python 3.12, app dependencies, and FFmpeg. An internet connection is required.
3. After installation, VideoLingo opens automatically in your browser. Enter your API URL, key, and model in the sidebar to start using it.

### Install from source (Windows, macOS, Linux)

```bash
git clone https://github.com/Huanshere/VideoLingo.git && cd VideoLingo
uv run start.py
```

To start it later, run `uv run start.py` again from the VideoLingo folder.

### Docker
For Linux NVIDIA containers, use Docker with a compatible driver and NVIDIA Container Toolkit. The image uses the same Python 3.12 setup; see [Docker docs](./docker.en-US.md):

```bash
docker build -t videolingo .
docker run -d -p 8501:8501 --gpus all videolingo
```

## Providers and local HTTP API

- LLM: choose an OpenAI-compatible Chat Completions provider that can return structured JSON. Configure it in the sidebar.
- ASR: local Qwen3-ASR + ForcedAligner by default; optional WhisperX, ElevenLabs Scribe v3 and MAI-Transcribe-2 (Azure or OpenRouter).
- TTS: Edge TTS, OpenAI-compatible speech endpoints (OpenLux or a custom provider), OpenRouter TTS, Fish Audio, SiliconFlow FishTTS / CosyVoice2, GPT-SoVITS, 302.ai F5-TTS, ModelBest VoxCPM and a custom adapter.

Cloud services can charge for usage and receive the audio or text sent to them. See the [Start guide](./start.en-US.md) or [简体中文](https://docs.videolingo.io/docs/start) for configuration.

Start the local HTTP API with `uv run start.py --api` to automate the same processing pipeline used by Streamlit, replacing the old Excel batch mode. See the [API guide](https://github.com/Huanshere/VideoLingo/blob/main/docs/api.md).

## Current Limitations

1. Transcription and word timestamps may be affected by background noise. For videos with loud background music, enable Voice Separation Enhancement: Qwen3-ASR still transcribes the original audio, while the ForcedAligner aligns against the separated vocals. Punctuation is re-attached to aligned words heuristically; in rare cases a word may lose its punctuation.

2. The LLM must return JSON matching the workflow schema. On failure, inspect `output/gpt_log/error.json`. Completed stages and successful responses may be reused on retry; changing the model alone does not rerun every completed step. Preserve existing output when troubleshooting.

3. Dubbing quality depends on translation, the TTS service, the chosen voice and speech rate. Timing adjustment cannot guarantee natural delivery or perfect synchronization.

4. **Multilingual video transcription recognition is only reliable for the main language**. Alignment runs with one language per audio window, so text and timing in other languages are not guaranteed.

5. Some recognition backends provide speaker labels, and some cloning methods use them to choose references. The workflow does not guarantee a consistent, independently assigned voice for every character.

## 📄 License

This project is licensed under the Apache 2.0 License. Special thanks to the following open source projects for their contributions:

[Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR), [MLX Audio](https://github.com/Blaizzy/mlx-audio), [whisperX](https://github.com/m-bain/whisperX), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [json_repair](https://github.com/mangiucugna/json_repair), [BELLE](https://github.com/LianjiaTech/BELLE)

## 📬 Contact Us

- Submit [Issues](https://github.com/Huanshere/VideoLingo/issues) or [Pull Requests](https://github.com/Huanshere/VideoLingo/pulls) on GitHub
- Follow me on Twitter: [@Huanshere](https://x.com/Huanshere)
- Email me at: team@videolingo.io

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=Huanshere/VideoLingo&type=Date)](https://www.star-history.com/#Huanshere/VideoLingo&Date)

---

<p align="center">If you find VideoLingo helpful, please give us a ⭐️!</p>
