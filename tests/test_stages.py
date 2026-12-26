'''Stage lifecycle data, inference, forward-only checks, and the rule table.'''

from conversation_agent import stages
from conversation_agent.stages.lifecycle import STAGE_DEPTH
from conversation_agent.stages.rules import TurnFacts

ALL_STAGES = ('NEW', 'EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING', 'SERVICED')


def test_lifecycle_order_and_depth():
    '''The lifecycle is the fixed six-stage ladder with matching depths.'''
    assert stages.LIFECYCLE == ALL_STAGES
    assert STAGE_DEPTH == {stage: index for index, stage in enumerate(ALL_STAGES)}
    assert STAGE_DEPTH['NEW'] == 0
    assert STAGE_DEPTH['SERVICED'] == len(ALL_STAGES) - 1


def test_infer_stage_default_is_new():
    '''No facts at all infer the NEW stage.'''
    assert stages.infer_stage() == 'NEW'


def test_infer_stage_each_tier_wins():
    '''Every boolean fact wins at its tier, deepest first.'''
    assert stages.infer_stage(engaged=True) == 'EXPLORING'
    assert stages.infer_stage(engaged=True, asked_price=True) == 'EVALUATING'
    assert stages.infer_stage(engaged=True, asked_price=True, buy_intent=True) == 'COMMITTED'
    assert stages.infer_stage(buy_intent=True, order_open=True) == 'ORDERING'
    assert stages.infer_stage(order_open=True, order_completed=True) == 'SERVICED'


def test_infer_stage_argument_order_irrelevant():
    '''The strongest signal wins regardless of argument order.'''
    one_way = stages.infer_stage(order_completed=True, engaged=True)
    other_way = stages.infer_stage(engaged=True, order_completed=True)
    assert one_way == other_way == 'SERVICED'


def test_can_advance_full_matrix():
    '''Forward-only: for known stages the target rank must not be shallower.'''
    for current in ALL_STAGES + ('UNKNOWN',):
        for target in ALL_STAGES + ('UNKNOWN',):
            expected = (
                current in STAGE_DEPTH
                and target in STAGE_DEPTH
                and STAGE_DEPTH[target] >= STAGE_DEPTH[current]
            )
            assert stages.can_advance(current, target) is expected
    assert stages.can_advance('NEW', 'NEW') is True


def test_propose_stage_defaults_hold_in_new():
    '''A missing facts snapshot reads as all-defaults and holds via R13.'''
    proposal = stages.propose_stage('NEW')
    assert isinstance(proposal, stages.StageProposal)
    assert proposal.target is None
    assert proposal.rule == 'R13'
    assert proposal.note


def test_propose_new_skip_ahead_on_repeated_price():
    '''NEW: two price mentions skip straight to EVALUATING via R11.'''
    proposal = stages.propose_stage('NEW', TurnFacts(mentions_price=2))
    assert (proposal.target, proposal.rule) == ('EVALUATING', 'R11')


def test_propose_new_product_and_use_case_start_exploring():
    '''NEW: product plus use case known starts guided exploring via R12.'''
    proposal = stages.propose_stage('NEW', TurnFacts(product_known=True, use_case_known=True))
    assert (proposal.target, proposal.rule) == ('EXPLORING', 'R12')


def test_propose_exploring_moves_to_evaluating():
    '''EXPLORING: one price mention or confirmed interest moves on via R09.'''
    price = stages.propose_stage('EXPLORING', TurnFacts(mentions_price=1))
    interest = stages.propose_stage('EXPLORING', TurnFacts(confirmed_interest=True))
    assert (price.target, price.rule) == ('EVALUATING', 'R09')
    assert (interest.target, interest.rule) == ('EVALUATING', 'R09')


def test_propose_evaluating_commit_signals():
    '''EVALUATING: commitment signals move to COMMITTED via R07.'''
    for facts in (
        TurnFacts(confirmed_interest=True),
        TurnFacts(asks_payment=True),
        TurnFacts(budget_known=True),
    ):
        proposal = stages.propose_stage('EVALUATING', facts)
        assert (proposal.target, proposal.rule) == ('COMMITTED', 'R07')


def test_propose_committed_active_order():
    '''COMMITTED: an active order moves to ORDERING via R05.'''
    proposal = stages.propose_stage('COMMITTED', TurnFacts(active_order=True))
    assert (proposal.target, proposal.rule) == ('ORDERING', 'R05')


def test_propose_ordering_finished_order():
    '''ORDERING: completion or cancellation moves to SERVICED via R04.'''
    done = stages.propose_stage('ORDERING', TurnFacts(completed_order=True))
    cancelled = stages.propose_stage('ORDERING', TurnFacts(cancelled_order=True))
    assert (done.target, done.rule) == ('SERVICED', 'R04')
    assert (cancelled.target, cancelled.rule) == ('SERVICED', 'R04')


def test_propose_stage_holds_keep_rule_and_none_target():
    '''Holds keep their rule id, carry a note, and never move the stage.'''
    cases = [
        ('NEW', TurnFacts(), 'R13'),
        ('EXPLORING', TurnFacts(), 'R10'),
        ('EVALUATING', TurnFacts(), 'R17'),
        ('COMMITTED', TurnFacts(), 'R16'),
        ('ORDERING', TurnFacts(), 'R15'),
        ('SERVICED', TurnFacts(), 'R18'),
        ('NEW', TurnFacts(off_topic=True), 'R01'),
        ('NEW', TurnFacts(wants_human=True), 'R03'),
        ('NEW', TurnFacts(open_concerns=2), 'R02'),
        ('SERVICED', TurnFacts(repeat_interest=True), 'R14'),
        ('EVALUATING', TurnFacts(open_concerns=1), 'R08'),
        ('COMMITTED', TurnFacts(mentions_price=3), 'R06'),
    ]
    for stage, facts, rule in cases:
        proposal = stages.propose_stage(stage, facts)
        assert proposal.target is None, (stage, rule)
        assert proposal.rule == rule, (stage, rule)
        assert proposal.note, (stage, rule)


def test_propose_first_match_wins():
    '''Table order decides: earlier rules beat later ones for the same facts.'''
    off_topic_first = stages.propose_stage('NEW', TurnFacts(off_topic=True, mentions_price=2))
    assert off_topic_first.rule == 'R01'
    escalation_first = stages.propose_stage('NEW', TurnFacts(intent='complaint', wants_human=True))
    assert escalation_first.rule == 'R02'
    commit_before_concern = stages.propose_stage(
        'EVALUATING', TurnFacts(confirmed_interest=True, open_concerns=1))
    assert commit_before_concern.rule == 'R07'


def test_propose_unknown_stage_falls_to_terminal_hold():
    '''A stage outside the table ends in the terminal R19 hold.'''
    proposal = stages.propose_stage('MYSTERY', TurnFacts(mentions_price=2))
    assert proposal.target is None
    assert proposal.rule == 'R19'
