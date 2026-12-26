"""Package source selection and the language of the setup scripts."""
import pytest

import network_check as network
from network_check import Result, Sources
from translations import translations

FAST, SLOW, DOWN = Result(0.05, 50e6), Result(0.3, 0.5e6), Result(float("inf"), 0)


def _measurements(monkeypatch, **results):
    """results: pypi, pypi_mirror, torch, torch_mirror"""
    tested = []

    def measure(index, package):
        tested.append(index)
        kind = "torch" if package.startswith("torch==") else "pypi"
        mirror = index.startswith((network.PYPI_MIRROR, network.TORCH_MIRROR))
        return results[kind + ("_mirror" if mirror else "")]

    monkeypatch.setattr(network, "measure", measure)
    return tested


@pytest.mark.parametrize("pypi,pypi_mirror,torch,torch_mirror,expected", [
    (SLOW, FAST, SLOW, FAST, Sources(network.PYPI_MIRROR, True)),
    (FAST, SLOW, FAST, SLOW, Sources(None, False)),
    (FAST, FAST, FAST, FAST, Sources(None, False)),  # no clear gain: stay on the official source
    (FAST, FAST, SLOW, FAST, Sources(None, True)),  # each source is judged on its own
    (DOWN, SLOW, DOWN, SLOW, Sources(network.PYPI_MIRROR, True)),
    (DOWN, DOWN, DOWN, DOWN, Sources(None, False)),
])
def test_auto_takes_the_faster_source(monkeypatch, pypi, pypi_mirror, torch, torch_mirror, expected):
    _measurements(monkeypatch, pypi=pypi, pypi_mirror=pypi_mirror, torch=torch, torch_mirror=torch_mirror)
    assert network.choose_sources("auto", "cu128", "2.8.0") == expected


def test_latency_counts_even_with_the_same_speed(monkeypatch):
    far = Result(2.0, 50e6)
    _measurements(monkeypatch, pypi=far, pypi_mirror=FAST)
    assert network.choose_sources("auto", None, "2.8.0") == Sources(network.PYPI_MIRROR, False)


@pytest.mark.parametrize("answer,expected", [
    ("", Sources(network.PYPI_MIRROR, False)),
    ("2", Sources(None, False)),
    ("3", Sources(network.PYPI_MIRROR, True)),
    ("9\n2", Sources(None, False)),
])
def test_user_can_overrule_the_recommendation(monkeypatch, answer, expected):
    _measurements(monkeypatch, pypi=SLOW, pypi_mirror=FAST, torch=FAST, torch_mirror=SLOW)
    monkeypatch.setattr(network.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    answers = iter(answer.split("\n"))
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert network.choose_sources("ask", "cu128", "2.8.0") == expected


def test_ask_without_a_terminal_takes_the_recommendation(monkeypatch):
    _measurements(monkeypatch, pypi=SLOW, pypi_mirror=FAST)
    monkeypatch.setattr(network.sys, "stdin", None)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("must not prompt"))
    assert network.choose_sources("ask", None, "2.8.0") == Sources(network.PYPI_MIRROR, False)


def test_fixed_modes_and_a_custom_index_are_not_tested(monkeypatch):
    tested = _measurements(monkeypatch, torch=SLOW, torch_mirror=FAST)
    assert network.choose_sources("direct", "cu128", "2.8.0") == Sources(None, False)
    assert network.choose_sources("mirror", "cu128", "2.8.0") == Sources(network.PYPI_MIRROR, True)
    assert network.choose_sources("auto", None, "2.8.0", custom_index=True) == Sources(None, False)
    assert tested == []
    assert network.choose_sources("auto", "cpu", "2.8.0", custom_index=True) == Sources(None, True)
    assert tested == [network.TORCH_INDEX + "/cpu", network.TORCH_MIRROR + "/cpu"]


def test_speed_is_read_from_pip_progress(monkeypatch):
    import io

    class Pip:
        stdout = io.StringIO("Collecting scipy\nProgress 1000 of 9000000\nProgress 5001000 of 9000000\n")
        kill = wait = lambda self: None

    commands = []
    monkeypatch.setattr(network.subprocess, "Popen", lambda command, **kwargs: commands.append(command) or Pip())
    clock = iter([10.0, 12.0])
    monkeypatch.setattr(network.time, "monotonic", lambda: next(clock))
    assert network.measure_speed("https://mirror.example/simple", "scipy") == 2_500_000
    assert commands[0][1:4] == ["-m", "pip", "download"]


def test_latency_is_the_best_of_three_and_tolerates_a_failure(monkeypatch):
    import io

    answers = iter([OSError("reset"), io.BytesIO(b"x"), io.BytesIO(b"x")])

    def urlopen(url, timeout):
        answer = next(answers)
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(network.urllib.request, "urlopen", urlopen)
    clock = iter([0, 10, 17, 20, 20.5])
    monkeypatch.setattr(network.time, "monotonic", lambda: next(clock))
    assert network.measure_latency("https://mirror.example/simple/") == 0.5


def test_an_unreachable_index_is_not_downloaded_from(monkeypatch):
    def blocked(url):
        raise OSError("connection reset")

    monkeypatch.setattr(network, "measure_latency", blocked)
    monkeypatch.setattr(network, "measure_speed", lambda *args: pytest.fail("must not download"))
    assert not network.measure("https://blocked.example/simple", "scipy").speed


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
