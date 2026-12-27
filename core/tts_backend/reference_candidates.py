import pandas as pd


def reference_candidates(number, task_df):
    """Only a known speaker can borrow another cue's recording."""
    if task_df is None:
        return [(number, "")]
    target = task_df.loc[task_df["number"] == number]
    if len(target) != 1:
        return []
    candidates = target
    column = next((key for key in ("speaker_id", "speaker") if key in task_df), None)
    if column:
        speaker = target.iloc[0][column]
        if pd.isna(speaker) or str(speaker).strip().lower() in {"", "unknown", "-1", "-1.0"}:
            return []
        others = task_df.loc[(task_df[column] == speaker) & (task_df["number"] != number)]
        candidates = pd.concat([target, others])
    if "reference_clean" in candidates:
        candidates = candidates[candidates.reference_clean.eq(True)]
    return [(row.number, getattr(row, "origin", "")) for row in candidates.itertuples()]
