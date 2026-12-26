'''Engine package — the pipeline-of-steps turn engine.

Design idea: the turn is a pipeline, not a function call tree. ``turn`` owns
the ordered steps, ``steps`` are the small per-stage workers (context,
understanding, gating, planning, tools, audit, stage proposal, trace,
delivery) collaborating over one mutable ``TurnState``, and ``actions`` is
the pure decision ladder from guard verdict to one action. The engine
composes every other seam of the package and never raises — errors land on
the state with a safe fallback delivered.

Re-exports the sealed seam: ``TurnPipeline``, ``TurnState``, ``Plan``,
``select_action`` and ``SAFE_FALLBACK_TEXT``. The plan-ladder version lives
at ``engine.actions.PLAN_VERSION``.
'''

from .actions import PLAN_VERSION, ACTION_TO_TOOLS, DEFAULT_FALLBACK, INTENT_TO_ACTION, Plan, TIER_CONFIDENCE, select_action
from .state import TurnState
from .steps import SAFE_FALLBACK_TEXT
from .turn import DEFAULT_STEPS, TurnPipeline, process_jobs

__all__ = [
    'DEFAULT_STEPS',
    'PLAN_VERSION',
    'SAFE_FALLBACK_TEXT',
    'ACTION_TO_TOOLS',
    'DEFAULT_FALLBACK',
    'INTENT_TO_ACTION',
    'TIER_CONFIDENCE',
    'Plan',
    'TurnPipeline',
    'TurnState',
    'process_jobs',
    'select_action',
]
