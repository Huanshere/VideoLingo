"""Create a VideoLingo Python environment, then run the stage-based installer.

The environment is the ``.venv`` in this folder, so no other project can change it. A new
VideoLingo folder does not download everything again: uv links the packages from its cache.
``--shared`` still creates or reuses ``~/.venvs/videolingo`` for several checkouts.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from installer import add_install_options, install_options, whisperx_unsupported
from package_manager import find_uv
from runtime_libraries import configure_utf8_console
from translations.translations import system_translate as t


PYTHON_VERSION = "3.12"
SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_VENV = SCRIPT_DIR / ".venv"
SHARED_VENV = Path.home() / ".venvs" / "videolingo"


def run(cmd: list[str], check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    print("  > " + " ".join(str(x) for x in cmd))
    return subprocess.run(cmd, check=check, **kwargs)


def runtime_env(python_exe: Path) -> dict[str, str]:
    """Environment variables for a process of this environment. Nothing is saved on the computer.

    Packages and settings of other Python installations stay out, and commands such as yt-dlp
    are found in this environment first.
    """
    env = {name: value for name, value in os.environ.items() if name.upper() not in ("PYTHONHOME", "PYTHONPATH")}
    folders = [python_exe.parent, python_exe.parent / "Scripts"] if platform.system() == "Windows" else [python_exe.parent]
    env["PATH"] = os.pathsep.join([*(str(folder) for folder in folders if folder.is_dir()), os.environ.get("PATH", "")])
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    if (python_exe.parent.parent / "pyvenv.cfg").is_file():
        env["VIRTUAL_ENV"] = str(python_exe.parent.parent)
    return env


def install_uv() -> None:
    print("\n[1/3] " + t("Check uv"))
    if find_uv():
        ver = subprocess.run([find_uv(), "--version"], capture_output=True, text=True).stdout.strip()
        print("  " + t("Already installed: {packages}").format(packages=ver))
        return

    if platform.system() == "Windows":
        methods = [
            ["winget", "install", "astral-sh.uv", "--accept-package-agreements", "--accept-source-agreements"],
            ["powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://astral.sh/uv/install.ps1 | iex"],
        ]
    else:
        methods = [["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"]]
    methods.append([sys.executable, "-m", "pip", "install", "uv"])

    for cmd in methods:
        try:
            run(cmd)
            if find_uv():
                return
        except (subprocess.CalledProcessError, FileNotFoundError):
            print("  " + t("This method failed, trying the next one..."))

    raise SystemExit(t("ERROR: uv could not be installed. Install it manually: https://docs.astral.sh/uv/"))


def venv_python(venv_path: Path) -> Path:
    if platform.system() == "Windows":
        return venv_path / "Scripts" / "python.exe"
    return venv_path / "bin" / "python"


def python_version_ok(python_exe: Path) -> bool:
    if not python_exe.is_file():
        return False
    try:
        result = subprocess.run([str(python_exe), "--version"], capture_output=True, text=True)
    except OSError:
        return False
    return f"Python {PYTHON_VERSION}." in (result.stdout or result.stderr)


def ensure_pip(python_exe: Path) -> None:
    """Add pip from the copy bundled with Python, so a slow or blocked PyPI cannot stop this step."""
    if subprocess.run([str(python_exe), "-m", "pip", "--version"], capture_output=True).returncode == 0:
        return
    try:
        run([str(python_exe), "-m", "ensurepip", "--upgrade", "--default-pip"])
    except subprocess.CalledProcessError:
        # Some Linux distributions ship Python without ensurepip.
        run([find_uv(), "pip", "install", "--python", str(python_exe), "pip"])


def create_venv(path: Path, yes: bool = False) -> Path:
    print("\n[2/3] " + t("Prepare the Python environment"))
    python_exe = venv_python(path)
    if python_version_ok(python_exe):
        print("  " + t("Reusing the existing environment."))
        ensure_pip(python_exe)
        return python_exe

    if path.exists():
        if not yes:
            question = t("The environment at {path} does not use Python {version}. Remove and recreate it? [y/N] ")
            if input("  " + question.format(path=path, version=PYTHON_VERSION)).strip().lower() != "y":
                raise SystemExit(t("Cancelled."))
        shutil.rmtree(path, ignore_errors=True)

    path.parent.mkdir(parents=True, exist_ok=True)
    run([find_uv(), "venv", "--python", PYTHON_VERSION, str(path)], cwd=SCRIPT_DIR)
    if not python_version_ok(python_exe):
        raise SystemExit(t("ERROR: The Python {version} environment could not be created.").format(version=PYTHON_VERSION))
    ensure_pip(python_exe)
    return python_exe


def run_installer(python_exe: Path, args: argparse.Namespace) -> None:
    print("\n[3/3] " + t("Install the VideoLingo dependencies"))
    run([str(python_exe), str(SCRIPT_DIR / "installer.py"), "--yes", *install_options(args)], cwd=SCRIPT_DIR,
        env=runtime_env(python_exe))


def ask_whisperx(args: argparse.Namespace, command: str = "uv run start.py --whisperx") -> None:
    """Offer the optional WhisperX backend, but only to a person at a terminal; the default is no."""
    if args.whisperx or (args.yes and not args.ask_whisperx):
        return
    if platform.system() == "Darwin" or not sys.stdin or not sys.stdin.isatty():
        return
    print("\n  " + t("Speech recognition uses Qwen3-ASR by default. WhisperX is an optional second local backend."))
    print("  " + t("It adds a few hundred MB of packages, and its model (about 3 GB) downloads on first use."))
    print("  " + t("You can add it later with: {command}").format(command=command))
    try:
        args.whisperx = input("  " + t("Install WhisperX too? [y/N] ")).strip().lower() in ("y", "yes")
    except EOFError:
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create and install a VideoLingo environment")
    parser.add_argument("--shared", action="store_true", help=f"use shared venv at {SHARED_VENV}")
    parser.add_argument("--path", help="custom venv path; implies --shared-style external venv")
    parser.add_argument("--skip-install", action="store_true", help="only create/reuse the venv")
    parser.add_argument("--yes", action="store_true", help="recreate a wrong-version venv without asking")
    parser.add_argument("--ask-whisperx", action="store_true", help="ask about WhisperX even with --yes")
    add_install_options(parser)
    return parser


def main() -> None:
    configure_utf8_console()
    args = build_parser().parse_args()
    # Reject unsupported add-ons before --yes can replace a wrong-version environment.
    if args.whisperx and (reason := whisperx_unsupported()):
        raise SystemExit(t("ERROR: {error}").format(error=reason))
    target = Path(args.path).expanduser() if args.path else (SHARED_VENV if args.shared else LOCAL_VENV)

    print("=" * 60)
    print("  " + t("VideoLingo setup"))
    print("=" * 60)
    print("  " + t("Project folder: {path}").format(path=SCRIPT_DIR))
    print("  " + t("Environment: {path}").format(path=target))

    install_uv()
    python_exe = create_venv(target, yes=args.yes)

    if args.skip_install:
        command = f"{python_exe} {SCRIPT_DIR / 'installer.py'} --yes"
        print("\n  " + t("The dependencies were not installed. To install them later: {command}").format(command=command))
        return
    command = "uv run start.py" + (" --shared" if target == SHARED_VENV else "")
    add_whisperx = f"{command} --whisperx"
    if target not in (SHARED_VENV, LOCAL_VENV):
        command = f'"{python_exe}" -m streamlit run st.py'
        add_whisperx = f'"{python_exe}" installer.py --whisperx'
    ask_whisperx(args, add_whisperx)
    run_installer(python_exe, args)
    print("\n  " + t("Setup complete. Start with: {command}").format(command=command))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        # The failed command has already explained itself.
        raise SystemExit(error.returncode)
