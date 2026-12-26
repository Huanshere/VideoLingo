import os
import shutil

from core.utils.models import _AUDIO_DONE_MARKER, _AUDIO_SEGS_DIR

DUBBING_FILES = (_AUDIO_DONE_MARKER, "output/dub.mp3", "output/normalized_dub.wav", "output/dub.srt",
                 "output/dub_src.srt", "output/output_dub.mp4")


def delete_dubbing_files():
    """Remove the results of the dubbing, so that it can run again."""
    for path in DUBBING_FILES:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f"Error deleting {path}: {e}")
    shutil.rmtree(_AUDIO_SEGS_DIR, ignore_errors=True)


if __name__ == "__main__":
    delete_dubbing_files()