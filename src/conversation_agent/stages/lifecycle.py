'''Stage lifecycle — pure data and inference for the conversation stage.

Design idea: the stage system is split by purity, not by mechanics. This module
is the purely declarative half: the stage lattice (``LIFECYCLE`` order and
``STAGE_DEPTH`` ranks) plus two pure functions — ``infer_stage`` derives a
stage from coarse boolean facts, and ``can_advance`` enforces the forward-only
invariant by comparing ranks. Nothing here touches the database, the clock, or
any sibling module, so the deepest semantic rule of the assistant (stages
never move backwards) lives in one trivially testable file.

The database-facing half lives in ``stages.apply``; the declarative
transition-rule table lives in ``stages.rules``.
'''

LIFECYCLE = ('NEW', 'EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING', 'SERVICED')
STAGE_DEPTH = {stage: depth for depth, stage in enumerate(LIFECYCLE)}

_DEFAULT_STAGE = 'NEW'


def infer_stage(*, order_completed: bool = False, order_open: bool = False,
                buy_intent: bool = False, asked_price: bool = False,
                engaged: bool = False) -> str:
    '''Derive the stage implied by coarse conversation facts.

    Precedence is deepest-first: SERVICED > ORDERING > COMMITTED >
    EVALUATING > EXPLORING > NEW, so the strongest signal wins regardless of
    argument order.
    '''
    if order_completed:
        return 'SERVICED'
    if order_open:
        return 'ORDERING'
    if buy_intent:
        return 'COMMITTED'
    if asked_price:
        return 'EVALUATING'
    if engaged:
        return 'EXPLORING'
    return _DEFAULT_STAGE


def can_advance(current, target) -> bool:
    '''Forward-only check: valid when the target rank is not shallower.

    Same-stage moves are valid no-ops; unknown stages on either side are
    invalid. This is the single definition of the forward-only invariant.
    '''
    if current not in STAGE_DEPTH or target not in STAGE_DEPTH:
        return False
    return STAGE_DEPTH[target] >= STAGE_DEPTH[current]
