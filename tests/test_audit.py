'''Deterministic output guardrails: per-area checks and the folded verdict.'''

import pytest

from conversation_agent import audit


def _codes(issues):
    return [issue.code for issue in issues]


def test_audit_reply_missing_blocks():
    '''Empty or whitespace replies produce the blocking reply.missing issue.'''
    for reply in ('', None, '   '):
        issues = audit.audit_reply(reply)
        assert _codes(issues) == ['reply.missing']
        assert issues[0].severity == 'block'


def test_audit_reply_too_long_warns():
    '''Replies beyond 4000 chars warn without blocking.'''
    issues = audit.audit_reply('a' * 4001)
    assert _codes(issues) == ['reply.too_long']
    assert issues[0].severity == 'warn'


def test_audit_reply_amount_text_blocks():
    '''A digit run of 6+ is a blocking amount leak.'''
    issues = audit.audit_reply('that will be 123456 credits')
    assert _codes(issues) == ['reply.amount_text']
    assert issues[0].severity == 'block'


def test_audit_reply_url_warns():
    '''URLs in replies warn.'''
    assert _codes(audit.audit_reply('see https://help.example.test/x')) == ['reply.url']


def test_audit_reply_iban_blocks():
    '''IBAN-like tokens are blocked (the long digit run is caught too).'''
    issues = audit.audit_reply('account DE89370400440532013000 thanks')
    assert 'reply.iban' in _codes(issues)
    assert all(issue.severity == 'block' for issue in issues)


def test_audit_reply_clean_text_passes():
    '''A normal sentence triggers nothing.'''
    assert audit.audit_reply('Hello, how can I help you today?') == []


def test_audit_reading_checks():
    '''Unknown intents warn; confidences outside 0..1 or non-numeric warn.'''
    assert _codes(audit.audit_reading({'intent': 'weather'})) == ['reading.intent_unknown']
    assert _codes(audit.audit_reading({'confidence': 0.5})) == ['reading.intent_unknown']
    assert _codes(audit.audit_reading({'intent': 'buy', 'confidence': 1.5})) == ['reading.confidence_range']
    assert _codes(audit.audit_reading({'intent': 'buy', 'confidence': 'abc'})) == ['reading.confidence_range']
    assert audit.audit_reading({'intent': 'buy', 'confidence': 0.42}) == []


def test_audit_decision_shape():
    '''A decision missing required keys blocks; a complete one passes.'''
    issues = audit.audit_decision({})
    assert _codes(issues) == ['decision.malformed']
    assert issues[0].severity == 'block'
    assert audit.audit_decision({'permitted': [], 'denied': [], 'notes': []}) == []


def test_audit_plan_checks():
    '''Empty actions block; unknown tools warn; known tools pass.'''
    assert _codes(audit.audit_plan({})) == ['plan.no_action']
    issues = audit.audit_plan({'action': 'recommend', 'tools': ('no_such_tool',)})
    assert _codes(issues) == ['plan.unknown_tool']
    assert issues[0].severity == 'warn'
    assert audit.audit_plan({'action': 'recommend', 'tools': ['find_product']}) == []
    assert _codes(audit.audit_plan({'action': 'reply', 'tools': 'find_product'})) == ['plan.tools_type']
    assert audit.audit_plan({'primary_action': 'reply', 'required_tools': []}) == []


def test_audit_context_over_budget():
    '''used_chars beyond budget warns; within budget (or missing fields) passes.'''
    assert _codes(audit.audit_context({'used_chars': 4000, 'budget': 3500})) == ['context.over_budget']
    assert audit.audit_context({'used_chars': 100, 'budget': 3500}) == []
    assert audit.audit_context({}) == []


def test_audit_turn_folds_blockers_and_advisories():
    '''audit_turn separates blockers from advisories and computes passed.'''
    verdict = audit.audit_turn(reply='', reading={'intent': 'dancing'}, source='tests')
    assert verdict.passed is False
    assert _codes(verdict.blockers) == ['reply.missing']
    assert _codes(verdict.advisories) == ['reading.intent_unknown']
    assert verdict.by_area == {'reply': 1, 'reading': 1}
    assert verdict.source == 'tests'


def test_audit_turn_advisory_only_passes():
    '''Warn-only verdicts still pass.'''
    verdict = audit.audit_turn(reply='plain text', reading={'intent': 'dancing'})
    assert verdict.passed is True
    assert verdict.blockers == ()
    assert len(verdict.advisories) == 1


def test_audit_turn_mode_accepted_and_identical():
    '''observe and enforce compute the same passed verdict; unknown modes raise.'''
    observe = audit.audit_turn(reply='', mode='observe')
    enforce = audit.audit_turn(reply='', mode='enforce')
    assert observe.passed is False and enforce.passed is False
    assert observe.blockers == enforce.blockers
    with pytest.raises(ValueError):
        audit.audit_turn(reply='hi', mode='yolo')


def test_check_notes_document_codes():
    '''CHECK_NOTES documents the check codes with areas and severities.'''
    assert audit.CHECK_NOTES['reply.missing']['severity'] == 'block'
    assert audit.CHECK_NOTES['context.over_budget']['area'] == 'context'
