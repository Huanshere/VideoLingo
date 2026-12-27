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


def _estimate(words, active, start, end):
    """A guessed target may consume clean references but never supply one."""
    if not active.empty:
        durations = (active.end.clip(upper=end) - active.start.clip(lower=start)).clip(lower=0)
        totals = durations.groupby(active.speaker_id).sum()
        if not totals.empty and totals.max() > 0 and totals.max() >= .75 * durations.sum():
            return str(totals.idxmax()), "dominant"
        return None, "unknown"

    before = words.loc[(words.end <= start) & (words.end >= start - 1.5)]
    after = words.loc[(words.start >= end) & (words.start <= end + 1.5)]
    if not before.empty and not after.empty:
        left = before.loc[before.end.idxmax(), "speaker_id"]
        right = after.iloc[0].speaker_id
        if pd.notna(left) and pd.notna(right) and left == right:
            return str(left), "neighbors"
    return None, "unknown"


def label_cues(df):
    if not Path(_2_CLEANED_CHUNKS).is_file():
        return
    words = pd.read_excel(_2_CLEANED_CHUNKS)
    if "speaker_id" not in words or not words.speaker_id.notna().any():
        return
    words = words.sort_values("start")
    labels, usable, methods = [], [], []
    for row in df.itertuples():
        start = pd.to_timedelta(str(row.start_time)).total_seconds()
        end = pd.to_timedelta(str(row.end_time)).total_seconds()
        active = words.loc[(words.start < end) & (words.end > start)]
        label, clean = _identify(active, row.origin)
        if label is None:
            label, method = _estimate(words, active, start, end)
        else:
            method = "single" if clean else "transcript"
        methods.append(method)
        labels.append(label)
        usable.append(clean)
    df["speaker_id"] = labels
    df["reference_clean"] = usable
    df["speaker_method"] = methods
