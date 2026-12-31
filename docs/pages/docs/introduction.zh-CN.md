# VideoLingo: 连接世界的每一帧

## 🌟 简介（[在线体验！](https://videolingo.io)）

VideoLingo 是开源的视频本地化工具，将语音识别、字幕翻译、断句排版和可选配音集成到 Streamlit 界面中。生成字幕文件，也可以输出带字幕或配音的视频。实际效果取决于源音频、语言和所选模型。

主要功能：

- 使用 yt-dlp 下载 YouTube 视频，也可上传本地视频或音频。
- 默认使用 Qwen3-ASR 与 ForcedAligner 进行词级识别和对齐，支持可选的本地及云端识别服务。
- NLP 与大模型驱动的字幕分割、术语提取和上下文翻译。
- 支持直译和可选的反思、自然改写。
- 可配置字幕长度、双语字幕样式、配音与背景音音量。
- 支持多种 TTS、音色克隆，以及本地 HTTP API。
- 支持多语言界面、详细日志和任务暂停、恢复、停止。

## 🎥 效果演示

<table>
<tr>
<td width="50%">

### 俄语翻译
---
https://github.com/user-attachments/assets/25264b5b-6931-4d39-948c-5a1e4ce42fa7

</td>
<td width="50%">

### GPT-SoVITS配音
---
https://github.com/user-attachments/assets/47d965b2-b4ab-4a0b-9d08-b49a7bf3508c

</td>
</tr>
</table>

### 语言支持

默认本地识别模型 Qwen3-ASR 支持 30 种语言，界面可选择识别语言或自动检测。实际支持范围还取决于所选识别后端、翻译模型和 TTS；混合语言音频的识别和对齐有局限。

## 安装

VideoLingo 支持 Windows、macOS（Apple Silicon / Intel）和 Linux。

### 让本地 AI Agent 帮你安装 🤖

如果你的 AI Agent 可以操作这台电脑，直接告诉它：

> `帮我安装 GitHub 上的 Huanshere/VideoLingo，并启动它。`

### Windows：双击安装 🎉

1. 从[最新版本页面](https://github.com/Huanshere/VideoLingo/releases/latest)下载 **Source code (zip)**，解压到桌面等方便找到的位置，并打开文件夹。
2. 双击 `OneKeyStart.bat`，保持窗口打开。首次运行会自动安装 uv、Python 3.12、应用依赖和 FFmpeg，需要联网。
3. 安装完成后，VideoLingo 会自动在浏览器中打开。在侧栏填写 API 地址、密钥和模型，就可以开始使用了。

### 从源码安装（Windows、macOS、Linux）

```bash
git clone https://github.com/Huanshere/VideoLingo.git && cd VideoLingo
uv run start.py
```

以后在 VideoLingo 文件夹中运行 `uv run start.py` 即可启动。

### Docker
Linux NVIDIA 容器使用 Docker、兼容驱动和 NVIDIA Container Toolkit。镜像采用相同的 Python 3.12 安装流程，详见 [Docker 文档](./docker.zh-CN.md)：

```bash
docker build -t videolingo .
docker run -d -p 8501:8501 --gpus all videolingo
```

## 服务商与本地 HTTP API

- 大模型：使用兼容 OpenAI Chat Completions、能返回结构化 JSON 的服务，在侧栏选择服务商和模型。
- 语音识别：默认本地 Qwen3-ASR + ForcedAligner，可选 WhisperX、ElevenLabs Scribe v3、MAI-Transcribe-2（Azure 或 OpenRouter）。
- 配音：Edge TTS、OpenAI 兼容语音接口（OpenLux 或自定义服务）、OpenRouter TTS、Fish Audio、硅基流动 FishTTS / CosyVoice2、GPT-SoVITS、302.ai F5-TTS、ModelBest VoxCPM 和自定义适配器。

云服务可能收费，语音或文本会发送给选定的服务商。详细配置见[使用文档](./start.zh-CN.md)或 [English guide](https://docs.videolingo.io/en-US/docs/start)。

使用 `uv run start.py --api` 启动本地 HTTP API，取代原来的 Excel 批处理方式。API 与 Streamlit 共享处理流程，详见 [API 使用说明](https://github.com/Huanshere/VideoLingo/blob/main/docs/api.md)。

## 当前限制
1. 转录和词级时间轴可能受到视频背景声影响。对于背景音乐较大的视频，请开启人声分离增强：Qwen3-ASR 仍对原始音频转写，ForcedAligner 用分离出的人声对齐。对齐后的词会按启发式规则贴回标点，少数情况下个别词可能丢失标点。

2. 大模型必须返回符合流程要求的 JSON。失败时先查看 `output/gpt_log/error.json`。已完成的步骤和成功响应可能被重试复用，更换模型不会自动重做每个步骤。故障排查时先保留已有输出。

3. 配音效果与翻译、TTS 服务、声音及语速有关。时长调整无法保证自然度或完美同步。

4. **多语言视频转录识别只对主要语言可靠**，对齐时每个音频窗口只使用一种语言，其他语言的文字和时间轴不保证准确。

5. 部分识别后端会返回说话人标签，部分克隆方法会据此选择参考音频。当前仍不能保证为每个角色自动生成稳定一致的独立音色。

## 📄 许可证

本项目采用 Apache 2.0 许可证，衷心感谢以下开源项目的贡献：

[Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR), [MLX Audio](https://github.com/Blaizzy/mlx-audio), [whisperX](https://github.com/m-bain/whisperX), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [json_repair](https://github.com/mangiucugna/json_repair), [BELLE](https://github.com/LianjiaTech/BELLE)

## 📬 联系我们

- 在 GitHub 上提交 [Issues](https://github.com/Huanshere/VideoLingo/issues) 或 [Pull Requests](https://github.com/Huanshere/VideoLingo/pulls)
- 关注我的 Twitter：[@Huanshere](https://x.com/Huanshere)
- 联系邮箱：team@videolingo.io

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=Huanshere/VideoLingo&type=Date)](https://www.star-history.com/#Huanshere/VideoLingo&Date)
