'''Tolerant boundary parsing of model output.

Architecture pattern demonstrated: an anti-corruption layer at the LLM
boundary. Model output is untrusted text: it may arrive wrapped in markdown
fences, padded with prose, truncated or simply wrong. ``parse_model_json``
extracts the first JSON object, maps it onto the immutable contracts and
NEVER raises — any failure degrades to a default result with an issue string,
so a malformed model reply can never crash a turn.
'''

import json

from .contracts import IntentSignal

# Mirrors the shared action vocabulary of the agent contract.
ACTION_VOCABULARY = frozenset({'reply', 'clarify', 'recommend', 'quote_price', 'start_order', 'escalate', 'record_concern', 'send_media'})

_REPLY_LIMIT = 500
_DEFAULT_ACTION = 'reply'


def parse_model_json(raw):
    '''Parse one raw model response into the merged-result dict shape.'''
    try:
        return _parse(raw)
    except Exception as exc:  # pragma: no cover - the boundary must never raise
        return _failure(raw, f'unexpected parse failure: {exc}')


def _parse(raw):
    text = raw if isinstance(raw, str) else '' if raw is None else str(raw)
    stripped = _strip_fences(text)
    start = stripped.find('{')
    end = stripped.rfind('}')
    if start == -1 or end == -1 or end < start:
        return _failure(raw, 'no json object found in response')
    try:
        data = json.loads(stripped[start:end + 1])
    except ValueError as exc:
        return _failure(raw, f'invalid json: {exc}')
    if not isinstance(data, dict):
        return _failure(raw, 'json payload is not an object')

    issues = []
    if not isinstance(data.get('reading'), dict):
        issues.append('reading missing or not an object; defaults used')
    action = data.get('proposed_action')
    if action is None:
        issues.append('missing proposed_action; defaulted to reply')
    elif action not in ACTION_VOCABULARY:
        issues.append(f'unknown action: {action!r}')

    return {
        'reading': IntentSignal.from_dict(data.get('reading')),
        'reply': str(data.get('reply') or ''),
        'proposed_action': action if action in ACTION_VOCABULARY else _DEFAULT_ACTION,
        'topic': str(data.get('topic') or ''),
        'parsed_ok': True,
        'issues': tuple(issues),
    }


def _strip_fences(text):
    '''Remove markdown code fences around a payload, when present.'''
    value = text.strip()
    if not value.startswith('```'):
        return value
    first_line_end = value.find('\n')
    value = value[first_line_end + 1:] if first_line_end != -1 else ''
    if value.rstrip().endswith('```'):
        value = value.rstrip()[:-3]
    return value.strip()


def _failure(raw, message):
    '''Build the degraded result used whenever parsing fails.'''
    reply = '' if raw is None else str(raw)
    return {
        'reading': IntentSignal(),
        'reply': reply[:_REPLY_LIMIT],
        'proposed_action': _DEFAULT_ACTION,
        'topic': '',
        'parsed_ok': False,
        'issues': (message,),
    }
