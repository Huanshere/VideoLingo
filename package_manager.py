"""Install Python packages with uv, for setup and for updates from the running app.

uv keeps every downloaded package in one cache for the whole computer and links it into each
environment, so a new VideoLingo folder gets its own environment in seconds. pip is used only
when uv is missing or fails. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from translations.translations import system_translate as t


STATE_FILE = Path(sys.prefix) / ".videolingo-install.json"
SOURCES_DAYS = 90  # then the network is tested again


def cache_folder() -> Path:
    """What VideoLingo keeps once per computer instead of once per folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "VideoLingo"


def load_sources() -> dict[str, str | None]:
    """{"PyPI": url, "PyTorch": url} of the last installation on this computer; None is the official source.

    uv caches packages per source, so staying with a source is what makes the next installation fast.
    """
    try:
        file = cache_folder() / "sources.json"
        if time.time() - file.stat().st_mtime < SOURCES_DAYS * 24 * 3600:
            return dict(json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        pass
    return {}


def save_sources(sources: dict[str, str | None]) -> None:
    try:
        file = cache_folder() / "sources.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({**load_sources(), **sources}, indent=2), encoding="utf-8")
    except OSError:
        pass  # only costs another test

def find_uv() -> str | None:
    """uv on PATH, or where its installers put it before a new terminal knows about it."""
    found = shutil.which("uv")
    if found:
        return found
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    folders = [Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin",
               local / "uv" / "bin", local / "Programs" / "uv", local / "Microsoft" / "WinGet" / "Links"]
    name = "uv.exe" if os.name == "nt" else "uv"
    return next((str(folder / name) for folder in folders if (folder / name).is_file()), None)


def pip_settings() -> dict[str, str]:
    """The user's pip options, such as index-url, from pip's files and environment variables."""
    result = subprocess.run([sys.executable, "-m", "pip", "config", "list"], capture_output=True, text=True)
    settings = {}
    # pip's own order: the environment wins over the `install` section, which wins over `global`.
    for section in ("global", "install", ":env:"):
        for name, value in re.findall(rf"^{section}\.([\w-]+)='(.*)'$", result.stdout, re.MULTILINE):
            settings[name] = value
    return settings


def has_custom_index() -> bool:
    return bool(os.environ.get("UV_DEFAULT_INDEX") or os.environ.get("UV_INDEX_URL") or pip_settings().get("index-url"))


def uv_command(uv: str, packages: list[str], index: str | None, upgrade: bool, reinstall: list[str],
               options: list[str]) -> list[str]:
    command = [uv, "pip", "install", "--python", sys.executable]
    if index:
        command += ["--default-index", index]
    else:
        settings = pip_settings()  # uv does not read them itself
        if settings.get("index-url"):
            command += ["--default-index", settings["index-url"]]
        for url in settings.get("extra-index-url", "").split():
            command += ["--index", url]
        for host in settings.get("trusted-host", "").split():
            command += ["--allow-insecure-host", host]
    for name in reinstall:
        command += ["--reinstall-package", name]
    if upgrade:
        # Only what was asked for, like pip. Plain --upgrade would also replace the CUDA build of PyTorch.
        for package in packages:
            command += ["--upgrade-package", re.match(r"[\w.-]+", package).group()]
    return command + options + packages


def pip_command(packages: list[str], index: str | None, upgrade: bool, reinstall: list[str], options: list[str]) -> list[str]:
    command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--prefer-binary",
               "--retries", "5", "--timeout", "120"]
    if index:
        command += ["--index-url", index]
    return command + ["--force-reinstall"] * bool(reinstall) + ["--upgrade"] * upgrade + options + packages


def install(packages: list[str], *, index: str | None = None, upgrade: bool = False,
            reinstall: list[str] | None = None, options: list[str] | None = None, run=None) -> None:
    """Install into the running environment; raises subprocess.CalledProcessError when it fails.

    index: use this index only. reinstall: packages to replace even when their version fits.
    options: arguments that uv and pip share. run: called as run(command, env=...).
    """
    if not packages:
        return
    run = run or (lambda command, env: subprocess.run(command, env=env, check=True))
    env = {"UV_HTTP_TIMEOUT": "120", **os.environ}
    arguments = (packages, index, upgrade, reinstall or [], options or [])
    uv = find_uv()
    if uv:
        try:
            run(uv_command(uv, *arguments), env=env)
            return
        except subprocess.CalledProcessError:
            print("  " + t("uv failed. Trying pip instead."))
    run(pip_command(*arguments), env=env)


def uninstall(packages: list[str], run=None) -> None:
    if not packages:
        return
    run = run or (lambda command: subprocess.run(command, check=True))
    uv = find_uv()
    run([uv, "pip", "uninstall", "--python", sys.executable, *packages] if uv
        else [sys.executable, "-m", "pip", "uninstall", "-y", *packages])
