import json
import importlib
from types import SimpleNamespace

import pytest

from core.asr_backend.transcript_quality import find_repetition_loops
from core.utils.decorator import NonRetryableError, except_handler

ask_gpt_module = importlib.import_module('core.utils.ask_gpt')


def test_repetition_loop_detection():
    words = ['normal', 'speech'] + ['you', 'know'] * 12 + ['continues']
    loops = find_repetition_loops(words, min_cycles=12)
    assert len(loops) == 1
    assert loops[0]['pattern'] == ['you', 'know']
    assert loops[0]['cycles'] == 12


def test_normal_repetition_is_not_rejected():
    assert find_repetition_loops(['very', 'very', 'useful'], min_cycles=12) == []


def test_non_retryable_error_is_not_retried():
    calls = 0

    @except_handler('failed', retry=5, delay=0)
    def fail_once():
        nonlocal calls
        calls += 1
        raise NonRetryableError('limit reached')

    with pytest.raises(NonRetryableError):
        fail_once()
    assert calls == 1


def test_usage_is_recorded_by_stage(tmp_path, monkeypatch):
    usage_file = tmp_path / 'usage.json'
    monkeypatch.setattr(ask_gpt_module, 'USAGE_FILE', str(usage_file))
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)
    totals = ask_gpt_module._record_usage(usage, 'translate_faithfulness')
    assert totals['total_tokens'] == 120
    assert totals['stages']['translate_faithfulness'] == {'requests': 1, 'total_tokens': 120}
    assert json.loads(usage_file.read_text())['requests'] == 1


def test_usage_limit_raises_non_retryable_error(tmp_path, monkeypatch):
    usage_file = tmp_path / 'usage.json'
    usage_file.write_text(json.dumps({'total_tokens': 1000}))
    monkeypatch.setattr(ask_gpt_module, 'USAGE_FILE', str(usage_file))
    monkeypatch.setattr(
        ask_gpt_module,
        'load_key_or',
        lambda key, default: 1000 if key == 'api.max_total_tokens' else default,
    )
    with pytest.raises(NonRetryableError, match='token limit reached'):
        ask_gpt_module._check_usage_limit()


def test_official_deepseek_thinking_parameter_is_configurable(monkeypatch):
    monkeypatch.setattr(
        ask_gpt_module,
        'load_key_or',
        lambda key, default: 'disabled' if key == 'api.thinking' else default,
    )
    assert ask_gpt_module._deepseek_extra_body('https://api.deepseek.com/v1') == {
        'thinking': {'type': 'disabled'}
    }
    assert ask_gpt_module._deepseek_extra_body('https://openrouter.ai/api/v1') is None
    assert ask_gpt_module._deepseek_extra_body('https://proxy.example/api.deepseek.com/v1') is None


@pytest.mark.parametrize('value, sent', [(False, 'disabled'), (True, 'enabled'), ('enabled', 'enabled')])
def test_thinking_accepts_yaml_booleans(monkeypatch, value, sent):
    monkeypatch.setattr(ask_gpt_module, 'load_key_or', lambda key, default: value)
    assert ask_gpt_module._deepseek_extra_body('https://api.deepseek.com') == {'thinking': {'type': sent}}


@pytest.fixture
def llm(tmp_path, monkeypatch):
    """A fake LLM: every reply costs 100 tokens. state["reply"] is its content, state["sent"] the requests."""
    state = {'limit': 0, 'reply': '{"ok": 1}', 'sent': [], 'base_url': 'https://example.com/v1'}
    config = {'api.key': 'k', 'api.model': 'm', 'api.llm_support_json': False}

    def create(**params):
        state['sent'].append(params)
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=80, completion_tokens=20, total_tokens=100),
            choices=[SimpleNamespace(message=SimpleNamespace(content=state['reply']))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(ask_gpt_module, 'OpenAI', lambda **kwargs: client)
    monkeypatch.setattr(ask_gpt_module, 'GPT_LOG_FOLDER', str(tmp_path / 'log'))
    monkeypatch.setattr(ask_gpt_module, 'USAGE_FILE', str(tmp_path / 'log' / 'usage.json'))
    monkeypatch.setattr(ask_gpt_module, 'load_key',
                        lambda key: state['base_url'] if key == 'api.base_url' else config[key])
    monkeypatch.setattr(ask_gpt_module, 'load_key_or',
                        lambda key, default: state['limit'] if key == 'api.max_total_tokens' else default)
    ask_gpt_module._client.cache_clear()  # clients are kept between requests
    yield state
    ask_gpt_module._client.cache_clear()


def test_limit_stops_new_requests_but_serves_cached_replies(llm):
    llm['limit'] = 200
    ask = ask_gpt_module.ask_gpt
    ask('one', resp_type='json')
    ask('two', resp_type='json')
    with pytest.raises(NonRetryableError, match='200 >= 200'):
        ask('three', resp_type='json')
    assert len(llm['sent']) == 2
    assert ask('one', resp_type='json') == {'ok': 1}
    llm['limit'] = 300
    ask('three', resp_type='json')
    assert len(llm['sent']) == 3


def test_usage_file_saved_with_a_bom_still_counts(llm, tmp_path):
    llm['limit'] = 100
    (tmp_path / 'log').mkdir()
    (tmp_path / 'log' / 'usage.json').write_text('{"total_tokens": 100}', encoding='utf-8-sig')
    with pytest.raises(NonRetryableError, match='100 >= 100'):
        ask_gpt_module.ask_gpt('one')


def test_unreadable_usage_stops_without_a_retry(llm, tmp_path, monkeypatch):
    from core.utils import decorator
    monkeypatch.setattr(decorator.time, 'sleep', lambda seconds: pytest.fail('must not retry'))
    llm['limit'] = 100
    (tmp_path / 'log').mkdir()
    (tmp_path / 'log' / 'usage.json').write_text('')
    with pytest.raises(NonRetryableError, match='could not be read'):
        ask_gpt_module.ask_gpt('one')
    assert llm['sent'] == []


def test_rejected_replies_count_towards_the_limit(llm, monkeypatch):
    from core.utils import decorator
    monkeypatch.setattr(decorator.time, 'sleep', lambda seconds: None)
    llm.update(limit=300, reply='I cannot help with that.')
    with pytest.raises(NonRetryableError):
        ask_gpt_module.ask_gpt('one', resp_type='json')
    assert len(llm['sent']) == 3


def test_connection_check_is_not_part_of_a_video(llm, tmp_path):
    llm['limit'] = 100
    ask_gpt_module.ask_gpt('one')
    counted = (tmp_path / 'log' / 'usage.json').read_text()
    assert ask_gpt_module.ask_gpt.__wrapped__('ping', use_cache=False) == llm['reply']
    assert (tmp_path / 'log' / 'usage.json').read_text() == counted


def test_a_paid_reply_is_not_requested_again_when_usage_cannot_be_saved(llm, monkeypatch):
    def full_disk(*args):
        raise OSError('No space left on device')

    monkeypatch.setattr(ask_gpt_module, '_record_usage', full_disk)
    with pytest.raises(NonRetryableError, match='No space left'):
        ask_gpt_module.ask_gpt('one')
    assert len(llm['sent']) == 1


def test_deepseek_request_carries_the_thinking_setting(llm):
    ask_gpt_module.ask_gpt('one')
    llm['base_url'] = 'https://api.deepseek.com'
    ask_gpt_module.ask_gpt('two')
    assert [params.get('extra_body') for params in llm['sent']] == [None, {'thinking': {'type': 'disabled'}}]


def _reach_limit(*args, **kwargs):
    raise NonRetryableError('limit reached')


def test_limit_is_not_replaced_by_a_fallback(monkeypatch, tmp_path):
    """These steps survive a failed LLM request, but must not hide the limit behind worse subtitles."""
    from core import _3_2_split_meaning as split, _5_split_sub as split_sub, _8_1_audio_task as audio, translate_lines
    from core.tts_backend import tts_main

    monkeypatch.setattr(split, 'ask_gpt', _reach_limit)
    monkeypatch.setattr(split, 'get_split_prompt', lambda *args: '')
    with pytest.raises(NonRetryableError):
        split.split_sentence('a long sentence to split', 2)

    monkeypatch.setattr(split_sub, 'split_sentence', _reach_limit)
    monkeypatch.setattr(split_sub, 'length_check', lambda src, tr: lambda a, b: True)
    monkeypatch.setattr(split_sub, 'load_key', lambda key: 2)
    with pytest.raises(NonRetryableError):
        split_sub.split_align_subs(['source'], ['translation'])

    def polish_reaches_limit(prompt, log_title, **kwargs):
        if log_title == 'translate_expressiveness':
            _reach_limit()
        return {'1': {'origin': 'a', 'direct': 'b'}}

    monkeypatch.setattr(translate_lines, 'ask_gpt', polish_reaches_limit)
    monkeypatch.setattr(translate_lines, 'load_key', lambda key: True)
    for name in ('generate_shared_prompt', 'get_prompt_faithfulness', 'get_prompt_expressiveness'):
        monkeypatch.setattr(translate_lines, name, lambda *args: '')
    with pytest.raises(NonRetryableError):
        translate_lines.translate_lines('a', None, None, None, None)

    monkeypatch.setattr(audio, 'ask_gpt', _reach_limit)
    monkeypatch.setattr(audio, 'ESTIMATOR', object())
    monkeypatch.setattr(audio, 'speed_factor', {'max': 1})
    monkeypatch.setattr(audio, 'estimate_duration', lambda text, estimator: 10)
    monkeypatch.setattr(audio, 'get_subtitle_trim_prompt', lambda *args: '')
    with pytest.raises(NonRetryableError):
        audio.check_len_then_trim('a long line', 1)

    def broken_tts(*args):
        raise RuntimeError('no audio')

    monkeypatch.setattr(tts_main, 'ask_gpt', _reach_limit)
    monkeypatch.setattr(tts_main, 'load_key', lambda key: 'edge_tts')
    monkeypatch.setattr(tts_main, 'edge_tts', broken_tts)
    with pytest.raises(NonRetryableError):
        tts_main.tts_main('some text', str(tmp_path / 'out.wav'), 1, None)


def test_task_shows_the_limit_as_an_error():
    from core.task_runner import TaskRunner
    later = []
    runner = TaskRunner()
    runner.start([('translate', _reach_limit), ('next', lambda: later.append(1))])
    runner._thread.join(10)
    assert (runner.state, runner.error_msg, later) == ('error', 'limit reached', [])


@pytest.mark.parametrize('limit, stops', [(None, False), (0, False), (12, True)])
def test_repetition_check_is_optional(limit, stops):
    import pandas as pd
    from core.asr_backend import transcript_quality
    df = pd.DataFrame({'text': ['哈'] * 12})
    if stops:
        with pytest.raises(RuntimeError, match='repetition loop'):
            transcript_quality.validate_transcript_quality(df, limit)
    else:
        transcript_quality.validate_transcript_quality(df, limit)
