'''Action selection — an explicit decision ladder from guard decision to one action.

Design idea: a priority-ladder planner over a permission object. The guard
(``guard.gate.decide``) says which actions are permitted; this module chooses
exactly one action and one fallback action, always naming the tier that won
(safety, intent, stage or default) and why it won. The ladder is pure — no
database, no model call, no I/O — so identical inputs always produce an
identical ``Plan``, ready for the decision log. ``blocked`` carries the
actions the stage matrix would allow but the turn's vetoes removed (the
actions behind ``decision.vetoes``), keeping the plan honest about what was
taken off the table.
'''

from dataclasses import dataclass

from ..guard.permissions import STAGE_PERMISSIONS

# Kept for decision-log versioning; the Plan itself is version-free.
PLAN_VERSION = '1'

# The ladder runs in this order; each tier carries its own confidence.
TIER_ORDER = ('safety', 'intent', 'stage', 'default')
TIER_CONFIDENCE = {'safety': 0.9, 'intent': 0.75, 'stage': 0.55, 'default': 0.25}

DEFAULT_FALLBACK = 'clarify'

INTENT_TO_ACTION = {
    'greeting': 'reply',
    'product_question': 'recommend',
    'price_inquiry': 'quote_price',
    'buy': 'start_order',
    'objection': 'reply',
    'human_request': 'escalate',
    'off_topic': 'reply',
    'unknown': 'clarify',
}

ACTION_TO_TOOLS = {
    'recommend': ('find_product', 'search_faq'),
    'quote_price': ('find_product',),
    'start_order': ('start_order',),
    'escalate': ('escalate_to_human',),
    'record_concern': ('record_concern',),
    'send_media': ('send_media',),
    'reply': (),
    'clarify': (),
}


@dataclass(frozen=True)
class Plan:
    '''Immutable action plan for one turn, with its winning tier and reason.'''

    stage: str
    action: str
    fallback_action: str
    tools: tuple
    tier: str
    confidence: float
    rationale: str
    blocked: tuple


def _intent_of(reading):
    '''Read the turn intent from a signal-like object or dict; unknown otherwise.

    Understands both the raw ``IntentSignal`` and a ``ParsedTurn`` wrapper
    (whose ``reading`` field holds the signal), plus plain dicts.
    '''
    if reading is None:
        return 'unknown'
    if hasattr(reading, 'intent'):
        return str(getattr(reading, 'intent') or 'unknown')
    if hasattr(reading, 'reading'):
        return _intent_of(getattr(reading, 'reading'))
    if isinstance(reading, dict):
        return str(reading.get('intent') or 'unknown')
    return 'unknown'


def _permitted_of(decision):
    '''Extract the permitted-action set from a Decision object or dict.'''
    if decision is None:
        raise ValueError('decision: expected a guard Decision')
    permitted = getattr(decision, 'permitted', None)
    if permitted is None and isinstance(decision, dict):
        permitted = decision.get('permitted')
    if permitted is None:
        raise ValueError('decision: expected a guard Decision')
    return frozenset(permitted)


def _blocked_of(stage, decision) -> tuple:
    '''Derive the vetoed action names from the decision.

    For a guard ``Decision`` the vetoed actions are exactly the matrix
    actions the vetoes removed; dict-shaped decisions carry their own
    ``denied`` tuple.
    '''
    if isinstance(decision, dict):
        return tuple(decision.get('denied') or ())
    permitted = getattr(decision, 'permitted', None)
    if permitted is None:
        return ()
    return tuple(sorted(frozenset(STAGE_PERMISSIONS.get(stage, frozenset())) - frozenset(permitted)))


def select_action(stage, decision, reading) -> Plan:
    '''Choose the action and fallback action for one turn.

    The ladder runs in strict tier order: safety, intent, stage, default.
    ``rationale`` always names the winning tier. The fallback escalates when
    the guard still permits it, otherwise it clarifies.
    '''
    permitted = _permitted_of(decision)
    intent = _intent_of(reading)

    chosen = None

    # Tier 1 — safety: a human request the guard explicitly permits to escalate.
    if intent == 'human_request' and 'escalate' in permitted:
        chosen = (
            'safety',
            'escalate',
            'safety tier: human request detected and escalate is permitted by the guard',
        )

    # Tier 2 — intent: the action this intent naturally maps to is permitted.
    if chosen is None:
        wanted = INTENT_TO_ACTION.get(intent)
        if wanted is not None and wanted in permitted:
            chosen = (
                'intent',
                wanted,
                f'intent tier: intent {intent} maps to {wanted} and the guard permits it in stage {stage}',
            )

    # Tier 3 — stage default: a safe conversational action for this stage.
    if chosen is None:
        if 'reply' in permitted:
            chosen = ('stage', 'reply', f'stage tier: reply is permitted in stage {stage}')
        elif 'clarify' in permitted:
            chosen = ('stage', 'clarify', f'stage tier: reply is not permitted in stage {stage}; clarify used instead')

    # Tier 4 — default: last resort when nothing guard-permitted matched.
    if chosen is None:
        chosen = ('default', DEFAULT_FALLBACK, 'default tier: no permitted action matched; defaulting to clarify')

    tier, action, rationale = chosen
    return Plan(
        stage=stage,
        action=action,
        fallback_action='escalate' if 'escalate' in permitted else DEFAULT_FALLBACK,
        tools=tuple(ACTION_TO_TOOLS.get(action, ())),
        tier=tier,
        confidence=TIER_CONFIDENCE[tier],
        rationale=rationale,
        blocked=_blocked_of(stage, decision),
    )
