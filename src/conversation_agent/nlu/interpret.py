'''Understanding service — one merged call returns a reading and a reply.

Architecture pattern demonstrated: a single-call understanding pipeline with
injected dependencies. The customer message plus a bounded context bundle go
in; one immutable ``ParsedTurn`` comes out carrying the structured
``IntentSignal``, the proposed customer-facing reply and the proposed action.
The provider is injected (resolved through the plugin registry by callers),
and the system prompt is composed from versioned prompt modules — no prompt
text lives in code. This module stays pure: no database writes and no
infrastructure imports.
'''

import json
import time

from ..prompts import library
from .contracts import ParsedTurn
from .parser import parse_model_json
from .providers import OfflineProvider

_CONTEXT_HEADER = 'Conversation context:'
_CUSTOMER_TEXT_LIMIT = 1800


def build_nlu_prompt(*, stage, text, context_bundle=None, settings_map=None):
    '''Compose the message list for one understanding call.'''
    settings = settings_map if isinstance(settings_map, dict) else {}
    persona_json = json.dumps(
        {
            'name': settings.get('assistant_name') or '',
            'role': settings.get('assistant_role') or '',
        },
        ensure_ascii=False,
    )
    system_text = library.compose(persona_json=persona_json)['system']

    context_section = _context_section(context_bundle)
    if context_section:
        system_text = '\n\n'.join([system_text, context_section])
    system_text = '\n\n'.join([system_text, f'Current stage: {stage}'])

    messages = [{'role': 'system', 'content': system_text}]
    customer_text = '' if text is None else str(text)
    if customer_text:
        messages.append({'role': 'user', 'content': customer_text[:_CUSTOMER_TEXT_LIMIT]})
    return messages


def interpret_turn(*, text, stage, context_bundle=None, provider=None, settings_map=None) -> ParsedTurn:
    '''Run one understanding pass and return the immutable result.'''
    active = provider if provider is not None else OfflineProvider()
    messages = build_nlu_prompt(stage=stage, text=text, context_bundle=context_bundle, settings_map=settings_map)
    started = time.perf_counter()
    raw = active.call(messages)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    parsed = parse_model_json(raw)
    return ParsedTurn(
        reading=parsed['reading'],
        reply=parsed['reply'],
        proposed_action=parsed['proposed_action'],
        topic=parsed['topic'],
        parsed_ok=parsed['parsed_ok'],
        issues=parsed['issues'],
        provider=getattr(active, 'name', 'offline'),
        elapsed_ms={'interpret_ms': round(elapsed_ms, 3)},
    )


def _context_section(context_bundle):
    '''Render the non-empty blocks of a context bundle as one labeled section.'''
    blocks = None
    if context_bundle is not None:
        candidate = getattr(context_bundle, 'blocks', None)
        if candidate is None and isinstance(context_bundle, dict):
            candidate = context_bundle.get('blocks')
        if isinstance(candidate, dict):
            blocks = candidate
    if not blocks:
        return ''
    lines = [f'{name}: {value}' for name, value in blocks.items() if value]
    if not lines:
        return ''
    return '\n'.join([_CONTEXT_HEADER] + lines)
