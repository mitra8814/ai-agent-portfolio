'''OpenAI-compatible provider: retry discipline at the urllib seam.

The provider module calls ``urllib.request.urlopen(request, timeout=...)`` and
module-level ``_sleep``, so the fakes below patch exactly those two seams: a
fake urlopen that pops scripted outcomes (bytes for success, real
``urllib.error.HTTPError`` instances or exceptions for failures).
'''

import json
import socket
import urllib.error
import urllib.request

import pytest

from conversation_agent.nlu.providers import openai_provider as oai
from conversation_agent.nlu.providers.provider import ProviderError

SETTINGS = {'base_url': 'https://unit.test/v1', 'model': 'test-model'}


class _FakeResponse:
    '''Minimal urlopen result: read() plus status/headers for fidelity.'''

    status = 200
    headers = {}

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body


def _http_error(code, headers=None):
    '''Build a real urllib HTTPError, the type the provider catches.'''
    return urllib.error.HTTPError('https://unit.test/v1/chat/completions', code, 'err', headers, None)


def _install_urlopen(monkeypatch, outcomes, calls):
    '''Install a fake urlopen that records requests and pops one outcome each.'''
    def fake_urlopen(request, timeout=None):
        calls.append(request)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResponse(outcome)
    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)


def _success_body(**extra):
    '''One successful chat-completions body with a plain string content.'''
    body = {
        'choices': [{'message': {'role': 'assistant', 'content': 'hello from the wire'},
                     'finish_reason': 'stop'}],
    }
    body.update(extra)
    return json.dumps(body).encode('utf-8')


def test_success_extracts_content(monkeypatch):
    '''A 200 response returns the assistant message text and the right payload.'''
    calls = []
    _install_urlopen(monkeypatch, [_success_body()], calls)
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    assert provider.call([{'role': 'user', 'content': 'hi'}]) == 'hello from the wire'
    assert len(calls) == 1
    assert calls[0].full_url == 'https://unit.test/v1/chat/completions'
    payload = json.loads(calls[0].data.decode('utf-8'))
    assert payload['model'] == 'test-model'
    assert payload['stream'] is False


def test_retry_on_429_then_success(monkeypatch):
    '''A 429 is retried with a positive sleep, then the call succeeds.'''
    calls, sleeps, attempts = [], [], []
    _install_urlopen(monkeypatch, [_http_error(429), _success_body()], calls)

    def note(status, attempt, response):
        attempts.append((status, attempt))

    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS, record_attempt=note))
    assert provider.call([{'role': 'user', 'content': 'hi'}]) == 'hello from the wire'
    assert len(calls) == 2
    assert sleeps and all(wait > 0 for wait in sleeps)
    assert attempts == [('http_429', 1), ('ok', 2)]


def test_retry_after_header_honored(monkeypatch):
    '''A short Retry-After is slept exactly, then the call succeeds.'''
    calls, sleeps = [], []
    _install_urlopen(monkeypatch, [_http_error(429, headers={'Retry-After': '2'}), _success_body()], calls)
    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    assert provider.call([{'role': 'user', 'content': 'hi'}]) == 'hello from the wire'
    assert sleeps == [2.0]


def test_429_exhausts_attempts(monkeypatch):
    '''Three 429 responses exhaust the attempt budget and raise http_429.'''
    calls, sleeps, attempts = [], [], []
    _install_urlopen(monkeypatch, [_http_error(429) for _ in range(3)], calls)

    def note(status, attempt, response):
        attempts.append(status)

    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS, record_attempt=note))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'http_429'
    assert len(calls) == 3
    assert len(sleeps) == 2
    assert attempts == ['http_429', 'http_429', 'http_429']


def test_401_fails_immediately(monkeypatch):
    '''A 401 is not retried: one request, no sleep, http_401 error.'''
    calls, sleeps = [], []
    _install_urlopen(monkeypatch, [_http_error(401)], calls)
    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'http_401'
    assert len(calls) == 1
    assert sleeps == []


def test_socket_timeout_fails_without_retry(monkeypatch):
    '''A socket timeout fails fast as network_or_timeout.'''
    calls, sleeps = [], []
    _install_urlopen(monkeypatch, [socket.timeout('timed out')], calls)
    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'network_or_timeout'
    assert len(calls) == 1
    assert sleeps == []


def test_urlerror_fails_without_retry(monkeypatch):
    '''A URLError fails fast as network_or_timeout (no duplicate request).'''
    calls, sleeps = [], []
    _install_urlopen(monkeypatch, [urllib.error.URLError('refused')], calls)
    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'network_or_timeout'
    assert len(calls) == 1
    assert sleeps == []


def test_retry_after_too_long_aborts(monkeypatch):
    '''A required wait above 10 seconds aborts instead of sleeping.'''
    calls, sleeps = [], []
    _install_urlopen(monkeypatch, [_http_error(429, headers={'Retry-After': '30'})], calls)
    monkeypatch.setattr(oai, '_sleep', lambda seconds: sleeps.append(seconds))
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'retry_after_too_long'
    assert len(calls) == 1
    assert sleeps == []


def test_refusal_flag_raises_response_refused(monkeypatch):
    '''A refusal field in the message raises response_refused.'''
    body = json.dumps({'choices': [{'message': {'role': 'assistant', 'content': '', 'refusal': 'policy'},
                                    'finish_reason': 'stop'}]}).encode('utf-8')
    _install_urlopen(monkeypatch, [body], [])
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'response_refused'


def test_content_filter_finish_reason_raises(monkeypatch):
    '''finish_reason content_filter raises response_refused.'''
    body = json.dumps({'choices': [{'message': {'role': 'assistant', 'content': 'x'},
                                    'finish_reason': 'content_filter'}]}).encode('utf-8')
    _install_urlopen(monkeypatch, [body], [])
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'response_refused'


def test_usage_sink_populated(monkeypatch):
    '''Token usage from the body is copied into the caller's sink dict.'''
    body = _success_body(usage={'prompt_tokens': 12, 'completion_tokens': 34, 'total_tokens': 46})
    _install_urlopen(monkeypatch, [body], [])
    sink = {}
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS, usage=sink))
    assert provider.call([{'role': 'user', 'content': 'hi'}]) == 'hello from the wire'
    assert sink['prompt_tokens'] == 12
    assert sink['completion_tokens'] == 34


def test_invalid_body_raises_invalid_response(monkeypatch):
    '''A non-JSON 200 body is classified as invalid_response.'''
    _install_urlopen(monkeypatch, [b'not json'], [])
    provider = oai.OpenAICompatProvider(settings=dict(SETTINGS))
    with pytest.raises(ProviderError) as excinfo:
        provider.call([{'role': 'user', 'content': 'hi'}])
    assert excinfo.value.code == 'invalid_response'


def test_missing_base_url_and_model_fail_fast(monkeypatch):
    '''Configuration errors raise before any request is attempted.'''
    calls = []
    _install_urlopen(monkeypatch, [], calls)
    with pytest.raises(ProviderError) as excinfo:
        oai.OpenAICompatProvider(settings={}).call([])
    assert excinfo.value.code == 'missing_base_url'
    with pytest.raises(ProviderError) as excinfo:
        oai.OpenAICompatProvider(settings={'base_url': 'https://unit.test'}).call([])
    assert excinfo.value.code == 'missing_model'
    assert calls == []
