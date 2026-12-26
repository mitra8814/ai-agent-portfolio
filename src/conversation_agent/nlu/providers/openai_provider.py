'''OpenAI-compatible HTTP provider with disciplined retry semantics.

Architecture pattern demonstrated: a provider adapter behind the LLMProvider
port. This adapter speaks the widely implemented ``/chat/completions`` HTTP
dialect using only ``urllib.request`` — no third-party dependencies, and no
network activity at import time. The endpoint is derived from the
caller-supplied ``base_url`` and is never hardcoded. Retry discipline is
deliberate and narrow:

- retry ONLY on HTTP 429/502/503/504, at most 3 attempts;
- exponential backoff with jitter, honoring a ``Retry-After`` header;
- a required wait above 10 seconds aborts instead of sleeping;
- any other HTTP status fails immediately;
- network and timeout failures fail immediately WITHOUT retry, because an
  uncertain request may already have consumed tokens — never duplicate it.

Every attempt is reported to the optional ``record_attempt`` callback and
token usage is copied into the optional ``usage`` sink, so callers can log
behavior and cost without this module knowing about logging.
'''

import http.client
import json
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .provider import LLMProvider, ProviderError

_RETRY_STATUS = (429, 502, 503, 504)
_MAX_ATTEMPTS = 3
_BACKOFF_JITTER_SECONDS = 0.4
_MAX_WAIT_SECONDS = 10.0
_CONNECT_TIMEOUT_SECONDS = 3
_READ_TIMEOUT_SECONDS = 30
_DEFAULT_MAX_TOKENS = 512

# urllib.request exposes a single scalar socket timeout (unlike the
# (connect, read) tuple some clients offer). The read timeout is applied —
# generation latency dominates — and the connect timeout is kept as a
# documented intent for deployments that need a dedicated connect cap.

# Module-level reference so tests can patch sleeping without stdlib surgery.
_sleep = time.sleep


class OpenAICompatProvider(LLMProvider):
    '''Minimal OpenAI-compatible chat-completions client for one-shot calls.'''

    name = 'openai_compat'

    def __init__(self, settings=None):
        self._settings = dict(settings) if isinstance(settings, dict) else {}

    def call(self, messages, settings=None):
        '''POST one chat completion and return the assistant message text.'''
        merged = dict(self._settings)
        if isinstance(settings, dict):
            merged.update(settings)

        base_url = str(merged.get('base_url') or '').strip()
        if not base_url:
            raise ProviderError('missing_base_url')
        model = str(merged.get('model') or '').strip()
        if not model:
            raise ProviderError('missing_model')

        endpoint = base_url.rstrip('/') + '/chat/completions'
        record_attempt = merged.get('record_attempt')
        usage_sink = merged.get('usage')
        headers = {'Content-Type': 'application/json'}
        api_key = merged.get('api_key')
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        payload = {
            'model': model,
            'messages': list(messages),
            'max_tokens': merged.get('max_tokens', _DEFAULT_MAX_TOKENS),
            'temperature': merged.get('temperature', 0),
            'stream': False,
        }
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers=headers,
            method='POST',
        )

        attempt = 0
        while True:
            attempt += 1
            try:
                response = urllib.request.urlopen(request, timeout=_READ_TIMEOUT_SECONDS)
                raw_body = response.read()
            except urllib.error.HTTPError as exc:
                status_code = int(getattr(exc, 'code', 0) or 0)
                retry_after = _retry_after_seconds(getattr(exc, 'headers', None))
                if status_code in _RETRY_STATUS and attempt < _MAX_ATTEMPTS:
                    wait = _wait_seconds(attempt, retry_after)
                    if wait is None:
                        _report(record_attempt, 'retry_after_too_long', attempt, None)
                        raise ProviderError('retry_after_too_long') from exc
                    _report(record_attempt, f'http_{status_code}', attempt, None)
                    _sleep(wait)
                    continue
                _report(record_attempt, f'http_{status_code}', attempt, None)
                raise ProviderError(f'http_{status_code}') from exc
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                # An uncertain request may already have reached the provider;
                # retrying could duplicate a billed completion. Fail fast.
                _report(record_attempt, 'network_or_timeout', attempt, None)
                raise ProviderError('network_or_timeout') from exc
            return _extract(raw_body, record_attempt, attempt, usage_sink)


def _extract(raw_body, record_attempt, attempt, usage_sink):
    '''Validate, record and unpack one successful HTTP response.'''
    try:
        data = json.loads(raw_body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        _report(record_attempt, 'invalid_response', attempt, None)
        raise ProviderError('invalid_response') from exc
    if not isinstance(data, dict):
        _report(record_attempt, 'invalid_response', attempt, None)
        raise ProviderError('invalid_response')

    choices = data.get('choices')
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    message = choice.get('message') if isinstance(choice, dict) else None
    if not isinstance(message, dict):
        _report(record_attempt, 'invalid_response', attempt, None)
        raise ProviderError('invalid_response')

    if message.get('refusal') or choice.get('finish_reason') == 'content_filter':
        _report(record_attempt, 'response_refused', attempt, data)
        raise ProviderError('response_refused')

    _copy_usage(data, usage_sink)
    _report(record_attempt, 'ok', attempt, data)
    return _message_content(message)


def _message_content(message):
    '''Extract the reply text: a plain string or a list of text blocks.'''
    content = message.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get('type') in ('text', 'output_text') and block.get('text') is not None:
                parts.append(str(block['text']))
        return '\n'.join(parts)
    return ''


def _copy_usage(data, usage_sink):
    '''Copy token counts into the usage sink of the caller when both exist.'''
    usage = data.get('usage')
    if not isinstance(usage, dict) or not isinstance(usage_sink, dict):
        return
    for key in ('prompt_tokens', 'completion_tokens'):
        if key in usage:
            usage_sink[key] = usage[key]


def _wait_seconds(attempt, retry_after):
    '''Compute the next sleep; None means the required wait is too long.'''
    if retry_after is not None:
        if retry_after > _MAX_WAIT_SECONDS:
            return None
        return retry_after
    return 2 ** attempt + random.uniform(0, _BACKOFF_JITTER_SECONDS)


def _retry_after_seconds(headers):
    '''Read a Retry-After header (seconds or HTTP-date) as seconds; None when absent.'''
    if headers is None:
        return None
    try:
        value = headers.get('Retry-After')
    except AttributeError:
        return None
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (moment - datetime.now(timezone.utc)).total_seconds())


def _report(record_attempt, status, attempt, response_obj):
    '''Report one attempt to the observer; a broken observer never breaks the call.'''
    if callable(record_attempt):
        try:
            record_attempt(status, attempt, response_obj)
        except Exception:
            pass
