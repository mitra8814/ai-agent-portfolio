'''Stages package — the conversation lifecycle, split by purity.

The seam has three layers with different responsibilities:

- ``lifecycle``: pure stage data and inference (the lattice, forward-only
  checks) — no database, no I/O.
- ``rules``: the declarative transition-rule table over immutable
  ``TurnFacts`` — pure data, first match wins, holds keep their rule id.
- ``apply``: the ONLY database-touching stage code (read the stored stage,
  apply an audited, forward-only advance).

Re-exports the sealed seam: ``LIFECYCLE``, ``STAGE_DEPTH``, ``infer_stage``,
``can_advance``, ``TurnFacts``, ``StageProposal``, ``propose_stage``,
``stage_of`` and ``advance_stage``.
'''

from .apply import advance_stage, stage_of
from .lifecycle import LIFECYCLE, STAGE_DEPTH, can_advance, infer_stage
from .rules import StageProposal, TurnFacts, propose_stage

__all__ = [
    'LIFECYCLE',
    'STAGE_DEPTH',
    'infer_stage',
    'can_advance',
    'TurnFacts',
    'StageProposal',
    'propose_stage',
    'stage_of',
    'advance_stage',
]
