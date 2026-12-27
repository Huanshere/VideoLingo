import os
import shutil

from core.utils.models import (
    _8_1_AUDIO_TASK, _10_DUB_TRUNCATED, _AUDIO_DONE_MARKER,
    _AUDIO_REFERS_DIR, _AUDIO_SEGS_DIR, _AUDIO_TMP_DIR,
)

DUBBING_FILES = (
    _AUDIO_DONE_MARKER, _8_1_AUDIO_TASK, _10_DUB_TRUNCATED,
    "output/dub.mp3", "output/normalized_dub.wav", "output/dub.srt",
    "output/dub_src.srt", "output/output_dub.mp4",
)
DUBBING_DIRS = (_AUDIO_SEGS_DIR, _AUDIO_TMP_DIR, _AUDIO_REFERS_DIR, "output/ass/dubbed")


def delete_dubbing_files():
    """Remove the results of the dubbing, so that it can run again from a clean slate."""
    for path in DUBBING_FILES:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f"Error deleting {path}: {e}")
    for directory in DUBBING_DIRS:
        shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    delete_dubbing_files()