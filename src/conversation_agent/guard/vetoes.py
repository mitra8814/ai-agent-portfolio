'''Veto guards — dynamic, single-purpose restrictions on one turn.

Design idea: veto-as-data. A guard states exactly one opinion: "these actions
must not happen this turn, and here is why". Guards are pure functions
``(stage, reading, context) ->
Veto | None`` collected in the ordered tuple ``VETO_GUARDS``; the gate
subtracts the union of all vetoed actions from the stage matrix. Guards never
negotiate with each other and never grant anything — they can only take
permissions away, which is why their composition is trivially predictable.

The built-in guards cover the classic safety cases: low understanding confidence blocks
commercial certainty, concerns must be addressed before orders open, an
explicit human request pauses commercial actions, and off-topic turns earn a
polite reply and nothing else.
'''

from __future__ import annotations

from dataclasses import dataclass

from .permissions import ACTIONS


@dataclass(frozen=True)
class Veto:
    '''One guard's verdict: remove these actions for this stated reason.'''

    guard: str
    actions: frozenset
    reason: str


def _as_float(value):
    '''Best-effort float conversion; None when the value is not numeric.'''
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def guard_low_confidence(stage, reading, context):
    '''Low understanding confidence vetoes the certainty-heavy actions.'''
    confidence = _as_float(getattr(reading, 'confidence', None))
    if confidence is None or confidence >= 0.35:
        return None
    return Veto(
        guard='guard_low_confidence',
        actions=frozenset({'quote_price', 'start_order', 'send_media'}),
        reason=f'low understanding confidence ({confidence:.2f} < 0.35): commercial actions paused',
    )


def guard_concern_first(stage, reading, context):
    '''Concern-first: acknowledge and record before any selling.'''
    intent = getattr(reading, 'intent', '')
    if intent == 'objection' or getattr(reading, 'concern', ''):
        return Veto(
            guard='guard_concern_first',
            actions=frozenset({'start_order'}),
            reason='concern-first: order creation is paused until the concern is addressed',
        )
    return None


def guard_human_requested(stage, reading, context):
    '''A human request pauses commercial actions until the colleague takes over.'''
    if getattr(reading, 'intent', '') == 'human_request':
        return Veto(
            guard='guard_human_requested',
            actions=frozenset({'quote_price', 'start_order', 'send_media'}),
            reason='human request: escalation takes priority over commercial actions',
        )
    return None


def guard_off_topic(stage, reading, context):
    '''Off-topic turns earn a polite reply and nothing else.'''
    if getattr(reading, 'intent', '') == 'off_topic':
        return Veto(
            guard='guard_off_topic',
            actions=frozenset(ACTIONS) - {'reply', 'clarify'},
            reason='off-topic: only a polite reply is allowed',
        )
    return None


VETO_GUARDS = (guard_low_confidence, guard_concern_first, guard_human_requested, guard_off_topic)
