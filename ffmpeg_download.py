"""Download the FFmpeg command line tools once per computer. Standard library only.

The tools are kept in the user's cache folder, so a new VideoLingo folder or environment uses
the same copy. A source that is blocked, stalls or crawls is given up for the next one.
"""

from __future__ import annotations

import gzip
import os
import platform
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from package_manager import cache_folder
from translations.translations import system_translate as t


# (sys.platform, machine) -> (name in the FFmpeg 8.0 archive, name in the FFmpeg 6.1.1 mirror)
BUILDS = {
    ("win32", "amd64"): ("win32", "win32-x64"),
    ("win32", "x86_64"): ("win32", "win32-x64"),
    ("darwin", "arm64"): ("darwin_arm64", "darwin-arm64"),
    ("darwin", "x86_64"): ("darwin", "darwin-x64"),
    ("linux", "x86_64"): ("linux", "linux-x64"),
    ("linux", "aarch64"): ("linux_arm64", "linux-arm64"),
    ("linux", "arm64"): ("linux_arm64", "linux-arm64"),
}
ARCHIVE = "https://github.com/zackees/ffmpeg_bins/raw/main/v8.0/{build}.zip"
MIRROR = "https://registry.npmmirror.com/-/binary/ffmpeg-static/b6.1.1/{tool}-{build}.gz"  # mainland China
TOOLS = ("ffmpeg", "ffprobe")
SUFFIX = ".exe" if sys.platform == "win32" else ""
STALL_SECONDS = 15
MIN_SPEED = 300_000  # bytes per second, checked after STALL_SECONDS


def build() -> tuple[str, str]:
    key = (sys.platform, platform.machine().lower())
    if key not in BUILDS:
        raise OSError(f"No managed FFmpeg build for {'/'.join(key)}")
    return BUILDS[key]


def ffmpeg_folder() -> Path:
    return cache_folder() / "ffmpeg" / build()[0]


def has_tools(folder: Path) -> bool:
    return all(path.is_file() and path.stat().st_size > 0 for path in (folder / (tool + SUFFIX) for tool in TOOLS))


def _download(url: str, target: Path) -> None:
    print("  " + t("Downloading {url}").format(url=url), flush=True)
    start, received = time.monotonic(), 0
    with urllib.request.urlopen(url, timeout=STALL_SECONDS) as response, open(target, "wb") as file:
        size = int(response.headers.get("Content-Length") or 0)
        while chunk := response.read(1 << 18):
            file.write(chunk)
            received += len(chunk)
            elapsed = time.monotonic() - start
            if elapsed > STALL_SECONDS and received / elapsed < MIN_SPEED:
                raise TimeoutError(f"only {received / elapsed / 1000:.0f} KB/s")
    if size and received != size:
        raise OSError(f"incomplete download: {received} of {size} bytes")


def _from_archive(folder: Path) -> None:
    archive = folder / "ffmpeg.zip"
    _download(ARCHIVE.format(build=build()[0]), archive)
    with zipfile.ZipFile(archive) as content:
        for name in content.namelist():
            if Path(name).name in {tool + SUFFIX for tool in TOOLS}:
                with content.open(name) as source, open(folder / Path(name).name, "wb") as file:
                    shutil.copyfileobj(source, file)
    archive.unlink()


def _from_mirror(folder: Path) -> None:
    def fetch(tool):
        packed = folder / f"{tool}.gz"
        _download(MIRROR.format(tool=tool, build=build()[1]), packed)
        with gzip.open(packed) as source, open(folder / (tool + SUFFIX), "wb") as file:
            shutil.copyfileobj(source, file)
        packed.unlink()

    with ThreadPoolExecutor() as pool:
        list(pool.map(fetch, TOOLS))


def download_ffmpeg() -> Path:
    """Folder with ffmpeg and ffprobe; downloads them when this computer does not have them yet."""
    target = ffmpeg_folder()
    if has_tools(target):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for source in (_from_archive, _from_mirror):
        # Complete tools are moved into place at once: an interrupted download leaves nothing half done.
        with tempfile.TemporaryDirectory(dir=target.parent, ignore_cleanup_errors=True) as name:
            folder = Path(name)
            try:
                source(folder)
                if not has_tools(folder):
                    raise OSError("the download does not contain ffmpeg and ffprobe")
                target.mkdir(exist_ok=True)
                for tool in TOOLS:
                    dest = target / (tool + SUFFIX)
                    if dest.exists():
                        dest.chmod(0o755)  # Windows refuses os.replace over a read-only survivor
                    (folder / (tool + SUFFIX)).chmod(0o755)
                    os.replace(folder / (tool + SUFFIX), dest)
                return target
            except (OSError, zipfile.BadZipFile, EOFError) as error:
                errors.append(str(error))
                print("  " + t("This source failed: {error}").format(error=error), flush=True)
    raise OSError("; ".join(errors))
