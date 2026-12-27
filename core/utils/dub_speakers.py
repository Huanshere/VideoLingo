"""Carry existing ASR labels into dubbing without loading a diarization model."""
import re
from pathlib import Path

import pandas as pd

from core.utils.models import _2_CLEANED_CHUNKS


def _text(value):
    return re.sub(r"[\W_]+", "", str(value)).casefold()


def _identify(active, origin):
    ids = active.speaker_id
    if ids.empty or ids.isna().any():
        return None, False
    if ids.nunique() == 1:
        return str(ids.iloc[0]), True
    # Simultaneous speech can identify a target but must never become a reference.
    target = _text(origin)
    if target and "text" in active:
        matches = [str(label) for label, group in active.groupby("speaker_id")
                   if _text("".join(group.text.fillna("").astype(str))) == target]
        if len(matches) == 1:
            return matches[0], False
    return None, False


def label_cues(df):
    if not Path(_2_CLEANED_CHUNKS).is_file():
        return
    words = pd.read_excel(_2_CLEANED_CHUNKS)
    if "speaker_id" not in words or not words.speaker_id.notna().any():
        return
    words = words.sort_values("start")
    labels, usable = [], []
    for row in df.itertuples():
        start = pd.to_timedelta(str(row.start_time)).total_seconds()
        end = pd.to_timedelta(str(row.end_time)).total_seconds()
        active = words.loc[(words.start < end) & (words.end > start)]
        label, clean = _identify(active, row.origin)
        labels.append(label)
        usable.append(clean)
    df["speaker_id"] = labels
    df["reference_clean"] = usable
