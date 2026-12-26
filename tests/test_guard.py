'''Permission matrix, veto guards, and the matrix-minus-vetoes gate.'''

import pytest

from conversation_agent import guard
from conversation_agent.nlu import IntentSignal
from conversation_agent.stages import LIFECYCLE


def test_permission_matrix_contents():
    '''Spot-check the full permitted set of every lifecycle stage.'''
    assert guard.STAGE_PERMISSIONS['NEW'] == frozenset(
        {'reply', 'clarify', 'record_concern', 'escalate'})
    assert guard.STAGE_PERMISSIONS['EXPLORING'] == frozenset(
        {'reply', 'clarify', 'record_concern', 'escalate', 'recommend', 'send_media'})
    assert guard.STAGE_PERMISSIONS['EVALUATING'] == guard.STAGE_PERMISSIONS['EXPLORING'] | {'quote_price'}
    assert guard.STAGE_PERMISSIONS['COMMITTED'] == guard.STAGE_PERMISSIONS['EVALUATING'] | {'start_order'}
    assert guard.STAGE_PERMISSIONS['ORDERING'] == guard.STAGE_PERMISSIONS['COMMITTED'] - {'recommend'}
    assert guard.STAGE_PERMISSIONS['SERVICED'] == frozenset(
        {'reply', 'clarify', 'record_concern', 'escalate'})
    assert set(guard.STAGE_PERMISSIONS) == set(LIFECYCLE)
    union = frozenset()
    for permitted in guard.STAGE_PERMISSIONS.values():
        assert isinstance(permitted, frozenset)
        union |= permitted
    assert union == frozenset(guard.ACTIONS)


def test_guard_low_confidence_vetoes_commercial():
    '''Below 0.35 confidence the certainty-heavy actions are vetoed.'''
    guard_fn = guard.VETO_GUARDS[0]
    veto = guard_fn('EVALUATING', IntentSignal(intent='price_inquiry', confidence=0.2), None)
    assert veto is not None
    assert veto.guard == 'guard_low_confidence'
    assert veto.actions == frozenset({'quote_price', 'start_order', 'send_media'})
    assert veto.reason
    assert guard_fn('EVALUATING', IntentSignal(intent='price_inquiry', confidence=0.35), None) is None
    # A reading with no confidence attribute at all never vetoes.
    assert guard_fn('EVALUATING', _ReadingWithoutConfidence(), None) is None


class _ReadingWithoutConfidence:
    '''Minimal reading double exposing only an intent (confidence absent).'''

    intent = 'price_inquiry'


def test_guard_concern_first_vetoes_start_order():
    '''An objection or a recorded concern pauses order creation.'''
    guard_fn = guard.VETO_GUARDS[1]
    by_objection = guard_fn('COMMITTED', IntentSignal(intent='objection'), None)
    by_concern = guard_fn('COMMITTED', IntentSignal(intent='reply', concern='warranty'), None)
    for veto in (by_objection, by_concern):
        assert veto is not None
        assert veto.actions == frozenset({'start_order'})
    assert guard_fn('COMMITTED', IntentSignal(intent='price_inquiry'), None) is None


def test_guard_human_requested_vetoes_commercial():
    '''A human request pauses commercial actions until a colleague takes over.'''
    guard_fn = guard.VETO_GUARDS[2]
    veto = guard_fn('NEW', IntentSignal(intent='human_request'), None)
    assert veto is not None
    assert veto.actions == frozenset({'quote_price', 'start_order', 'send_media'})
    assert guard_fn('NEW', IntentSignal(intent='greeting'), None) is None


def test_guard_off_topic_allows_only_reply_and_clarify():
    '''Off-topic turns keep only the polite conversational actions.'''
    guard_fn = guard.VETO_GUARDS[3]
    veto = guard_fn('NEW', IntentSignal(intent='off_topic'), None)
    assert veto is not None
    assert veto.actions == frozenset(guard.ACTIONS) - {'reply', 'clarify'}
    assert guard_fn('NEW', IntentSignal(intent='product_question'), None) is None


def test_decide_no_vetoes_returns_matrix():
    '''A clean reading keeps the full stage matrix and no veto notes.'''
    decision = guard.decide('EVALUATING', IntentSignal(intent='price_inquiry', confidence=0.8))
    assert decision.permitted == guard.STAGE_PERMISSIONS['EVALUATING']
    assert decision.vetoes == ()
    assert decision.notes == ()


def test_decide_subtracts_vetoed_actions():
    '''decide() removes exactly the union of vetoed actions from the matrix.'''
    reading = IntentSignal(intent='objection', confidence=0.1)
    decision = guard.decide('COMMITTED', reading)
    expected = guard.STAGE_PERMISSIONS['COMMITTED'] - {'start_order', 'quote_price', 'send_media'}
    assert decision.permitted == expected
    assert [name for name, _reason in decision.vetoes] == ['guard_low_confidence', 'guard_concern_first']
    assert all(reason for _name, reason in decision.vetoes)
    assert decision.notes == tuple(f'{name}: {reason}' for name, reason in decision.vetoes)


def test_decide_off_topic_leaves_only_conversation():
    '''Off-topic in NEW permits exactly reply and clarify.'''
    decision = guard.decide('NEW', IntentSignal(intent='off_topic'))
    assert decision.permitted == frozenset({'reply', 'clarify'})


def test_decide_keeps_escalate_for_human_request():
    '''A human request keeps escalate permitted (the safety valve stays open).'''
    decision = guard.decide('NEW', IntentSignal(intent='human_request'))
    assert 'escalate' in decision.permitted


def test_decide_unknown_stage_raises():
    '''Unknown stages are a programming error and raise ValueError.'''
    with pytest.raises(ValueError):
        guard.decide('NOWHERE', IntentSignal(intent='reply'))


def test_decide_requires_intent_attribute():
    '''A reading without an intent (or with intent None) raises ValueError.'''
    with pytest.raises(ValueError):
        guard.decide('NEW', object())
    with pytest.raises(ValueError):
        guard.decide('NEW', IntentSignal(intent=None))
