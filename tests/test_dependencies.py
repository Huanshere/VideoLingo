"""Regression checks for staged installation and shared audio decoding."""
import ast
import importlib.util
import io
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from types import SimpleNamespace
import wave

import pytest

from network_check import Sources

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('installer', ROOT / 'installer.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


@pytest.fixture(autouse=True)
def without_uv(monkeypatch):
    """The commands are compared in pip's form; test_setup_network.py covers the ones of uv."""
    monkeypatch.setattr(installer.package_manager, 'find_uv', lambda: None)


@pytest.mark.parametrize('cuda,tag', [((13, 4),'cu128'), ((12, 8),'cu128'), ((12, 6),'cu126'), (None,'cu126')])
def test_cuda_index(monkeypatch, cuda, tag):
    monkeypatch.setattr(installer, 'detect_cuda_version_from_smi', lambda: cuda)
    assert installer.detect_torch_index().endswith('/' + tag)


@pytest.mark.parametrize('output', ['CUDA Version: 13.3', 'CUDA UMD Version: 13.3'])
def test_driver_cuda_output_formats(monkeypatch, output):
    monkeypatch.setattr(installer, 'nvidia_smi', lambda: output)
    assert installer.detect_cuda_version_from_smi() == (13, 3)


def test_noto_lookup_uses_font_family(monkeypatch):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(installer.shutil, 'which', lambda _: '/usr/bin/fc-match')
    def match(cmd, **kwargs):
        assert cmd == ['fc-match', 'Noto Sans CJK SC']
        return subprocess.CompletedProcess(cmd, 0, stdout='NotoSansCJK-Regular.ttc: "Noto Sans CJK SC"', stderr='')
    monkeypatch.setattr(installer.subprocess, 'run', match)
    assert installer.noto_cjk_font_available()


def test_requirements_exclude_staged_torch():
    names = {installer.requirement_name(r) for r in installer.read_base_requirements()}
    assert not names.intersection({'torch', 'torchaudio', 'torchvision'})
    assert {'qwen-asr', 'mlx-audio', 'spacy'} <= names
    # WhisperX is optional and has its own installer step.
    assert not names.intersection({'whisperx', 'torchcodec', 'pyannote-audio', 'ctranslate2'})
    assert not names.intersection({'moviepy', 'replicate', 'resampy'})


def _platform_requirements(system, machine):
    from packaging.requirements import Requirement
    env = {'sys_platform': {'Darwin': 'darwin', 'Linux': 'linux', 'Windows': 'win32'}[system],
           'platform_machine': machine, 'python_version': '3.12'}
    reqs = {}
    for raw in installer.read_base_requirements():
        req = Requirement(raw)
        if not req.marker or req.marker.evaluate(env):
            reqs.setdefault(req.name, []).append(req)
    return reqs


@pytest.mark.parametrize('system,machine,engine,transformers_major', [
    ('Darwin', 'arm64', 'mlx-audio', '5'),
    ('Darwin', 'x86_64', 'qwen-asr', '4'),
    ('Linux', 'x86_64', 'qwen-asr', '4'),
    ('Windows', 'AMD64', 'qwen-asr', '4'),
])
def test_qwen_asr_requirements_follow_platform(monkeypatch, system, machine, engine, transformers_major):
    reqs = _platform_requirements(system, machine)
    other = {'mlx-audio', 'qwen-asr'} - {engine}
    assert engine in reqs and not other.intersection(reqs)
    assert len(reqs['transformers']) == len(reqs['huggingface-hub']) == 1
    assert reqs['transformers'][0].specifier.contains(transformers_major + '.99')
    assert ('nagisa' in reqs) == (engine == 'mlx-audio')
    monkeypatch.setattr(installer.platform, 'system', lambda: system)
    monkeypatch.setattr(installer.platform, 'machine', lambda: machine)
    assert installer.qwen_asr_package() == engine


@pytest.mark.parametrize('system,machine,release,expected', [
    ('Darwin', 'x86_64', '13.6', None),
    ('Darwin', 'ppc', '13.6', 'Unsupported Mac processor'),
    ('Darwin', 'arm64', '13.6.1', 'macOS 14 or newer'),
    ('Darwin', 'arm64', '14.5', None),
    ('Darwin', 'arm64', '26.0', None),
    ('Linux', 'x86_64', '', None),
    ('Windows', 'AMD64', '', None),
])
def test_unsupported_platform(monkeypatch, system, machine, release, expected):
    monkeypatch.setattr(installer.platform, 'system', lambda: system)
    monkeypatch.setattr(installer.platform, 'machine', lambda: machine)
    monkeypatch.setattr(installer.platform, 'mac_ver', lambda: (release, ('', '', ''), ''))
    reason = installer.unsupported_platform()
    assert (reason is None) if expected is None else (expected in reason)


def test_install_all_stops_before_pip_on_unsupported_platform(monkeypatch, capsys):
    monkeypatch.setattr(installer, 'unsupported_platform', lambda: 'Unsupported macOS CPU architecture')
    monkeypatch.setattr(installer, 'install_bootstrap', lambda: pytest.fail('pip must not run'))
    args = installer.build_parser().parse_args([])
    assert installer.install_all(args) == 1
    assert 'ERROR: Unsupported macOS CPU architecture' in capsys.readouterr().out


@pytest.mark.parametrize('health_status,has_install_state', [(0, True), (1, False)])
def test_install_state_records_only_successful_setup(tmp_path, monkeypatch, health_status, has_install_state):
    monkeypatch.setattr(installer, 'STATE_FILE', tmp_path / '.videolingo-install.json')
    monkeypatch.setattr(installer, 'unsupported_platform', lambda: None)
    for name in ('choose_package_sources', 'install_bootstrap', 'install_torch',
                 'install_base_requirements', 'install_project_metadata',
                 'install_linux_noto_fonts', 'print_asr_summary', 'print_storage_report'):
        monkeypatch.setattr(installer, name, lambda *args, **kwargs: Sources())
    monkeypatch.setattr(installer, 'prepare_ffmpeg', lambda: True)
    monkeypatch.setattr(installer, 'health_check', lambda **kwargs: health_status)

    args = installer.build_parser().parse_args(['--skip-demucs'])
    assert installer.install_all(args) == health_status
    assert installer.STATE_FILE.exists() is has_install_state


@pytest.mark.parametrize('flags,mode', [
    (['--auto-mirror'], 'auto'), (['--network', 'ask'], 'ask'), (['--network', 'mirror', '--auto-mirror'], 'mirror'),
])
@pytest.mark.parametrize('ready', [False, True])
def test_installed_torch_is_not_tested_for_a_source(monkeypatch, flags, mode, ready):
    monkeypatch.setattr(installer, 'torch_ready', lambda backend: ready)
    monkeypatch.setattr(installer, 'torch_index', lambda backend: installer.TORCH_INDEX + '/cu128')
    monkeypatch.setattr(installer.package_manager, 'has_custom_index', lambda: False)
    calls, saved, sources = [], [], Sources('https://mirror.example/simple', None)
    monkeypatch.setattr(installer, 'choose_sources', lambda *args: calls.append(args) or sources)
    monkeypatch.setattr(installer.package_manager, 'load_sources', lambda: {'PyPI': None})
    monkeypatch.setattr(installer.package_manager, 'save_sources', saved.append)
    assert installer.choose_package_sources(installer.build_parser().parse_args(flags)) is sources
    assert calls == [(mode, None if ready else 'cu128', '2.8.0', False, {'PyPI': None})]
    assert saved == [{'PyPI': sources.pypi} if ready else {'PyPI': sources.pypi, 'PyTorch': None}]


def test_official_sources_are_the_default(monkeypatch):
    monkeypatch.setattr(installer, 'choose_sources', lambda *args: pytest.fail('must not test the network'))
    assert installer.choose_package_sources(installer.build_parser().parse_args([])) == Sources()


def _distributions(monkeypatch, packages):
    """packages: name -> requirements"""
    class Metadata(dict):
        def get_all(self, name): return ['server'] if name == 'Provides-Extra' else None

    dists = [type('Dist', (), {'metadata': Metadata(Name=name), 'requires': requires, 'version': '1.0'})()
             for name, requires in packages.items()]
    monkeypatch.setattr(installer.metadata, 'distributions', lambda: dists)
    monkeypatch.setattr(installer, 'package_version', lambda name: '1.0' if name in packages else None)


@pytest.mark.parametrize('project_environment', [True, False])
def test_only_packages_dropped_by_videolingo_are_removed(monkeypatch, tmp_path, project_environment):
    root = tmp_path.resolve()
    monkeypatch.setattr(installer, 'ROOT', root)
    monkeypatch.setattr(installer.sys, 'prefix', str(root / '.venv' if project_environment else root / 'shared'))
    monkeypatch.setattr(installer, 'read_base_requirements', lambda: ['streamlit>=1', 'uvicorn; sys_platform == "win32"'])
    _distributions(monkeypatch, {
        'streamlit': ['Shared_Lib>=2'], 'shared-lib': [], 'uvicorn': ['websockets; extra == "server"'], 'websockets': [],
        'old-tool': ['old-lib', 'shared-lib'], 'old-lib': [], 'my-own-package': ['plugin-lib'], 'torch': [], 'pip': [],
        'plugin-lib': ['inner-lib'], 'inner-lib': [],
    })
    monkeypatch.setattr(installer, 'load_state', lambda: {
        'packages': ['streamlit', 'shared-lib', 'uvicorn', 'websockets', 'old-tool', 'old-lib', 'already-gone',
                     'plugin-lib', 'inner-lib']})
    removed = []
    monkeypatch.setattr(installer.package_manager, 'uninstall', lambda packages, run: removed.extend(packages))
    installer.remove_dropped_packages()
    log = root / 'logs' / 'removed-packages.txt'
    if project_environment:
        assert removed == ['old-lib', 'old-tool']
        assert log.read_text(encoding='utf-8').splitlines()[1:] == ['old-lib==1.0', 'old-tool==1.0']
    else:
        assert not removed and not log.exists()
    assert 'my-own-package' not in installer.needed_packages()

def test_storage_report_lists_shared_models_without_writing(tmp_path, monkeypatch, capsys):
    hub = tmp_path / 'hf' / 'hub'
    blob = hub / 'models--Systran--faster-whisper-large-v3' / 'blobs' / 'abc'
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b'x' * 2048)
    snap = hub / 'models--Systran--faster-whisper-large-v3' / 'snapshots' / 'rev'
    snap.mkdir(parents=True)
    (snap / 'model.bin').write_bytes(b'x' * 2048)
    (hub / 'models--Systran--faster-whisper-large-v3' / 'refs').mkdir()
    (hub / 'models--Systran--faster-whisper-large-v3' / 'refs' / 'main').write_text('rev')
    from huggingface_hub import constants
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(hub))
    monkeypatch.setenv('HF_HOME', str(tmp_path / 'hf'))
    monkeypatch.setenv('VIDEOLINGO_FFMPEG_DIR', str(tmp_path / 'ffmpeg'))
    before = sorted(p for p in tmp_path.rglob('*'))
    installer.print_storage_report()
    out = capsys.readouterr().out
    assert f'(HF_HOME): {hub}' in out and 'Systran/faster-whisper-large-v3' in out
    assert '(VIDEOLINGO_FFMPEG_DIR)' in out
    assert sorted(p for p in tmp_path.rglob('*')) == before


def test_storage_report_explains_empty_cache(tmp_path, monkeypatch, capsys):
    from huggingface_hub import constants
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(tmp_path / 'missing'))
    monkeypatch.delenv('VIDEOLINGO_FFMPEG_DIR', raising=False)
    installer.print_storage_report()
    out = capsys.readouterr().out
    assert 'set HF_HOME' in out and str(installer.ffmpeg_folder()) in out
    assert not (tmp_path / 'missing').exists()


def test_storage_report_recognizes_huggingface_hub_cache(tmp_path, monkeypatch, capsys):
    from huggingface_hub import constants
    hub = tmp_path / 'legacy-hub'
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(hub))
    monkeypatch.delenv('HF_HUB_CACHE', raising=False)
    monkeypatch.delenv('HF_HOME', raising=False)
    monkeypatch.setenv('HUGGINGFACE_HUB_CACHE', str(hub))
    monkeypatch.delenv('VIDEOLINGO_FFMPEG_DIR', raising=False)
    installer.print_storage_report()
    out = capsys.readouterr().out
    assert f'(HUGGINGFACE_HUB_CACHE): {hub}' in out


def test_storage_report_survives_ffmpeg_print_error(tmp_path, monkeypatch, capsys):
    from huggingface_hub import constants
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(tmp_path / 'missing'))
    real_get = installer.os.environ.get
    def get(key, default=None):
        if key == 'VIDEOLINGO_FFMPEG_DIR':
            raise RuntimeError('cannot read env')
        return real_get(key, default)
    monkeypatch.setattr(installer.os.environ, 'get', get)
    installer.print_storage_report()
    out = capsys.readouterr().out
    assert 'FFmpeg: cannot read env' in out


def _apple_silicon(monkeypatch, apple=True):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Darwin' if apple else 'Linux')
    monkeypatch.setattr(installer.platform, 'machine', lambda: 'arm64' if apple else 'x86_64')


@pytest.mark.parametrize('apple,installed,removed', [
    (True, {'whisperx': '3.8.6', 'torchcodec': '0.7.0'}, ['whisperx', 'torchcodec']),
    (True, {'whisperx': '3.8.6'}, ['whisperx']),
    (True, {}, None),
    (False, {'whisperx': '3.8.6', 'torchcodec': '0.7.0'}, None),
])
def test_whisperx_removed_before_mlx_install(monkeypatch, apple, installed, removed):
    _apple_silicon(monkeypatch, apple)
    monkeypatch.setattr(installer, 'package_version', installed.get)
    monkeypatch.setattr(installer, 'required_by_other_packages', lambda names: set())
    monkeypatch.setattr(installer, 'load_state', lambda: {})
    monkeypatch.setattr(installer, 'health_check', lambda **kwargs: 1)
    events = []
    monkeypatch.setattr(installer, 'run', lambda cmd, **kwargs: events.append(('run', cmd)))
    monkeypatch.setattr(installer, 'install_packages', lambda packages, **kwargs: events.append(('pip', packages)))
    installer.install_base_requirements()
    if removed:
        assert events[0] == ('run', [installer.sys.executable, '-m', 'pip', 'uninstall', '-y', *removed])
    assert events[-1][0] == 'pip' and all(kind == 'pip' for kind, _ in events[bool(removed):])


def _fake_distribution(name, *requires):
    from types import SimpleNamespace
    return SimpleNamespace(metadata={'Name': name}, requires=list(requires))


def test_required_by_other_packages_ignores_stack_project_and_extras(monkeypatch):
    dists = [
        _fake_distribution('pyannote.audio', 'torchcodec>=0.7', 'pyannote-core'),  # inside the stack
        _fake_distribution('VideoLingo', 'whisperx<3.9'),                           # stale project metadata
        _fake_distribution('someapp', 'CTranslate2>=4', "faster_whisper; extra == 'asr'"),
        _fake_distribution('other', 'numpy'),
    ]
    monkeypatch.setattr(installer.metadata, 'distributions', lambda: dists)
    names = ['whisperx', 'torchcodec', 'ctranslate2', 'faster-whisper', 'pyannote-audio', 'pyannote-core']
    assert installer.required_by_other_packages(names) == {'ctranslate2'}


def test_apple_silicon_removes_whole_whisperx_stack_but_keeps_needed(monkeypatch):
    _apple_silicon(monkeypatch)
    installed = {name: '1.0' for name in installer.WHISPERX_ONLY_PACKAGES}
    monkeypatch.setattr(installer, 'package_version', installed.get)
    monkeypatch.setattr(installer, 'required_by_other_packages', lambda names: {'ctranslate2'})
    calls = []
    monkeypatch.setattr(installer, 'run', lambda cmd, **kwargs: calls.append(cmd))
    installer.remove_whisperx_for_mlx()
    removed = calls[0][calls[0].index('-y') + 1:]
    assert 'ctranslate2' not in removed
    assert set(removed) == set(installer.WHISPERX_ONLY_PACKAGES) - {'ctranslate2'}
    assert {'pyannote-audio', 'faster-whisper', 'torchcodec', 'whisperx'} <= set(removed)


def test_whisperx_only_packages_are_not_default_requirements():
    names = {installer.requirement_name(r) for r in installer.read_base_requirements()}
    assert not names.intersection(installer.WHISPERX_ONLY_PACKAGES)


@pytest.mark.parametrize('previous,installed,upgrade,refreshed', [
    ('old-hash', True, False, True),     # upgrade from an older checkout: refresh stale metadata first
    ('old-hash', False, False, False),   # project not registered yet: nothing to refresh
    ('same', True, True, False),         # --upgrade with unchanged requirements
])
def test_stale_project_metadata_refreshed_before_sync(monkeypatch, previous, installed, upgrade, refreshed):
    _apple_silicon(monkeypatch, False)
    monkeypatch.setattr(installer, 'package_version', lambda name: '3.0.4' if installed and name == 'videolingo' else None)
    monkeypatch.setattr(installer, 'load_state', lambda: {'requirements_hash': previous})
    monkeypatch.setattr(installer, 'requirements_hash', lambda: 'same')
    monkeypatch.setattr(installer, 'health_check', lambda **kwargs: 1)
    calls = []
    monkeypatch.setattr(installer, 'install_packages', lambda packages, **kwargs: calls.append((packages, kwargs)))
    installer.install_base_requirements(upgrade=upgrade)
    if refreshed:
        assert calls[0] == (['-e', str(installer.ROOT)], {'index': None, 'options': ['--no-deps']})
    assert len(calls) == 1 + refreshed
    assert calls[-1][0] == installer.read_base_requirements()


def test_health_check_rejects_whisperx_next_to_mlx(monkeypatch, capsys):
    versions = _requirement_versions(('', '', ''), host=APPLE_HOST)
    _patch_health_environment(monkeypatch, versions, gpu=False, host=APPLE_HOST)
    assert installer.health_check(check_state=False, torch_backend='cpu') == 0
    versions['whisperx'] = '3.8.6'
    assert installer.health_check(check_state=False, torch_backend='cpu') == 1
    assert 'separate environment for WhisperX' in capsys.readouterr().out


def _load_script(name):
    script_spec = importlib.util.spec_from_file_location(name, ROOT / f'{name}.py')
    module = importlib.util.module_from_spec(script_spec)
    script_spec.loader.exec_module(module)
    return module


def _stub_install(monkeypatch, tmp_path):
    monkeypatch.setattr(installer, 'STATE_FILE', tmp_path / '.videolingo-install.json')
    monkeypatch.setattr(installer, 'unsupported_platform', lambda: None)
    for name in ('choose_package_sources', 'install_bootstrap', 'install_torch', 'install_base_requirements',
                 'install_demucs', 'install_project_metadata', 'install_linux_noto_fonts',
                 'remove_dropped_packages', 'print_asr_summary', 'print_storage_report'):
        monkeypatch.setattr(installer, name, lambda *args, **kwargs: Sources('https://mirror.example/simple'))
    monkeypatch.setattr(installer, 'prepare_ffmpeg', lambda: True)
    monkeypatch.setattr(installer, 'health_check', lambda **kwargs: 0)


@pytest.mark.parametrize('flags,installed,expected', [
    ([], None, 0), (['--whisperx'], None, 1), ([], '3.8.6', 0), (['--upgrade'], '3.8.6', 1), (['--upgrade'], None, 0),
])
def test_whisperx_is_installed_only_on_request(monkeypatch, tmp_path, flags, installed, expected):
    _stub_install(monkeypatch, tmp_path)
    monkeypatch.setattr(installer, 'whisperx_unsupported', lambda: None)
    monkeypatch.setattr(installer, 'package_version', lambda name: installed if name == 'whisperx' else '1.0')
    calls = []
    # Its failure must not break the default install.
    monkeypatch.setattr(installer, 'install_whisperx', lambda index: calls.append(index) and False)
    assert installer.install_all(installer.build_parser().parse_args(flags)) == 0
    assert calls == ['https://mirror.example/simple'] * expected


@pytest.mark.parametrize('system,machine', [('win32', 'AMD64'), ('linux', 'x86_64')])
def test_whisperx_install_keeps_the_default_packages(monkeypatch, system, machine):
    # Evaluate the actual requirements markers for a supported target, even on Apple Silicon.
    import packaging.markers
    env = packaging.markers.default_environment()
    monkeypatch.setattr(packaging.markers, 'default_environment',
                        lambda: {**env, 'sys_platform': system, 'platform_machine': machine})
    monkeypatch.setattr(installer, 'whisperx_unsupported', lambda: None)
    monkeypatch.setattr(installer, 'package_version', lambda name: '2.8.0+cu128')
    seen = {}

    def install(packages, retries, index, upgrade, options):
        assert upgrade and options[0] == '--constraint'
        seen.update(packages=packages, constraints=Path(options[1]).read_text(encoding='utf-8').splitlines())

    monkeypatch.setattr(installer, 'install_packages', install)
    monkeypatch.setattr(installer.metadata, 'distributions', lambda: [
        _fake_distribution('qwen-asr', 'transformers==4.57.6', 'gradio[oauth]>=5', 'vllm==0.14.0; extra == "vllm"'),
        _fake_distribution('gradio', 'pillow<13.0,>=8.0'),
        _fake_distribution('pyannote.audio', 'torchcodec==0.7'),  # an older WhisperX stack may be updated
        _fake_distribution('VideoLingo', 'whisperx<3.8'),          # stale project metadata
    ])
    assert installer.install_whisperx()
    # A newer WhisperX or one of its packages must not replace what the default install needs.
    assert {'transformers==4.57.6', 'gradio>=5', 'pillow<13.0,>=8.0'} <= set(seen['constraints'])
    assert not [line for line in seen['constraints'] if line.startswith(('vllm', 'torchcodec', 'whisperx'))]
    assert 'whisperx>=3.8.6' in seen['packages']  # no upper bound: the newest release that fits
    assert 'torch==2.8.0+cu128' in seen['constraints']
    assert any(line.startswith('transformers') and '<5' in line for line in seen['constraints'])


@pytest.mark.parametrize('apple,intel', [(True, False), (False, True)])
def test_whisperx_is_refused_on_macs(monkeypatch, capsys, apple, intel):
    monkeypatch.setattr(installer, 'apple_silicon', lambda: apple)
    monkeypatch.setattr(installer, 'intel_mac', lambda: intel)
    monkeypatch.setattr(installer, 'install_packages', lambda *a, **k: pytest.fail('nothing may be installed'))
    assert not installer.install_whisperx()
    assert 'Warning: WhisperX' in capsys.readouterr().out
    # The whole command must stop before the step that removes WhisperX for MLX.
    monkeypatch.setattr(installer, 'unsupported_platform', lambda: None)
    monkeypatch.setattr(installer, 'choose_package_sources', lambda args: pytest.fail('nothing may change'))
    monkeypatch.setattr(installer.package_manager, 'uninstall', lambda *a, **k: pytest.fail('nothing may be removed'))
    assert installer.main(['--whisperx']) == 1
    assert 'ERROR: WhisperX' in capsys.readouterr().out


@pytest.mark.parametrize('flags,version,expected', [
    (['--whisperx'], '{}+cpu', 'cpu'), (['--whisperx'], '{}+cu126', 'cu126'),
    (['--whisperx', '--force'], '{}+cpu', 'auto'), (['--whisperx'], None, 'auto'), ([], '{}+cpu', 'auto'),
])
def test_adding_whisperx_keeps_a_working_pytorch(monkeypatch, tmp_path, flags, version, expected):
    _stub_install(monkeypatch, tmp_path)
    monkeypatch.setattr(installer, 'whisperx_unsupported', lambda: None)
    monkeypatch.setattr(installer, 'install_whisperx', lambda index: True)
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: True)
    versions = installer.torch_versions()
    monkeypatch.setattr(installer, 'package_version', lambda name: version and version.format(versions.get(name, '1.0')))
    used = []
    monkeypatch.setattr(installer, 'install_torch', lambda force, backend, mirror: used.append(backend))
    monkeypatch.setattr(installer, 'health_check', lambda torch_backend, **kwargs: used.append(torch_backend) or 0)
    assert installer.install_all(installer.build_parser().parse_args(flags)) == 0
    assert used == [expected] * 2


def test_whisperx_command_names_the_running_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(installer.sys, 'prefix', str(ROOT / '.venv'))
    assert installer.whisperx_command() == 'uv run start.py --whisperx'
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    assert installer.whisperx_command() == f'"{installer.sys.executable}" installer.py --whisperx'


@pytest.mark.parametrize('flags,tty,answer,expected', [
    ([], True, 'y', True), ([], True, '', False), (['--yes', '--ask-whisperx'], True, 'y', True),
    (['--yes', '--ask-whisperx'], False, None, False), (['--yes'], True, None, False),
    (['--yes', '--whisperx'], True, None, True),
])
def test_setup_asks_about_whisperx_only_at_a_terminal(monkeypatch, flags, tty, answer, expected):
    setup = _load_script('setup_env')
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(setup.sys, 'stdin', type('Stdin', (), {'isatty': lambda self: tty})())
    monkeypatch.setattr('builtins.input', lambda prompt: pytest.fail('must not prompt') if answer is None else answer)
    calls = []
    monkeypatch.setattr(setup, 'run', lambda cmd, **kwargs: calls.append(cmd))
    args = setup.build_parser().parse_args(flags)
    setup.ask_whisperx(args)
    setup.run_installer(Path('/example/bin/python'), args)
    assert ('--whisperx' in calls[0]) is expected


@pytest.mark.parametrize('machine', ['arm64', 'x86_64'])
@pytest.mark.parametrize('entry', ['start', 'setup_env'])
def test_mac_whisperx_refusal_preserves_existing_environment(monkeypatch, tmp_path, machine, entry):
    # A wrong-version environment would otherwise be removed without prompting by --yes.
    script = _load_script(entry)
    marker = tmp_path / 'installed-package'
    marker.write_text('keep me')
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(installer.platform, 'machine', lambda: machine)
    monkeypatch.setattr(script, 'LOCAL_VENV', tmp_path)
    monkeypatch.setattr(script, 'configure_utf8_console', lambda: None)
    monkeypatch.setattr(script.sys, 'argv', [entry + '.py', '--whisperx'] + (['--yes'] if entry == 'setup_env' else []))
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: pytest.fail('must not run environment commands'))
    if entry == 'start':
        assert script.main() == 1
    else:
        with pytest.raises(SystemExit, match='WhisperX'):
            script.main()
    assert marker.read_text() == 'keep me'


@pytest.mark.parametrize('existing,flags,expected', [
    (False, [], ['--ask-whisperx']), (False, ['--whisperx'], ['--whisperx']),
    (True, [], None), (True, ['--whisperx'], ['--whisperx']),
])
def test_start_passes_the_whisperx_choice_on(monkeypatch, tmp_path, existing, flags, expected):
    start = _load_script('start')
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(start, 'configure_utf8_console', lambda: None)
    monkeypatch.setattr(start, 'LOCAL_VENV', tmp_path)
    monkeypatch.setattr(start, 'SHARED_VENV', tmp_path / 'none')
    monkeypatch.delenv('CONDA_DEFAULT_ENV', raising=False)
    monkeypatch.setattr(start, 'python_version_ok', lambda exe: existing and exe == start.venv_python(tmp_path))
    monkeypatch.setattr(start, 'is_healthy', lambda exe: True)
    calls = []
    monkeypatch.setattr(start.subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(start.sys, 'argv', ['start.py', *flags])
    assert start.main() == 0
    assert calls[-1][1:] == ['-m', 'streamlit', 'run', 'st.py']
    install = [cmd for cmd in calls if 'setup_env.py' in cmd or 'installer.py' in cmd]
    assert [cmd[-len(expected):] for cmd in install] == [expected] if expected else not install
    monkeypatch.setattr(start.sys, 'argv', ['start.py', '--check', '--whisperx'])
    with pytest.raises(SystemExit):
        start.main()


def test_whisperx_model_list(monkeypatch):
    from core.asr_backend import whisper_models as models

    files = [{'rfilename': name} for name in ('config.json', 'model.bin', 'tokenizer.json')]
    pages = iter([
        [{'id': 'Systran/faster-whisper-large-v4', 'downloads': 5, 'siblings': files},
         {'id': 'Systran/faster-whisper-small.en', 'downloads': 4, 'siblings': files}],
        [{'id': 'someone/whisper-hindi-ct2', 'downloads': 9, 'siblings': files},
         {'id': 'someone/whisper-large-v3-turbo-ct2', 'downloads': 8, 'siblings': files},
         {'id': 'someone/whisper-incomplete', 'downloads': 7, 'siblings': files[:1]}],
    ])

    class Response:
        def raise_for_status(self): pass
        def json(self): return next(pages)

    urls = []
    monkeypatch.setenv('HF_ENDPOINT', 'https://mirror.example/')
    monkeypatch.setattr(models.requests, 'get', lambda url, **kwargs: urls.append(url) or Response())
    found = models.fetch_models()
    # Unknown Systran releases keep their repo id so faster_whisper.download_model accepts them.
    assert found == ['someone/whisper-hindi-ct2', 'someone/whisper-large-v3-turbo-ct2',
                     'Systran/faster-whisper-large-v4', 'small.en']
    assert set(urls) == {'https://mirror.example/api/models'}
    options = models.model_options('large-v3', 'de', [*found, 'distil-large-v3'])
    assert options[0] == 'large-v3' and {'Systran/faster-whisper-large-v4', 'someone/whisper-hindi-ct2'} <= set(options)
    assert not [name for name in options if 'turbo' in name or models.english_only(name)]
    assert 'small.en' in models.model_options('large-v3', 'en', ['small.en'])
    assert models.model_options('large-v3-turbo', 'de')[0] == 'large-v3'
    assert 'small.en' not in models.model_options('small.en', 'de')
    assert models.effective_model('distil-large-v3', 'auto') == 'large-v3'
    assert models.effective_model('Systran/faster-distil-whisper-large-v3', 'fr') == 'large-v3'
    assert models.effective_model('someone/whisper-large-v3-french-distil', 'fr') == 'someone/whisper-large-v3-french-distil'
    assert models.effective_model('small.en', 'en') == 'small.en'
    assert models.effective_model('someone/whisper-small.en-ct2', 'fr') == 'large-v3'
    for own in (r'C:\distil\french', 'C:/distil/french', 'distil-fr', './distil-fr', 'someone/whisper.english-and-french'):
        assert models.effective_model(own, 'fr') == own


def test_whisperx_model_list_falls_back_to_the_mirror(monkeypatch):
    from core.asr_backend import whisper_models as models

    asked = []

    def get(url, **kwargs):
        asked.append(url)
        if url.startswith(models.OFFICIAL):
            raise models.requests.ConnectionError('blocked')
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: [])

    monkeypatch.delenv('HF_ENDPOINT', raising=False)
    monkeypatch.setattr(models.requests, 'get', get)
    assert models.fetch_models() == []
    assert asked == [f'{models.OFFICIAL}/api/models'] + [f'{models.MIRROR}/api/models'] * 2


def test_whisperx_sidebar_checks_and_saves_the_model(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.asr_backend import whisper_models
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    data['whisper'].update(backend='whisperx', language='en')
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))
    monkeypatch.setattr(whisper_models, 'fetch_models', lambda: ['someone/whisper-new'])

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    assert not app.exception
    model = next(item for item in app.selectbox if item.value == 'large-v3')
    assert 'someone/whisper-new' not in model.options
    app = app.button(key='whisperx_check_models').click().run()
    model = next(item for item in app.selectbox if item.value == 'large-v3')
    app = model.set_value('someone/whisper-new').run()
    assert not app.exception
    assert config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']['model'] == 'someone/whisper-new'


def test_cpu_torch_repaired_on_gpu(monkeypatch):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(installer.platform, 'machine', lambda: 'x86_64')
    versions = {'torch':'2.8.0+cpu', 'torchaudio':'2.8.0+cpu', 'torchvision':'0.23.0+cpu'}
    monkeypatch.setattr(installer, 'package_version', versions.get)
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: True)
    monkeypatch.setattr(installer, 'detect_torch_index', lambda: installer.TORCH_INDEX + '/cu128')
    calls = []
    monkeypatch.setattr(installer, 'install_packages', lambda packages, **kwargs: calls.append((packages, kwargs)))
    installer.install_torch()
    assert calls and 'torchvision==0.23.0' in calls[0][0]
    assert calls[0][1]['reinstall'] == ['torch', 'torchaudio', 'torchvision']


@pytest.mark.parametrize('backend', ['cu126', 'cu128', 'cpu'])
def test_explicit_backend_without_gpu(monkeypatch, backend):
    monkeypatch.setattr(installer, 'package_version', lambda _: None)
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: pytest.fail('Explicit build must not probe GPU'))
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Linux')
    calls = []
    monkeypatch.setattr(installer, 'install_packages', lambda packages, **kwargs: calls.append((packages, kwargs)))
    installer.install_torch(backend=backend)
    assert calls[0][0] == ['torch==2.8.0', 'torchaudio==2.8.0', 'torchvision==0.23.0']
    assert calls[0][1]['index'] == installer.TORCH_INDEX + '/' + backend


def test_mixed_cuda_builds_are_repaired(monkeypatch):
    versions = {'torch': '2.8.0+cu128', 'torchaudio': '2.8.0+cu126', 'torchvision': '0.23.0+cu128'}
    monkeypatch.setattr(installer, 'package_version', versions.get)
    calls = []
    monkeypatch.setattr(installer, 'install_packages', lambda *args, **kwargs: calls.append(args))
    installer.install_torch(backend='cu128')
    assert len(calls) == 1


@pytest.mark.parametrize('machine,torch_version,vision_version', [
    ('arm64', '2.8.0', '0.23.0'),
    ('x86_64', '2.2.2', '0.17.2'),
])
def test_plain_macos_cpu_versions_are_reused(monkeypatch, machine, torch_version, vision_version):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(installer.platform, 'machine', lambda: machine)
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: pytest.fail('macOS uses CPU/MLX, not CUDA'))
    versions = {'torch': torch_version, 'torchaudio': torch_version, 'torchvision': vision_version}
    monkeypatch.setattr(installer, 'package_version', versions.get)
    monkeypatch.setattr(installer, 'install_packages', lambda *args, **kwargs: pytest.fail('Compatible packages should be reused'))
    installer.install_torch()


@pytest.mark.parametrize('required', [False, True])
def test_intel_mac_skips_optional_demucs_without_building_sphn(monkeypatch, capsys, required):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(installer.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(installer, 'package_version', lambda _: None)
    monkeypatch.setattr(installer, 'install_optional', lambda *a, **k: pytest.fail('sphn would need a local build'))
    if required:
        with pytest.raises(RuntimeError, match='sphn'):
            installer.install_demucs(require=True)
    else:
        installer.install_demucs()
        assert 'Vocal separation will be unavailable' in capsys.readouterr().out


# Health-check tests run as an x86_64 macOS host whatever machine runs them: markers,
# platform.system() and platform.machine() must agree, or an Apple Silicon or Linux host
# would select a different Qwen engine than the test expects.
HEALTH_HOST = {'sys_platform': 'darwin', 'platform_system': 'Darwin', 'platform_machine': 'x86_64', 'python_version': '3.12'}
APPLE_HOST = {**HEALTH_HOST, 'platform_machine': 'arm64'}
LINUX_HOST = {**HEALTH_HOST, 'sys_platform': 'linux', 'platform_system': 'Linux'}


def _requirement_versions(builds=('cpu', 'cpu', 'cpu'), host=HEALTH_HOST):
    from packaging.requirements import Requirement
    versions = {}
    for raw in installer.REQUIREMENTS.read_text(encoding='utf-8').splitlines():
        if installer.requirement_name(raw):
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate(host):
                continue
            lower = [s.version for s in req.specifier if s.operator in ('==', '>=')]
            versions[req.name] = lower[0] if lower else '1.0'
    versions_for_host = ('2.2.2', '2.2.2', '0.17.2') if host['sys_platform'] == 'darwin' and host['platform_machine'] == 'x86_64' else ('2.8.0', '2.8.0', '0.23.0')
    for name, version, build in zip(('torch', 'torchaudio', 'torchvision'), versions_for_host, builds):
        versions[name] = version + ('+' + build if build else '')
    return versions


def _patch_health_environment(monkeypatch, versions, gpu=False, host=HEALTH_HOST):
    monkeypatch.setattr(installer, 'package_version', versions.get)
    monkeypatch.setattr(installer, 'load_state', lambda: {'requirements_hash': installer.requirements_hash()})
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: gpu)
    # Pin OS, architecture and the marker environment together (see HEALTH_HOST). With only
    # the OS mocked, an Apple Silicon host enabled the MLX-only "whisperx next to MLX" error.
    import packaging.markers
    host_environment = packaging.markers.default_environment
    monkeypatch.setattr(packaging.markers, 'default_environment', lambda: {**host_environment(), **host})
    monkeypatch.setattr(installer.platform, 'system', lambda: host['platform_system'])
    monkeypatch.setattr(installer.platform, 'machine', lambda: host['platform_machine'])
    monkeypatch.setattr(installer.shutil, 'which', lambda _: '/example/ffmpeg')
    monkeypatch.setattr(installer, 'configure_ffmpeg', lambda **kwargs: Path('/example'))
    monkeypatch.setattr(installer, 'validate_ffmpeg', lambda: 'FFmpeg test runtime')
    monkeypatch.setattr(installer, 'noto_cjk_font_available', lambda: True)
    monkeypatch.setattr(installer, 'whisperx_selected', lambda: False)


@pytest.mark.parametrize('builds,backend,expected', [
    (('cu128', 'cu128', 'cu128'), 'cu128', 0),
    (('cu128', 'cu126', 'cu128'), 'auto', 1),
    (('cpu', 'cpu', 'cpu'), 'cu128', 1),
    (('', '', ''), 'cpu', 0),
])
def test_health_checks_build_family(monkeypatch, builds, backend, expected):
    _patch_health_environment(monkeypatch, _requirement_versions(builds), gpu=False)
    assert installer.health_check(quiet=True, check_state=False, torch_backend=backend) == expected


@pytest.mark.parametrize('builds,expected', [
    (('cu128', 'cu128', 'cu128'), 0),
    (('cu126', 'cu126', 'cu126'), 0),
    (('cu118', 'cu118', 'cu118'), 1),
    (('cu129', 'cu129', 'cu129'), 1),
    (('cu126', 'cu128', 'cu126'), 1),
    (('cpu', 'cpu', 'cpu'), 1),
])
def test_health_check_auto_gpu_accepts_only_cu126_cu128(monkeypatch, capsys, builds, expected):
    _patch_health_environment(monkeypatch, _requirement_versions(builds, host=LINUX_HOST), gpu=True, host=LINUX_HOST)
    assert installer.health_check(check_state=False, torch_backend='auto') == expected
    output = capsys.readouterr().out
    if not set(builds) <= {'cu126', 'cu128'}:
        assert f"({', '.join(sorted(set(builds)))}) is not cu126 or cu128" in output


def test_health_check_requires_platform_qwen_package(monkeypatch, capsys):
    versions = _requirement_versions(('', '', ''))
    _patch_health_environment(monkeypatch, versions, gpu=False)
    assert installer.health_check(check_state=False, torch_backend='cpu') == 0
    package = installer.qwen_asr_package()
    del versions[package]
    assert installer.health_check(check_state=False, torch_backend='cpu') == 1
    assert f'missing package: {package}' in capsys.readouterr().out


def test_quick_check_detects_missing_dependencies_without_runtime_probes(monkeypatch):
    versions = _requirement_versions(('cpu', 'cpu', 'cpu'))
    _patch_health_environment(monkeypatch, versions, gpu=False)
    monkeypatch.setattr(installer, 'validate_ffmpeg', lambda: pytest.fail('slow FFmpeg probe'))
    monkeypatch.setattr(installer, 'detect_nvidia_gpu', lambda: pytest.fail('slow GPU probe'))
    monkeypatch.setattr(installer, 'whisperx_selected', lambda: pytest.fail('slow WhisperX probe'))

    assert installer.main(['--quick-check', '--quiet']) == 0
    del versions['streamlit']
    assert installer.main(['--quick-check', '--quiet']) == 1


def test_whisperx_audio_probe_skipped_without_whisperx(monkeypatch):
    _patch_health_environment(monkeypatch, _requirement_versions(('', '', '')), gpu=False)
    monkeypatch.setattr(installer.subprocess, 'run', lambda *a, **k: pytest.fail('TorchCodec is WhisperX-only'))
    assert installer.health_check(quiet=True, check_state=True, torch_backend='cpu') == 0


def test_leftover_whisperx_does_not_block_qwen(monkeypatch):
    _patch_health_environment(monkeypatch, dict(_requirement_versions(('', '', '')), whisperx='3.8.6'))
    monkeypatch.setattr(installer.subprocess, 'run', lambda *a, **k: pytest.fail('Qwen must not probe TorchCodec'))
    assert installer.health_check(quiet=True, torch_backend='cpu') == 0


def test_selected_whisperx_that_is_missing_does_not_block_the_app(monkeypatch, capsys):
    _patch_health_environment(monkeypatch, _requirement_versions(('', '', '')))
    monkeypatch.setattr(installer, 'whisperx_selected', lambda: True)
    monkeypatch.setattr(installer.subprocess, 'run', lambda *a, **k: pytest.fail('nothing to probe'))
    monkeypatch.setattr(installer, 'whisperx_unsupported', lambda: None)
    assert installer.health_check(torch_backend='cpu') == 0
    assert installer.whisperx_command() in capsys.readouterr().out
    monkeypatch.setattr(installer, 'whisperx_unsupported', lambda: 'not on this Mac')
    assert installer.health_check(torch_backend='cpu') == 0
    output = capsys.readouterr().out
    assert 'not on this Mac' in output and '--whisperx' not in output


def test_missing_ffmpeg_is_reported_without_downloading(monkeypatch, capsys):
    _patch_health_environment(monkeypatch, _requirement_versions())
    def missing(**kwargs):
        assert kwargs == {'required': True}
        raise RuntimeError('Run python installer.py')
    monkeypatch.setattr(installer, 'configure_ffmpeg', missing)
    assert installer.health_check() == 1
    assert 'Run python installer.py' in capsys.readouterr().out


@pytest.mark.parametrize('runtime,backend,expected', [('local', 'qwen', False), ('local', 'whisperx', True), ('elevenlabs', 'whisperx', False), ('local', None, False)])
def test_whisperx_probe_follows_selected_backend(tmp_path, monkeypatch, runtime, backend, expected):
    from ruamel.yaml import YAML
    config = {'whisper': {'runtime': runtime}}
    if backend:
        config['whisper']['backend'] = backend
    with (tmp_path / 'config.yaml').open('w') as stream:
        YAML().dump(config, stream)
    monkeypatch.setattr(installer, 'ROOT', tmp_path)
    assert installer.whisperx_selected() is expected


@pytest.mark.parametrize('returncode', [0, 1])
def test_whisperx_audio_probe_result(monkeypatch, capsys, returncode):
    _patch_health_environment(monkeypatch, dict(_requirement_versions(('', '', '')), whisperx='3.8.6'), gpu=False)
    monkeypatch.setattr(installer, 'whisperx_selected', lambda: True)
    calls = []
    def probe(cmd, **kwargs):
        calls.append(cmd)
        assert cmd[:2] == [installer.sys.executable, '-c']
        assert 'check_whisperx_runtime()' in cmd[2]
        assert kwargs['timeout'] == 60
        return subprocess.CompletedProcess(cmd, returncode, stdout='', stderr='missing optional dependency' if returncode else '')
    monkeypatch.setattr(installer.subprocess, 'run', probe)
    assert installer.health_check(check_state=True, torch_backend='cpu') == returncode
    assert len(calls) == 1
    output = capsys.readouterr().out
    if returncode:
        assert 'WhisperX does not work' in output
        assert 'missing optional dependency' in output
    else:
        assert 'ERROR:' not in output


@pytest.mark.parametrize('error', [
    OSError('synthetic process launch failure'),
    subprocess.TimeoutExpired('torchcodec probe', 60),
])
def test_whisperx_audio_probe_exception_is_an_error(monkeypatch, capsys, error):
    _patch_health_environment(monkeypatch, dict(_requirement_versions(), whisperx='3.8.6'), gpu=False)
    monkeypatch.setattr(installer, 'whisperx_selected', lambda: True)
    def probe(*args, **kwargs):
        raise error
    monkeypatch.setattr(installer.subprocess, 'run', probe)
    assert installer.health_check(check_state=True, torch_backend='cpu') == 1
    output = capsys.readouterr().out
    assert 'WhisperX does not work' in output
    assert str(error) in output


def _docker_setup_args(dockerfile):
    # Join Docker continuations, then tokenize only RUN instructions. Shell
    # comments and adjacent commands must not supply the missing argument.
    dockerfile = '\n'.join(line for line in dockerfile.splitlines() if not line.lstrip().startswith('#'))
    dockerfile = dockerfile.replace('\\\n', ' ')
    calls = []
    for shell in re.findall(r'^\s*RUN\s+(.+)$', dockerfile, flags=re.MULTILINE | re.IGNORECASE):
        lexer = shlex.shlex(shell, posix=True, punctuation_chars=';&|')
        lexer.whitespace_split = True
        command = []
        for token in [*lexer, ';']:
            if set(token) <= set(';&|'):
                if len(command) >= 2 and Path(command[0]).name in {'python', 'python3'} and command[1] == 'setup_env.py':
                    calls.append(command[2:])
                command = []
            else:
                command.append(token)
    return calls


def _colab_setup_args(notebook):
    calls = []
    for cell in json.loads(notebook)['cells']:
        if cell['cell_type'] != 'code':
            continue
        source = ''.join(cell['source'])
        # The clone cell uses IPython shell/magic commands.
        source = '\n'.join('pass' if line.lstrip().startswith(('!', '%')) else line for line in source.splitlines())
        for node in ast.walk(ast.parse(source)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'subprocess'
                    and node.func.attr == 'run' and node.args and isinstance(node.args[0], (ast.List, ast.Tuple))):
                continue
            args = node.args[0].elts
            if len(args) >= 2 and isinstance(args[1], ast.Constant) and args[1].value == 'setup_env.py':
                calls.append([arg.value for arg in args[2:] if isinstance(arg, ast.Constant)])
    return calls


@pytest.mark.parametrize('filename,extract', [
    ('Dockerfile', _docker_setup_args),
    ('VideoLingo_colab.ipynb', _colab_setup_args),
])
def test_noninteractive_setup_entry_points_pass_yes(filename, extract):
    calls = extract((ROOT / filename).read_text(encoding='utf-8'))
    assert calls, 'No setup_env.py invocation found'
    assert all('--yes' in args for args in calls)


def test_setup_argument_checks_ignore_decoys():
    dockerfile = '# RUN python3 setup_env.py --yes\nRUN python3 setup_env.py && echo --yes # --yes\n'
    assert _docker_setup_args(dockerfile) == [[]]
    notebook = json.dumps({'cells': [
        {'cell_type': 'markdown', 'source': ["subprocess.run([sys.executable, 'setup_env.py', '--yes'])"]},
        {'cell_type': 'code', 'source': [
            "# subprocess.run([sys.executable, 'setup_env.py', '--yes'])\n",
            "\"subprocess.run([sys.executable, 'setup_env.py', '--yes'])\"\n",
            "subprocess.run([sys.executable, 'setup_env.py'])\n",
        ], 'outputs': [{'text': ["setup_env.py', '--yes'"]}]},
    ]})
    assert _colab_setup_args(notebook) == [[]]


@pytest.mark.parametrize('yes', [True, False])
def test_setup_recreation_confirmation(monkeypatch, tmp_path, yes):
    setup_spec = importlib.util.spec_from_file_location('setup_env', ROOT / 'setup_env.py')
    setup = importlib.util.module_from_spec(setup_spec)
    setup_spec.loader.exec_module(setup)
    args = setup.build_parser().parse_args(['--yes'] if yes else [])
    checks = iter([False, True])
    monkeypatch.setattr(setup, 'python_version_ok', lambda _: next(checks))
    removed, commands, prompts = [], [], []
    monkeypatch.setattr(setup.shutil, 'rmtree', lambda path, **kw: removed.append(path))
    monkeypatch.setattr(setup, 'run', lambda cmd, **kw: commands.append(cmd))
    monkeypatch.setattr(setup, 'ensure_pip', lambda python: commands.append('pip'))
    monkeypatch.setattr(setup, 'find_uv', lambda: 'uv')
    def answer(prompt):
        assert not yes, '--yes must not prompt'
        prompts.append(prompt)
        return 'n'
    monkeypatch.setattr('builtins.input', answer)
    if yes:
        assert setup.create_venv(tmp_path, yes=args.yes) == setup.venv_python(tmp_path)
        assert removed == [tmp_path]
        assert commands == [['uv', 'venv', '--python', setup.PYTHON_VERSION, str(tmp_path)], 'pip']
        assert not prompts
    else:
        with pytest.raises(SystemExit, match='Cancelled'):
            setup.create_venv(tmp_path, yes=args.yes)
        assert len(prompts) == 1
        assert not removed and not commands


@pytest.mark.parametrize('has_pip,has_ensurepip,expected', [
    (True, True, []), (False, True, ['ensurepip']), (False, False, ['ensurepip', 'uv']),
])
def test_setup_adds_missing_pip_without_pypi(monkeypatch, has_pip, has_ensurepip, expected):
    setup_spec = importlib.util.spec_from_file_location('setup_env', ROOT / 'setup_env.py')
    setup = importlib.util.module_from_spec(setup_spec)
    setup_spec.loader.exec_module(setup)
    used = []

    def run(cmd, check=False, **kwargs):
        if cmd[1:3] == ['-m', 'pip']:
            return subprocess.CompletedProcess(cmd, 0 if has_pip else 1)
        used.append('uv' if cmd[0] == 'uv' else cmd[2])
        if cmd[0] != 'uv' and not has_ensurepip:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(setup.subprocess, 'run', run)
    monkeypatch.setattr(setup, 'find_uv', lambda: 'uv')
    setup.ensure_pip(Path('/example/bin/python'))
    assert used == expected


@pytest.mark.parametrize('mirror,mirror_works,expected', [
    (False, True, ['official']), (True, True, ['mirror']), (True, False, ['mirror', 'official']),
])
def test_torch_mirror_falls_back_to_the_official_index(monkeypatch, mirror, mirror_works, expected):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Linux')
    used = []

    def install(packages, index, reinstall, **kwargs):
        used.append({'https://mirror.example/whl/cu128': 'mirror', installer.TORCH_INDEX + '/cu128': 'official'}[index])
        if used[-1] == 'mirror' and not mirror_works:
            raise subprocess.CalledProcessError(1, 'uv')

    monkeypatch.setattr(installer, 'install_packages', install)
    installer.install_torch(force=True, backend='cu128', mirror='https://mirror.example/whl' if mirror else None)
    assert used == expected

def test_setup_forwards_launch_and_backend(monkeypatch):
    setup_spec = importlib.util.spec_from_file_location('setup_env', ROOT / 'setup_env.py')
    setup = importlib.util.module_from_spec(setup_spec)
    setup_spec.loader.exec_module(setup)
    calls = []
    monkeypatch.setattr(setup, 'run', lambda cmd, **kwargs: calls.append(cmd))
    args = setup.build_parser().parse_args(['--torch-backend', 'cu126', '--network', 'ask', '--launch'])
    setup.run_installer(Path('/example/bin/python'), args)
    assert calls[0][calls[0].index('--torch-backend') + 1] == 'cu126'
    assert calls[0][calls[0].index('--network') + 1] == 'ask'
    assert '--launch' in calls[0]
    # installer.py accepts exactly what setup_env.py passes on.
    assert installer.build_parser().parse_args(calls[0][2:]).network == 'ask'
    assert 'installer.py' == Path(calls[0][1]).name


def test_audio_slice(tmp_path):
    from core.asr_backend.audio_preprocess import audio_slice_wav
    path = tmp_path / 'audio.wav'
    subprocess.run(['ffmpeg', '-v','error','-f','lavfi','-i','sine=frequency=440:duration=3','-ar','44100',str(path)], check=True)
    data = audio_slice_wav(path, 1, 2)
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getnchannels() == 1
        samples = wav.readframes(32000)
        assert len(samples) == 32000
    with pytest.raises(ValueError):
        audio_slice_wav(path, 2, 1)


def test_homepage():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    assert not app.exception


def test_voxcpm_mode_selector_shows_three_distinct_choices(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import yaml

    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    config["tts_method"] = "voxcpm"
    config["display_language"] = "en"
    config["voxcpm"]["api_key"] = ""
    config["voxcpm"].pop("model_id", None)
    config["voxcpm"]["mode"] = "clone"
    config["voxcpm"]["prompt_text"] = ""
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True), encoding="utf-8"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "logo.png").write_bytes((ROOT / "docs" / "logo.png").read_bytes())
    shutil.copytree(ROOT / "translations", tmp_path / "translations")
    monkeypatch.chdir(tmp_path)

    app = AppTest.from_file(ROOT / "st.py", default_timeout=60).run()
    assert not app.exception
    mode = next(item for item in app.segmented_control if item.label == "VoxCPM Mode")
    model_id = next(item for item in app.text_input if item.label == "VoxCPM Model ID")
    assert model_id.value == "VoxCPM2"
    assert mode.options == ["Default Voice", "Voice Clone", "High Fidelity"]
    assert mode.value == "clone"
    assert any(item.label == "Reference audio" for item in app.file_uploader)
    assert not any(item.label == "Matching transcript" for item in app.text_area)

    mode.set_value("high_fidelity").run()
    assert not app.exception
    assert any(item.label == "Reference audio" for item in app.file_uploader)
    assert any(item.label == "Matching transcript" for item in app.text_area)

    mode = next(item for item in app.segmented_control if item.label == "VoxCPM Mode")
    mode.set_value("default").run()
    assert not app.exception
    assert not any(item.label == "Reference audio" for item in app.file_uploader)
    assert not any(item.label == "Matching transcript" for item in app.text_area)


def test_voxcpm_clear_reference_resets_transcript(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import yaml

    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    config["tts_method"] = "voxcpm"
    config["display_language"] = "en"
    config["voxcpm"]["mode"] = "high_fidelity"
    config["voxcpm"]["prompt_text"] = "Old transcript"
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True), encoding="utf-8"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "logo.png").write_bytes((ROOT / "docs" / "logo.png").read_bytes())
    shutil.copytree(ROOT / "translations", tmp_path / "translations")
    reference = tmp_path / "runtime" / "voxcpm" / "reference.wav"
    uploaded_audio = io.BytesIO()
    with wave.open(uploaded_audio, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x00\x00" * 160)
    monkeypatch.chdir(tmp_path)

    app = AppTest.from_file(ROOT / "st.py", default_timeout=60).run()
    transcript = next(
        item for item in app.text_area if item.label == "Matching transcript"
    )
    assert transcript.value == "Old transcript"
    uploader = next(item for item in app.file_uploader if item.label == "Reference audio")
    uploader.upload("reference.wav", uploaded_audio.getvalue(), "audio/wav").run()

    assert not app.exception
    assert reference.exists()
    transcript = next(
        item for item in app.text_area if item.label == "Matching transcript"
    )
    assert transcript.value == ""
    clear = next(item for item in app.button if item.label == "Clear reference audio")
    clear.click().run()

    assert not app.exception
    assert not reference.exists()
    transcript = next(
        item for item in app.text_area if item.label == "Matching transcript"
    )
    assert transcript.value == ""


def test_reference_audio_module_import_does_not_require_demucs(monkeypatch):
    import builtins
    import importlib
    import sys

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "demucs" or name.startswith("demucs."):
            raise ImportError("synthetic missing optional dependency")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    sys.modules.pop("core._9_refer_audio", None)
    module = importlib.import_module("core._9_refer_audio")
    assert callable(module.extract_refer_audio_main)


def test_dubbing_keeps_the_background_when_demucs_is_off_for_recognition(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    from core import _9_refer_audio as references

    separated = []
    references.sf.write(tmp_path / "1.wav", [0.25] * 1600, 16000)
    monkeypatch.setattr(references, "_AUDIO_REFERS_DIR", str(tmp_path))
    monkeypatch.setattr(references.pd, "read_excel", lambda path: references.pd.DataFrame({"number": [1]}))
    monkeypatch.setattr(references, "find_spec", lambda name: object())
    monkeypatch.setattr(references, "load_key", lambda key: False)
    monkeypatch.setitem(sys.modules, "core.asr_backend.demucs_vl",
                        SimpleNamespace(demucs_audio=lambda: separated.append(True)))

    references.extract_refer_audio_main()

    assert separated == [True]


def test_mai_sidebar_adds_credentials_to_an_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    data['whisper'].pop('mai_api_key', None)
    data['whisper'].pop('mai_region', None)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('mai').run()
    assert not app.exception
    speech_key = next(item for item in app.text_input if item.label in ('Azure Speech key', 'Azure Speech 密钥'))
    app = speech_key.set_value('test-key').run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']
    assert saved['runtime'] == 'mai'
    assert saved['mai_api_key'] == 'test-key'


def test_fonada_sidebar_offers_indian_languages_and_saves_the_key(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    data['whisper'].pop('fonada_api_key', None)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('fonada').run()
    assert not app.exception
    from core.asr_backend.fonada_asr import LANGUAGES
    language = next(item for item in app.selectbox if item.label in ('Recog Lang', '识别语言'))
    assert len(language.options) == len(LANGUAGES) and 'Auto' not in language.options
    app = language.set_value('ta').run()
    key = next(item for item in app.text_input if item.label in ('FonadaLabs API key', 'FonadaLabs API 密钥'))
    app = key.set_value(' test-key ').run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']
    assert (saved['runtime'], saved['language'], saved['fonada_api_key']) == ('fonada', 'ta', 'test-key')


def test_mai_sidebar_switches_to_openrouter_on_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    data['whisper'].pop('mai_provider', None)
    data['whisper'].pop('mai_openrouter_api_key', None)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('mai').run()
    assert not app.exception
    provider = next(item for item in app.selectbox if item.label in ('MAI provider', 'MAI 服务商'))
    app = provider.set_value('openrouter').run()
    assert not app.exception
    router_key = next(item for item in app.text_input if item.label in ('OpenRouter API key', 'OpenRouter API 密钥'))
    app = router_key.set_value('test-router-key').run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']
    assert saved['mai_provider'] == 'openrouter'
    assert saved['mai_openrouter_api_key'] == 'test-router-key'
    assert all('Azure Speech region' not in item.label for item in app.text_input)



def test_restoring_the_subtitle_lengths_resets_an_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    data['max_split_length'] = 25
    data['subtitle']['max_length'] = 75  # the old defaults, made for counted characters
    data['subtitle']['target_multiplier'] = 1.2
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    def page():
        import st as app_page
        app_page._subtitle_length_controls()  # shown once a video is in, before its subtitles are made

    app = AppTest.from_function(page, default_timeout=60).run()
    app = app.button(key='restore_subtitle_length_defaults').click().run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))
    assert saved['max_split_length'] == 20
    assert saved['subtitle']['max_length'] == 80
    assert saved['subtitle']['target_multiplier'] == 1.0
    assert [box.value for box in app.number_input] == [20, 80]  # and the inputs show them

def test_fractional_tts_durations(monkeypatch):
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'process_row', lambda row, tasks: (row['number'], 4.08))
    monkeypatch.setattr(audio, 'load_key', lambda key: 'edge_tts' if key == 'tts_method' else 2)
    tasks = pd.DataFrame({'number': range(7), 'lines': [['hello']] * 7})
    result = audio.generate_tts_audio(tasks)
    assert result['real_dur'].tolist() == [4.08] * 7


def test_edge_tts_uses_current_interpreter(monkeypatch, tmp_path):
    import sys
    from core.tts_backend import edge_tts as backend
    monkeypatch.setattr(backend, 'load_key', lambda key: {'voice':'en-US-JennyNeural'})
    calls = []
    monkeypatch.setattr(backend.subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd))
    backend.edge_tts('hello', tmp_path / 'speech.mp3')
    assert calls[0][:3] == [sys.executable, '-m', 'edge_tts']


def test_numpy_timestamps_roundtrip(monkeypatch, tmp_path):
    import ast
    import numpy as np
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'load_key', lambda key: 1.2 if key.endswith('accept') else 1.0)
    monkeypatch.setattr(audio, 'adjust_audio_speed', lambda *args: None)
    monkeypatch.setattr(audio, 'get_audio_duration', lambda path: 0.5)
    tasks = pd.DataFrame({'number':[1,2], 'cut_off':[0,1], 'real_dur':[0.5,0.5], 'tol_dur':[1.0,1.0], 'tolerance':[0.0,0.0], 'gap':[np.float64(0.1),0.0], 'start_time':['00:00:00.000','00:00:01.000'], 'end_time':['00:00:01.000','00:00:02.000'], 'lines':[['hello'],['world']]})
    result = audio.merge_chunks(tasks)
    path = tmp_path / 'tasks.xlsx'
    result.to_excel(path, index=False)
    restored = pd.read_excel(path)
    for value in restored['new_sub_times']:
        assert isinstance(ast.literal_eval(value)[0][0], float)


def test_explicit_upgrade_bypasses_healthy_state(monkeypatch):
    monkeypatch.setattr(installer, 'load_state', lambda: {'requirements_hash':'same'})
    monkeypatch.setattr(installer, 'requirements_hash', lambda: 'same')
    monkeypatch.setattr(installer, 'health_check', lambda **kwargs: 0)
    calls = []
    monkeypatch.setattr(installer, 'install_packages', lambda packages, **kwargs: calls.append(kwargs))
    installer.install_base_requirements()
    assert not calls
    installer.install_base_requirements(upgrade=True)
    assert calls[0]['upgrade'] is True


@pytest.mark.skipif(not __import__('os').environ.get('VIDEOLINGO_TEST_SERVER'), reason='Opt-in live server check')
def test_live_server(tmp_path):
    import socket
    import sys
    import time
    import requests
    from websockets.sync.client import connect
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with (tmp_path / 'server.log').open('w', encoding='utf-8') as log:
        proc = subprocess.Popen([sys.executable,'-m','streamlit','run',str(ROOT / 'st.py'),'--server.address=127.0.0.1',f'--server.port={port}','--server.headless=true','--browser.gatherUsageStats=false'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        try:
            session = requests.Session()
            session.trust_env = False
            deadline = time.monotonic() + 45
            while True:
                assert proc.poll() is None
                try:
                    if session.get(f'http://127.0.0.1:{port}/_stcore/health',timeout=2).ok:
                        break
                except requests.RequestException:
                    pass
                assert time.monotonic() < deadline
                time.sleep(0.2)
            with connect(f'ws://127.0.0.1:{port}/_stcore/stream',origin=f'http://127.0.0.1:{port}',subprotocols=['streamlit'],proxy=None,max_size=10_000_000) as ws:
                request = BackMsg()
                request.rerun_script.query_string = ''
                ws.send(request.SerializeToString())
                saw_delta = False
                while True:
                    msg = ForwardMsg.FromString(ws.recv(timeout=60))
                    if msg.WhichOneof('type') == 'delta':
                        saw_delta = True
                        assert not msg.delta.new_element.HasField('exception')
                    if msg.WhichOneof('type') == 'script_finished':
                        assert saw_delta and msg.script_finished == ForwardMsg.FINISHED_SUCCESSFULLY
                        break
        finally:
            proc.terminate()
            proc.wait(timeout=20)

@pytest.mark.parametrize('system,machine,gpu,memory,bf16,precision,note', [
    ('Windows', 'AMD64', True, 8151, True, 'BF16', None),
    ('Windows', 'AMD64', True, 6144, False, 'FP16', 'limited GPU memory'),
    ('Linux', 'x86_64', True, 16384, True, 'BF16', None),
    ('Linux', 'x86_64', False, 0, False, 'FP32', 'CPU recognition is slow'),
    ('Darwin', 'arm64', False, 0, False, '8-bit', None),
])
def test_asr_install_summary_matches_device(monkeypatch, tmp_path, capsys,
                                           system, machine, gpu, memory, bf16, precision, note):
    import sys
    from types import SimpleNamespace
    config = tmp_path / 'config.yaml'
    config.write_text('display_language: en\nwhisper:\n  qwen_model: 0.6b\n', encoding='utf-8')
    before = config.read_bytes()
    monkeypatch.setattr(installer, 'ROOT', tmp_path)
    monkeypatch.setattr(installer.platform, 'system', lambda: system)
    monkeypatch.setattr(installer.platform, 'machine', lambda: machine)
    cuda = SimpleNamespace(is_available=lambda: gpu, is_bf16_supported=lambda: bf16,
                           get_device_properties=lambda _: SimpleNamespace(name='Test GPU', total_memory=memory * 1024**2))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=cuda))
    installer.print_asr_summary()
    output = capsys.readouterr().out
    assert f'Model: Qwen3-ASR-0.6B ({precision})' in output
    assert 'Aligner: Qwen3-ForcedAligner-0.6B' in output
    assert ('limited GPU memory' in output) == (note == 'limited GPU memory')
    assert ('CPU recognition is slow' in output) == (note == 'CPU recognition is slow')
    assert config.read_bytes() == before


def test_asr_install_summary_probe_failure_is_nonfatal(monkeypatch, tmp_path, capsys):
    import sys
    from types import SimpleNamespace
    (tmp_path / 'config.yaml').write_text('invalid: [', encoding='utf-8')
    monkeypatch.setattr(installer, 'ROOT', tmp_path)
    monkeypatch.setattr(installer, 'apple_silicon', lambda: False)
    def unavailable():
        raise RuntimeError('driver unavailable')
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=SimpleNamespace(is_available=unavailable)))
    installer.print_asr_summary()
    output = capsys.readouterr().out
    assert 'Device: unknown' in output
    assert 'Qwen3-ASR-1.7B' in output


@pytest.mark.parametrize("external", [True, False])
def test_mlx_cleanup_keeps_transitive_dependencies_and_handles_cycles(monkeypatch, external):
    _apple_silicon(monkeypatch)
    dists = [
        _fake_distribution('faster-whisper', 'ctranslate2'),
        _fake_distribution('ctranslate2', 'faster-whisper'),  # a cycle must terminate
        _fake_distribution('whisperx', 'faster-whisper', 'torchcodec'),
        _fake_distribution('VideoLingo', 'whisperx'),
    ]
    if external:
        dists.append(_fake_distribution('another-asr-app', 'faster_whisper'))
    monkeypatch.setattr(installer.metadata, 'distributions', lambda: dists)
    installed = {'faster-whisper': '1', 'ctranslate2': '1', 'whisperx': '1', 'torchcodec': '1'}
    monkeypatch.setattr(installer, 'package_version', installed.get)
    calls = []
    monkeypatch.setattr(installer, 'run', lambda cmd, **kwargs: calls.append(cmd))
    installer.remove_whisperx_for_mlx()
    removed = set(calls[0][calls[0].index('-y') + 1:])
    assert removed == ({'whisperx', 'torchcodec'} if external else set(installed))
