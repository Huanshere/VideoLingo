"""Compare the official package sources with mainland China mirrors before an install.

Standard library only: this runs before any package is installed. Nothing is written to the
user's pip configuration; the installer passes the choice to pip for one run.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from typing import NamedTuple

from translations.translations import system_translate as t


PYPI = "https://pypi.org/simple"
PYPI_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
TORCH_INDEX = "https://download.pytorch.org/whl"
TORCH_MIRROR = "https://mirror.nju.edu.cn/pytorch/whl"  # same layout as TORCH_INDEX

SAMPLE_SECONDS = 4
SAMPLE_BYTES = 64 * 1024 ** 2
TIMEOUT_SECONDS = 12
# A mirror has to save at least this share of the time to be recommended over the official source.
MIN_SAVING = 0.2


class Result(NamedTuple):
    latency: float  # seconds
    speed: float  # bytes per second, 0 when the source is unusable

    def seconds(self, size: int, requests: int) -> float:
        """Rough time for `size` bytes spread over `requests` index and file requests."""
        return self.latency * requests + size / self.speed if self.speed else float("inf")


class Sources(NamedTuple):
    pypi: str | None  # None: leave pip's own index alone
    torch_mirror: bool


def measure_latency(url: str) -> float:
    """Seconds until the index answers, through the same system proxy that pip uses. The best of three:
    one slow answer says little about the hundreds of requests of an install."""
    answers, error = [], None
    for _ in range(3):
        start = time.monotonic()
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                response.read(1)
            answers.append(time.monotonic() - start)
        except OSError as exc:
            error = exc
    if not answers:
        raise error
    return min(answers)


def measure_speed(index: str, package: str) -> float:
    """Bytes per second of a real pip download, stopped after a few seconds.

    pip does the download because PyPI serves files from another host than its index, and the
    Tsinghua mirror only serves files to installers.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        command = [sys.executable, "-m", "pip", "download", package, "--no-deps", "--no-cache-dir",
                   "--only-binary", ":all:", "--retries", "0", "--timeout", "10", "--progress-bar", "raw",
                   "--disable-pip-version-check", "--index-url", index, "--dest", folder]
        env = {**os.environ, "TMP": folder, "TEMP": folder, "TMPDIR": folder}
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        timer = threading.Timer(TIMEOUT_SECONDS, process.kill)
        timer.start()
        started = first = None
        speed = 0.0
        try:
            for line in process.stdout:
                progress = re.match(r"Progress (\d+) of \d+", line)
                if not progress:
                    continue
                now, received = time.monotonic(), int(progress.group(1))
                if started is None:
                    started, first = now, received
                    continue
                speed = (received - first) / max(now - started, 0.001)
                if now - started >= SAMPLE_SECONDS or received >= SAMPLE_BYTES:
                    break
        finally:
            timer.cancel()
            process.kill()
            process.stdout.close()
            process.wait()
        return speed


def measure(index: str, package: str) -> Result:
    try:
        latency = measure_latency(f"{index}/{package.partition('==')[0]}/")
        return Result(latency, measure_speed(index, package))
    except (OSError, ValueError, subprocess.SubprocessError):
        return Result(float("inf"), 0)


def prefer_mirror(official: Result, mirror: Result, size: int, requests: int) -> bool:
    if not mirror.speed:
        return False
    return mirror.seconds(size, requests) < (1 - MIN_SAVING) * official.seconds(size, requests)


def describe(result: Result, size: int, requests: int) -> str:
    if not result.speed:
        return t("unavailable")
    minutes = result.seconds(size, requests) / 60
    return t("latency {latency} ms, {speed} MB/s, about {minutes} min to download").format(
        latency=round(result.latency * 1000), speed=f"{result.speed / 1e6:.1f}",
        minutes=max(1, round(minutes)))


def ask(options: list[str]) -> int:
    """Number of the chosen option; Enter, or no terminal, takes the first."""
    for number, option in enumerate(options, 1):
        print(f"  {number}. {option}")
    while True:
        try:
            answer = input("  " + t("Your choice [1]: ")).strip() or "1"
        except EOFError:
            return 0
        if answer.isdecimal() and 1 <= int(answer) <= len(options):
            return int(answer) - 1


def choose_sources(mode: str, torch_tag: str | None, torch_version: str, custom_index: bool = False) -> Sources:
    """Pick the package sources for one install.

    mode: "direct" and "mirror" skip the test, "auto" takes the recommendation, "ask" lets a user at a
    terminal confirm it. torch_tag is None when PyTorch comes from PyPI (macOS) or is already installed.
    custom_index: the user configured pip's index, which is then neither tested nor replaced.
    """
    if mode == "direct":
        return Sources(None, False)
    if mode == "mirror":
        return Sources(None if custom_index else PYPI_MIRROR, True)

    print("  " + t("Testing latency and download speed. This takes up to a minute..."))
    # (label, official index, mirror index, package to sample, bytes and requests of a full install)
    tests = []
    if custom_index:
        print("  " + t("pip already has its own index configured; keeping it."))
    else:
        tests.append(("PyPI", PYPI, PYPI_MIRROR, "scipy", 800 * 10 ** 6, 320))
    if torch_tag:
        tests.append(("PyTorch", f"{TORCH_INDEX}/{torch_tag}", f"{TORCH_MIRROR}/{torch_tag}",
                      f"torch=={torch_version}", (250 if torch_tag == "cpu" else 3500) * 10 ** 6, 20))
    recommended = {"PyPI": False, "PyTorch": False}
    for label, official, mirror, package, size, requests in tests:
        results = []
        for name, index in ((t("official"), official), (t("mirror"), mirror)):
            results.append(measure(index, package))
            print(f"  {label} ({name}): {describe(results[-1], size, requests)}", flush=True)
        recommended[label] = prefer_mirror(*results, size, requests)
    if not tests:
        return Sources(None, False)

    # The same choice for every tested source, unless the measurements say otherwise.
    labels = [label for label, *_ in tests]
    names = {True: t("mirror"), False: t("official")}
    choices = [recommended]
    for everything in (False, True):
        choice = {label: everything and label in labels for label in recommended}
        if choice not in choices:
            choices.append(choice)

    def text(choice):
        return ", ".join(f"{label}: {names[choice[label]]}" for label in labels)

    print("  " + t("Recommended: {sources}").format(sources=text(recommended)))
    chosen = recommended
    if mode == "ask" and sys.stdin and sys.stdin.isatty():
        chosen = choices[ask([text(choice) for choice in choices])]
    return Sources(PYPI_MIRROR if chosen["PyPI"] else None, chosen["PyTorch"])
