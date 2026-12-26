'''Action selection ladder from guard decision to one plan.'''

from conversation_agent import engine, guard
from conversation_agent.nlu import IntentSignal, ParsedTurn


def test_safety_tier_human_request():
    '''A permitted human request wins the safety tier with 0.9 confidence.'''
    reading = IntentSignal(intent='human_request')
    plan = engine.select_action('NEW', guard.decide('NEW', reading), reading)
    assert plan.tier == 'safety'
    assert plan.action == 'escalate'
    assert plan.confidence == engine.TIER_CONFIDENCE['safety'] == 0.9
    assert plan.tools == ('escalate_to_human',)
    assert plan.fallback_action == 'escalate'
    assert 'safety tier' in plan.rationale


def test_intent_tier_price_inquiry_in_evaluating():
    '''price_inquiry in EVALUATING maps to quote_price with find_product.'''
    reading = IntentSignal(intent='price_inquiry', confidence=0.8)
    plan = engine.select_action('EVALUATING', guard.decide('EVALUATING', reading), reading)
    assert (plan.tier, plan.action) == ('intent', 'quote_price')
    assert plan.confidence == 0.75
    assert plan.tools == ('find_product',)
    assert plan.blocked == ()
    assert plan.fallback_action == 'escalate'
    assert 'intent tier' in plan.rationale


def test_intent_tier_product_question_tools():
    '''product_question in EXPLORING requires the catalog and FAQ tools.'''
    reading = IntentSignal(intent='product_question', confidence=0.9)
    plan = engine.select_action('EXPLORING', guard.decide('EXPLORING', reading), reading)
    assert (plan.action, plan.tier) == ('recommend', 'intent')
    assert plan.tools == ('find_product', 'search_faq')


def test_stage_tier_when_intent_action_not_permitted():
    '''buy in NEW falls to the stage tier (reply); blocked tracks vetoes only.'''
    reading = IntentSignal(intent='buy')
    plan = engine.select_action('NEW', guard.decide('NEW', reading), reading)
    assert (plan.tier, plan.action) == ('stage', 'reply')
    assert plan.confidence == engine.TIER_CONFIDENCE['stage'] == 0.55
    assert plan.tools == ()
    assert plan.blocked == ()


def test_blocked_reflects_matrix_minus_permitted():
    '''plan.blocked is exactly the vetoed slice the guard cut from the matrix.'''
    reading = IntentSignal(intent='price_inquiry', confidence=0.1)
    plan = engine.select_action('COMMITTED', guard.decide('COMMITTED', reading), reading)
    assert plan.blocked == ('quote_price', 'send_media', 'start_order')


def test_intent_tier_reply_for_off_topic():
    '''Off-topic keeps reply on the intent tier; the vetoes are reported.'''
    reading = IntentSignal(intent='off_topic')
    plan = engine.select_action('NEW', guard.decide('NEW', reading), reading)
    assert (plan.tier, plan.action) == ('intent', 'reply')
    assert plan.blocked == ('escalate', 'record_concern')
    assert plan.fallback_action == 'clarify'


def test_default_tier_clarify_when_nothing_permitted():
    '''With an empty permitted surface the default tier clarifies at 0.25.'''
    plan = engine.select_action('NEW', {'permitted': frozenset()}, {'intent': 'unknown'})
    assert (plan.tier, plan.action) == ('default', engine.DEFAULT_FALLBACK)
    assert plan.confidence == 0.25
    assert plan.fallback_action == 'clarify'
    assert plan.tools == ()
    assert 'default tier' in plan.rationale


def test_tier_confidence_table():
    '''The confidence table covers every ladder tier.'''
    assert engine.TIER_CONFIDENCE == {'safety': 0.9, 'intent': 0.75, 'stage': 0.55, 'default': 0.25}


def test_intent_mapping_and_tool_tables():
    '''The intent-to-action and action-to-tools tables are bound as documented.'''
    assert engine.INTENT_TO_ACTION['buy'] == 'start_order'
    assert engine.INTENT_TO_ACTION['human_request'] == 'escalate'
    assert engine.INTENT_TO_ACTION['unknown'] == 'clarify'
    assert engine.ACTION_TO_TOOLS['quote_price'] == ('find_product',)
    assert engine.ACTION_TO_TOOLS['recommend'] == ('find_product', 'search_faq')
    assert engine.ACTION_TO_TOOLS['reply'] == ()


def test_select_action_accepts_parsed_turn_wrapper():
    '''The ladder reads the intent through a ParsedTurn wrapper too.'''
    parsed = ParsedTurn(reading=IntentSignal(intent='greeting'))
    plan = engine.select_action('NEW', guard.decide('NEW', parsed.reading), parsed)
    assert plan.action == 'reply'
    assert plan.tier == 'intent'
