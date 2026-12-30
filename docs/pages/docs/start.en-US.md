# 🚀 Getting Started

## 📋 API Configuration
VideoLingo uses an LLM for translation. TTS is optional and only needed for dubbing. Choose your own provider and model.

### 1. **Get API_KEY for LLM**:

Set the API URL, key and model in the sidebar. The client uses OpenAI-compatible
Chat Completions, with structured JSON required by several processing steps.
Use a model supported by your endpoint; parameter count alone does not establish
translation quality or JSON reliability. Enable JSON mode only if supported.

[OpenLux](https://www.openlux.ai/register?aff=wKYu) is the recommended relay. Set the base URL to `https://api.openlux.ai/v1`. The three models below are listed in the public OpenLux catalog. The examples are lower-context tier prices recorded on December 30, 2026 (USD per 1M tokens). Your actual rate depends on the token routing group, context length and provider updates.

| Recommendation | Model ID (live pricing) | Example group | Input | Output |
|:---|:---|:---|---:|---:|
| Default, low cost | [`gpt-6-luna`](https://www.openlux.ai/pricing/model/gpt-6-luna) | Azure-Gpt-4 | $0.044 | $0.22 |
| Optional higher-tier model | [`gpt-6-sol`](https://www.openlux.ai/pricing/model/gpt-6-sol) | Codex-Gpt-1 | $0.0735 | $0.3677 |
| Optional Claude model | [`claude-opus-5-5`](https://www.openlux.ai/pricing/model/claude-opus-5-5) | Claude-Code-1 | $0.7059 | $3.529 |

Other OpenAI-compatible providers also work, for example OpenRouter at `https://openrouter.ai/api/v1`, or a local compatible server. The application requires a non-empty key field even when that server does not authenticate requests; use a placeholder only for a server that explicitly ignores the key. Edge TTS requires network access and is not an offline synthesizer.

### 2. **TTS API**
VideoLingo provides multiple TTS integration methods. Here's a comparison (skip if only using translation without dubbing)

| TTS option | Provider | Usage |
|:---|:---|:---|
| Edge TTS (default) | Online service | No separate API key; network required |
| OpenAI-compatible TTS | [OpenLux](https://www.openlux.ai/register?aff=wKYu) or compatible provider | Preset voices; check endpoint and model availability |
| OpenRouter TTS | [OpenRouter](https://openrouter.ai/google/gemini-2.5-flash-tts) | Gemini 2.5 Flash TTS, Kore voice, separate key |
| Fish Audio | [Fish Audio](https://fish.audio) | Video voice cloning or fixed voices |
| SiliconFlow FishTTS | [SiliconFlow](https://cloud.siliconflow.cn/i/ttKDEsxE) | Preset, uploaded or dynamic reference voices |
| SiliconFlow CosyVoice2 | [SiliconFlow](https://cloud.siliconflow.cn/i/ttKDEsxE) | Reference-audio cloning or preset voice |
| GPT-SoVITS | Local | Current adapter supports Chinese and English; local inference required |
| F5-TTS | [302.ai](https://302.ai/) | Cloud voice cloning API |
| VoxCPM | [ModelBest](https://platform.modelbest.cn/console/docs/api/audio) | Default voice, reference audio or transcript-guided cloning |
| Custom TTS | Your implementation | Edit `core/tts_backend/custom_tts.py` |

Cloud providers determine quotas, prices, languages and voices. The list reflects the integrations in the current source code; an actual request requires an eligible account and valid key.

- For SiliconFlow FishTTS / CosyVoice2, get a key from [SiliconFlow](https://cloud.siliconflow.cn/i/ttKDEsxE), see the [SiliconFlow speech documentation](https://docs.siliconflow.cn/docs/userguide/capabilities/text-to-speech) for available models and billing;
- For OpenAI TTS, use [OpenLux](https://www.openlux.ai/register?aff=wKYu) with the same key as for the LLM. Another service with the speech endpoint of OpenAI works with `openai_tts.base_url` and `openai_tts.model` in `config.yaml`;
- For Fish Audio, get the key at [Fish Audio API Keys](https://fish.audio/app/developers/api-keys/). Charges and account credits depend on current provider terms;
- For F5-TTS, use [302.ai](https://302.ai/) and see its [API reference](https://doc.302.ai/api-243947256). It clones a voice from video reference audio;
- For ModelBest VoxCPM, set an API key in the sidebar. The model ID defaults to the verified `VoxCPM2` and remains editable for other models with the `speech_synthesis` capability. ModelBest does not currently expose a VoxCPM voice catalog, so the adapter uses the required `default` protocol value. Choose **Default Voice** for text-only synthesis, **Voice Clone** to send `ref_audio`, or **High-fidelity Clone** to additionally send `prompt_audio` and `prompt_text`. Clone modes let you upload one reference clip in the sidebar and use it for the whole video; High-fidelity Clone also reveals a field for the exact transcript of that clip. Without an upload, VideoLingo prefers the current clean clip. If it is unavailable, only a clean clip labelled with the same speaker can replace it. High-fidelity mode uses the chosen clip's own transcript. With no suitable reference, only that line uses the default voice.
> For a custom TTS adapter, edit `core/tts_backend/custom_tts.py`.

<details>
<summary>SiliconFlow FishTTS Tutorial</summary>

Currently supports 3 modes:

1. `preset`: Uses fixed voice, can preview on [Official Playground](https://cloud.siliconflow.cn/playground/text-to-speech/17885302608), default is `anna`.
2. `clone(stable)`: API mode `custom`; combines eligible reference segments from the task list, subject to text-length and duration limits, and uploads a reusable voice. This is not necessarily the first ten seconds of the video.
3. `clone(dynamic)`: API mode `dynamic`; uses the current sentence's reference clip. Voice consistency and quality depend on the reference and service, with no guaranteed improvement over custom mode.

</details>

<details>
<summary>How to choose OpenAI voices?</summary>

See the [OpenAI speech guide](https://developers.openai.com/api/docs/guides/text-to-speech#voice-options) for voices such as `alloy`, `echo` and `nova`. Modify `openai_tts.voice` in `config.yaml`. The current OpenLux/custom endpoint defaults to `gpt-4o-mini-tts`. OpenAI has scheduled this and its other legacy Speech API models for shutdown on **January 6, 2027** (see the [deprecation schedule](https://developers.openai.com/api/docs/deprecations)). Its replacement uses Realtime and cannot be passed directly to the current Speech API adapter. Confirm continued support with your relay or select another TTS provider, such as Fish Audio, Edge TTS or OpenRouter TTS.

</details>
<details>
<summary>How to choose Fish Audio voices?</summary>

Select the provider `Fish Audio` in the page. There are two modes:

- **Voice of the video (cloned)**: the default. VideoLingo selects about 15–30 seconds of suitable clean speech and, when speaker labels exist, uses clips of the same speaker. It falls back to the preset or default voice if no suitable reference is found. Reference audio and text are sent to Fish Audio. Clone only voices you are allowed to use.
- **Fixed voice**: the configuration includes [语彤 Yutong](https://fish.audio/m/74c6aba5cbf94a15bbdc547ffce5cb38/) and [浩然 Haoran](https://fish.audio/m/d675c275d1d44e57b4ef3840c5a23209/). Access depends on Fish Audio. For any other voice, select `Another voice of fish.audio`, find a voice that you like on [fish.audio](https://fish.audio), open it and paste the address of its page or its ID.

To have your favourite voices in the list, add them with a name and their ID to `fish_audio.voices` in `config.yaml`. The current default is `fish_audio.model: s2.1-pro`. See [Fish Audio’s synthesis documentation](https://docs.fish.audio/features/text-to-speech) for available models such as the newer `s3-pro`. The legacy `s1` is scheduled for retirement on December 31, 2026.

</details>

<details>
<summary>How to choose Edge TTS voices?</summary>

Edge TTS is the default and needs no API key. Run `edge-tts --list-voices` to list the voices, e.g. `zh-CN-XiaoxiaoNeural` or `en-US-JennyNeural`, and select one of the target language. Modify `edge_tts.voice` in `config.yaml` or in the sidebar.

</details>


<details>
<summary>GPT-SoVITS-v2 Tutorial</summary>

1. See the [official GPT-SoVITS repository](https://github.com/RVC-Boss/GPT-SoVITS) and [Yuque v2 guide](https://www.yuque.com/baicaigongchang1145haoyuangong/ib3g1e/dkxgpiy9zb96hob4#KTvnO).

2. Place `GPT-SoVITS-v2-xxx` and `VideoLingo` in the same directory. **Note they should be parallel folders.**

3. Choose one of the following ways to configure the model:

   a. Self-trained model:
   - After training, `tts_infer.yaml` under `GPT-SoVITS-v2-xxx\GPT_SoVITS\configs` will have your model path auto-filled. Copy and rename it to `your_preferred_english_character_name.yaml`
   - In the same directory as the `yaml` file, place reference audio named `your_preferred_english_character_name_reference_audio_text.wav` or `.mp3`, e.g. `Huanyuv2_Hello, this is a test audio.wav`
   - In VideoLingo's sidebar, set `GPT-SoVITS Character` to `your_preferred_english_character_name`.

   b. Use pre-trained model:
   - The historical example model is available at the [original download link](https://vip.123pan.cn/1817874751/8137723). Use only models you have permission to use, extract it and copy it into `GPT-SoVITS-v2-xxx`.
   - Set `GPT-SoVITS Character` to `Huanyuv2`.

   c. Use other trained models:
   - Place `xxx.ckpt` in `GPT_weights_v2` folder and `xxx.pth` in `SoVITS_weights_v2` folder.
   - Following method a, rename `tts_infer.yaml` and modify `t2s_weights_path` and `vits_weights_path` under `custom` to point to your models, e.g.:
  
      ```yaml
      # Example config for method b:
      t2s_weights_path: GPT_weights_v2/Huanyu_v2-e10.ckpt
      version: v2
      vits_weights_path: SoVITS_weights_v2/Huanyu_v2_e10_s150.pth
      ```
   - Following method a, place reference audio in the same directory as the `yaml` file, named `your_preferred_english_character_name_reference_audio_text.wav` or `.mp3`, e.g. `Huanyuv2_Hello, this is a test audio.wav`. The program will auto-detect and use it.
   - ⚠️ Warning: **Please use English for `character_name`** to avoid errors. `reference_audio_text` can be in Chinese. Currently in beta, may produce errors.


   ```
   # Expected directory structure:
   .
   ├── VideoLingo
   │   └── ...
   └── GPT-SoVITS-v2-xxx
       ├── GPT_SoVITS
       │   └── configs
       │       ├── tts_infer.yaml
       │       ├── your_preferred_english_character_name.yaml
       │       └── your_preferred_english_character_name_reference_audio_text.wav
       ├── GPT_weights_v2
       │   └── [your GPT model file]
       └── SoVITS_weights_v2
           └── [your SoVITS model file]
   ```
        
After configuration, select `Reference Audio Mode` in the sidebar (see Yuque docs for details). During dubbing, VideoLingo will automatically open GPT-SoVITS inference API port in the command line, which can be closed manually after completion. Note that stability depends on the base model chosen.</details>

## 🛠️ Quick Start

VideoLingo supports Windows, macOS (Apple Silicon / Intel), and Linux.

### Ask your local AI agent 🤖

If your AI agent can operate your computer, tell it:

> Install and launch GitHub's Huanshere/VideoLingo on my computer.

### Windows: double-click to install 🎉

1. Download **Source code (zip)** from the [latest Release](https://github.com/Huanshere/VideoLingo/releases/latest), extract it to your Desktop or another folder, and open the folder.
2. Double-click `OneKeyStart.bat` and keep the window open. On the first run, it automatically installs uv, Python 3.12, app dependencies, and FFmpeg. An internet connection is required.
3. After installation, VideoLingo opens automatically in your browser. Enter your API URL, key, and model in the sidebar to start using it.

If you use an NVIDIA GPU, install a compatible driver first; see [GPU runtime](#gpu-runtime).

### Install from source (Windows, macOS, Linux)

```bash
git clone https://github.com/Huanshere/VideoLingo.git && cd VideoLingo
uv run start.py
```

To start it later, run `uv run start.py` again from the VideoLingo folder. Apple Silicon uses MLX; Intel Macs use CPU recognition. By default, Intel Mac dubbing uses the new voice without the original background sound.

Before installing, it tests the latency and download speed of the official sources and of mirrors in mainland China (eight PyPI mirrors and two PyTorch mirrors) and recommends one; press Enter to accept. The choice is remembered in VideoLingo's cache for 90 days while that source answers, and does not change your pip configuration. If you have already configured an index for pip, it is kept. `setup_env.py` and `installer.py` use the official sources by default when run directly; choose with `--network auto` (take the faster ones), `ask`, `mirror` or `direct`. Setup messages follow the language of your system.

After startup, use the sidebar to select the display language, set the LLM endpoint, key and model, then choose recognition and target languages and optional TTS. Download or upload a video in the main interface, generate subtitles, then generate dubbing if needed.

<a id="asr-runtime"></a>
### Speech recognition (Qwen3-ASR + ForcedAligner)

Local recognition transcribes with **Qwen3-ASR** and then produces word timestamps with **Qwen3-ForcedAligner-0.6B**. With vocal separation enabled, transcription uses the original audio and alignment uses the separated vocals.

- **Model size**: `whisper.qwen_model` in `config.yaml` (not in the sidebar). `1.7b` (default) is more accurate; `0.6b` is faster and uses less memory. For English-only noncommercial use, `oruk-fourier-2b` selects [Oruk Fourier 2B](https://huggingface.co/oruk/oruk-fourier-2b) ([CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)) via `audiocpp` or native `transformers >= 5.21` (not `mlx` or the default `qwen-asr 0.0.6` environment). The aligner is always ForcedAligner-0.6B.
- **Engine**: `whisper.qwen_engine: auto` selects it automatically; you normally do not need to change it. `audiocpp` is an optional engine that uses a running audio.cpp server, see [below](#audiocpp-engine).

| Platform | Engine | Models | Notes |
|:---------|:-------|:-------|:------|
| Apple Silicon Mac | MLX (mlx-audio) | `mlx-community/Qwen3-ASR-{1.7B,0.6B}-8bit`, `mlx-community/Qwen3-ForcedAligner-0.6B-8bit` | Requires **macOS 14 or newer** (mlx only ships macOS ≥14 arm64 wheels) |
| Windows / Linux + NVIDIA | Official qwen-asr (transformers) | `Qwen/Qwen3-ASR-{1.7B,0.6B}`, `Qwen/Qwen3-ForcedAligner-0.6B` | `cuda:0`, bf16 when the GPU supports it, otherwise fp16 |
| Windows / Linux without NVIDIA | Same | Same | CPU fp32 works but is **slow**; prefer 0.6B or the ElevenLabs runtime |
| Intel Mac | Official qwen-asr (transformers) | `Qwen/Qwen3-ASR-{1.7B,0.6B}`, `Qwen/Qwen3-ForcedAligner-0.6B` | CPU fp32 with PyTorch 2.2.2 installed automatically; recognition is slow, so prefer 0.6B. Optional vocal separation is not installed automatically |

- On Apple Silicon the default requirements install mlx-audio, not qwen-asr; using `qwen_engine: transformers` there needs a separate environment. Below macOS 14 the installer stops with an error. If an older environment has WhisperX, rerunning `installer.py` first uninstalls the WhisperX stack (whisperx, torchcodec, faster-whisper, ctranslate2, pyannote-*), which conflicts with the MLX dependencies.
- **Model downloads**: models are downloaded from Hugging Face on first use (several GB for 1.7B plus the aligner). Set `HF_ENDPOINT` to use a mirror. If `_model_cache/<last part of the repo id>/config.json` exists (for example `_model_cache/Qwen3-ASR-1.7B`), that local copy is used.
- **Languages**: every recognition language in the sidebar is supported (Qwen3-ASR supports 30 languages). With `Auto`, each window of about 3 minutes is first probed with up to three 20 s clips, the clips vote on the language, and the window is then transcribed with that language forced (recognition takes about a third longer); for mixed speech the first language reported is treated as primary. If `Auto` detects a language outside the sidebar list (e.g. Korean, Vietnamese, Thai), sentence splitting picks a spaced or unspaced joiner automatically and uses the matching spaCy pipeline, or punctuation-only splitting when spaCy has none.
- **Degenerate output**: if a window's transcript is one phrase looping, or much shorter than what its probe clips heard, it is retried in 60 s windows; if it is still degenerate, recognition stops with an error asking you to set the language, instead of passing a broken transcript on. With a manually selected language, a window whose transcript is unusually sparse (under 2 letters/digits per second) is checked against a few auto-language probe clips; if they heard far more it fails, and if the probes heard a different language it fails right away with a hint that the selected language may not match the audio (use auto or switch the model size), instead of passing a retry in another language downstream. A transcript whose writing system clearly does not fit the selected language (e.g. Korean text with English or Chinese selected, Japanese with almost no kana) fails the same way; that check reads the text only, adds no recognition time and runs after each window, so it stops at the first mismatching window. Silence and music never trigger this.
- **Known limitation**: choosing the wrong language among languages written in Latin letters (e.g. Spanish selected for an English video) cannot be detected. The model may **translate** some windows into the selected language instead of transcribing what was said, leaving part original and part translation. Prefer `Auto`, or double-check the recognition language before processing.
- The transcription cache distinguishes backend, model size and engine; changing any of them re-runs recognition.
- **WhisperX (optional)**: the first install asks whether to add it. To add or update it later, close VideoLingo and run `uv run start.py --whisperx`. Pick it under Local ASR Backend, where you can also choose its model. Windows and Linux only; see [WhisperX (optional)](whisperx-manual.en-US.md).
- The official `qwenllm/qwen3-asr` Docker image can host a standalone Qwen3-ASR service, but VideoLingo does not call it directly.

<a id="audiocpp-engine"></a>
#### Optional audio.cpp engine

[audio.cpp](https://github.com/0xShug0/audio.cpp) runs the same Qwen3-ASR and Qwen3-ForcedAligner models as GGUF files in a native server, without PyTorch. With `whisper.qwen_engine: audiocpp`, VideoLingo sends each window to that server and keeps everything else of the Qwen path: windows, language probes, degenerate-output checks, alignment on the vocal track and punctuation mapping. It is never selected by `auto`, and the installer does not install audio.cpp or its models.

1. Download a build for your platform from the [audio.cpp releases](https://github.com/0xShug0/audio.cpp/releases) (for an NVIDIA GPU, a CUDA build plus its matching `cudart` package), and the GGUF files `Qwen3-ASR-1.7B-GGUF/qwen3-asr-1.7b-q8_0.gguf` (or 0.6B) and `Qwen3-ForcedAligner-0.6B-GGUF/qwen3-forced-aligner-0.6b-q8_0.gguf` from [audio-cpp/audio.cpp-gguf](https://huggingface.co/audio-cpp/audio.cpp-gguf).
2. Start `audiocpp_server --config server.json` with these model ids, which VideoLingo uses as the request `model`:

```json
{
  "host": "127.0.0.1", "port": 8080, "backend": "cuda", "lazy_load": true, "max_loaded_models": 0,
  "models": [
    {"id": "Qwen3-ASR-1.7B", "family": "qwen3_asr", "path": "/path/to/qwen3-asr-1.7b-q8_0.gguf", "task": "asr", "mode": "offline"},
    {"id": "Qwen3-ForcedAligner-0.6B", "family": "qwen3_forced_aligner", "path": "/path/to/qwen3-forced-aligner-0.6b-q8_0.gguf", "task": "align", "mode": "offline"}
  ]
}
```

3. In `config.yaml`, set `whisper.qwen_engine: audiocpp`, and `whisper.audiocpp_url` if the server is not at `http://127.0.0.1:8080`. `whisper.qwen_model` picks the `Qwen3-ASR-1.7B`, `Qwen3-ASR-0.6B`, or `Oruk-Fourier-2B` id.

For optional English-only noncommercial transcription with [Oruk Fourier 2B](https://huggingface.co/oruk/oruk-fourier-2b) ([CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)), install the pinned native checkpoint directly from Hugging Face via audio.cpp's model manager (`python3 tools/model_manager_v2.py install oruk_fourier_2b_safetensors --models-root models`), add `{"id": "Oruk-Fourier-2B", "family": "qwen3_asr", "path": "/path/to/models/Oruk-Fourier-2B", "task": "asr", "mode": "offline"}` alongside `Qwen3-ForcedAligner-0.6B` in `server.json`, and set `whisper.qwen_model: oruk-fourier-2b`, `whisper.qwen_engine: audiocpp`, and `whisper.language: en`. Alternatively, in a separate environment with `transformers >= 5.21` and `torch` (note that VideoLingo's default Windows/Linux install pins `qwen-asr 0.0.6` with `transformers < 5`, and `mlx` is not supported for this checkpoint), set `whisper.qwen_model: oruk-fourier-2b` and `whisper.qwen_engine: transformers` to load `oruk/oruk-fourier-2b` and `Qwen/Qwen3-ForcedAligner-0.6B-hf` directly from Hugging Face.

Windows are at most 90 s with this engine, because the audio.cpp forced aligner rejects clips of about 115 s or more. Audio is sent to the server as 16 kHz WAV over HTTP. The transcription cache keeps audio.cpp results apart from the other engines, but does not track which GGUF files or audio.cpp version the server uses: after changing them, delete `.cache/asr` to transcribe again.

#### Optional ElevenLabs Scribe v3

Choose **ASR Runtime → ElevenLabs** and enter an ElevenLabs API key. The current adapter uses `scribe_v3` to request word timestamps and speaker labels from the [Speech to Text API](https://elevenlabs.io/docs/api-reference/speech-to-text/convert). Audio is sent to ElevenLabs and may incur charges. [Scribe v1 has been retired](https://elevenlabs.io/docs/changelog/2026/6/8); upgrade older versions of VideoLingo before selecting this provider. If the latest release does not yet include the fix, install the source from the main branch.

#### Optional MAI-Transcribe-2 (Azure Speech or OpenRouter)

Choose **ASR Runtime → MAI-Transcribe-2** in the sidebar, then select **Azure Speech** or **OpenRouter** as the MAI provider. Azure uses `whisper.mai_api_key` and `whisper.mai_region` (a region such as `eastus`, a resource endpoint, or blank for detection). OpenRouter uses its own key field, `whisper.mai_openrouter_api_key`; no Azure region is needed. Existing configurations without `whisper.mai_provider` continue to use Azure. The default ASR runtime remains local Qwen3-ASR.

Azure MAI uses the fast transcription API; OpenRouter uses its [dedicated audio transcription API](https://openrouter.ai/docs/guides/overview/multimodal/stt) with model `microsoft/mai-transcribe-2`. Both request clean text and word timestamps. OpenRouter uploads are split into roughly two-minute clips to fit its processing timeout. Audio is sent to the selected cloud provider and may incur charges. Check [Microsoft’s MAI-Transcribe documentation](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-transcribe) for the current Azure availability and supported regions. See [OpenRouter’s model page](https://openrouter.ai/microsoft/mai-transcribe-2) for provider pricing and availability. Provider and API version distinguish cached transcripts; credentials and resource region are excluded from cache identity. The [contributor's evaluation in #618](https://github.com/Huanshere/VideoLingo/pull/618) compared MAI with WhisperX, not the current Qwen3-ASR default.

### LLM usage limits

These settings are only in `config.yaml`:

- `api.max_total_tokens`: stops the task with an error once the current video has used this many tokens. `0` (default) means unlimited. Requests already running still finish, so the total can end slightly above the limit. Finished replies are cached: raise the limit and run again to continue. Usage per step is in `output/gpt_log/usage.json`. The limit has no effect if the provider does not report token usage.
- `api.thinking`: `disabled` (default) or `enabled`, sent only to the official DeepSeek API, where V4 thinks by default and uses more tokens.
- `whisper.max_repetition_cycles`: stops before the LLM steps when a word or phrase of up to 4 words repeats this many times in a row. `0` (default) turns it off, because laughter or chants can also repeat.

<a id="storage"></a>
### Where files are stored

| What | Location | Shared with other tools |
|:-----|:---------|:------------------------|
| Python environment | `.venv` in the project folder by default, or `~/.venvs/videolingo` with `--shared` | No. WhisperX, if used, must be installed into this environment |
| Recognition models (Qwen, WhisperX, aligners) | Hugging Face cache: `~/.cache/huggingface/hub`, or `$HF_HOME/hub` when `HF_HOME` is set | Yes. Every Hugging Face tool reads the same cache |
| Pre-placed models | `model_dir` in `config.yaml` (default `_model_cache`), checked before the cache. Qwen uses `_model_cache/<last part of the repo id>` (for example `_model_cache/Qwen3-ASR-1.7B`). WhisperX uses `_model_cache/<model name>` (for example `_model_cache/large-v3`; with recognition language `zh`, `_model_cache/Belle-whisper-large-v3-zh-punct-fasterwhisper`) | Only by copying |
| FFmpeg and ffprobe | Downloaded once per computer into the user cache folder (`%LOCALAPPDATA%\VideoLingo\ffmpeg`, `~/.cache/VideoLingo/ffmpeg` or `~/Library/Caches/VideoLingo/ffmpeg`), or the folder in `VIDEOLINGO_FFMPEG_DIR` | Yes |

The installer does not set environment variables.

To reuse what is already on your computer, set these as user environment variables before starting VideoLingo:

- `HF_HOME`: the cache folder of another tool that already downloaded the models (for example a standalone WhisperX), so they are not downloaded again.
- `VIDEOLINGO_FFMPEG_DIR`: a folder that contains both `ffmpeg` and `ffprobe`. The build is checked for the filters and encoders VideoLingo needs.

`uv run start.py --check` lists the models found in the cache, the local model folder and the FFmpeg in use.

<a id="gpu-runtime"></a>
### GPU runtime

- Install a driver compatible with your NVIDIA GPU. `nvidia-smi` reports the driver's CUDA capability, not an installed Toolkit version.
- On hosts, the installer selects PyTorch `cu128` for a reported capability >=12.8, otherwise `cu126` when NVIDIA is detected. An unreadable capability falls back to cu126, which is not a guarantee of compatibility with an old driver. Without NVIDIA it selects CPU packages. Compatible existing packages may be reused.
- The default Qwen3-ASR runs on PyTorch and uses the CUDA runtime bundled with the PyTorch wheels; no separate cuBLAS/cuDNN installation is needed. WhisperX needs CUDA 12 cuBLAS and cuDNN 9; see [WhisperX (optional)](whisperx-manual.en-US.md#cuda-runtime).

The installer selects Python wheels; it does not install a system CUDA Toolkit. Newer CUDA 13-capable drivers do not require CUDA 13 Python packages for this project.

## HTTP API

The local HTTP API replaces Excel batch mode and shares the Streamlit pipeline. See the [API guide](https://github.com/Huanshere/VideoLingo/blob/main/docs/api.md).

## 🚨 Common Errors & Pitfalls

1. **'All array must be of the same length' or 'Key Error' during translation**: 
   - Reason 1: Weaker models have poor JSON format compliance causing response parsing errors.
   - Reason 2: LLM may refuse to translate sensitive content.
    Inspect `resp_content`, `resp` and `message` in `output/gpt_log/error.json`. Failed validation is logged separately from successful response caches. Diagnose the failing stage before clearing its cached results.

2. **'Retry Failed', 'SSL', 'Connection', 'Timeout'**: Usually network issues. Solution: Users in mainland China please switch network nodes and retry.

3. **`Qwen ASR engine '...' needs the 'qwen-asr' package`** (or `mlx-audio`): the recognition package is missing. Close VideoLingo, then start it again to repair: double-click `OneKeyStart.bat` on Windows, or run `uv run start.py` for a source installation. On Apple Silicon, if you set `qwen_engine: transformers` manually, change it back to `auto`.

4. **`Qwen3-ASR could not detect the language`** or **`... is still degenerate after retrying`**: `Auto` could not determine the language, or the transcript degenerated (a looping phrase, far too little text). Select the recognition language explicitly in the sidebar and retry, or try the other model size.

5. **CUDA out of memory**: set `whisper.qwen_model` to `0.6b` in `config.yaml`, or close other programs using the GPU.

6. **mlx cannot be resolved / no matching distribution on macOS**: mlx only ships wheels for Apple Silicon on macOS 14 or newer. Upgrade macOS first.

7. **WhisperX errors** (`cublas64_12.dll not found`, segfaults, `Weights only load failed`, TorchCodec, etc.): these only occur with the WhisperX backend selected; see [WhisperX (optional)](whisperx-manual.en-US.md#common-errors).

8. **spaCy model missing**: VideoLingo normally downloads the model when it is first needed. Check your internet connection, then retry the step.

9. **Torch package versions disagree**: Close VideoLingo, then start it again to repair: double-click `OneKeyStart.bat` on Windows, or run `uv run start.py` for a source installation. Intel Macs use Torch/torchaudio 2.2.2 with torchvision 0.17.2; other platforms use 2.8.0 with 0.23.0. Keep the three packages matched. Demucs is not installed automatically on Intel Macs.

### OpenRouter speech preset

For optional OpenRouter TTS, choose **OpenRouter** in the TTS settings and enter an OpenRouter API key. This sends the text to OpenRouter and may incur charges. According to the [OpenRouter TTS documentation](https://openrouter.ai/docs/guides/overview/multimodal/tts), WAV is supported for Gemini TTS. The preset uses `google/gemini-2.5-flash-tts`, the `Kore` voice and WAV output at `https://openrouter.ai/api/v1/audio/speech`. The model is listed on [OpenRouter’s model page](https://openrouter.ai/google/gemini-2.5-flash-tts). Availability and pricing depend on OpenRouter and account access; this integration has not been verified with a live synthesis request.

For manual configuration, set `tts_method: openai_tts`, `openai_tts.provider: openrouter`, and `openai_tts.openrouter_api_key`. The OpenRouter key is separate from `openai_tts.api_key`; `base_url`, `model`, and `voice` are legacy OpenLux/custom settings and do not override this preset. Only Kore is supported. To return to OpenLux, select it in the UI or set `provider: openlux`. An OpenRouter URL in the legacy `base_url` is rejected to prevent sending the legacy key to OpenRouter.
