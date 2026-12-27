"""Package source selection, uv commands and the language of the setup scripts."""
import io
import subprocess
import sys

import pytest

import network_check as network
import package_manager
from network_check import Sources
from translations import translations

FAST, SLOW, DOWN = (0.05, 100e6), (0.3, 0.5e6), (float("inf"), 0)
TSINGHUA = network.PYPI_MIRRORS["Tsinghua"]
NANJING = network.TORCH_MIRRORS["Nanjing University"]


def _network(monkeypatch, pypi=FAST, torch=FAST, **mirrors):
    """Answers of the official sources, and of mirrors by the start of their name; other mirrors are down."""
    answers = {network.PYPI: pypi, network.TORCH_INDEX: torch}
    for name, answer in mirrors.items():
        answers[{**network.PYPI_MIRRORS, **network.TORCH_MIRRORS}[name.replace("_", " ")]] = answer
    downloads = []

    def answer(url):
        return next((value for base, value in answers.items() if url.startswith(base)), DOWN)

    monkeypatch.setattr(network, "measure_latency", lambda url: answer(url)[0])
    monkeypatch.setattr(network, "measure_speed", lambda index, package: downloads.append(index) or answer(index)[1])
    return downloads


@pytest.mark.parametrize("pypi,mirror,expected", [
    (SLOW, FAST, TSINGHUA),
    (DOWN, SLOW, TSINGHUA),
    (DOWN, DOWN, None),
    ((0.1, 3e6), (0.1, 3.2e6), None),  # no clear gain: stay on the official source
    ((8.0, 50e6), FAST, TSINGHUA),  # latency counts even with the same speed
])
def test_auto_takes_the_faster_source(monkeypatch, pypi, mirror, expected):
    _network(monkeypatch, pypi=pypi, Tsinghua=mirror)
    assert network.choose_sources("auto", None, "2.8.0") == Sources(expected)


def test_a_fast_official_source_is_used_without_testing_mirrors(monkeypatch):
    downloads = _network(monkeypatch, Tsinghua=FAST, Nanjing_University=FAST)
    assert network.choose_sources("auto", "cu128", "2.8.0") == Sources()
    assert sorted(downloads) == sorted([network.PYPI, network.TORCH_INDEX + "/cu128"])


def test_each_source_is_judged_on_its_own(monkeypatch):
    _network(monkeypatch, torch=SLOW, Nanjing_University=FAST)
    assert network.choose_sources("auto", "cu128", "2.8.0") == Sources(None, NANJING)


def test_only_the_closest_mirrors_are_downloaded_from(monkeypatch):
    names = ["Tsinghua", "Alibaba Cloud", "Huawei Cloud", "Tencent Cloud", "BFSU"]
    answers = {name.replace(" ", "_"): (0.1 * number, number * 1e7) for number, name in enumerate(names, 1)}
    downloads = _network(monkeypatch, pypi=SLOW, **answers)
    assert network.choose_sources("auto", None, "2.8.0").pypi == network.PYPI_MIRRORS["Huawei Cloud"]
    assert set(downloads) == {network.PYPI, *(network.PYPI_MIRRORS[name] for name in names[:3])}


@pytest.mark.parametrize("answer,expected", [
    ("", Sources(TSINGHUA, None)), ("2", Sources()), ("3", Sources(TSINGHUA, NANJING)), ("9\n2", Sources()),
])
def test_user_can_overrule_the_recommendation(monkeypatch, answer, expected):
    _network(monkeypatch, pypi=SLOW, Tsinghua=FAST, Nanjing_University=SLOW)
    monkeypatch.setattr(network.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    answers = iter(answer.split("\n"))
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert network.choose_sources("ask", "cu128", "2.8.0") == expected


def test_ask_without_a_terminal_takes_the_recommendation(monkeypatch):
    _network(monkeypatch, pypi=SLOW, Tsinghua=FAST)
    monkeypatch.setattr(network.sys, "stdin", None)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("must not prompt"))
    assert network.choose_sources("ask", None, "2.8.0") == Sources(TSINGHUA)


def test_mirror_mode_never_uses_the_official_source(monkeypatch):
    downloads = _network(monkeypatch, Tsinghua=SLOW, BFSU=FAST, Nanjing_University=SLOW)
    assert network.choose_sources("mirror", "cpu", "2.8.0") == Sources(network.PYPI_MIRRORS["BFSU"], NANJING)
    assert not any(index.startswith((network.PYPI, network.TORCH_INDEX)) for index in downloads)


def test_forced_mirror_needs_a_reachable_source(monkeypatch):
    _network(monkeypatch)
    with pytest.raises(SystemExit, match='PyPI'):
        network.choose_sources('mirror', None, '2.8.0')


def test_direct_mode_and_a_custom_index_are_not_tested(monkeypatch):
    downloads = _network(monkeypatch, torch=SLOW, Nanjing_University=FAST)
    assert network.choose_sources("direct", "cu128", "2.8.0") == Sources()
    assert network.choose_sources("auto", None, "2.8.0", custom_index=True) == Sources()
    assert downloads == []
    assert network.choose_sources("auto", "cpu", "2.8.0", custom_index=True) == Sources(None, NANJING)
    assert all(index.endswith("/cpu") for index in downloads)


@pytest.mark.parametrize("latency,used_again", [(0.1, True), (5.0, False), (float("inf"), False)])
def test_the_last_source_is_used_again_while_it_answers(monkeypatch, latency, used_again):
    bfsu = network.PYPI_MIRRORS["BFSU"]
    downloads = _network(monkeypatch, Tsinghua=FAST, BFSU=(latency, 50e6), pypi=SLOW)
    remembered = {"PyPI": bfsu, "PyTorch": None}
    sources = network.choose_sources("ask", "cu128", "2.8.0", remembered=remembered)
    assert sources == Sources(bfsu if used_again else TSINGHUA, None)
    assert bool(downloads) is not used_again
    downloads.clear()
    network.choose_sources("mirror", None, "2.8.0", remembered=remembered)
    assert downloads  # an explicit choice is not replaced


def test_sources_are_remembered_per_computer(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(package_manager, "cache_folder", lambda: tmp_path / "VideoLingo")
    assert package_manager.load_sources() == {}
    package_manager.save_sources({"PyPI": TSINGHUA, "PyTorch": None})
    package_manager.save_sources({"PyPI": None})
    assert package_manager.load_sources() == {"PyPI": None, "PyTorch": None}
    os.utime(tmp_path / "VideoLingo" / "sources.json", (0, 0))
    assert package_manager.load_sources() == {}


def test_table_columns_line_up_with_wide_characters(capsys):
    network.print_table([["PyPI", "延迟"], ["清华大学", "50 ms"]])
    border, header, _, row, _ = capsys.readouterr().out.splitlines()
    cells = lambda line: sum(2 if ord(char) > 0x2E80 else 1 for char in line)
    assert cells(header) == cells(row) == len(border)


def test_speed_is_read_from_pip_progress(monkeypatch):
    class Pip:
        stdout = io.StringIO("Collecting scipy\nProgress 1000 of 9000000\nProgress 5001000 of 9000000\n")
        kill = wait = lambda self: None

    commands = []
    monkeypatch.setattr(network.subprocess, "Popen", lambda command, **kwargs: commands.append(command) or Pip())
    clock = iter([10.0, 12.0])
    monkeypatch.setattr(network.time, "monotonic", lambda: next(clock))
    assert network.measure_speed("https://mirror.example/simple", "scipy") == 2_500_000
    assert commands[0][1:4] == ["-m", "pip", "download"]


def test_latency_is_the_best_answer_and_a_blocked_source_is_given_up(monkeypatch):
    answers = [io.BytesIO(b"x"), OSError("reset"), io.BytesIO(b"x"), OSError("blocked")]

    def urlopen(url, timeout):
        answer = answers.pop(0)
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(network.urllib.request, "urlopen", urlopen)
    clock = iter([0, 7, 10, 20, 20.5, 30])
    monkeypatch.setattr(network.time, "monotonic", lambda: next(clock))
    assert network.measure_latency("https://mirror.example/simple/") == 0.5
    assert network.measure_latency("https://blocked.example/simple/") == float("inf")
    assert not answers


# ------------------------------------------------------------------
# uv
# ------------------------------------------------------------------

def _commands(monkeypatch, uv="uv", settings="", fail=()):
    monkeypatch.setattr(package_manager, "find_uv", lambda: uv)
    monkeypatch.setattr(package_manager.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=settings))
    commands = []

    def run(command, env):
        commands.append(command)
        if command[0] in fail:
            raise subprocess.CalledProcessError(1, command)

    return commands, run


def test_uv_upgrades_only_what_was_asked_for(monkeypatch):
    commands, run = _commands(monkeypatch)
    package_manager.install(["yt-dlp>=2026.6", "ruamel.yaml"], index="https://mirror.example/simple", upgrade=True, run=run)
    assert commands == [["uv", "pip", "install", "--python", sys.executable, "--default-index",
                         "https://mirror.example/simple", "--upgrade-package", "yt-dlp",
                         "--upgrade-package", "ruamel.yaml", "yt-dlp>=2026.6", "ruamel.yaml"]]


def test_uv_follows_the_pip_settings_of_the_user(monkeypatch):
    commands, run = _commands(monkeypatch, settings=(
        "global.index-url='https://own.example/simple'\nglobal.extra-index-url='https://more.example/simple'\n"
        "install.trusted-host='own.example'\n:env:.index-url='https://env.example/simple'\n"))
    assert package_manager.has_custom_index()
    package_manager.install(["demo"], run=run)
    assert commands[0][5:] == ["--default-index", "https://env.example/simple", "--index", "https://more.example/simple",
                               "--allow-insecure-host", "own.example", "demo"]
    # The index of one step, such as the PyTorch one, is used alone.
    package_manager.install(["torch"], index="https://torch.example/cu128", reinstall=["torch"], run=run)
    assert commands[1][5:] == ["--default-index", "https://torch.example/cu128", "--reinstall-package", "torch", "torch"]


@pytest.mark.parametrize("uv,fail,used", [(None, (), ["pip"]), ("uv", ("uv",), ["uv", "pip"])])
def test_pip_is_only_the_fallback(monkeypatch, uv, fail, used):
    commands, run = _commands(monkeypatch, uv=uv, fail=fail)
    package_manager.install(["torch"], index="https://torch.example", reinstall=["torch"], run=run)
    assert ["uv" if command[0] == "uv" else command[2] for command in commands] == used
    assert commands[-1][-4:] == ["--index-url", "https://torch.example", "--force-reinstall", "torch"]


def test_yt_dlp_is_updated_at_most_once_a_day(monkeypatch, tmp_path):
    import os
    import core._1_ytdlp as module

    calls = []
    monkeypatch.setattr(module.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(module.package_manager, "load_sources", lambda: {"PyPI": "https://mirror.example/simple"})
    monkeypatch.setattr(module.package_manager, "install", lambda *a, **k: calls.append((a, k)))
    module.update_ytdlp()
    module.update_ytdlp()
    assert calls == [((["yt-dlp"],), {"upgrade": True, "index": "https://mirror.example/simple"})]
    os.utime(tmp_path / ".yt-dlp-checked", (0, 0))
    module.update_ytdlp()
    assert len(calls) == 2


# ------------------------------------------------------------------
# Language
# ------------------------------------------------------------------

@pytest.mark.parametrize("system,expected", [
    ("zh_CN", "zh-CN"), ("zh-Hans-CN", "zh-CN"), ("zh_TW.UTF-8", "zh-HK"), ("zh-Hant-HK", "zh-HK"),
    ("ja_JP.eucJP", "ja"), ("ca_ES@valencia", "en"), ("de_DE.UTF-8", "en"), ("C", "en"), (None, "en"),
])
def test_setup_scripts_follow_the_system_language(monkeypatch, system, expected):
    monkeypatch.delenv("VIDEOLINGO_LANG", raising=False)
    monkeypatch.setattr(translations, "_system_locale", lambda: system)
    assert translations.get_system_language.__wrapped__() == expected


def test_setup_text_never_fails(monkeypatch):
    monkeypatch.setattr(translations, "get_system_language", lambda: "zh-CN")
    assert translations.system_translate("Install PyTorch") == "安装 PyTorch"
    assert translations.system_translate("no such text") == "no such text"
    monkeypatch.setattr(translations, "get_system_language", lambda: "missing-file")
    assert translations.system_translate("Install PyTorch") == "Install PyTorch"


def test_every_source_name_is_translated():
    names = {"official source", *network.PYPI_MIRRORS, *network.TORCH_MIRRORS}
    for language in translations.SUPPORTED_LANGUAGES:
        assert names <= set(translations.load_translations(language))
