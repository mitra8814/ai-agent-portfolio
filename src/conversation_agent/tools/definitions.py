'''Tool definitions — the static capability surface as frozen data.

Design idea: tools-as-specs. Every tool is one frozen ``ToolSpec`` value in
the ``TOOL_SPECS`` mapping: its identity (``name``, ``kind``, ``summary``),
where it may appear (``stages``), its declared input fields with type,
requiredness and enum, its canned ``fallback_message``, its rate limits
(``rate`` = per-session and per-user-hour caps), timeout and retries. The
spec layer is pure documentation-shaped data with two small pure helpers —
``lookup``, ``list_tools`` and ``validate`` — so the tool surface is
reviewable in one screen and the policy layer can reason about tools without
importing any implementation code.

Runtime execution and failure state live apart: ``runtime.ToolRuntime`` runs
the handlers, ``breaker.CircuitBreaker`` tracks whether a tool is currently
safe to call.
'''

from __future__ import annotations

from dataclasses import dataclass

from ..stages.lifecycle import LIFECYCLE

_ALL_STAGES = tuple(LIFECYCLE)
_STAGES_AFTER_NEW = ('EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING', 'SERVICED')
_ORDER_STAGES = ('EVALUATING', 'COMMITTED', 'ORDERING', 'SERVICED')
_DRAFT_ORDER_STAGES = ('COMMITTED', 'ORDERING')
_MEDIA_STAGES = ('EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING')

_CONCERN_KINDS = ('price', 'availability', 'trust', 'timing', 'other')
_MEDIA_KINDS = ('photo', 'video')


def _field(kind: str, required: bool = False, enum: tuple | None = None) -> dict:
    '''Build one declared input-field descriptor.'''
    return {'type': kind, 'required': bool(required), 'enum': enum}


@dataclass(frozen=True)
class ToolSpec:
    '''Immutable declaration of one tool's static capability surface.

    ``rate`` is a two-int tuple ``(per_session, per_user_hour)``;
    ``input_fields`` maps field name to ``{'type', 'required', 'enum'}``.
    '''

    name: str
    kind: str
    summary: str
    stages: tuple
    input_fields: dict
    fallback_message: str
    rate: tuple
    timeout_ms: int = 4000
    retries: int = 3


TOOL_SPECS = {
    'find_product': ToolSpec(
        name='find_product',
        kind='knowledge',
        summary='Search the sample shop catalog by free-text query or exact item id.',
        stages=_ALL_STAGES,
        input_fields={
            'query': _field('string'),
            'item_id': _field('string'),
        },
        fallback_message='Sorry, I could not search the catalog just now - please try again in a moment.',
        rate=(5, 12),
    ),
    'search_faq': ToolSpec(
        name='search_faq',
        kind='knowledge',
        summary='Look up a canned answer to a frequently asked shop question.',
        stages=_ALL_STAGES,
        input_fields={
            'question': _field('string', required=True),
        },
        fallback_message='Sorry, I could not fetch that answer right now - please try again shortly.',
        rate=(5, 12),
    ),
    'fetch_profile': ToolSpec(
        name='fetch_profile',
        kind='profile',
        summary='Load the stored sample profile for one customer id.',
        stages=_STAGES_AFTER_NEW,
        input_fields={
            'user_id': _field('string', required=True),
        },
        fallback_message='Sorry, I could not load the customer profile right now.',
        rate=(5, 12),
    ),
    'check_order': ToolSpec(
        name='check_order',
        kind='orders',
        summary='List the sample orders recorded for one customer id.',
        stages=_ORDER_STAGES,
        input_fields={
            'user_id': _field('string', required=True),
        },
        fallback_message='Sorry, I could not check order status right now - please try again shortly.',
        rate=(5, 12),
    ),
    'start_order': ToolSpec(
        name='start_order',
        kind='orders',
        summary='Open a draft order for one sample item; nothing is charged or shipped.',
        stages=_DRAFT_ORDER_STAGES,
        input_fields={
            'user_id': _field('string', required=True),
            'item_id': _field('string', required=True),
            'quantity': _field('integer'),
        },
        fallback_message='Sorry, I could not start that order right now - please try again in a moment.',
        rate=(5, 12),
    ),
    'escalate_to_human': ToolSpec(
        name='escalate_to_human',
        kind='escalation',
        summary='Mark the conversation for a human colleague and carry a short reason.',
        stages=_ALL_STAGES,
        input_fields={
            'reason': _field('string', required=True),
        },
        fallback_message='I will connect you with a human colleague as soon as one is available.',
        rate=(1, 3),
    ),
    'record_concern': ToolSpec(
        name='record_concern',
        kind='concern',
        summary='Record a customer concern kind for the learning loop.',
        stages=_ALL_STAGES,
        input_fields={
            'kind': _field('string', required=True, enum=_CONCERN_KINDS),
            'note': _field('string'),
        },
        fallback_message='Sorry, I could not note that concern right now - please tell me again in a moment.',
        rate=(5, 12),
    ),
    'send_media': ToolSpec(
        name='send_media',
        kind='media',
        summary='Fetch sample photo or video references for one sample item.',
        stages=_MEDIA_STAGES,
        input_fields={
            'item_id': _field('string', required=True),
            'kind': _field('string', required=True, enum=_MEDIA_KINDS),
        },
        fallback_message='Sorry, I could not load the pictures right now - please try again shortly.',
        rate=(5, 12),
    ),
}


def lookup(name) -> ToolSpec:
    '''Return the ``ToolSpec`` for one tool; raises KeyError for unknown names.'''
    try:
        return TOOL_SPECS[name]
    except (KeyError, TypeError):
        raise KeyError(f'unknown tool: {name}') from None


def list_tools(stage=None) -> tuple:
    '''Return the tool specs, optionally filtered by a lifecycle stage.

    Specs are yielded in name order. Filtering is informational: whether a
    turn may CALL a tool is decided by the guard layer, not here.
    '''
    chosen = []
    for name in sorted(TOOL_SPECS):
        spec = TOOL_SPECS[name]
        if stage is not None and stage not in spec.stages:
            continue
        chosen.append(spec)
    return tuple(chosen)


def _is_blank(value) -> bool:
    '''Treat None and whitespace-only strings as missing.'''
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _check_field(key, value, field_spec):
    '''Return an error string for one declared field, or None when it validates.'''
    enum = field_spec.get('enum')
    if enum is not None and value not in enum:
        return f'invalid value for {key}: expected one of {", ".join(str(item) for item in enum)}'
    kind = field_spec.get('type')
    if kind == 'string' and not isinstance(value, str):
        return f'invalid type for {key}: expected string'
    if kind == 'integer' and (not isinstance(value, int) or isinstance(value, bool)):
        return f'invalid type for {key}: expected integer'
    if kind == 'number' and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        return f'invalid type for {key}: expected number'
    if kind == 'boolean' and not isinstance(value, bool):
        return f'invalid type for {key}: expected boolean'
    return None


def validate(spec_or_name, args) -> dict:
    '''Light schema validation without external dependencies.

    Accepts a ``ToolSpec`` or a tool name. Checks required arguments (present
    and non-empty), enum membership, and the basic declared types
    (string/integer/number/boolean). Unknown extra keys are tolerated; deeper
    semantics are the handler's business. Returns ``{'ok', 'errors'}`` and
    never raises for an unknown name — that surfaces as an error entry.
    '''
    if isinstance(spec_or_name, ToolSpec):
        spec = spec_or_name
    else:
        try:
            spec = lookup(spec_or_name)
        except KeyError:
            return {'ok': False, 'errors': (f'unknown tool: {spec_or_name}',)}
    args = args if isinstance(args, dict) else {}
    errors = []
    for key, field_spec in spec.input_fields.items():
        if field_spec.get('required') and _is_blank(args.get(key)):
            errors.append(f'missing required argument: {key}')
    for key, value in args.items():
        field_spec = spec.input_fields.get(key)
        if not isinstance(field_spec, dict):
            continue
        error = _check_field(key, value, field_spec)
        if error:
            errors.append(error)
    return {'ok': not errors, 'errors': tuple(errors)}
