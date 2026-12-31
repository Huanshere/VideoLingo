import pandas as pd
import os
import re
from rich.panel import Panel
from rich.console import Console
import autocorrect_py as autocorrect
from core.utils import *
from core.utils.config_utils import get_text_joiner, join_words
from core.utils.models import *
from core.utils.srt import format_srt_time
console = Console()

SUBTITLE_OUTPUT_CONFIGS = [ 
    ('src.srt', ['Source']),
    ('trans.srt', ['Translation']),
    ('src_trans.srt', ['Source', 'Translation']),
    ('trans_src.srt', ['Translation', 'Source'])
]

AUDIO_SUBTITLE_OUTPUT_CONFIGS = [
    ('src_subs_for_audio.srt', ['Source']),
    ('trans_subs_for_audio.srt', ['Translation'])
]

def convert_to_srt_format(start_time, end_time):
    """Convert time (in seconds) to the format: hours:minutes:seconds,milliseconds"""
    return f"{format_srt_time(start_time)} --> {format_srt_time(end_time)}"

def remove_punctuation(text):
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'[^\w\s]', '', text)
    return text.strip()

def show_difference(str1, str2):
    """Show the difference positions between two strings"""
    min_len = min(len(str1), len(str2))
    diff_positions = []
    
    for i in range(min_len):
        if str1[i] != str2[i]:
            diff_positions.append(i)
    
    if len(str1) != len(str2):
        diff_positions.extend(range(min_len, max(len(str1), len(str2))))
    
    print("Difference positions:")
    print(f"Expected sentence: {str1}")
    print(f"Actual match: {str2}")
    print("Position markers: " + "".join("^" if i in diff_positions else " " for i in range(max(len(str1), len(str2)))))
    print(f"Difference indices: {diff_positions}")

def get_sentence_timestamps(df_words, df_sentences):
    time_stamp_list = []
    
    # Build complete string and position mapping
    full_words_str = ''
    position_to_word_idx = {}
    
    for idx, word in enumerate(df_words['text']):
        clean_word = remove_punctuation(word.lower())
        start_pos = len(full_words_str)
        full_words_str += clean_word
        for pos in range(start_pos, len(full_words_str)):
            position_to_word_idx[pos] = idx
    
    current_pos = 0
    for idx, sentence in df_sentences['Source'].items():
        clean_sentence = remove_punctuation(sentence.lower()).replace(" ", "")
        sentence_len = len(clean_sentence)

        # A line with nothing but punctuation has no words to match; place it after the loop
        if sentence_len == 0:
            time_stamp_list.append(None)
            continue

        match_found = False
        while current_pos <= len(full_words_str) - sentence_len:
            if full_words_str[current_pos:current_pos+sentence_len] == clean_sentence:
                start_word_idx = position_to_word_idx[current_pos]
                end_word_idx = position_to_word_idx[current_pos + sentence_len - 1]
                
                time_stamp_list.append((
                    float(df_words['start'][start_word_idx]),
                    float(df_words['end'][end_word_idx])
                ))
                
                current_pos += sentence_len
                match_found = True
                break
            current_pos += 1
            
        if not match_found:
            print(f"\n⚠️ Warning: No exact match found for sentence: {sentence}")
            show_difference(clean_sentence, 
                          full_words_str[current_pos:current_pos+len(clean_sentence)])
            print("\nOriginal sentence:", df_sentences['Source'][idx])
            raise ValueError("❎ No match found for sentence.")

    # Punctuation-only lines fill the gap between their neighbours
    for i, stamp in enumerate(time_stamp_list):
        if stamp is None:
            start = time_stamp_list[i-1][1] if i > 0 else 0.0
            following = next((s for s in time_stamp_list[i+1:] if s is not None), None)
            time_stamp_list[i] = (start, max(start, following[0]) if following else start)

    return time_stamp_list

def merge_shared_spans(df, df_words):
    """Assign a shared utterance to one cue. Keep both lines when a measured
    boundary separates them, and merge only lines confined to the same span.
    """
    sizes = df_words.groupby(["start", "end"]).size()
    shared = {(start, end) for start, end in sizes[sizes > 1].index if end > start}
    if not shared:
        return df
    spans = list(sizes.index)
    next_start = {a: b[0] for a, b in zip(spans, spans[1:])}
    previous_end = {b: a[1] for a, b in zip(spans, spans[1:])}
    text_columns = [c for c in ("Source", "Translation") if c in df.columns]

    def append_text(last, row):
        for column in text_columns:
            parts = [p for p in (str(last[column]).strip(), str(row[column]).strip()) if p]
            last[column] = join_words(parts, get_text_joiner("".join(parts)))

    rows = []
    for row in df.to_dict("records"):
        start, end = row['timestamp']
        if rows and start == end and not remove_punctuation(str(row['Source'])):
            # Punctuation inside a phrase has no time of its own: the next line would inherit its empty cue
            append_text(rows[-1], row)
            continue
        overlap = (start, rows[-1]['timestamp'][1]) if rows else None
        if overlap in shared:
            last = rows[-1]
            before, boundary = last['timestamp']
            if end > boundary and boundary <= next_start.get(overlap, end) < end:
                row['timestamp'] = (next_start[overlap], end)
            elif before < previous_end.get(overlap, before) <= start:
                last['timestamp'] = (before, previous_end[overlap])
            else:
                append_text(last, row)
                last['timestamp'] = (before, max(boundary, end))
                continue
        rows.append(row)
    return pd.DataFrame(rows, columns=df.columns).reset_index(drop=True)

def align_timestamp(df_text, df_translate, subtitle_output_configs: list, output_dir: str, for_display: bool = True):
    """Align timestamps and add a new timestamp column to df_translate"""
    df_trans_time = df_translate.copy()

    # Assign an ID to each word in df_text['text'] and create a new DataFrame
    words = df_text['text'].str.split(expand=True).stack().reset_index(level=1, drop=True).reset_index()
    words.columns = ['id', 'word']
    words['id'] = words['id'].astype(int)

    # Process timestamps ⏰
    time_stamp_list = get_sentence_timestamps(df_text, df_translate)
    df_trans_time['timestamp'] = time_stamp_list
    df_trans_time = merge_shared_spans(df_trans_time, df_text)
    df_trans_time['duration'] = df_trans_time['timestamp'].apply(lambda x: x[1] - x[0])

    # Remove gaps 🕳️
    for i in range(len(df_trans_time)-1):
        delta_time = df_trans_time.loc[i+1, 'timestamp'][0] - df_trans_time.loc[i, 'timestamp'][1]
        if 0 < delta_time < 1:
            df_trans_time.at[i, 'timestamp'] = (df_trans_time.loc[i, 'timestamp'][0], df_trans_time.loc[i+1, 'timestamp'][0])

    # Convert start and end timestamps to SRT format
    df_trans_time['timestamp'] = df_trans_time['timestamp'].apply(lambda x: convert_to_srt_format(x[0], x[1]))

    # Polish subtitles: replace punctuation in Translation if for_display
    if for_display:
        df_trans_time['Translation'] = df_trans_time['Translation'].apply(lambda x: re.sub(r'[，。]', ' ', x).strip())

    # Output subtitles 📜
    def generate_subtitle_string(df, columns):
        return ''.join([f"{i+1}\n{row['timestamp']}\n{row[columns[0]].strip()}\n{row[columns[1]].strip() if len(columns) > 1 else ''}\n\n" for i, row in df.iterrows()]).strip()

    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        for filename, columns in subtitle_output_configs:
            subtitle_str = generate_subtitle_string(df_trans_time, columns)
            with open(os.path.join(output_dir, filename), 'w', encoding='utf-8') as f:
                f.write(subtitle_str)
    
    return df_trans_time

def gen_source_subtitles():
    """Transcription only: `src.srt` from the split sentences, without a translation."""
    from core._1_ytdlp import find_subtitle_file
    from core._5_split_sub import split_source_lines
    df_text = pd.read_excel(_2_CLEANED_CHUNKS)
    df_text['text'] = df_text['text'].str.strip('"').str.strip()
    with open(_3_2_SPLIT_BY_MEANING, 'r', encoding='utf-8') as f:
        lines = [line.strip() for line in f if line.strip()]

    # The subtitles of the user keep their lines
    df_source = pd.DataFrame({'Source': lines if find_subtitle_file() else split_source_lines(lines)})
    align_timestamp(df_text, df_source, [('src.srt', ['Source'])], _OUTPUT_DIR, for_display=False)
    console.print(Panel("[bold green]🎉📝 Source subtitles are ready: `output/src.srt`[/bold green]"))

# ✨ Beautify the translation
def clean_translation(x):
    if pd.isna(x):
        return ''
    cleaned = str(x).strip('。').strip('，')
    return autocorrect.format(cleaned)

def align_timestamp_main():
    df_text = pd.read_excel(_2_CLEANED_CHUNKS)
    df_text['text'] = df_text['text'].str.strip('"').str.strip()
    df_translate = pd.read_excel(_5_SPLIT_SUB)
    df_translate['Translation'] = df_translate['Translation'].apply(clean_translation)
    
    align_timestamp(df_text, df_translate, SUBTITLE_OUTPUT_CONFIGS, _OUTPUT_DIR)
    console.print(Panel("[bold green]🎉📝 Subtitles generation completed! Please check in the `output` folder 👀[/bold green]"))

    # for audio
    df_translate_for_audio = pd.read_excel(_5_REMERGED) # use remerged file to avoid unmatched lines when dubbing
    df_translate_for_audio['Translation'] = df_translate_for_audio['Translation'].apply(clean_translation)
    
    align_timestamp(df_text, df_translate_for_audio, AUDIO_SUBTITLE_OUTPUT_CONFIGS, _AUDIO_DIR)
    console.print(Panel(f"[bold green]🎉📝 Audio subtitles generation completed! Please check in the `{_AUDIO_DIR}` folder 👀[/bold green]"))
    

if __name__ == '__main__':
    align_timestamp_main()
