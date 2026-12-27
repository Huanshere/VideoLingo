"""Compare the official package sources with mainland China mirrors before an install.

Standard library only: this runs before any package is installed. Nothing is written to the
user's pip or uv configuration; the installer passes the choice on.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from translations.translations import system_translate as t


PYPI = "https://pypi.org/simple"
TORCH_INDEX = "https://download.pytorch.org/whl"
# Every mirror here resolved the whole requirements.txt from mainland China (2026-12-27).
# Left out: NetEase and Volcengine (missing packages), HUST (outdated), USTC (refuses parallel requests).
PYPI_MIRRORS = {
    "Tsinghua": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "Alibaba Cloud": "https://mirrors.aliyun.com/pypi/simple",
    "Huawei Cloud": "https://repo.huaweicloud.com/repository/pypi/simple",
    "Tencent Cloud": "https://mirrors.cloud.tencent.com/pypi/simple",
    "BFSU": "https://mirrors.bfsu.edu.cn/pypi/web/simple",
    "Peking University": "https://mirrors.pku.edu.cn/pypi/web/simple",
    "Shanghai Jiao Tong University": "https://mirror.sjtu.edu.cn/pypi/web/simple",
    "Nanjing University": "https://mirror.nju.edu.cn/pypi/web/simple",
}
# Same layout as TORCH_INDEX
TORCH_MIRRORS = {
    "Nanjing University": "https://mirror.nju.edu.cn/pytorch/whl",
    "Shanghai Jiao Tong University": "https://mirror.sjtu.edu.cn/pytorch-wheels",
}

LATENCY_TRIES = 3
SAMPLE_SECONDS = 3
SAMPLE_BYTES = 64 * 1024 ** 2
TIMEOUT_SECONDS = 10
# Only the mirrors that answer first are worth a download test.
CANDIDATES = 3
# An official source this fast is used without testing the mirrors. Strict, because from mainland China
# it often keeps its first speed only for some seconds.
FAST_ENOUGH_SECONDS = 60
# Otherwise a mirror has to save at least this share of the time.
MIN_SAVING = 0.2
# Slower than this (seconds), the source of the last installation is tested again.
REMEMBERED_LATENCY = 2


class Source(NamedTuple):
    """One index to test. size and rounds describe a full install: bytes, and requests that wait for each other."""
    name: str
    url: str  # what the installer uses
    index: str  # what is tested, with the build tag of PyTorch
    package: str
    size: int
    rounds: int


class Result(NamedTuple):
    latency: float = float("inf")  # seconds
    speed: float = 0  # bytes per second, 0 when unusable or not tested

    def seconds(self, source: Source) -> float:
        return self.latency * source.rounds + source.size / self.speed if self.speed else float("inf")


class Sources(NamedTuple):
    """Index URLs for one install; None is the official source, or the index the user configured."""
    pypi: str | None = None
    torch: str | None = None


def measure_latency(url: str) -> float:
    """Best of a few answers of the index, through the same system proxy that uv and pip use."""
    best = float("inf")
    for _ in range(LATENCY_TRIES):
        start = time.monotonic()
        try:
            # Some mirrors refuse the default name of Python's HTTP client.
            request = urllib.request.Request(url, headers={"User-Agent": "VideoLingo"})
            with urllib.request.urlopen(request, timeout=5) as response:
                response.read(1)
        except (OSError, ValueError):
            if best == float("inf"):
                break  # blocked: more tries only cost time
            continue
        best = min(best, time.monotonic() - start)
    return best


def measure_speed(index: str, package: str) -> float:
    """Bytes per second of a real download, stopped after a few seconds; 0 when it fails.

    pip downloads because PyPI serves files from another host than its index, because some
    mirrors only serve files to installers, and because it can report its progress.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        command = [sys.executable, "-m", "pip", "download", package, "--no-deps", "--no-cache-dir",
                   "--only-binary", ":all:", "--retries", "0", "--timeout", "8", "--progress-bar", "raw",
                   "--disable-pip-version-check", "--index-url", index, "--dest", folder]
        env = {**os.environ, "TMP": folder, "TEMP": folder, "TMPDIR": folder}
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        except OSError:
            return 0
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


def measure_sources(groups: dict[str, list[Source]]) -> dict[str, dict[Source, Result]]:
    """Results per group; the first source of a group is the official one.

    Everything that can run side by side does: all latencies, then the official downloads, then,
    only where the official source is slow, the downloads of the closest mirrors.
    """
    results = {label: {source: Result() for source in sources} for label, sources in groups.items()}

    def download(pairs):
        speeds = pool.map(lambda pair: measure_speed(pair[1].index, pair[1].package), pairs)
        for (label, source), speed in zip(pairs, speeds):
            results[label][source] = results[label][source]._replace(speed=speed)

    with ThreadPoolExecutor(max_workers=16) as pool:
        everything = [(label, source) for label, sources in groups.items() for source in sources]
        urls = [f"{source.index}/{source.package.partition('==')[0]}/" for _, source in everything]
        for (label, source), latency in zip(everything, pool.map(measure_latency, urls)):
            results[label][source] = Result(latency)
        reachable = lambda label, source: results[label][source].latency < float("inf")
        download([(label, sources[0]) for label, sources in groups.items() if reachable(label, sources[0])])
        candidates = []
        for label, (official, *mirrors) in groups.items():
            if results[label][official].seconds(official) > FAST_ENOUGH_SECONDS:
                closest = sorted(mirrors, key=lambda source: results[label][source].latency)[:CANDIDATES]
                candidates += [(label, source) for source in closest if reachable(label, source)]
        download(candidates)
    return results


def recommend(results: dict[Source, Result]) -> Source:
    official, *mirrors = results
    seconds = {source: result.seconds(source) for source, result in results.items()}
    fastest = min(mirrors, key=seconds.get, default=official)
    if seconds[official] <= FAST_ENOUGH_SECONDS or seconds[fastest] == float("inf"):
        return official
    return fastest if seconds[fastest] < (1 - MIN_SAVING) * seconds[official] else official


def print_table(rows: list[list[str]]) -> None:
    """Aligned columns; Chinese and Japanese characters take two cells of a terminal."""
    def width(text):
        return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)

    widths = [max(width(row[i]) for row in rows) for i in range(len(rows[0]))]
    line = "  +" + "+".join("-" * (w + 2) for w in widths) + "+"
    print(line)
    for number, row in enumerate(rows):
        print("  |" + "|".join(f" {cell}{' ' * (w - width(cell))} " for cell, w in zip(row, widths)) + "|")
        if number == 0:
            print(line)
    print(line, flush=True)


def print_results(label: str, results: dict[Source, Result]) -> None:
    rows = [[label, t("Latency"), t("Speed"), t("Estimated download")]]
    for source, result in sorted(results.items(), key=lambda item: (item[1].seconds(item[0]), item[1].latency)):
        latency = f"{result.latency * 1000:.0f} ms" if result.latency < float("inf") else t("unavailable")
        speed = f"{result.speed / 1e6:.1f} MB/s" if result.speed else "-"
        minutes = t("about {minutes} min").format(minutes=max(1, round(result.seconds(source) / 60))) if result.speed else "-"
        rows.append([t(source.name), latency, speed, minutes])
    print_table(rows)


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


def source_groups(torch_tag: str | None, torch_version: str, custom_index: bool) -> dict[str, list[Source]]:
    groups = {}
    if not custom_index:
        groups["PyPI"] = [Source(name, url, url, "scipy", 800 * 10 ** 6, 30)
                          for name, url in {"official source": PYPI, **PYPI_MIRRORS}.items()]
    if torch_tag:
        size = (250 if torch_tag == "cpu" else 3500) * 10 ** 6
        groups["PyTorch"] = [Source(name, url, f"{url}/{torch_tag}", f"torch=={torch_version}", size, 5)
                             for name, url in {"official source": TORCH_INDEX, **TORCH_MIRRORS}.items()]
    return groups


def choose_sources(mode: str, torch_tag: str | None, torch_version: str, custom_index: bool = False,
                   remembered: dict[str, str | None] | None = None) -> Sources:
    """Pick the package sources for one install.

    mode: "direct" uses the official sources, "mirror" the fastest mirrors, "auto" takes the
    recommendation, "ask" lets a user at a terminal confirm it. torch_tag is None when PyTorch comes
    from PyPI (macOS) or is already installed. custom_index: the user configured an index, which is kept.
    remembered: sources of the last installation, used again without a test while they answer.
    """
    if custom_index and mode != "direct":
        print("  " + t("You have configured your own package index; keeping it."))
    groups = source_groups(torch_tag, torch_version, custom_index)
    if mode == "direct" or not groups:
        return Sources()

    urls = {}
    if mode in ("auto", "ask"):
        for label, url in (remembered or {}).items():
            source = next((source for source in groups.get(label, []) if source.url == (url or groups[label][0].url)), None)
            if source and measure_latency(f"{source.index}/{source.package.partition('==')[0]}/") < REMEMBERED_LATENCY:
                print("  " + t("Using the source of the last installation: {source}").format(source=f"{label}: {t(source.name)}"))
                urls[label] = url
                del groups[label]
    if groups:
        urls.update(compare_sources(mode, groups))
    return Sources(urls.get("PyPI"), urls.get("PyTorch"))


def compare_sources(mode: str, groups: dict[str, list[Source]]) -> dict[str, str | None]:
    print("  " + t("Testing latency and download speed..."), flush=True)
    if mode == "mirror":
        # Without the official source the closest mirrors are always compared.
        results = measure_sources({label: [Source(*sources[0][:2], "", *sources[0][3:]), *sources[1:]]
                                for label, sources in groups.items()})
    else:
        results = measure_sources(groups)
    for label in groups:
        print_results(label, {source: result for source, result in results[label].items() if source.index})

    def fastest_mirror(label):
        official, *mirrors = groups[label]
        ranked = {source: results[label][source] for source in mirrors}
        available = [source for source, result in ranked.items() if result.latency < float('inf')]
        if not available and mode == 'mirror':
            raise SystemExit(f"{label}: {t('mirror')} {t('unavailable')}")
        return min(available, key=lambda source: (ranked[source].seconds(source), ranked[source].latency), default=official)

    official = {label: sources[0] for label, sources in groups.items()}
    mirrors = {label: fastest_mirror(label) for label in groups}
    chosen = mirrors
    if mode != "mirror":
        chosen = {label: recommend(results[label]) for label in groups}
        text = lambda choice: ", ".join(f"{label}: {t(source.name)}" for label, source in choice.items())
        print("  " + t("Recommended: {sources}").format(sources=text(chosen)))
        if mode == "ask" and sys.stdin and sys.stdin.isatty():
            choices = [chosen, *(choice for choice in (official, mirrors) if choice != chosen)]
            chosen = choices[ask([text(choice) for choice in choices])]
    return {label: None if source == official[label] else source.url for label, source in chosen.items()}
