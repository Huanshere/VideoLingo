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

from installer import whisperx_unsupported
from runtime_libraries import configure_utf8_console
from setup_env import LOCAL_VENV, SCRIPT_DIR as ROOT, SHARED_VENV, python_version_ok, runtime_env, venv_python
from translations.translations import system_translate as t


def find_environment(shared: bool = False) -> tuple[Path, Path] | None:
    """(environment folder, Python) of the project or active Conda environment, or of the shared one."""
    if shared:
        candidates = [(SHARED_VENV, venv_python(SHARED_VENV))]
        return candidates[0] if python_version_ok(candidates[0][1]) else None
    candidates = [(LOCAL_VENV, venv_python(LOCAL_VENV))]
    if os.environ.get("CONDA_DEFAULT_ENV") == "videolingo" and os.environ.get("CONDA_PREFIX"):
        conda = Path(os.environ["CONDA_PREFIX"])
        candidates.append((conda, conda / ("python.exe" if os.name == "nt" else "bin/python")))
    return next((found for found in candidates if python_version_ok(found[1])), None)


def is_healthy(python: Path) -> bool:
    return subprocess.run(
        [str(python), "installer.py", "--quick-check", "--quiet"], cwd=ROOT, env=runtime_env(python)
    ).returncode == 0


def install(environment: Path, python: Path, *options: str) -> int:
    print(t("Installing or repairing VideoLingo. This needs an internet connection..."), flush=True)
    if environment in (SHARED_VENV, LOCAL_VENV):
        command = [sys.executable, "setup_env.py"] + (["--shared"] if environment == SHARED_VENV else [])
    else:
        command = [str(python), "installer.py"]
    env = None if environment in (SHARED_VENV, LOCAL_VENV) else runtime_env(python)  # setup_env.py sets its own
    return subprocess.run([*command, "--yes", "--network", "ask", *options], cwd=ROOT, env=env).returncode


def launch(command: list[str], log_file: str | None) -> int:
    env = runtime_env(Path(command[0]))
    if not log_file:
        return subprocess.run(command, cwd=ROOT, env=env).returncode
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
    parser.add_argument("--shared", action="store_true", help=f"use {SHARED_VENV} instead of the .venv of this folder")
    parser.add_argument("--log-file", help="also write the output of the app to this file")
    parser.add_argument("--whisperx", action="store_true",
                        help="install or update the optional WhisperX backend, then start")
    args = parser.parse_args()
    if args.check and args.whisperx:
        parser.error("argument --whisperx: not allowed with argument --check")

    if args.whisperx and (reason := whisperx_unsupported()):
        print(t("ERROR: {error}").format(error=reason))
        return 1

    found = find_environment(args.shared)
    if args.check:
        if found is None:
            print(t("ERROR: No VideoLingo Python 3.12 environment found. Run `uv run start.py` to install it."))
            return 1
        return subprocess.run([str(found[1]), "installer.py", "--check"], cwd=ROOT, env=runtime_env(found[1])).returncode

    default = SHARED_VENV if args.shared else LOCAL_VENV
    environment, python = found or (default, venv_python(default))
    if found is None and environment == LOCAL_VENV and SHARED_VENV.is_dir():
        print(t("VideoLingo now uses its own environment in this folder. {path} is no longer used; delete it if nothing else needs it.")
              .format(path=SHARED_VENV))
    if args.whisperx or found is None or not is_healthy(python):
        # Only a first installation asks; setup_env.py knows how.
        options = ["--whisperx"] if args.whisperx else ["--ask-whisperx"] if found is None else []
        status = install(environment, python, *options)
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
