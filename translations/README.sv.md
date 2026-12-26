<div align="center">

<img src="/docs/logo.png" alt="VideoLingo Logo" height="140">

# Knyt ihop världen, bildruta för bildruta

<a href="https://trendshift.io/repositories/12200" target="_blank"><img src="https://trendshift.io/api/badge/repositories/12200" alt="Huanshere%2FVideoLingo | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

[**English**](/README.md)｜[**简体中文**](/translations/README.zh.md)｜[**繁體中文**](/translations/README.zh-TW.md)｜[**日本語**](/translations/README.ja.md)｜[**Español**](/translations/README.es.md)｜[**Русский**](/translations/README.ru.md)｜[**Français**](/translations/README.fr.md)｜[**العربية**](/translations/README.ar.md)｜[**Svenska**](/translations/README.sv.md)

</div>

## 🌟 Översikt ([Prova VL nu!](https://videolingo.io))

VideoLingo samlar taligenkänning, översättning och delning av undertexter samt dubbning i ett Streamlit-gränssnitt. Programmet skapar undertextfiler och, om du vill, videor med undertexter eller dubbning. Översättningens kvalitet beror på ljudet, språket och de modeller du väljer.

Huvudfunktioner:
- 🎥 Nedladdning av YouTube-videor med yt-dlp

- Taligenkänning och tidssättning på ordnivå med Qwen3-ASR + Qwen3-ForcedAligner

- **📝 Delning av undertexter med NLP och AI**

- **📚 Egen och AI-genererad terminologi för en enhetlig översättning**

- Direkt översättning med valfri granskning och omskrivning till naturligt språk

- Delning av undertexter med inställbara längdgränser

- **🗣️ Dubbning med GPT-SoVITS, OpenAI, Edge TTS med flera**

- 🚀 Start och bearbetning med ett klick i Streamlit

- 🌍 Streamlit-gränssnitt på flera språk

- 📝 Detaljerad loggning, och arbetet kan återupptas

- 🔍 Sökruta för modeller som hämtar leverantörens hela modellista via API

- ⏯️ Pausa, återuppta eller stoppa bearbetningen i vilket steg som helst

Arbetsflödet samlar transkribering, översättning, undertextlayout och dubbning i ett projekt.

## 🎥 Demo

<table>
<tr>
<td width="33%">

### Dubbla undertexter
---
https://github.com/user-attachments/assets/a5c3d8d1-2b29-4ba9-b0d0-25896829d951

</td>
<td width="33%">

### Röstkloning med Cosy2
---
https://github.com/user-attachments/assets/e065fe4c-3694-477f-b4d6-316917df7c0a

</td>
<td width="33%">

### GPT-SoVITS med min röst
---
https://github.com/user-attachments/assets/47d965b2-b4ab-4a0b-9d08-b49a7bf3508c

</td>
</tr>
</table>

### Språkstöd

**Språk i videon:**

🇺🇸 Engelska 🤩 | 🇷🇺 Ryska 😊 | 🇫🇷 Franska 🤩 | 🇩🇪 Tyska 🤩 | 🇮🇹 Italienska 🤩 | 🇪🇸 Spanska 🤩 | 🇯🇵 Japanska 😊 | 🇨🇳 Kinesiska 🤩

Vilka språk som kan dubbas beror på vald TTS-metod.

## Installation

VideoLingo stöder Windows, macOS (Apple Silicon / Intel) och Linux.

### Be din lokala AI-agent 🤖

Om du använder en AI-agent som kan styra datorn kan du skicka den här prompten:

> Installera och starta Huanshere/VideoLingo från GitHub på min dator.

### Windows: installera med ett klick 🎉

1. Ladda ner **Source code (zip)** från den [senaste versionen](https://github.com/Huanshere/VideoLingo/releases/latest), packa upp den på skrivbordet eller i en annan mapp och öppna mappen.
2. Dubbelklicka på `OneKeyStart.bat` och låt fönstret vara öppet. Första gången installeras uv, Python 3.12, programmets beroenden och FFmpeg automatiskt. Det kräver en internetanslutning.
3. Efter installationen öppnas VideoLingo automatiskt i webbläsaren. Ange API-adress, nyckel och modell i sidofältet för att komma igång.

### Installera från källkoden (Windows, macOS, Linux)

```bash
git clone https://github.com/Huanshere/VideoLingo.git && cd VideoLingo
uv run start.py
```

Kör `uv run start.py` igen från VideoLingo-mappen när du vill starta programmet senare. Apple Silicon använder MLX; Intel-Mac använder CPU för taligenkänningen. På Intel-Mac innehåller dubbningen som standard bara den nya rösten, utan det ursprungliga bakgrundsljudet.

#### Docker (valfritt)

För att köra i en container på Linux med NVIDIA installerar du Docker, en kompatibel grafikdrivrutin och [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). Avbildningen använder samma Python 3.12-miljö och samma beroenden, med CUDA 12.8.1/cu128 som standard. Se [Docker-dokumentationen](/docs/pages/docs/docker.en-US.md) för alternativet med CUDA 12.6 och för hur data sparas.

```bash
docker build -t videolingo .
docker run -d -p 8501:8501 --gpus all videolingo
```

## HTTP API (ersätter batchläget med Excel)

Agenter och skript använder det lokala HTTP API:et i stället för det tidigare batchläget med Excel.
Det delar arbetsflöde med Streamlit och kör en uppgift i taget i `output/`.
Ställ in `config.yaml` och starta från projektets rotmapp. Första gången installerar kommandot också beroenden som saknas:

```bash
uv run start.py --api
```

Se **[guiden till HTTP API](/docs/api.md)** för indata, bearbetning, förlopp, nedladdningar,
nya försök och flera filer i följd. Interaktiv dokumentation: [localhost:8000/docs](http://localhost:8000/docs).

## Leverantörer av LLM, ASR och TTS
VideoLingo stöder API:er i OpenAI-format och flera TTS-gränssnitt:
- LLM: välj en leverantör och modell som är kompatibel med OpenAI Chat Completions och kan returnera den strukturerade JSON som arbetsflödet kräver. [OpenLux](https://www.openlux.ai/register?aff=wKYu) rekommenderas; ange API-adressen `https://api.openlux.ai/v1`. Välj GPT-6 Luna med modell-ID `gpt-6-luna` för mest valuta för pengarna, GPT-6 Sol med `gpt-6-sol` för bättre kvalitet eller Claude Opus 5.5 med `claude-opus-5-5` för bästa kvalitet. Priserna hos OpenLux finns i installationsguiden. Ställ in API-adress, nyckel och modell i sidofältet.
- Taligenkänning: kör Qwen3-ASR + ForcedAligner lokalt (standard), eller välj ElevenLabs eller MAI-Transcribe-2 i sidofältet. MAI fungerar med en nyckel från Azure Speech eller OpenRouter som anges i sidofältet; ljudet skickas till vald leverantör och kan medföra kostnader. WhisperX ingår inte i installationen; följ [WhisperX (manuell installation)](/docs/pages/docs/whisperx-manual.en-US.md) om du vill använda det.
- TTS: OpenAI, Fish Audio, SiliconFlow Fish/CosyVoice2, GPT-SoVITS, Edge TTS, F5-TTS och en egen adapter i `core/tts_backend/custom_tts.py`.

Utförliga anvisningar om installation, LLM-inställningar och användning finns i dokumentationen: [English](/docs/pages/docs/start.en-US.md) | [中文](/docs/pages/docs/start.zh-CN.md)

## Nuvarande begränsningar

1. Bakgrundsljud och språkspecifika modeller för tidssättning påverkar igenkänningen och ordens tider. Röstseparering kan hjälpa. Siffror och symboler kan sakna tillförlitliga tider; kontrollera de färdiga undertexterna.

2. Språkmodellens svar måste följa arbetsflödets JSON-struktur. Titta i `output/gpt_log/error.json` om något går fel. Lyckade svar och färdiga resultat kan återanvändas vid ett nytt försök; att bara byta modell gör inte om alla färdiga steg. Börja inte felsökningen med att ta bort all utdata.

3. Dubbningens kvalitet och tajming beror på översättningen, TTS-tjänsten och taltempot. Anpassad hastighet garanterar varken naturligt tal eller perfekt synkronisering.

4. Lokal taligenkänning använder ett huvudspråk per ljudsegment. Om flera språk talas blir text och tider inte säkert korrekta på alla språk.

5. Dubbningen ger inte automatiskt varje talare en egen röst.

## 📄 Licens

Projektet är licensierat under Apache 2.0. Ett särskilt tack till följande projekt med öppen källkod:

[Qwen3-ASR](https://github.com/Qwen/Qwen3-ASR), [MLX Audio](https://github.com/Blaizzy/mlx-audio), [whisperX](https://github.com/m-bain/whisperX), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [json_repair](https://github.com/mangiucugna/json_repair), [BELLE](https://github.com/LianjiaTech/BELLE)

## 📬 Kontakta mig

- Skapa [Issues](https://github.com/Huanshere/VideoLingo/issues) eller [Pull Requests](https://github.com/Huanshere/VideoLingo/pulls) på GitHub
- Skicka ett meddelande på Twitter: [@Huanshere](https://twitter.com/Huanshere)
- Mejla mig: team@videolingo.io

## ⭐ Stjärnhistorik

[![Star History Chart](https://api.star-history.com/svg?repos=Huanshere/VideoLingo&type=Timeline)](https://star-history.com/#Huanshere/VideoLingo&Timeline)

---

<p align="center">Om du har nytta av VideoLingo får du gärna ge projektet en ⭐️!</p>
