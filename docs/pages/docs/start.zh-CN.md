# 🚀 开始使用

## 📋 API 配置指南
VideoLingo 使用大模型进行翻译，TTS 仅在配音时需要。服务商和模型由用户自行选择。

### 1. **大模型的 API_KEY**：

在侧栏设置 API 地址、密钥和模型。客户端使用兼容 OpenAI 的 Chat Completions，
多个步骤需要结构化 JSON。选择接口实际支持的模型，参数量本身不能证明翻译质量
或 JSON 可靠性。仅在服务支持时开启 JSON 模式。

推荐使用 [OpenLux](https://www.openlux.ai/register?aff=wKYu) 中转，API 地址填 `https://api.openlux.ai/v1`。以下三个模型仍在 OpenLux 的公开目录中，表中为 2026-12-30 查询的示例分组低上下文档价格（美元 / 百万 token）。实际价格取决于令牌分组、上下文长度和服务商调整。

| 建议 | 模型 ID（实时价格） | 示例分组 | 输入 | 输出 |
|:---|:---|:---|---:|---:|
| 默认，低成本 | [`gpt-6-luna`](https://www.openlux.ai/pricing/model/gpt-6-luna) | Azure-Gpt-4 | $0.044 | $0.22 |
| 可选的更高规格模型 | [`gpt-6-sol`](https://www.openlux.ai/pricing/model/gpt-6-sol) | Codex-Gpt-1 | $0.0735 | $0.3677 |
| 可选的 Claude 模型 | [`claude-opus-5-5`](https://www.openlux.ai/pricing/model/claude-opus-5-5) | Claude-Code-1 | $0.7059 | $3.529 |

也可以使用其他兼容服务，例如 OpenRouter，地址填 `https://openrouter.ai/api/v1`，或使用本地兼容服务。即使服务不验证凭据，应用仍要求密钥字段非空，只有在服务明确忽略密钥时才使用占位值。Edge TTS 需要联网，不是离线语音合成。

### 2. **TTS 的 API**
VideoLingo提供了多种 tts 接入方式，以下是对比（如不使用配音可跳过）

| TTS 方案 | 提供商 | 使用方式 |
|:---|:---|:---|
| Edge TTS（默认） | 在线服务 | 无需单独 API 密钥，需要联网 |
| OpenAI 兼容 TTS | [OpenLux](https://www.openlux.ai/register?aff=wKYu) 或兼容服务 | 固定音色，需确定接口和模型可用 |
| OpenRouter TTS | [OpenRouter](https://openrouter.ai/google/gemini-2.5-flash-tts) | Gemini 2.5 Flash TTS，Kore 音色，需单独密钥 |
| Fish Audio | [Fish Audio](https://fish.audio) | 视频音色克隆或固定音色 |
| SiliconFlow FishTTS | [硅基流动](https://cloud.siliconflow.cn/i/ttKDEsxE) | 预设、上传或动态参考声音 |
| SiliconFlow CosyVoice2 | [硅基流动](https://cloud.siliconflow.cn/i/ttKDEsxE) | 参考音频克隆或预设音色 |
| GPT-SoVITS | 本地 | 当前适配器支持中文、英文，需本地推理环境 |
| F5-TTS | [302.ai](https://302.ai/) | 当前适配器使用云端语音克隆 API |
| VoxCPM | [ModelBest](https://platform.modelbest.cn/console/docs/api/audio) | 默认音色、参考音频或逐字稿引导的克隆 |
| 自定义 TTS | 自行集成 | 修改 `core/tts_backend/custom_tts.py` |

云服务的配额、价格、语言和音色由服务商决定。下述适配器列表反映当前开源代码的接入情况，实际调用需使用有效的账号与密钥。

- SiliconFlow FishTTS / CosyVoice2 请在 [硅基流动](https://cloud.siliconflow.cn/i/ttKDEsxE) 获取 key，具体费用与模型支持见[硅基流动语音合成文档](https://docs.siliconflow.cn/docs/userguide/capabilities/text-to-speech)；
- OpenAI TTS 使用 [OpenLux](https://www.openlux.ai/register?aff=wKYu)，和 LLM 用同一个 key 即可。其他兼容 OpenAI 语音接口的服务，可以在 `config.yaml` 里修改 `openai_tts.base_url` 和 `openai_tts.model`；
- Fish Audio 请在 [Fish Audio API Keys](https://fish.audio/app/developers/api-keys/) 获取 key，按服务商当前的计费和账户额度使用；
- F5-TTS 可通过 [302.ai](https://302.ai/) 获取 API Key，参见[接口文档](https://doc.302.ai/api-243947256)。它使用视频中的参考音频克隆声音；
- ModelBest VoxCPM 需要在侧栏填写 API Key。模型 ID 默认使用已验证的 `VoxCPM2`，也可手动修改为账号下其他具备 `speech_synthesis` 能力的模型。平台目前没有暴露 VoxCPM 音色列表，适配器固定使用协议要求的 `default`。可选择 **默认音色**（只发送文本）、**音色克隆**（发送 `ref_audio`，不要求逐字稿）或 **高保真克隆**（额外发送 `prompt_audio` 与 `prompt_text`）。音色克隆模式支持在侧栏上传一段参考音频并用于整段视频；高保真模式还会显示与该音频逐字对应的原文输入框。未上传时，优先使用当前句的干净原声。如果这段录音不可用，只在有说话人标签时尝试同一人的其他干净片段，高保真模式同时使用该片段的原文。仍无合适参考时，仅该句使用默认音色。
> 自定义 TTS 适配器位于 `core/tts_backend/custom_tts.py`。

<details>
<summary>SiliconFlow FishTTS 使用教程</summary>

目前支持 3 种模式：

1. `preset`: 使用固定音色，可以在 [官网Playground](https://cloud.siliconflow.cn/playground/text-to-speech/17885302608) 试听，默认 `anna`。
2. `clone(stable)`：API 模式 `custom`，按文本长度和时长限制，从任务列表选择合适的参考片段合并并上传为可复用音色，不一定是视频最初十秒。
3. `clone(dynamic)`：API 模式 `dynamic`，使用当前句子的参考片段。音色一致性和质量取决于参考音频及服务，不保证比 custom 模式更好。

</details>

<details>
<summary>OpenAI 声音怎么选？</summary>

声音列表可以参考 [OpenAI 语音文档](https://developers.openai.com/api/docs/guides/text-to-speech#voice-options)，如 `alloy`、`echo`、`nova`。在 `config.yaml` 修改 `openai_tts.voice`。当前 OpenLux/自定义接口默认模型为 `gpt-4o-mini-tts`。OpenAI 官方将于 **2027-01-06** 下线该模型及旧版 Speech API 模型（见[弃用公告](https://developers.openai.com/api/docs/deprecations)）。官方替代模型使用 Realtime API，无法直接填到现有 Speech API 字段中。请确认中转服务的后续兼容性，或选用 Fish Audio、Edge TTS、OpenRouter TTS 等其他配音方式。

</details>
<details>
<summary>Fish Audio 声音怎么选？</summary>

在页面里选择服务商 `Fish Audio`，有两种模式：

- **视频里的声音（克隆）**：默认模式。从可用的干净人声片段选择约 15–30 秒参考音频，存在说话人标签时优先使用相同说话人的片段；缺少合适参考时回退到预设或默认音色。参考音频和文本会发送给 Fish Audio。请只克隆你有权使用的声音。
- **固定音色**：配置内预置了两个音色，[语彤](https://fish.audio/m/74c6aba5cbf94a15bbdc547ffce5cb38/) 和 [浩然](https://fish.audio/m/d675c275d1d44e57b4ef3840c5a23209/)，具体使用权限以 Fish Audio 为准。想用其他音色时，选择 `fish.audio 上的其他音色`，在 [fish.audio](https://fish.audio) 找到喜欢的音色并打开，把页面网址或 ID 粘贴进来即可。

想把喜欢的音色放进列表，在 `config.yaml` 的 `fish_audio.voices` 里添加名字和 ID。模型通过 `fish_audio.model` 设置，代码当前默认 `s2.1-pro`。可参考 [Fish Audio 模型与语音合成说明](https://docs.fish.audio/features/text-to-speech) 选择账户支持的模型，如更新的 `s3-pro`；旧 `s1` 已安排于 2026-12-31 退役。

</details>

<details>
<summary>Edge TTS 声音怎么选？</summary>

Edge TTS 是默认的配音方式，不需要 API 密钥。运行 `edge-tts --list-voices` 可以列出所有声音，例如 `zh-CN-XiaoxiaoNeural`、`en-US-JennyNeural`，请选择目标语言的声音，在 `config.yaml` 的 `edge_tts.voice` 或侧栏中修改。

</details>


<details>
<summary>GPT-SoVITS-v2 使用教程</summary>

1. 前往 [GPT-SoVITS 官方仓库](https://github.com/RVC-Boss/GPT-SoVITS) 和 [语雀 v2 文档](https://www.yuque.com/baicaigongchang1145haoyuangong/ib3g1e/dkxgpiy9zb96hob4#KTvnO) 查看配置要求并下载整合包。

2. 将 `GPT-SoVITS-v2-xxx` 与 `VideoLingo` 放在同一个目录下。**注意是两文件夹并列。**

3. 选择以下任一方式配置模型：

   a. 自训练模型：
   - 训练好模型后， `GPT-SoVITS-v2-xxx\GPT_SoVITS\configs` 下的 `tts_infer.yaml` 已自动填写好你的模型地址，将其复制并重命名为 `你喜欢的英文角色名.yaml`
   - 在和 `yaml` 文件同个目录下，放入后续使用的参考音，命名为 `你喜欢的英文角色名_参考音频的文字内容.wav` 或 `.mp3`，例如 `Huanyuv2_你好，这是一条测试音频.wav`
   - 在 VideoLingo 网页的侧边栏中，将 `GPT-SoVITS 角色` 配置为 `你喜欢的英文角色名`。

   b. 使用预训练模型：
   - 历史示例模型仍可从 [原下载链接](https://vip.123pan.cn/1817874751/8137723) 获取；仅使用有授权的模型，解压后覆盖到 `GPT-SoVITS-v2-xxx`。
   - 在 `GPT-SoVITS 角色` 配置为 `Huanyuv2`。

   c. 使用其他训练好的模型：
   - 将 `xxx.ckpt` 模型文件放在 `GPT_weights_v2` 文件夹下，将 `xxx.pth` 模型文件放在 `SoVITS_weights_v2` 文件夹下。
   - 参考方法 a，重命名 `tts_infer.yaml` 文件，并修改文件中的 `custom` 部分的 `t2s_weights_path` 和 `vits_weights_path` 指向你的模型，例如：
  
      ```yaml
      # 示例 法 b 的配置：
      t2s_weights_path: GPT_weights_v2/Huanyu_v2-e10.ckpt
      version: v2
      vits_weights_path: SoVITS_weights_v2/Huanyu_v2_e10_s150.pth
      ```
   - 参考方法 a，在和 `yaml` 文件同个目录下，放入后续使用的参考音频，命名为 `你喜欢的英文角色名_参考音频的文字内容.wav` 或 `.mp3`，例如 `Huanyuv2_你好，这是一条测试音频.wav`，程序会自动识别并使用。
   - ⚠️ 警告：**请使用英文命名 `角色名`** ，否则会出现错误。 `参考音频的文字内容` 可以使用中文。目前仍处于测试版，可能产生报错。


   ```
   # 期望的目录结构：
   .
   ├── VideoLingo
   │   └── ...
   └── GPT-SoVITS-v2-xxx
       ├── GPT_SoVITS
       │   └── configs
       │       ├── tts_infer.yaml
       │       ├── 你喜欢的英文角色名.yaml
       │       └── 你喜欢的英文角色名_参考音频的文字内容.wav
       ├── GPT_weights_v2
       │   └── [你的GPT模型文件]
       └── SoVITS_weights_v2
           └── [你的SoVITS模型文件]
   ```
        
配置完成后，注意在网页侧边栏选择 `参考音频模式`（具体原理可以参考语雀文档），VideoLingo 在配音步骤时会自动在弹出的命令行中打开 GPT-SoVITS 的推理 API 端口，配音完成后可手动关闭。注意，此方法的稳定性取决于选择的底模。</details>

## 🛠️ 快速上手

VideoLingo 支持 Windows、macOS（Apple Silicon / Intel）和 Linux。

### 让本地 AI Agent 帮你安装 🤖

如果你的 AI Agent 可以操作这台电脑，直接告诉它：

> `帮我安装 GitHub 上的 Huanshere/VideoLingo，并启动它。`

### Windows：双击安装 🎉

1. 从[最新版本页面](https://github.com/Huanshere/VideoLingo/releases/latest)下载 **Source code (zip)**，解压到桌面等方便找到的位置，并打开文件夹。
2. 双击 `OneKeyStart.bat`，保持窗口打开。首次运行会自动安装 uv、Python 3.12、应用依赖和 FFmpeg，需要联网。
3. 安装完成后，VideoLingo 会自动在浏览器中打开。在侧栏填写 API 地址、密钥和模型，就可以开始使用了。

如果使用 NVIDIA 显卡，先安装兼容的驱动，详见[显卡运行环境](#gpu-runtime)。

### 从源码安装（Windows、macOS、Linux）

```bash
git clone https://github.com/Huanshere/VideoLingo.git && cd VideoLingo
uv run start.py
```

以后在 VideoLingo 文件夹中运行 `uv run start.py` 即可启动。Apple Silicon 自动使用 MLX，Intel Mac 使用 CPU 识别。Intel Mac 默认配音只保留新生成的语音，不保留原视频的背景音。

安装前会测试官方源和国内镜像（8 个 PyPI 镜像、2 个 PyTorch 镜像）的延迟和下载速度，给出推荐，按回车即采用。所选源可用时会在 VideoLingo 缓存中记住 90 天，不会修改 pip 的配置；如果你已经给 pip 配置了下载源，则保持不变。直接运行 `setup_env.py` 或 `installer.py` 时默认使用官方源，可用 `--network auto`（自动选较快的）、`ask`、`mirror` 或 `direct` 指定。安装过程的提示跟随系统语言。

启动后，侧栏先选择显示语言、填写 LLM 的 API 地址、密钥和模型，再选择识别语言、目标语言和可选配音方式。主界面下载或上传视频，生成字幕后再按需生成配音。

<a id="asr-runtime"></a>
### 语音识别（Qwen3-ASR + ForcedAligner）

本地识别默认使用 **Qwen3-ASR** 转写，再用 **Qwen3-ForcedAligner-0.6B** 生成词级时间轴。开启人声分离时，转写用原始音频，对齐用分离出的人声。

- **模型大小**：`config.yaml` 的 `whisper.qwen_model`（侧栏不提供）。`1.7b`（默认）更准确；`0.6b` 更快、更省显存。对于纯英语非商业用途，可选 `oruk-fourier-2b` 使用 [Oruk Fourier 2B](https://huggingface.co/oruk/oruk-fourier-2b)（[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)），支持 `audiocpp` 或原生 `transformers >= 5.21`（不支持 `mlx` 或默认的 `qwen-asr 0.0.6` 环境）。对齐模型固定为 ForcedAligner-0.6B。
- **推理引擎**：`whisper.qwen_engine: auto` 时自动选择，一般不需要改。`audiocpp` 是可选引擎，需要先运行 audio.cpp 服务端，见[下文](#audiocpp-engine)。

| 平台 | 引擎 | 模型 | 说明 |
|:-----|:-----|:-----|:-----|
| Apple Silicon Mac | MLX（mlx-audio） | `mlx-community/Qwen3-ASR-{1.7B,0.6B}-8bit`、`mlx-community/Qwen3-ForcedAligner-0.6B-8bit` | 需要 **macOS 14 或更高**（mlx 只提供 macOS ≥14 的 arm64 包） |
| Windows / Linux + NVIDIA | 官方 qwen-asr（transformers） | `Qwen/Qwen3-ASR-{1.7B,0.6B}`、`Qwen/Qwen3-ForcedAligner-0.6B` | `cuda:0`，显卡支持 bf16 时用 bf16，否则 fp16 |
| Windows / Linux 无 NVIDIA | 同上 | 同上 | CPU fp32，可以运行但**很慢**，建议选 0.6B 或改用 ElevenLabs |
| Intel Mac | 官方 qwen-asr（transformers） | `Qwen/Qwen3-ASR-{1.7B,0.6B}`、`Qwen/Qwen3-ForcedAligner-0.6B` | CPU fp32，自动安装 PyTorch 2.2.2；识别较慢，建议选 0.6B。可选的人声分离暂不自动安装 |

- 在 Apple Silicon 上，默认依赖只安装 mlx-audio，不安装 qwen-asr；要用 `qwen_engine: transformers` 需要另建环境。macOS 低于 14 时安装器会直接报错退出。旧环境里如果装过 WhisperX，重跑 `installer.py` 时会先卸载WhisperX 整套依赖（whisperx、torchcodec、faster-whisper、ctranslate2、pyannote-*），它们与 MLX 依赖冲突。
- **模型下载**：首次识别时从 Hugging Face 下载，1.7B 加对齐模型共数 GB。可用 `HF_ENDPOINT` 指定镜像。如果 `_model_cache/<仓库名末段>/config.json` 存在（例如 `_model_cache/Qwen3-ASR-1.7B`），会直接使用这份本地模型。
- **语言**：侧栏「识别语言」中的语言都受支持（Qwen3-ASR 共支持 30 种语言）。选 `Auto` 时，每个约 3 分钟的窗口先取最多 3 段 20 秒的片段检测语言并投票，再以投票结果强制该语言转写整窗（识别时间约增加三分之一）；中英混说时以第一语言为准。Auto 检测出侧栏以外的语言（如韩语、越南语、泰语）时，后续断句会自动选用空格或无空格拼接，并使用对应的 spaCy 模型（没有时按标点断句）。
- **异常输出检测**：如果某个窗口的结果是同一短语循环重复，或明显少于检测片段听到的内容，会先切成 60 秒的小窗重试；仍然异常时直接报错，提示明确选择识别语言，而不会把残缺的结果交给后续步骤。手动指定语言时，如果某个窗口的文字异常稀少（每秒不到 2 个字母/数字），会额外用 auto 检测几段片段；片段听到的内容远多于转写结果时同样会报错；如果检测片段听出的是另一种语言，会直接报错提示「所选识别语言可能与音频不符，请改用 auto 或切换模型大小」，不会把换了语言的重试结果交给后续步骤。转写文字的书写系统与所选语言明显不符时（例如选了英文或中文却输出韩文，选了日文却几乎没有假名）也会报同样的错误，这个检查只看文字，不增加识别时间，每个窗口转写完就会检查，第一个窗口不符就会停止。静音和纯音乐不会触发报错。
- **已知限制**：同为拉丁字母的语言之间选错（例如英文视频选了西班牙语）无法自动检测。模型可能把部分窗口直接**翻译**成所选语言，而不是按原话转写，结果会半是原文半是译文。请优先使用 `Auto`，或在处理前确认识别语言设置正确。
- 识别结果缓存区分后端、模型大小和引擎，切换任一项都会重新识别。
- **WhisperX（可选）**：首次安装时会询问是否加装。以后要加装或更新，请关闭 VideoLingo，运行 `uv run start.py --whisperx`。在“本地识别后端”中选择它，并可在那里选模型。仅支持 Windows 和 Linux，见 [WhisperX（可选）](whisperx-manual.zh-CN.md)。
- 也可以使用官方 Docker 镜像 `qwenllm/qwen3-asr` 单独部署 Qwen3-ASR 服务，但 VideoLingo 目前不直接调用它。

<a id="audiocpp-engine"></a>
#### 可选的 audio.cpp 引擎

[audio.cpp](https://github.com/0xShug0/audio.cpp) 用原生服务端以 GGUF 格式运行同样的 Qwen3-ASR 和 Qwen3-ForcedAligner 模型，不需要 PyTorch。设置 `whisper.qwen_engine: audiocpp` 后，VideoLingo 把每个窗口发给这个服务端，Qwen 路径的其余部分保持不变：分窗、语言探测、退化输出检查、在人声轨上对齐以及标点还原。`auto` 永远不会选中它，安装器也不会安装 audio.cpp 或它的模型。

1. 从 [audio.cpp 发布页](https://github.com/0xShug0/audio.cpp/releases) 下载对应平台的版本（NVIDIA 显卡选 CUDA 版并下载配套的 `cudart` 包），再从 [audio-cpp/audio.cpp-gguf](https://huggingface.co/audio-cpp/audio.cpp-gguf) 下载 GGUF 文件 `Qwen3-ASR-1.7B-GGUF/qwen3-asr-1.7b-q8_0.gguf`（或 0.6B）和 `Qwen3-ForcedAligner-0.6B-GGUF/qwen3-forced-aligner-0.6b-q8_0.gguf`。
2. 用下面的模型 id 启动 `audiocpp_server --config server.json`，VideoLingo 请求时就用这些 id：

```json
{
  "host": "127.0.0.1", "port": 8080, "backend": "cuda", "lazy_load": true, "max_loaded_models": 0,
  "models": [
    {"id": "Qwen3-ASR-1.7B", "family": "qwen3_asr", "path": "/path/to/qwen3-asr-1.7b-q8_0.gguf", "task": "asr", "mode": "offline"},
    {"id": "Qwen3-ForcedAligner-0.6B", "family": "qwen3_forced_aligner", "path": "/path/to/qwen3-forced-aligner-0.6b-q8_0.gguf", "task": "align", "mode": "offline"}
  ]
}
```

3. 在 `config.yaml` 中设置 `whisper.qwen_engine: audiocpp`；服务端不在 `http://127.0.0.1:8080` 时再设置 `whisper.audiocpp_url`。`whisper.qwen_model` 决定使用 `Qwen3-ASR-1.7B`、`Qwen3-ASR-0.6B` 还是 `Oruk-Fourier-2B`。

如需仅限英语非商业用途的 [Oruk Fourier 2B](https://huggingface.co/oruk/oruk-fourier-2b)（[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)），可用 audio.cpp 的模型管理器直接从 Hugging Face 下载锁定版本（`python3 tools/model_manager_v2.py install oruk_fourier_2b_safetensors --models-root models`），在 `server.json` 中与 `Qwen3-ForcedAligner-0.6B` 一同添加 `{"id": "Oruk-Fourier-2B", "family": "qwen3_asr", "path": "/path/to/models/Oruk-Fourier-2B", "task": "asr", "mode": "offline"}`，并设置 `whisper.qwen_model: oruk-fourier-2b`、`whisper.qwen_engine: audiocpp` 和 `whisper.language: en`。也可在单独的 `transformers >= 5.21` + `torch` 环境中（注意 Windows/Linux 默认依赖锁定 `qwen-asr 0.0.6` 与 `transformers < 5`，且该模型不支持 `mlx`）设置 `whisper.qwen_model: oruk-fourier-2b` 和 `whisper.qwen_engine: transformers`，直接从 Hugging Face 加载 `oruk/oruk-fourier-2b` 与 `Qwen/Qwen3-ForcedAligner-0.6B-hf`。

使用这个引擎时每个窗口最长 90 秒，因为 audio.cpp 的强制对齐模型会拒绝约 115 秒及以上的片段。音频以 16 kHz WAV 通过 HTTP 发给服务端。识别缓存会把 audio.cpp 的结果和其他引擎分开，但不记录服务端用的是哪个 GGUF 文件或哪个 audio.cpp 版本：更换后请删除 `.cache/asr` 再重新识别。

#### 可选的 ElevenLabs Scribe v3

在侧栏选择 **ASR Runtime → ElevenLabs**，填写 ElevenLabs API Key。当前适配器使用 `scribe_v3`，通过 [Speech to Text API](https://elevenlabs.io/docs/api-reference/speech-to-text/convert) 请求词级时间戳和说话人标签。音频上传到 ElevenLabs，可能收费。[旧版 Scribe v1 已下线](https://elevenlabs.io/docs/changelog/2026/6/8)，旧版本的 VideoLingo 需要升级后才能使用此服务；若最新 Release 尚未包含此修复，请从 main 分支源码安装。

#### 可选的 MAI-Transcribe-2（Azure Speech 或 OpenRouter）

在侧栏选择 **ASR Runtime → MAI-Transcribe-2**，再选择 **Azure Speech** 或 **OpenRouter**。Azure 使用 `whisper.mai_api_key` 和 `whisper.mai_region`（例如 `eastus`、资源终结点，或留空自动检测）；OpenRouter 使用单独的密钥输入框 `whisper.mai_openrouter_api_key`，不需要 Azure 区域。旧配置未设置 `whisper.mai_provider` 时仍使用 Azure。默认识别方式仍是本地 Qwen3-ASR。

Azure MAI 使用快速转写 API；OpenRouter 使用[专用音频转写 API](https://openrouter.ai/docs/guides/overview/multimodal/stt) 和 `microsoft/mai-transcribe-2` 模型。两种方式都请求清理后的文本及词级时间戳。OpenRouter 会将音频拆为约两分钟的片段，以适应处理超时限制。音频会发送到选定的云服务商，可能产生费用。Azure MAI-Transcribe-2 的区域及可用状态请查阅 [Microsoft 官方文档](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-transcribe)，OpenRouter 价格及可用情况见 [MAI-Transcribe-2 模型页](https://openrouter.ai/microsoft/mai-transcribe-2)。缓存会区分服务商及 API 版本，但不包含密钥或 Azure 区域。[#618 的贡献者评测](https://github.com/Huanshere/VideoLingo/pull/618)比较的是 MAI 与 WhisperX，尚未比较当前默认的 Qwen3-ASR。

### 大模型用量限制

以下设置只能在 `config.yaml` 中修改：

- `api.max_total_tokens`：当前视频用掉这么多 token 后，任务会报错停止。默认 `0`，表示不限制。已经发出的请求会继续完成，所以最终用量可能略高于上限。已完成的回复有缓存，调高上限后重新运行即可继续。各步骤的用量记录在 `output/gpt_log/usage.json`。如果服务商不返回 token 用量，这个上限不起作用。
- `api.thinking`：`disabled`（默认）或 `enabled`，只发送给 DeepSeek 官方 API。V4 默认开启思考，会消耗更多 token。
- `whisper.max_repetition_cycles`：同一个词或不超过 4 个词的短语连续重复达到这个次数时，在调用大模型前停止。默认 `0`，表示关闭，因为笑声或口号也可能连续重复。

<a id="storage"></a>
### 文件存放位置

| 内容 | 位置 | 能否与其他工具共用 |
|:-----|:-----|:-------------------|
| Python 环境 | 默认使用项目文件夹里的 `.venv`；加 `--shared` 时使用 `~/.venvs/videolingo` | 不能。如需使用 WhisperX，必须装进这个环境 |
| 识别模型（Qwen、WhisperX、对齐模型） | Hugging Face 缓存：`~/.cache/huggingface/hub`；设置了 `HF_HOME` 时为 `$HF_HOME/hub` | 能。所有 Hugging Face 工具读同一个缓存 |
| 手动放置的模型 | `config.yaml` 的 `model_dir`（默认 `_model_cache`），优先于缓存。Qwen 使用 `_model_cache/<仓库名末段>`（例如 `_model_cache/Qwen3-ASR-1.7B`）。WhisperX 使用 `_model_cache/<模型名>`（例如 `_model_cache/large-v3`；识别语言为 `zh` 时为 `_model_cache/Belle-whisper-large-v3-zh-punct-fasterwhisper`） | 只能复制 |
| FFmpeg 和 ffprobe | 每台电脑下载一次，保存在用户缓存目录（`%LOCALAPPDATA%\VideoLingo\ffmpeg`、`~/.cache/VideoLingo/ffmpeg` 或 `~/Library/Caches/VideoLingo/ffmpeg`），或使用 `VIDEOLINGO_FFMPEG_DIR` 指定的文件夹 | 能 |

安装器不会设置环境变量。

要复用电脑上已有的文件，在启动 VideoLingo 前把下面的变量设为用户环境变量：

- `HF_HOME`：另一个已下载模型的工具的缓存文件夹（例如独立安装的 WhisperX），避免重复下载。
- `VIDEOLINGO_FFMPEG_DIR`：同时包含 `ffmpeg` 和 `ffprobe` 的文件夹。程序会检查这个版本是否具备 VideoLingo 需要的滤镜和编码器。

`uv run start.py --check` 会列出缓存中的模型、本地模型文件夹和当前使用的 FFmpeg。

<a id="gpu-runtime"></a>
### GPU 运行库

- 安装与 NVIDIA 显卡兼容的驱动。`nvidia-smi` 显示的是驱动支持的 CUDA 版本，不是已安装的 Toolkit 版本。
- 主机安装器在驱动报告 >=12.8 时选择 PyTorch `cu128`，否则在检测到 NVIDIA 时选择 `cu126`。无法读取支持版本时也回退到 cu126，但这不保证旧驱动一定兼容。没有 NVIDIA 则选择 CPU 包，已有兼容包可能直接复用。
- 默认的 Qwen3-ASR 通过 PyTorch 运行，使用 PyTorch 安装包自带的 CUDA 运行库，不需要另外安装 cuBLAS/cuDNN。WhisperX 需要 CUDA 12 cuBLAS 和 cuDNN 9，见 [WhisperX（可选）](whisperx-manual.zh-CN.md#cuda-runtime)。

安装器选择的是 Python 包，不会安装系统 CUDA Toolkit。支持 CUDA 13 的新驱动不代表本项目需要 CUDA 13 的 Python 包。

## HTTP API

Excel 批处理已由本地 HTTP API 替代，与 Streamlit 共用处理流程。参见 [API 使用说明](https://github.com/Huanshere/VideoLingo/blob/main/docs/api.md)。

## 🚨 常见报错与踩坑

1. **翻译过程的 'All array must be of the same length' 或 'Key Error'**: 
   - 原因1：弱模型遵循JSON格式能力较弱导致响应解析错误。
   - 原因2：对于敏感内容，LLM可能拒绝翻译。
    检查 `output/gpt_log/error.json` 中的 `resp_content`、`resp`、`message`。校验失败记录与成功响应缓存分开保存，先确定出错步骤，再考虑清除该步骤的缓存。

2. **'Retry Failed', 'SSL', 'Connection', 'Timeout'**: 通常是网络问题。解决方案：中国大陆用户请切换网络节点重试。

3. **`Qwen ASR engine '...' needs the 'qwen-asr' package`（或 `mlx-audio`）**：当前缺少识别包。关闭 VideoLingo 后重新启动即可修复：Windows 双击 `OneKeyStart.bat`，源码安装运行 `uv run start.py`。Apple Silicon 上如果手动设置了 `qwen_engine: transformers`，请改回 `auto`。

4. **`Qwen3-ASR could not detect the language`** 或 **`... is still degenerate after retrying`**：`Auto` 模式下没能识别出语言，或识别结果退化（循环重复、内容过少）。在侧栏明确选择识别语言后重试，也可以换另一个模型大小。

5. **显存不足（CUDA out of memory）**：在 `config.yaml` 里把 `whisper.qwen_model` 改为 `0.6b`；也可以关闭其他占用显卡的程序。

6. **macOS 安装时报 mlx 无法解析 / 没有可用的安装包**：mlx 只提供 macOS 14 及以上的 Apple Silicon 安装包，请先升级系统。

7. **WhisperX 相关报错**（`cublas64_12.dll not found`、段错误、`Weights only load failed`、TorchCodec 等）：只在选择了 WhisperX 后端时出现，见 [WhisperX（可选）](whisperx-manual.zh-CN.md#common-errors)。

8. **spaCy 模型缺失**：VideoLingo 首次用到模型时通常会自动下载。检查网络连接，再重试这一步。

9. **Torch 组件版本不一致**：关闭 VideoLingo 后重新启动即可修复：Windows 双击 `OneKeyStart.bat`，源码安装运行 `uv run start.py`。Intel Mac 使用 Torch/torchaudio 2.2.2、torchvision 0.17.2；其他平台使用 2.8.0、0.23.0。三者需要匹配。Intel Mac 不会自动安装 Demucs。

### OpenRouter 语音预设

如需使用可选的 OpenRouter TTS，请在配音设置中选择 **OpenRouter**，并输入 OpenRouter API 密钥。文本会发送给 OpenRouter，可能产生费用。根据 [OpenRouter TTS 文档](https://openrouter.ai/docs/guides/overview/multimodal/tts)，Gemini TTS 支持 WAV 格式。该预设使用 `google/gemini-2.5-flash-tts` 模型和 `Kore` 音色，通过 `https://openrouter.ai/api/v1/audio/speech` 输出 WAV 音频。模型列于 [OpenRouter 模型页](https://openrouter.ai/google/gemini-2.5-flash-tts)。实际可用性、价格及账户权限由 OpenRouter 决定；这项集成尚未做过实际联网合成验证。

手动配置时，请设置 `tts_method: openai_tts`、`openai_tts.provider: openrouter`，并填写 `openai_tts.openrouter_api_key`。OpenRouter 密钥与 `openai_tts.api_key` 分开填写；`base_url`、`model` 和 `voice` 是 OpenLux/自定义服务的旧配置，不会覆盖这个预设。仅支持 Kore 音色。要切回 OpenLux，可在界面中选择它，或设置 `provider: openlux`。如果旧的 `base_url` 里填的是 OpenRouter 地址，程序会拒绝该配置，以免把旧密钥发送给 OpenRouter。
