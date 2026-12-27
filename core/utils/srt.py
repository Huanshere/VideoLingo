def format_srt_time(seconds):
    """Split the timestamp into integer units after rounding to the nearest millisecond."""
    total_seconds, milliseconds = divmod(round(seconds * 1000), 1000)
    total_minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"
