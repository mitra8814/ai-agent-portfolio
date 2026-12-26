'''Gate — matrix minus vetoes, decided in one pass.

Design idea: permission = baseline minus vetoes. The stage permission matrix
(``permissions``) states what a stage MAY do; the veto guards (``vetoes``)
state what THIS turn must not do. ``decide`` walks the guards once, collects
every veto, subtracts the union of vetoed actions from the matrix and folds
the result into an immutable ``Decision`` — so a veto can only shrink the
surface, never grow it, and the decision records which guard blocked what and
why. There is no database, no LLM and no I/O here: the model never decides
what is allowed, it only proposes; this gate decides.
'''

from __future__ import annotations

from dataclasses import dataclass

from .permissions import STAGE_PERMISSIONS
from .vetoes import VETO_GUARDS


@dataclass(frozen=True)
class Decision:
    '''Immutable permission verdict for one turn.

    ``permitted`` is the vetoed stage matrix; ``vetoes`` records
    ``(guard name, reason)`` pairs; ``notes`` renders the same vetoes as
    human-readable lines for decision logs.
    '''

    stage: str
    permitted: frozenset
    vetoes: tuple
    notes: tuple


def decide(stage, reading, context=None) -> Decision:
    '''Evaluate every veto guard for (stage, reading) and fold one decision.

    Raises ValueError on an unknown stage or a reading that does not expose
    an ``intent``. Unknown stages are a programming error, not a permission
    question, so they fail loudly instead of silently permitting nothing.
    '''
    if stage not in STAGE_PERMISSIONS:
        raise ValueError(f'unknown stage: {stage}')
    if getattr(reading, 'intent', None) is None:
        raise ValueError('reading: expected an object exposing an intent')

    recorded = []
    blocked = set()
    for guard in VETO_GUARDS:
        veto = guard(stage, reading, context)
        if veto is None:
            continue
        recorded.append((veto.guard, veto.reason))
        blocked.update(veto.actions)

    permitted = frozenset(STAGE_PERMISSIONS[stage] - blocked)
    notes = tuple(f'{name}: {reason}' for name, reason in recorded)
    return Decision(stage=stage, permitted=permitted, vetoes=tuple(recorded), notes=notes)
