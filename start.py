# /// script
# requires-python = "==3.12.*"
# dependencies = []
# ///
"""Install VideoLingo when needed, then start it with its project environment.

OneKeyStart.bat only installs uv and calls this script, so the launch logic lives here.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from runtime_libraries import configure_utf8_console
from setup_env import LOCAL_VENV, SCRIPT_DIR as ROOT, SHARED_VENV, python_version_ok, venv_python
from translations.translations import system_translate as t


def find_environment() -> tuple[Path, Path] | None:
    """(environment folder, Python) of the shared, project or active Conda environment."""
    candidates = [(venv, venv_python(venv)) for venv in (SHARED_VENV, LOCAL_VENV)]
    if os.environ.get("CONDA_DEFAULT_ENV") == "videolingo" and os.environ.get("CONDA_PREFIX"):
        conda = Path(os.environ["CONDA_PREFIX"])
        candidates.append((conda, conda / ("python.exe" if os.name == "nt" else "bin/python")))
    return next((found for found in candidates if python_version_ok(found[1])), None)


def is_healthy(python: Path) -> bool:
    return subprocess.run(
        [str(python), "installer.py", "--quick-check", "--quiet"], cwd=ROOT
    ).returncode == 0


def install(environment: Path, python: Path) -> int:
    print(t("Installing or repairing VideoLingo. This needs an internet connection..."), flush=True)
    if environment in (SHARED_VENV, LOCAL_VENV):
        command = [sys.executable, "setup_env.py"] + (["--shared"] if environment == SHARED_VENV else [])
    else:
        command = [str(python), "installer.py"]
    return subprocess.run([*command, "--yes", "--network", "ask"], cwd=ROOT).returncode


def launch(command: list[str], log_file: str | None) -> int:
    if not log_file:
        return subprocess.run(command, cwd=ROOT).returncode
    env = {**os.environ, "PYTHONUTF8": "1"}
    with open(log_file, "a", encoding="utf-8") as log, subprocess.Popen(
            command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace") as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            log.write(line)
            log.flush()
    return process.returncode


def main() -> int:
    configure_utf8_console()
    parser = argparse.ArgumentParser(description="Install if needed, then start VideoLingo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--api", action="store_true", help="start the local HTTP API instead of the web UI")
    mode.add_argument("--check", action="store_true", help="check the environment without installing or launching")
    parser.add_argument("--log-file", help="also write the output of the app to this file")
    args = parser.parse_args()

    found = find_environment()
    if args.check:
        if found is None:
            print(t("ERROR: No VideoLingo Python 3.12 environment found. Run `uv run start.py` to install it."))
            return 1
        return subprocess.run([str(found[1]), "installer.py", "--check"], cwd=ROOT).returncode

    environment, python = found or (LOCAL_VENV, venv_python(LOCAL_VENV))
    if found is None or not is_healthy(python):
        status = install(environment, python)
        if status:
            print(t("Installation failed. Check the messages above, then start VideoLingo again to retry."))
            return status

    print(t("Starting VideoLingo with {python}").format(python=python), flush=True)
    command = ["api.py"] if args.api else ["-m", "streamlit", "run", "st.py"]
    return launch([str(python), *command], args.log_file)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
