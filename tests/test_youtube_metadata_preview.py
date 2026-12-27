"""Check that metadata preview never blocks a YouTube download."""
import ast
from contextlib import nullcontext
from pathlib import Path

import pytest


@pytest.mark.parametrize('preview_clicked, metadata', [
    (False, None),
    (True, None),
    (False, {'title': 'Example'}),
])
def test_download_with_optional_preview(preview_clicked, metadata):
    source = Path(__file__).resolve().parents[1] / 'core/st_utils/download_video_section.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == 'download_video_section']
    downloads = []
    rendered = []

    class Rerun(Exception):
        pass

    class Streamlit:
        session_state = {'_youtube_metadata_preview': {
            'url': 'https://video.example.com/item', 'metadata': metadata,
        }} if metadata else {}
        header = error = warning = lambda *args, **kwargs: None
        container = expander = spinner = lambda *args, **kwargs: nullcontext()
        columns = lambda *args: (nullcontext(), nullcontext())

        def text_input(self, label, **kwargs):
            return 'https://video.example.com/item' if 'YouTube' in label else ''

        def selectbox(self, label, options, index):
            return options[index]

        def button(self, label, key, **kwargs):
            return key == 'download_button' or (preview_clicked and key == 'get_video_info_button')

        def rerun(self):
            raise Rerun

    def no_media():
        raise ValueError('No media file found')

    def failed_preview(url):
        raise RuntimeError('Preview unavailable')

    namespace = {
        'st': Streamlit(), 't': lambda text: text, 'find_media_file': no_media,
        'load_key': lambda key: {'ytb_resolution': '1080'}.get(key), 'config_input': lambda *args, **kwargs: '',
        'get_video_info_ytdlp': failed_preview, 'needs_cookies': lambda error: False,
        'download_video_ytdlp': lambda url, **kwargs: downloads.append((url, kwargs)),
        '_render_youtube_metadata': rendered.append,
    }
    exec(compile(tree, str(source), 'exec'), namespace)

    with pytest.raises(Rerun):
        namespace['download_video_section']()
    assert downloads == [('https://video.example.com/item', {'resolution': '1080'})]
    assert rendered == ([metadata] if metadata else [])


def _preview_app(monkeypatch, tmp_path, get_info):
    import shutil
    from streamlit.testing.v1 import AppTest
    from core.st_utils import download_video_section as section

    root = Path(__file__).resolve().parents[1]
    shutil.copy(root / 'config.yaml', tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(section, 't', lambda text: text)
    monkeypatch.setattr(section, 'get_video_info_ytdlp', get_info)

    def page():
        from core.st_utils.download_video_section import download_video_section
        download_video_section()

    app = AppTest.from_function(page, default_timeout=60).run()
    app.text_input[0].input('https://video.example.com/item').run()
    app.button(key='get_video_info_button').click().run()
    assert not app.exception
    return app


def test_preview_shows_the_title_as_plain_text(monkeypatch, tmp_path):
    app = _preview_app(monkeypatch, tmp_path, lambda url: {'title': '*5* tips [here](https://example.com)'})

    title = next(item.value for item in app.markdown if item.value.startswith('**Title**'))
    assert title == r'**Title**: \*5\* tips \[here\]\(https\://example\.com\)'


def test_preview_of_a_stream_without_an_end(monkeypatch, tmp_path):
    app = _preview_app(monkeypatch, tmp_path, lambda url: {'title': 'Live &copy; 24/7', 'duration': float('inf')})

    shown = [item.value for item in app.markdown]
    assert r'**Title**: Live \&copy; 24/7' in shown
    assert '**Duration**: -' in shown
    assert not app.error


def test_preview_explains_how_to_sign_in(monkeypatch, tmp_path):
    def sign_in(url):
        raise RuntimeError("Sign in to confirm you're not a bot. Use --cookies")

    app = _preview_app(monkeypatch, tmp_path, sign_in)

    assert app.error
    assert any('cookies.txt' in item.value for item in app.info)


def test_refresh_failure_clears_the_previous_preview(monkeypatch, tmp_path):
    from unittest.mock import Mock
    lookup = Mock(side_effect=[{'title': 'Previous title'}, RuntimeError('timeout')])
    app = _preview_app(monkeypatch, tmp_path, lookup)
    assert any('Previous title' in item.value for item in app.markdown)
    app.button(key='get_video_info_button').click().run()
    assert app.error and not app.exception
    assert not any('Previous title' in item.value for item in app.markdown)
