'''Compact human escalation briefs.

Pattern demonstrated: when the assistant escalates to a human colleague it does
not forward the raw transcript. Instead it builds a small, bounded context brief
- current stage, a one-paragraph profile, the last few messages clipped to short
snippets, and the open concerns - so a human can resume the conversation in
seconds without scrolling, and so customer text stays out of long-lived systems
it does not need to reach.

``build_escalation_brief`` is pure; ``log_escalation`` persists the brief as an
activity-log row (kind ``escalation``) for the orchestrator to deliver.
'''

import json

from . import storage

BRIEF_VERSION = '1.0'
MAX_RECENT_MESSAGES = 10
MESSAGE_SNIPPET_CHARS = 200
PROFILE_CHARS = 500
CONCERN_SNIPPET_CHARS = 160


def _clip(value, limit: int) -> str:
    '''Return ``value`` as a string clipped to ``limit`` characters.'''
    text = '' if value is None else str(value)
    return text[:limit]


def _format_message(message) -> str:
    '''Render one message as a role-prefixed, clipped snippet.'''
    if isinstance(message, dict):
        role = str(message.get('role') or 'unknown')
        text = message.get('text') or ''
    else:
        try:
            role, text = message
        except (TypeError, ValueError):
            role, text = 'unknown', message
    return f'{role}: {_clip(text, MESSAGE_SNIPPET_CHARS)}'


def _format_concern(concern) -> str:
    '''Render one concern as a compact one-line summary.'''
    if isinstance(concern, dict):
        kind = str(concern.get('kind') or 'other')
        evidence = _clip(concern.get('evidence') or '', CONCERN_SNIPPET_CHARS)
        return f'{kind}: {evidence}' if evidence else kind
    return _clip(concern, CONCERN_SNIPPET_CHARS)


def build_escalation_brief(*, user_id, stage, profile_text: str = '', recent_messages=(),
                           concerns=()) -> dict:
    '''Build the bounded escalation brief (never a full transcript).

    Only the last ten messages are included, each clipped to 200 characters and
    prefixed with its role; the profile paragraph is clipped to 500 characters
    and each concern to a single short line.
    '''
    recent = [_format_message(message) for message in list(recent_messages)[-MAX_RECENT_MESSAGES:]]
    return {
        'version': BRIEF_VERSION,
        'user_id': user_id,
        'stage': stage,
        'profile': _clip(profile_text, PROFILE_CHARS),
        'recent': recent,
        'concerns': [_format_concern(concern) for concern in concerns],
        'built_at': storage.now(),
    }


def log_escalation(c, user_id, brief) -> int:
    '''Persist an escalation brief as an activity row and return its id.'''
    return storage.log_activity(c, user_id, 'escalation', json.dumps(brief, ensure_ascii=False))
