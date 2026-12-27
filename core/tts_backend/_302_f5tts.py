import hashlib
import http.client
import json
import os
from threading import Lock
import requests
from pydub import AudioSegment
from core.asr_backend.audio_preprocess import normalize_audio_volume
from core.utils import *
from core.utils.models import *

TIMEOUT = 180
UPLOADED_REFER = (None, None)  # (reference clips of the video, URL of the uploaded reference)
UPLOAD_LOCK = Lock()

def upload_file_to_302(file_path):
    API_KEY = load_key("f5tts.302_api")
    url = "https://api.302.ai/302/upload-file"
    
    headers = {'Authorization': f'Bearer {API_KEY}'}
    with open(file_path, 'rb') as audio:
        files = [('file', (os.path.basename(file_path), audio, 'application/octet-stream'))]
        check_cancel()
        response = requests.request("POST", url, headers=headers, data={}, files=files, timeout=TIMEOUT)

    if response.status_code == 200:
        response_data = response.json()
        if response_data.get('code') == 200:
            return response_data.get('data')
        return None
    return None

def _f5_tts(text: str, refer_url: str, save_path: str) -> bool:
    conn = http.client.HTTPSConnection("api.302.ai", timeout=TIMEOUT)
    payload = json.dumps({"gen_text": text, "ref_audio_url": refer_url, "model_type": "F5-TTS"})
    headers = {'Authorization': f'Bearer {load_key("f5tts.302_api")}', 'Content-Type': 'application/json'}

    check_cancel()
    conn.request("POST", "/302/submit/f5-tts", payload, headers)
    res = conn.getresponse()
    data = json.loads(res.read().decode("utf-8"))
    
    if "audio_url" in data and "url" in data["audio_url"]:
        # Download audio file
        audio_url = data["audio_url"]["url"]
        audio_conn = http.client.HTTPSConnection("file.302.ai", timeout=TIMEOUT)
        audio_conn.request("GET", audio_url.replace("https://file.302.ai", ""))
        audio_res = audio_conn.getresponse()
        
        with open(save_path, "wb") as f: 
            f.write(audio_res.read())
        print(f"Audio file saved to {save_path}")
        return True
    
    raise ValueError(f"F5-TTS request failed: {str(data)[:200]}")

def _merge_audio(files, output: str) -> bool:
    """Merge audio files, add a brief silence"""
    try:
        # Create an empty audio segment
        combined = AudioSegment.empty()
        silence = AudioSegment.silent(duration=100)  # 100ms silence
        
        # Add audio files one by one
        for file in files:
            audio = AudioSegment.from_wav(file)
            combined += audio + silence
        combined += silence
        combined.export(output, format="wav", parameters=["-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1"])
        
        if os.path.getsize(output) == 0:
            rprint(f"[red]Output file size is 0")
            return False
            
        rprint(f"[green]Successfully merged audio files")
        return True
        
    except Exception as e:
        rprint(f"[red]Failed to merge audio: {str(e)}")
        return False
    
def _reference_files(task_df, min_duration=8, max_duration=14.5):
    """Use the same ordered, bounded selection for hashing and merging."""
    duration = 0
    files = []
    for number, length in zip(task_df["number"], task_df["duration"]):
        if duration + length > max_duration:
            continue
        files.append(os.path.join(_AUDIO_REFERS_DIR, f"{number}.wav"))
        duration += length
        if duration > min_duration:
            break
    if not files:
        raise ValueError("No usable F5-TTS reference clips")
    return files


def _digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as audio:
        for block in iter(lambda: audio.read(65536), b""):
            check_cancel()
            digest.update(block)
    return digest.digest()


def _get_ref_audio(audio_files):
    combined_audio = os.path.join(_AUDIO_REFERS_DIR, "refer.wav")
    if not _merge_audio(audio_files, combined_audio):
        raise ValueError("The reference audio for F5-TTS could not be prepared")
    return combined_audio


def f5_tts_for_videolingo(text: str, save_as: str, number: int, task_df):
    global UPLOADED_REFER

    # Upload the reference audio once per video; the next video in the same process has another speaker
    with UPLOAD_LOCK:  # lines are spoken in parallel
        check_cancel()
        clips = _reference_files(task_df)
        refer = tuple(_digest(path) for path in clips)
        if UPLOADED_REFER[0] != refer:
            refer_path = _get_ref_audio(clips)
            normalized_refer_path = normalize_audio_volume(refer_path, f"{_AUDIO_REFERS_DIR}/refer_normalized.wav")
            check_cancel()
            url = upload_file_to_302(normalized_refer_path)
            if not url:
                raise ValueError("The reference audio could not be uploaded to 302.ai")
            UPLOADED_REFER = (refer, url)
            rprint(f"[green]✅ Reference audio uploaded, URL cached for reuse")
        refer_url = UPLOADED_REFER[1]

    check_cancel()
    return _f5_tts(text=text, refer_url=refer_url, save_path=save_as)

if __name__ == "__main__":
    test_refer_url = "https://file.302.ai/gpt/imgs/20250226/717e574dc8e440e3b6f8cb4b3acb40e0.mp3"
    test_text = "Hello, world!"
    test_save_as = "test_f5_tts.wav"
    success = _f5_tts(text=test_text, refer_url=test_refer_url, save_path=test_save_as)
    print(f"Test result: {success}")
