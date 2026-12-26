'''Declarative transition-rule table for the conversation stage.

Design idea: rules as data, not as a chain of if-branches. The whole stage
policy is one ordered tuple, ``TRANSITION_RULES``, of frozen ``TransitionRule``
entries. Each entry carries its rule id, its note, the target stage it wants
(or ``None`` for a hold), and a pure ``applies_when`` predicate over the
immutable ``TurnFacts`` snapshot. ``propose_stage`` walks the table in order
and the first matching entry wins, so precedence is readable as list position.

Because a rule's facts predicate cannot know which stage the conversation is
in, stage scoping is declared alongside the table in ``RULE_STAGES``: a
mapping of rule id to the stages where the rule is considered. A rule absent
from that mapping applies in every stage. Every known stage ends in its own
catch-all hold (R15/R16/R17/R10/R13/R18), so the terminal R19 entry — scoped
to every stage and placed last — is only ever reached from a stage the table
does not know.

This module imports nothing beyond ``dataclasses``: no database, no sibling
packages, no I/O. Holds are first-class outcomes — a ``StageProposal`` with
``target=None`` still names its rule, so decision logs can always explain why
the stage did not move.
'''

from __future__ import annotations

from dataclasses import dataclass

# Kept in sync with stages.lifecycle.LIFECYCLE; duplicated here on purpose so
# this module stays dependency-free by design.
_KNOWN_STAGES = ('NEW', 'EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING', 'SERVICED')
_ALL_STAGES = frozenset(_KNOWN_STAGES)


@dataclass(frozen=True)
class TurnFacts:
    '''Immutable snapshot of the facts a stage decision may consider.'''

    intent: str = ''
    mentions_price: int = 0
    product_known: bool = False
    use_case_known: bool = False
    budget_known: bool = False
    asks_payment: bool = False
    open_concerns: int = 0
    wants_human: bool = False
    active_order: bool = False
    completed_order: bool = False
    cancelled_order: bool = False
    off_topic: bool = False
    repeat_interest: bool = False
    confirmed_interest: bool = False


@dataclass(frozen=True)
class StageProposal:
    '''Outcome of stage resolution: a target stage, or a hold with its rule id.'''

    target: str | None = None
    rule: str = ''
    note: str = ''


@dataclass(frozen=True)
class TransitionRule:
    '''One declarative row of the transition table.

    ``applies_when`` is a pure predicate over ``TurnFacts``; ``target`` is the
    proposed stage, or ``None`` when the rule is a hold. ``rule_id`` and
    ``note`` travel into the proposal so every outcome is traceable.
    '''

    rule_id: str
    note: str
    applies_when: object
    target: str | None = None


def _rule(rule_id, note, predicate, target=None) -> TransitionRule:
    '''Build one table entry with its id and note bound to the predicate.'''
    return TransitionRule(rule_id=rule_id, note=note, applies_when=predicate, target=target)


# The table, in evaluation order. First match wins.
TRANSITION_RULES = (
    _rule('R01', 'off_topic — stage preserved', lambda f: f.off_topic),
    _rule('R02', 'escalation track — stage preserved while the issue is open',
          lambda f: f.intent in ('complaint', 'human_request') or f.open_concerns >= 2),
    _rule('R03', 'human requested — stage preserved for the human colleague',
          lambda f: f.wants_human),
    _rule('R04', 'order completed or cancelled — moving to service and follow-up',
          lambda f: f.completed_order or f.cancelled_order, 'SERVICED'),
    _rule('R15', 'order still in progress — stage preserved', lambda f: True),
    _rule('R05', 'active order — moving to ordering', lambda f: f.active_order, 'ORDERING'),
    _rule('R06', 'repeated price asks without a known budget — hold and follow up softly',
          lambda f: f.mentions_price >= 3 and not f.budget_known),
    _rule('R16', 'purchase committed — waiting for an active order', lambda f: True),
    _rule('R07', 'commitment signals present — moving to committed stage',
          lambda f: f.confirmed_interest or f.asks_payment or f.budget_known, 'COMMITTED'),
    _rule('R08', 'open concern recorded as data — keep evaluating before committing',
          lambda f: f.open_concerns >= 1),
    _rule('R17', 'customer is comparing options — keep evaluating', lambda f: True),
    _rule('R09', 'price interest or confirmed interest — moving to evaluating',
          lambda f: f.mentions_price >= 1 or f.confirmed_interest, 'EVALUATING'),
    _rule('R10', 'needs are still being explored — stay in exploring', lambda f: True),
    _rule('R11', 'skip-ahead — repeated price asks move straight to evaluating',
          lambda f: f.mentions_price >= 2, 'EVALUATING'),
    _rule('R12', 'product and use case known — start guided exploring',
          lambda f: f.product_known and f.use_case_known, 'EXPLORING'),
    _rule('R13', 'discovery preserved — greet and learn the use case first', lambda f: True),
    _rule('R14', 're-interest detected after service — hold while exploring topics reopen',
          lambda f: f.repeat_interest),
    _rule('R18', 'service phase — stage preserved', lambda f: True),
    _rule('R19', 'unknown stage preserved', lambda f: True),
)

# Stage scope of each rule; entries missing from this mapping apply in every
# stage (R01, R03 and the terminal R19). Every known stage has a catch-all
# hold earlier in the table, so R19 only fires for unknown stages.
RULE_STAGES = {
    'R02': _ALL_STAGES - {'SERVICED'},
    'R04': frozenset({'ORDERING'}),
    'R15': frozenset({'ORDERING'}),
    'R05': frozenset({'COMMITTED'}),
    'R06': frozenset({'COMMITTED'}),
    'R16': frozenset({'COMMITTED'}),
    'R07': frozenset({'EVALUATING'}),
    'R08': frozenset({'EVALUATING'}),
    'R17': frozenset({'EVALUATING'}),
    'R09': frozenset({'EXPLORING'}),
    'R10': frozenset({'EXPLORING'}),
    'R11': frozenset({'NEW'}),
    'R12': frozenset({'NEW'}),
    'R13': frozenset({'NEW'}),
    'R14': frozenset({'SERVICED'}),
    'R18': frozenset({'SERVICED'}),
}


def propose_stage(stage, facts=None) -> StageProposal:
    '''Resolve the proposed next stage for one turn; first matching rule wins.

    A missing ``facts`` snapshot is treated as all-defaults. Rules outside the
    current stage's scope (per ``RULE_STAGES``) are skipped, the first
    applicable rule decides, and a missing ``target`` means a hold that keeps
    the current stage with its rule id and note attached.
    '''
    snapshot = facts if facts is not None else TurnFacts()
    for entry in TRANSITION_RULES:
        scope = RULE_STAGES.get(entry.rule_id)
        if scope is not None and stage not in scope:
            continue
        if entry.applies_when(snapshot):
            return StageProposal(target=entry.target, rule=entry.rule_id, note=entry.note)
    return StageProposal(target=None, rule='R19', note='unknown stage preserved')
