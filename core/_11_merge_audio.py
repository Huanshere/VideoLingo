import os
import numpy as np
import pandas as pd
import soxr
from pydub import AudioSegment
import io
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from pydub.exceptions import CouldntDecodeError
from rich.console import Console
from core.utils import *
from core.utils.models import *
from core.utils.srt import format_srt_time
from core.utils.task_literals import parse_task_literal
console = Console()

DUB_VOCAL_FILE = 'output/dub.mp3'

DUB_SUB_FILE = 'output/dub.srt'
DUB_SRC_SUB_FILE = 'output/dub_src.srt'
OUTPUT_FILE_TEMPLATE = f"{_AUDIO_SEGS_DIR}/{{}}.wav"

def load_and_flatten_data(excel_file):
    """Load and flatten Excel data"""
    df = pd.read_excel(excel_file)
    lines = [parse_task_literal(line) for line in df['lines'].tolist()]
    lines = [item for sublist in lines for item in sublist]
    
    new_sub_times = [parse_task_literal(time) for time in df['new_sub_times'].tolist()]
    new_sub_times = [item for sublist in new_sub_times for item in sublist]
    
    return df, lines, new_sub_times

def get_audio_files(df):
    """Generate a list of audio file paths"""
    audios = []
    for index, row in df.iterrows():
        number = row['number']
        line_count = len(parse_task_literal(row['lines']))
        for line_index in range(line_count):
            temp_file = OUTPUT_FILE_TEMPLATE.format(f"{number}_{line_index}")
            audios.append(temp_file)
    return audios

RATE = 16000


def _decode(path, expected):
    clip = AudioSegment.from_file(str(path)).set_channels(1).set_sample_width(2)
    samples = np.frombuffer(clip.raw_data, dtype="<i2")
    if clip.frame_rate != RATE and samples.size:
        samples = soxr.resample(samples, clip.frame_rate, RATE)
    # Older checkpoints use container durations, which can include codec padding.
    if not samples.size or abs(len(samples) - expected) > min(800, max(2, expected // 10)):
        raise ValueError(f"Audio duration mismatch for {path}")
    return samples


def _read_line(path, expected, stage, speed):
    try:
        return _decode(path, expected)
    except (OSError, CouldntDecodeError, ValueError, EOFError):
        if stage is None:
            raise
        from core._10_gen_audio import TEMP_FILE_TEMPLATE, adjust_audio_speed
        source = TEMP_FILE_TEMPLATE.format(Path(path).stem)
        if not os.path.isfile(source):
            raise FileNotFoundError(f"Cannot restore {path}. Rerun speech generation.") from None
        restored = stage / Path(path).name
        adjust_audio_speed(source, str(restored), speed)
        return _decode(restored, expected)


def _stream(out, files, times, stage=None, speeds=None):
    """Keep only the active lines and one output block in memory."""
    if not files or len(files) != len(times):
        raise ValueError("Expected one time range per audio file")
    active = []
    cursor = 0

    def flush(limit):
        nonlocal cursor
        while cursor < limit:
            check_cancel()
            count = min(RATE, limit - cursor)
            block = np.zeros(count, dtype=np.int32)
            for i in reversed(range(len(active))):
                samples = active[i]
                block[:len(samples)] += samples[:count]
                if len(samples) <= count:
                    active.pop(i)
                else:
                    active[i] = samples[count:]
            out.write(block.clip(-32768, 32767).astype("<i2").tobytes())
            cursor += count

    for i, (path, (start, end)) in enumerate(zip(files, times)):
        check_cancel()
        if not 0 <= start < end < math.inf:
            raise ValueError(f"Invalid time range for {path}")
        onset = round(start * RATE)
        if onset < cursor:
            raise ValueError("Audio lines must be ordered by start time")
        samples = _read_line(path, round(end * RATE) - onset, stage, speeds[i] if speeds else 1.)
        flush(onset)
        active.append(samples)
    flush(cursor + max(map(len, active)))


def merge_audio_segments(audios, new_sub_times):
    """In-memory interface for callers that need an AudioSegment."""
    buffer = io.BytesIO()
    _stream(buffer, audios, new_sub_times)
    return AudioSegment(data=buffer.getvalue(), sample_width=2, frame_rate=RATE, channels=1)


def write_srt(path, times, lines):
    with open(path, 'w', encoding='utf-8') as f:
        for i, ((start_time, end_time), line) in enumerate(zip(times, lines), 1):
            start_str = format_srt_time(start_time)
            end_str = format_srt_time(end_time)

            f.write(f"{i}\n")
            f.write(f"{start_str} --> {end_str}\n")
            f.write(f"{line}\n\n")
    rprint(f"[bold green]✅ Subtitle file created: {path}[/bold green]")

def _subtitles(df, lines, times, target, source):
    write_srt(target, times, lines)
    if "src_lines" in df:
        try:
            groups = [parse_task_literal(row) for row in df.src_lines]
            if all(len(group) == len(parse_task_literal(row)) for group, row in zip(groups, df.lines)):
                write_srt(source, times, [line for group in groups for line in group])
                return
        except (TypeError, ValueError, SyntaxError):
            pass
    Path(source).unlink(missing_ok=True)


def create_srt_subtitle():
    _subtitles(*load_and_flatten_data(_8_1_AUDIO_TASK), DUB_SUB_FILE, DUB_SRC_SUB_FILE)


def _publish(stage, targets):
    # Backups remain available until all three replacements have succeeded.
    changed = []
    try:
        for dest in targets:
            new = stage / dest.name
            backup = stage / (dest.name + ".old")
            if dest.exists():
                shutil.copyfile(dest, backup)
            if new.exists():
                os.replace(new, dest)
            else:
                dest.unlink(missing_ok=True)
            changed.append((dest, backup))
    except BaseException:
        for dest, backup in reversed(changed):
            if backup.exists():
                os.replace(backup, dest)
            else:
                dest.unlink(missing_ok=True)
        raise


def merge_full_audio():
    df, lines, times = load_and_flatten_data(_8_1_AUDIO_TASK)
    if df.empty or df.number.duplicated().any() or not pd.api.types.is_integer_dtype(df.number):
        raise ValueError("Expected unique integer cue numbers")
    speeds = []
    for row in df.itertuples():
        count = len(parse_task_literal(row.lines))
        speed = float(getattr(row, "speed_factor", 1.))
        if not count or count != len(parse_task_literal(row.new_sub_times)) or not 0 < speed < math.inf:
            raise ValueError(f"Invalid checkpoint for cue {row.number}")
        speeds.extend([speed] * count)
    files = get_audio_files(df)
    targets = list(map(Path, (DUB_VOCAL_FILE, DUB_SUB_FILE, DUB_SRC_SUB_FILE)))
    with tempfile.TemporaryDirectory(dir=targets[0].parent) as folder:
        stage = Path(folder)
        audio, sub, source = [stage / path.name for path in targets]
        _subtitles(df, lines, times, sub, source)
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", str(RATE),
               "-ac", "1", "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", "64k", str(audio)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            try:
                _stream(encoder.stdin, files, times, stage, speeds)
                encoder.stdin.close()
                if encoder.wait() or not audio.is_file() or not audio.stat().st_size:
                    raise RuntimeError("Dub encoding failed")
            except BaseException:
                encoder.kill()
                raise
        check_cancel()
        _publish(stage, targets)


if __name__ == "__main__":
    merge_full_audio()
