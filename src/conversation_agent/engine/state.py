'''Turn state — the mutable carrier passed through the pipeline steps.

Design idea: one mutable carrier instead of a growing parameter list. Every
step in the turn pipeline reads what it needs from ``TurnState`` and writes
its outputs back onto it, so adding a stage to the pipeline never changes any
step signature. The carrier starts minimal (who and what: ``user_id``,
``text``) and fills up as the steps run: settings, the bounded context
bundle, the reading, the guard decision, the plan, tool results, the audit
verdict, the stage proposal, the delivered text, the outcome label, timings
and any step errors. ``timings`` keeps one ``*_ms`` entry per measured stage;
``errors`` accumulates ``step: exception`` lines — the pipeline never raises,
it records.

``ms`` is the shared timing helper so every step measures the same way.
'''

from __future__ import annotations

from dataclasses import dataclass, field
from time import perf_counter


@dataclass
class TurnState:
    '''Mutable per-turn state; each pipeline step fills its own fields.'''

    user_id: str = ''
    text: str = ''
    settings_map: dict = field(default_factory=dict)
    stage_before: str = ''
    stage_after: str = ''
    bundle: object = None
    reading: object = None
    decision: object = None
    plan: object = None
    tool_results: dict = field(default_factory=dict)
    audit: object = None
    proposal: object = None
    delivered: str = ''
    outcome: str = 'ok'
    timings: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)


def ms(started: float) -> int:
    '''Elapsed milliseconds since ``started`` (a ``perf_counter`` value), rounded.'''
    return int(round((perf_counter() - started) * 1000))
