"""Resumable VideoLingo installer and environment checker.

This script is intentionally split from setup_env.py:
- setup_env.py creates/selects the venv.
- installer.py installs packages inside the selected venv.
- start.py installs on first run, then uses ``--quick-check`` before launch.

The installer is stage-based and safe to rerun. Network-sensitive optional
packages (Demucs, spaCy model downloads) warn instead of breaking the whole
installation.

The default local ASR is Qwen3-ASR + Qwen3-ForcedAligner, installed from
requirements.txt (mlx-audio on Apple Silicon, qwen-asr elsewhere). WhisperX is an
optional extra on Windows and Linux: ``--whisperx`` adds the newest release that fits
this environment, and ``--upgrade`` also updates it when it is already installed. On
Apple Silicon, a rerun removes a leftover WhisperX stack from the default environment,
because it cannot share huggingface-hub with MLX.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.metadata as metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import package_manager
from ffmpeg_download import ffmpeg_folder
from network_check import TORCH_INDEX, Sources, choose_sources
from runtime_libraries import configure_ffmpeg, configure_utf8_console, validate_ffmpeg
from translations.translations import system_translate as t


ROOT = Path(__file__).resolve().parent
STATE_FILE = package_manager.STATE_FILE
REQUIREMENTS = ROOT / "requirements.txt"

BOOTSTRAP_PACKAGES = ["ruamel.yaml", "packaging"]
TORCH_PACKAGES = ("torch", "torchaudio", "torchvision")
WHISPERX_PAGE = "docs/pages/docs/whisperx-manual.en-US.md"
DEMUCS_REQUIREMENT = "demucs>=4.1.0,<5"
# No upper bound on whisperx: the newest release that the constraints allow is installed.
WHISPERX_REQUIREMENTS = ["whisperx>=3.8.6", "ctranslate2>=4.5,<5", "pyannote-audio>=4.0.4,<5"]


def warn(message: str) -> None:
    print("  " + t("Warning: {message}").format(message=message))


def run(cmd: list[str], retries: int = 0, env: dict[str, str] | None = None) -> None:
    for attempt in range(retries + 1):
        text = " ".join(str(x) for x in cmd)
        print("  > " + (text if len(text) < 400 else text[:400] + " ..."), flush=True)
        proc = subprocess.run(cmd, cwd=ROOT, env=env)
        if proc.returncode == 0:
            return
        if attempt < retries:
            delay = min(20, 3 * (attempt + 1))
            print("  " + t("The command failed. Retrying in {seconds}s ({attempt}/{retries})...").format(
                seconds=delay, attempt=attempt + 1, retries=retries))
            time.sleep(delay)
    raise subprocess.CalledProcessError(proc.returncode, cmd)


def install_packages(packages: list[str], retries: int = 1, **options) -> None:
    package_manager.install(packages, run=lambda command, env: run(command, retries=retries, env=env), **options)


def install_optional(packages: list[str], **options) -> bool:
    try:
        install_packages(packages, **options)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        warn(t("This step failed and was skipped: {error}").format(error=exc))
        return False

def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def package_ok(name: str, prefix: str | None = None) -> bool:
    version = package_version(name)
    if version is None:
        return False
    return prefix is None or version.split("+")[0].startswith(prefix)


def import_ok(module: str) -> bool:
    try:
        importlib.import_module(module)
        return True
    except Exception:
        return False


def requirements_hash() -> str:
    """Any edit of requirements.txt, also of a comment, updates the packages of every installation."""
    h = hashlib.sha256()
    h.update(REQUIREMENTS.read_bytes())
    versions = torch_versions()
    h.update(f"torch={versions['torch']};torchvision={versions['torchvision']}\n".encode())
    h.update(DEMUCS_REQUIREMENT.encode())
    return h.hexdigest()


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state() -> None:
    data = {
        "requirements_hash": requirements_hash(),
        "packages": sorted(needed_packages()),
        "python": sys.version.split()[0],
        "torch": package_version("torch"),
        "torchaudio": package_version("torchaudio"),
        "spacy": package_version("spacy"),
        "qwen-asr": package_version("qwen-asr"),
        "mlx-audio": package_version("mlx-audio"),
        "whisperx": package_version("whisperx"),
        "demucs": package_version("demucs"),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def requirement_name(line: str) -> str | None:
    line = line.strip()
    if not line or line.startswith("#") or line.startswith("-"):
        return None
    line = line.split(";", 1)[0].strip()
    name = re.split(r"\s*(?:==|>=|<=|~=|!=|>|<|\[)", line, maxsplit=1)[0]
    return name.strip().lower().replace("_", "-") or None


def read_base_requirements() -> list[str]:
    reqs: list[str] = []
    for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        name = requirement_name(raw)
        if not name or name in TORCH_PACKAGES:
            continue
        reqs.append(raw.strip())
    return reqs


def apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def intel_mac() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "x86_64"


def torch_versions() -> dict[str, str]:
    # PyTorch 2.2.x is the last wheel family published for Intel macOS.
    torch, vision = ("2.2.2", "0.17.2") if intel_mac() else ("2.8.0", "0.23.0")
    return dict(zip(TORCH_PACKAGES, (torch, torch, vision)))


def qwen_asr_package() -> str:
    """Package providing the default Qwen3-ASR backend on this platform."""
    return "mlx-audio" if apple_silicon() else "qwen-asr"


def unsupported_platform() -> str | None:
    """Explain why the default stack cannot install here, before pip fails on missing wheels."""
    if platform.system() != "Darwin":
        return None
    if intel_mac():
        return None
    if platform.machine() != "arm64":
        return t("Unsupported Mac processor: {name}").format(name=platform.machine())
    release = platform.mac_ver()[0]
    try:
        major = int(release.split(".")[0])
    except ValueError:
        return None
    if major < 14:
        return t("Apple Silicon needs macOS 14 or newer for MLX, and this Mac runs macOS {release}.").format(release=release)
    return None


# WhisperX 3.8 pins huggingface-hub<1; mlx-audio needs hub>=1, so on Apple Silicon
# a leftover WhisperX stack cannot stay in the default environment. These are the
# packages that only the WhisperX stack brings in (none is in the resolved default
# requirements); leaving pyannote-audio without torchcodec breaks `pip check`.
# This is conflict cleanup. Windows and Linux never uninstall them.
# Generic libraries it also pulled in (matplotlib, lightning, ...) stay installed.
WHISPERX_ONLY_PACKAGES = (
    "whisperx", "torchcodec", "faster-whisper", "ctranslate2",
    "pyannote-audio", "pyannote-core", "pyannote-database", "pyannote-metrics",
    "pyannote-pipeline", "pyannoteai-sdk",
)


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def dependency_graph(extras: bool = False) -> dict[str, set[str]]:
    """Installed package -> the packages it requires; with extras, also the ones of its optional features."""
    from packaging.requirements import InvalidRequirement, Requirement
    graph: dict[str, set[str]] = {}
    for dist in metadata.distributions():
        required = graph.setdefault(canonical_name(dist.metadata["Name"] or ""), set())
        features = ["", *(dist.metadata.get_all("Provides-Extra") or [])] if extras else [""]
        for raw in dist.requires or []:
            try:
                req = Requirement(raw)
            except InvalidRequirement:
                continue
            if not req.marker or any(req.marker.evaluate({"extra": feature}) for feature in features):
                required.add(canonical_name(req.name))
    # The project's own (possibly stale) metadata is re-registered from requirements.txt.
    graph.pop("videolingo", None)
    return graph


def reachable(graph: dict[str, set[str]], roots) -> set[str]:
    """The roots and everything they require, directly or not."""
    pending, visited = list(roots), set()
    while pending:
        name = pending.pop()
        if name not in visited:
            visited.add(name)
            pending.extend(graph.get(name, set()) - visited)
    return visited


def required_by_other_packages(names, *, extras=False) -> set[str]:
    """Candidates that a package outside the list requires, directly or not."""
    candidates = {canonical_name(name) for name in names}
    graph = dependency_graph(extras=extras)
    return candidates & reachable(graph, graph.keys() - candidates)


def needed_packages() -> set[str]:
    """Installed packages that this version of VideoLingo needs."""
    graph = dependency_graph(extras=True)
    roots = {canonical_name(requirement_name(raw)) for raw in read_base_requirements()}
    roots |= {*TORCH_PACKAGES, *BOOTSTRAP_PACKAGES, *WHISPERX_ONLY_PACKAGES, "demucs", "pip", "videolingo"}
    return reachable(graph, {canonical_name(name) for name in roots}) & {*graph, "videolingo"}


def remove_dropped_packages() -> None:
    """Uninstall what an earlier VideoLingo installed and this one no longer needs.

    Only in the project's own environment, and never a package that the user added. The removed
    versions are listed in logs/removed-packages.txt, so that they can be installed again.
    """
    if Path(sys.prefix).resolve() != ROOT / ".venv":
        return
    candidates = set(load_state().get("packages", [])) - needed_packages()
    if not candidates:
        return
    dropped = sorted(candidates - required_by_other_packages(candidates, extras=True))
    dropped = [f"{name}=={package_version(name)}" for name in dropped if package_version(name)]
    if not dropped:
        return
    print("\n" + t("Remove packages that this version no longer uses"))
    log = ROOT / "logs" / "removed-packages.txt"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as file:
        file.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')}\n" + "\n".join(dropped) + "\n")
    try:
        package_manager.uninstall([item.partition("==")[0] for item in dropped], run=run)
        print("  " + t("Their versions are listed in {path}").format(path=log))
    except (OSError, subprocess.SubprocessError) as exc:
        warn(t("This step failed and was skipped: {error}").format(error=exc))

def remove_whisperx_for_mlx() -> None:
    if not apple_silicon():
        return
    installed = [name for name in WHISPERX_ONLY_PACKAGES if package_version(name) is not None]
    if not installed:
        return
    kept = required_by_other_packages(installed)
    removable = [name for name in installed if name not in kept]
    print("  " + t("Removing WhisperX, which cannot share an environment with MLX on Apple Silicon: {packages}").format(
        packages=", ".join(removable)))
    if kept:
        print("  " + t("Kept, because other packages need them: {packages}").format(packages=", ".join(sorted(kept))))
    print("  " + t("To keep using WhisperX on this Mac, create a separate environment: {page}").format(page=WHISPERX_PAGE))
    if removable:
        package_manager.uninstall(removable, run=run)


def nvidia_smi() -> str | None:
    """Output of nvidia-smi, or None without a working NVIDIA driver."""
    if platform.system() == "Darwin":
        return None
    try:
        result = subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def detect_nvidia_gpu() -> bool:
    return nvidia_smi() is not None


def detect_cuda_version_from_smi() -> tuple[int, int] | None:
    match = re.search(r"CUDA(?: UMD)? Version:\s*(\d+)\.(\d+)", nvidia_smi() or "")
    return (int(match.group(1)), int(match.group(2))) if match else None


def detect_torch_index() -> str:
    # PyTorch 2.8 wheels exist for CUDA 12.6/12.8; CUDA 13 drivers run them too.
    tag = "cu128" if (detect_cuda_version_from_smi() or (0, 0)) >= (12, 8) else "cu126"
    return f"{TORCH_INDEX}/{tag}"


def torch_builds() -> set[str]:
    """Build tags of the installed PyTorch packages; more than one means a mixed installation."""
    return {(package_version(name) or "").partition("+")[2] or "cpu" for name in TORCH_PACKAGES}


def torch_ready(backend: str) -> bool:
    if backend == "auto":
        expected = {"cu126", "cu128"} if platform.system() != "Darwin" and detect_nvidia_gpu() else {"cpu"}
    else:
        expected = {backend}
    builds = torch_builds()
    versions_ok = all(package_ok(name, version) for name, version in torch_versions().items())
    return len(builds) == 1 and builds <= expected and versions_ok


def torch_index(backend: str) -> str | None:
    """Official wheel index for this machine; None on macOS, where PyTorch comes from PyPI."""
    if platform.system() == "Darwin":
        return None
    if backend == "auto":
        return detect_torch_index() if detect_nvidia_gpu() else f"{TORCH_INDEX}/cpu"
    return f"{TORCH_INDEX}/{backend}"


def step(number: int, title: str) -> None:
    print(f"\n[{number}/5] {title}")


def choose_package_sources(args: argparse.Namespace) -> Sources:
    step(1, t("Choose the package sources"))
    mode = "auto" if args.auto_mirror and args.network == "direct" else args.network
    if mode == "direct":
        print("  " + t("Using the official sources. Add --network auto to compare them with mirrors."))
        return Sources()
    needs_torch = args.force or not torch_ready(args.torch_backend)
    index = torch_index(args.torch_backend) if needs_torch else None
    custom = package_manager.has_custom_index()
    sources = choose_sources(mode, index and index.rpartition("/")[2], torch_versions()["torch"], custom,
                             package_manager.load_sources())
    # Only what was chosen here: an installed PyTorch or the user's own index says nothing about the network.
    package_manager.save_sources({**({} if custom else {"PyPI": sources.pypi}), **({"PyTorch": sources.torch} if index else {})})
    return sources


def install_bootstrap(index: str | None = None) -> None:
    step(2, t("Install the installer's own packages"))
    install_packages([pkg for pkg in BOOTSTRAP_PACKAGES if package_version(pkg) is None], index=index)


def install_torch(force: bool = False, backend: str = "auto", mirror: str | None = None) -> None:
    """mirror: base URL that replaces TORCH_INDEX."""
    step(3, t("Install PyTorch"))
    if not force and torch_ready(backend):
        installed = ", ".join(f"{name} {package_version(name)}" for name in TORCH_PACKAGES)
        print("  " + t("Already installed: {packages}").format(packages=installed))
        return
    packages = [f"{name}=={version}" for name, version in torch_versions().items()]
    reinstall = list(TORCH_PACKAGES)  # 2.8.0+cpu also satisfies torch==2.8.0
    index = torch_index(backend)
    if index and index.endswith("/cpu"):
        print("  " + t("No NVIDIA GPU detected. Installing the CPU version."))
    if index and mirror:
        if install_optional(packages, index=index.replace(TORCH_INDEX, mirror), reinstall=reinstall):
            return
        print("  " + t("The mirror failed. Using the official source instead."))
    install_packages(packages, retries=3, index=index, reinstall=reinstall)


def install_base_requirements(force: bool = False, upgrade: bool = False, index: str | None = None) -> None:
    step(4, t("Install the app dependencies"))
    remove_whisperx_for_mlx()
    current_hash = requirements_hash()
    previous_hash = load_state().get("requirements_hash")
    if not force and not upgrade and previous_hash in (None, current_hash) and health_check(quiet=True, check_state=False) == 0:
        print("  " + t("Everything is already up to date."))
        return
    if previous_hash and previous_hash != current_hash:
        print("  " + t("requirements.txt changed; updating the dependencies."))
        if package_version("videolingo") is not None:
            # The installed project metadata still lists the previous requirements
            # (e.g. whisperx, transformers<5); pip would print a resolver ERROR against
            # it while syncing. Re-register it first (--no-deps skips pip's conflict check).
            install_project_metadata(index)
    install_packages(read_base_requirements(), retries=3, index=index, upgrade=True)

def install_demucs(force: bool = False, require: bool = False, index: str | None = None) -> None:
    step(5, t("Install Demucs (optional, separates voice and background)"))
    from packaging.requirements import Requirement
    version = package_version("demucs")
    if not force and version and Requirement(DEMUCS_REQUIREMENT).specifier.contains(version) and import_ok("demucs.api"):
        print("  " + t("Already installed: {packages}").format(packages=f"demucs {version}"))
        return
    if intel_mac():
        message = t("Demucs has no Intel Mac build (sphn has no x86_64 wheel). Vocal separation will be unavailable.")
        if require:
            raise RuntimeError(message)
        warn(message)
        return
    ok = install_optional([DEMUCS_REQUIREMENT], index=index, upgrade=True)
    if require and not ok:
        raise RuntimeError(t("Demucs could not be installed."))


def whisperx_unsupported(t=t) -> str | None:
    """Why this computer cannot add WhisperX. The sidebar passes the translation of its own language."""
    if apple_silicon():
        return t("WhisperX cannot share an environment with the default speech recognition on Apple Silicon. "
                 "Use a separate environment for it: {page}").format(page=WHISPERX_PAGE)
    if intel_mac():
        return t("WhisperX needs PyTorch 2.8, which has no Intel Mac build.")
    return None


def whisperx_command() -> str:
    """How to add WhisperX to the environment that runs this script."""
    if Path(sys.prefix).resolve() == ROOT / ".venv":
        return "uv run start.py --whisperx"
    return f'"{sys.executable}" installer.py --whisperx'


def whisperx_constraints() -> list[str]:
    """Versions that keep PyTorch and every package outside the WhisperX stack working."""
    from packaging.requirements import InvalidRequirement, Requirement
    constraints = {f"{name}=={package_version(name)}" for name in TORCH_PACKAGES}
    raw_requirements = read_base_requirements()
    for dist in metadata.distributions():
        if canonical_name(dist.metadata["Name"] or "") not in (*WHISPERX_ONLY_PACKAGES, "videolingo"):
            raw_requirements += dist.requires or []
    for raw in raw_requirements:
        try:
            req = Requirement(raw)
        except InvalidRequirement:
            continue
        if req.specifier and (not req.marker or req.marker.evaluate({"extra": ""})):
            constraints.add(f"{req.name}{req.specifier}")  # constraints cannot have extras
    return sorted(constraints)


def install_whisperx(index: str | None = None) -> bool:
    """Add WhisperX without breaking the packages of the default install."""
    print("\n" + t("Install WhisperX (optional)"))
    reason = whisperx_unsupported()
    if reason:
        warn(reason)
        return False
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "constraints.txt"
        path.write_text("\n".join(whisperx_constraints()) + "\n", encoding="utf-8")
        ok = install_optional(WHISPERX_REQUIREMENTS, retries=2, index=index, upgrade=True,
                              options=["--constraint", str(path)])
    if ok:
        print("  " + t("whisperx {version} is ready. Select it under Local ASR Backend in the sidebar.").format(
            version=package_version("whisperx")))
    else:
        print("  " + t("WhisperX was not installed; the default Qwen3-ASR still works. Try again with: {command}").format(
            command=whisperx_command()))
    return ok


def install_project_metadata(index: str | None = None) -> bool:
    return install_optional(["-e", str(ROOT)], index=index, options=["--no-deps"])


def prepare_ffmpeg() -> bool:
    print("\n" + t("Prepare FFmpeg"))
    try:
        configure_ffmpeg(download=True, required=True)
        print("  " + validate_ffmpeg())
    except Exception as exc:
        print("  " + t("ERROR: FFmpeg could not be set up: {error}. Check your connection and run the installer again.").format(error=exc))
        return False
    return True


def read_config() -> dict:
    """config.yaml, or an empty dict when it is unreadable."""
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    try:
        config = YAML(typ="safe").load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    except (OSError, ValueError, YAMLError):
        return {}
    return config if isinstance(config, dict) else {}


def whisper_config() -> dict:
    whisper = read_config().get("whisper")
    return whisper if isinstance(whisper, dict) else {}


def whisperx_selected() -> bool:
    """A leftover optional package must not block the default Qwen install."""
    whisper = whisper_config()
    return whisper.get("runtime", "local") == "local" and whisper.get("backend", "qwen") == "whisperx"


def noto_cjk_font_available() -> bool:
    if platform.system() != "Linux" or not shutil.which("fc-match"):
        return False
    result = subprocess.run(
        ["fc-match", "Noto Sans CJK SC"],
        capture_output=True,
        text=True,
    )
    output = f"{result.stdout} {result.stderr}".lower()
    return result.returncode == 0 and "noto" in output and "cjk" in output


def _privileged_command(cmd: list[str]) -> list[str] | None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return cmd
    if shutil.which("sudo"):
        return ["sudo", *cmd]
    return None


def install_linux_noto_fonts() -> None:
    if platform.system() != "Linux" or noto_cjk_font_available():
        return
    print("\n" + t("Install the Noto CJK fonts for subtitles"))
    if os.path.exists("/etc/debian_version"):
        cmd = ["apt-get", "install", "-y", "fonts-noto-cjk"]
    elif shutil.which("dnf"):
        cmd = ["dnf", "install", "-y", "google-noto-sans-cjk-fonts"]
    elif shutil.which("yum"):
        cmd = ["yum", "install", "-y", "google-noto-sans-cjk-fonts"]
    elif shutil.which("pacman"):
        cmd = ["pacman", "-S", "--noconfirm", "noto-fonts-cjk"]
    else:
        cmd = None
    cmd = cmd and _privileged_command(cmd)
    try:
        if cmd is None:
            raise OSError("no supported package manager or sudo")
        run(cmd)
        if shutil.which("fc-cache"):
            subprocess.run(["fc-cache", "-f"], check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        warn(t("The Noto CJK fonts could not be installed ({error}). Please install them yourself.").format(error=exc))


def health_check(quiet: bool = False, require_demucs: bool = False, check_state: bool = True,
                 torch_backend: str = "auto", quick: bool = False) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    if sys.version_info[:2] != (3, 12):
        errors.append(t("VideoLingo needs Python 3.12. Run setup_env.py."))
    # requirements.txt also pins PyTorch, spaCy and the speech recognition of this platform.
    try:
        from packaging.requirements import Requirement
        for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
            if not requirement_name(raw):
                continue
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate():
                continue
            installed = package_version(req.name)
            if installed is None:
                errors.append(t("missing package: {name}").format(name=req.name))
            elif not req.specifier.contains(installed):
                errors.append(t("{name} {installed} is installed, but {required} is required").format(
                    name=req.name, installed=installed, required=req.specifier))
    except ImportError:
        errors.append(t("missing package: {name}").format(name="packaging"))
    if check_state:
        installed_hash = load_state().get("requirements_hash")
        if not installed_hash:
            errors.append(t("The last installation did not finish. Run installer.py."))
        elif installed_hash != requirements_hash():
            errors.append(t("The requirements changed since the last installation. Run installer.py."))
    if package_version("demucs") is None:
        if require_demucs:
            errors.append(t("missing package: {name}").format(name="demucs"))
        else:
            warnings.append(t("Demucs is not installed; vocal separation is unavailable."))
    if platform.system() == "Linux" and not noto_cjk_font_available():
        warnings.append(t("The Noto CJK fonts are not installed; Chinese, Japanese and Korean subtitles may not be burned in correctly."))
    try:
        configure_ffmpeg(required=True)
        if not errors and not quick:
            validate_ffmpeg()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        errors.append(t("FFmpeg does not work: {error}").format(error=exc))
    builds = torch_builds()
    if len(builds) != 1:
        errors.append(t("torch, torchaudio and torchvision must be the same CPU or CUDA build."))
    if torch_backend == "auto":
        if not quick and platform.system() != "Darwin" and not builds <= {"cu126", "cu128"} and detect_nvidia_gpu():
            errors.append(t("An NVIDIA GPU was found, but the installed PyTorch build ({builds}) is not cu126 or cu128. Run installer.py.")
                          .format(builds=", ".join(sorted(builds))))
    elif builds != {torch_backend}:
        errors.append(t("The installed PyTorch is not the requested {build} build.").format(build=torch_backend))
    if apple_silicon() and package_version("whisperx") is not None:
        errors.append(t("WhisperX cannot share an environment with the default speech recognition on Apple Silicon. "
                        "Run installer.py to remove it, and use a separate environment for WhisperX: {page}").format(page=WHISPERX_PAGE))
    # Our WhisperX path uses CLI decoding and passes waveforms to pyannote.
    # TorchCodec's optional filename decoder need not load for this to work.
    probe_whisperx = not errors and not quick and whisperx_selected()
    if probe_whisperx and package_version("whisperx") is None:
        # The app still starts, and its sidebar offers Qwen3-ASR.
        warnings.append(whisperx_unsupported() or t(
            "WhisperX is selected in config.yaml but not installed. Add it with: {command}").format(command=whisperx_command()))
    elif probe_whisperx:
        problem = None
        try:
            probe = subprocess.run(
                [sys.executable, "-c", "from runtime_libraries import check_whisperx_runtime; "
                 "check_whisperx_runtime()"],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
            )
            if probe.returncode:
                problem = probe.stderr
        except (OSError, subprocess.TimeoutExpired) as exc:
            problem = exc
        if problem is not None:
            errors.append(t("WhisperX does not work. Check its packages and FFmpeg ({page}): {error}").format(
                page=WHISPERX_PAGE, error=problem))
    if not quiet:
        print("\n" + t("Environment check"))
        for package in ("streamlit", "torch", "torchaudio", "spacy", qwen_asr_package(), "demucs"):
            print(f"  {package}: {package_version(package) or t('missing')}")
        # Optional: mention it only when it is present.
        if package_version("whisperx"):
            print(f"  whisperx: {package_version('whisperx')} " + t("(optional)"))
        for warning in warnings:
            warn(warning)
        for error in errors:
            print("  " + t("ERROR: {error}").format(error=error))
    return 1 if errors else 0


def print_asr_summary() -> None:
    """Describe local Qwen settings without loading models or changing configuration."""
    whisper = whisper_config()
    size = str(whisper.get("qwen_model", "1.7b")).lower()
    engine = str(whisper.get("qwen_engine", "auto")).lower()
    if size in ("0.6b", "1.7b"):
        model = f"Qwen3-ASR-{size.upper()}"
    elif size == "oruk-fourier-2b":
        model = "Oruk-Fourier-2B (English, CC BY-NC 4.0)"
    else:
        model = "Qwen3-ASR-1.7B"
    device, precision, note = t("unknown"), None, None
    try:
        if size == "oruk-fourier-2b" and engine == "audiocpp":
            device = "audio.cpp server"
        elif size == "oruk-fourier-2b" and apple_silicon():
            device = "Apple Silicon"
            note = t("Oruk Fourier 2B requires whisper.qwen_engine: audiocpp or a separate "
                     "transformers >= 5.21 environment (not MLX).")
        elif apple_silicon():
            device, precision = "Apple Silicon / MLX", "8-bit"
        else:
            import torch
            if torch.cuda.is_available():
                properties = torch.cuda.get_device_properties(0)
                memory = properties.total_memory / (1024 ** 3)
                device = f"{properties.name} ({memory:.1f} GiB)"
                precision = "BF16" if torch.cuda.is_bf16_supported() else "FP16"
                if round(memory) < 8:
                    note = t("For limited GPU memory, Qwen3-ASR-0.6B is available in the model settings.")
            else:
                device, precision = "CPU", "FP32"
                note = t("CPU recognition is slow. Qwen3-ASR-0.6B is available in the model settings.")
    except (ImportError, RuntimeError, OSError):
        pass  # An informational hardware probe must not fail an otherwise healthy install.

    print("\n" + t("Local speech recognition"))
    print("  " + t("Device: {device}").format(device=device))
    print("  " + t("Model: {model}").format(model=model + (f" ({precision})" if precision else "")))
    print("  " + t("Aligner: {model}").format(model="Qwen3-ForcedAligner-0.6B"))
    if note:
        print("  " + note)


def print_storage_report() -> None:
    """Read-only: where models and FFmpeg come from, so existing copies can be reused."""
    print("\n" + t("Storage"))
    try:
        from huggingface_hub import constants, scan_cache_dir
        cache = Path(constants.HF_HUB_CACHE)
        source = next((name for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "HF_HOME") if os.environ.get(name)), "default")
        print("  " + t("Hugging Face model cache ({source}): {path}").format(source=source, path=cache))
        repos = sorted(scan_cache_dir(cache).repos, key=lambda r: r.repo_id) if cache.is_dir() else []
        for repo in repos:
            if repo.repo_type == "model" and repo.size_on_disk:
                print(f"    {repo.repo_id}: {repo.size_on_disk / 1024 ** 3:.2f} GB")
        if not any(r.size_on_disk for r in repos):
            print("    " + t("(empty) Models download here on first use. To share models that another tool already "
                             "downloaded, set HF_HOME to that tool's cache folder."))
    except Exception as exc:  # informational only
        print("  " + t("Hugging Face model cache: unavailable ({error})").format(error=exc))
    try:
        model_dir = read_config().get("model_dir")
        local = (ROOT / model_dir).resolve() if model_dir else None
        names = sorted(p.name for p in local.iterdir() if p.is_dir()) if local and local.is_dir() else []
        print("  " + t("Local model folder (model_dir, checked first): {path} ({content})").format(
            path=local, content=", ".join(names) or t("empty")))
    except Exception:
        pass
    try:
        override = os.environ.get("VIDEOLINGO_FFMPEG_DIR")
        print("  FFmpeg: " + (f"{override} (VIDEOLINGO_FFMPEG_DIR)" if override else str(ffmpeg_folder())))
    except Exception as exc:  # informational only; must not block post-install auto-start
        print(f"  FFmpeg: {exc}")


def launch_streamlit() -> int:
    env = {**os.environ, "PYTHONWARNINGS": "ignore"}
    return subprocess.run([sys.executable, "-m", "streamlit", "run", "st.py"], cwd=ROOT, env=env).returncode


def install_all(args: argparse.Namespace) -> int:
    reason = unsupported_platform()
    if sys.version_info[:2] != (3, 12):
        reason = t("VideoLingo needs Python 3.12. Run setup_env.py.")
    elif not reason and platform.system() == "Darwin" and args.torch_backend not in ("auto", "cpu"):
        reason = t("macOS has no CUDA version of PyTorch.")
    if args.whisperx and not reason:
        reason = whisperx_unsupported()  # before anything changes: on Apple Silicon the next steps remove WhisperX
    if reason:
        print(t("ERROR: {error}").format(error=reason))
        return 1
    if args.whisperx and args.torch_backend == "auto" and not args.force:
        # Adding WhisperX must not replace a working PyTorch, such as a CPU build chosen on a computer with a GPU.
        args.torch_backend = next((build for build in torch_builds() if torch_ready(build)), "auto")
    sources = choose_package_sources(args)
    install_bootstrap(sources.pypi)
    install_torch(force=args.force, backend=args.torch_backend, mirror=sources.torch)
    install_base_requirements(force=args.force, upgrade=args.upgrade, index=sources.pypi)
    if not args.skip_demucs:
        install_demucs(force=args.force or args.upgrade, require=args.require_demucs, index=sources.pypi)
    if args.whisperx or (args.upgrade and package_version("whisperx") and not whisperx_unsupported()):
        install_whisperx(sources.pypi)
    install_project_metadata(sources.pypi)
    install_linux_noto_fonts()
    ffmpeg_ok = prepare_ffmpeg()
    status = health_check(require_demucs=args.require_demucs, check_state=False,
                          torch_backend=args.torch_backend)
    if not ffmpeg_ok or status != 0:
        return 1
    remove_dropped_packages()
    save_state()
    print_asr_summary()
    print_storage_report()
    return launch_streamlit() if args.launch else 0


# Options of an installation, shared with setup_env.py, which passes them on.
INSTALL_FLAGS = {
    "--force": "force reinstall staged packages",
    "--upgrade": "refresh dependencies within requirements.txt compatibility bounds",
    "--auto-mirror": "same as --network auto",
    "--skip-demucs": "skip optional Demucs install",
    "--require-demucs": "fail if Demucs cannot be installed",
    "--whisperx": "also install the optional WhisperX backend (Windows and Linux)",
    "--launch": "launch Streamlit after a successful install",
}


def add_install_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--torch-backend", choices=("auto", "cpu", "cu126", "cu128"), default="auto",
                        help="auto-detect on hosts; select explicitly for GPU-less image builds")
    parser.add_argument("--network", choices=("direct", "mirror", "auto", "ask"), default="direct",
                        help="package sources: official, mainland China mirrors, the faster ones, or test and ask")
    for flag, description in INSTALL_FLAGS.items():
        parser.add_argument(flag, action="store_true", help=description)


def install_options(args: argparse.Namespace) -> list[str]:
    """The command line that add_install_options() parsed into args."""
    flags = [flag for flag in INSTALL_FLAGS if getattr(args, flag[2:].replace("-", "_"))]
    return ["--torch-backend", args.torch_backend, "--network", args.network, *flags]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Install or check VideoLingo dependencies")
    parser.add_argument("--check", action="store_true", help="check environment health only")
    parser.add_argument("--quick-check", action="store_true",
                        help="check installed package versions, install state and FFmpeg files without runtime probes")
    parser.add_argument("--quiet", action="store_true", help="quiet check output")
    parser.add_argument("--yes", action="store_true", help="accepted for non-interactive wrappers")
    parser.add_argument("--no-launch", action="store_true", help="compatibility alias; launching is opt-in")
    add_install_options(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.no_launch:
        args.launch = False
    if args.quick_check or args.check:
        status = health_check(quiet=args.quiet, require_demucs=args.require_demucs,
                              torch_backend=args.torch_backend, quick=args.quick_check)
        if args.check and not args.quick_check and not args.quiet:
            print_storage_report()
        return status
    try:
        return install_all(args)
    except subprocess.CalledProcessError:
        print("\n" + t("ERROR: {error}").format(error=t("A download or installation step failed. The messages above show why.")))
        return 1


if __name__ == "__main__":
    configure_utf8_console()
    raise SystemExit(main())
