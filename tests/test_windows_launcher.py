"""The launcher: OneKeyStart.bat through the real Windows batch parser, and start.py."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import start


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "nt", reason="Requires the Windows CMD parser")
@pytest.mark.parametrize("arguments,status", [([], 0), ([], 3), (["--check-only"], 0), (["--check-only"], 1)])
def test_batch_file_calls_start_and_keeps_its_status(tmp_path, arguments, status):
    folder = tmp_path / "path with spaces & (x)"
    tools = folder / "tools"
    tools.mkdir(parents=True)
    shutil.copy(ROOT / "OneKeyStart.bat", folder)
    # A stand-in for uv that records how it was called.
    (tools / "uv.cmd").write_text(f'@echo off\r\n> "%~dp0calls.txt" echo %*\r\nexit /b {status}\r\n')
    system = os.environ["SystemRoot"] + "\\System32"
    env = {**os.environ, "PATH": f"{tools};{system};{system}\\WindowsPowerShell\\v1.0", "USERPROFILE": str(folder)}
    comspec = os.environ.get("ComSpec", "cmd.exe")
    result = subprocess.run(
        f'"{comspec}" /d /s /c ""{folder / "OneKeyStart.bat"}" {" ".join(arguments)}"',
        env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert not result.stderr, result.stderr
    call = (tools / "calls.txt").read_text().strip()
    assert call.startswith("run --no-project --python 3.12 ")
    if arguments:
        assert '--offline --no-python-downloads start.py --check' in call
    assert call.endswith("--check" if arguments else '.log"')


def test_shared_setup_prints_the_matching_start_command(monkeypatch, capsys):
    import setup_env as setup
    monkeypatch.setattr(setup, 'configure_utf8_console', lambda: None)
    monkeypatch.setattr(setup, 'install_uv', lambda: None)
    monkeypatch.setattr(setup, 'create_venv', lambda target, yes: setup.venv_python(target))
    monkeypatch.setattr(setup, 'run_installer', lambda *args: None)
    monkeypatch.setattr(sys, 'argv', ['setup_env.py', '--shared'])
    setup.main()
    assert 'uv run start.py --shared' in capsys.readouterr().out


def test_app_output_reaches_the_console_and_the_log(tmp_path, capsys):
    log = tmp_path / "log with ' quote.log"
    code = "import sys; print('中文与 café'); print('second line', file=sys.stderr); sys.exit(4)"
    assert start.launch([sys.executable, "-c", code], str(log)) == 4
    raw = log.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert sorted(raw.decode("utf-8").splitlines()) == ["second line", "中文与 café"]
    assert sorted(capsys.readouterr().out.splitlines()) == ["second line", "中文与 café"]


@pytest.mark.parametrize("usable,shared,conda_name,expected", [
    (("shared", "local", "conda"), False, "videolingo", "local"),
    (("shared", "local", "conda"), True, "videolingo", "shared"),
    (("shared", "conda"), False, "videolingo", "conda"),
    (("shared", "conda"), False, "base", None),  # the shared environment is used only on request
    (("local",), True, None, None),
])
def test_environment_order(monkeypatch, tmp_path, usable, shared, conda_name, expected):
    folders = {name: tmp_path / name for name in ("shared", "local", "conda")}
    monkeypatch.setattr(start, "SHARED_VENV", folders["shared"])
    monkeypatch.setattr(start, "LOCAL_VENV", folders["local"])
    monkeypatch.setenv("CONDA_PREFIX", str(folders["conda"]))
    monkeypatch.setenv("CONDA_DEFAULT_ENV", conda_name or "")
    monkeypatch.setattr(start, "python_version_ok", lambda exe: any(exe.is_relative_to(folders[name]) for name in usable))
    found = start.find_environment(shared)
    assert (found and found[0]) == (folders[expected] if expected else None)


def test_other_python_installations_stay_out(monkeypatch, tmp_path):
    from setup_env import runtime_env, venv_python
    python = venv_python(tmp_path)
    python.parent.mkdir()
    (tmp_path / "pyvenv.cfg").touch()
    monkeypatch.setenv("PYTHONPATH", "elsewhere")
    monkeypatch.setenv("PYTHONHOME", "elsewhere")
    env = runtime_env(python)
    assert "PYTHONPATH" not in env and "PYTHONHOME" not in env and env["PYTHONNOUSERSITE"] == "1"
    assert env["PATH"].split(os.pathsep)[0] == str(python.parent)
    assert env["VIRTUAL_ENV"] == str(tmp_path)
    assert os.environ["PYTHONPATH"] == "elsewhere"  # nothing outside the new process changes

@pytest.mark.parametrize("name,script", [("shared", "setup_env.py"), ("local", "setup_env.py"), ("conda", "installer.py")])
def test_repair_uses_the_installer_of_the_environment(monkeypatch, tmp_path, name, script):
    folders = {key: tmp_path / key for key in ("shared", "local", "conda")}
    monkeypatch.setattr(start, "SHARED_VENV", folders["shared"])
    monkeypatch.setattr(start, "LOCAL_VENV", folders["local"])
    calls = []
    monkeypatch.setattr(start.subprocess, "run", lambda command, **kwargs: calls.append(command) or subprocess.CompletedProcess(command, 0))
    assert start.install(folders[name], folders[name] / "python") == 0
    assert calls[0][1] == script
    assert ("--shared" in calls[0]) is (name == "shared")
    assert calls[0][-3:] == ["--yes", "--network", "ask"]
