'''Audit output contracts.

Architecture pattern demonstrated: immutable findings. Checks produce
frozen ``Issue`` values and the auditor folds them into a frozen
``TurnAudit``, so a verdict cannot be silently edited after the fact;
downstream code can log it, count it or enforce on it with confidence.
'''

from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    '''One deterministic check outcome on one area of a turn.'''

    code: str
    area: str
    severity: str
    detail: str = ''


@dataclass(frozen=True)
class TurnAudit:
    '''Folded verdict for one turn: blocking issues, advisories, counts, source.'''

    passed: bool
    blockers: tuple
    advisories: tuple
    by_area: dict
    source: str
