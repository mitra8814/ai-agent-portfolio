'''End-to-end pipeline runs over the offline stack.'''

import json

from conversation_agent import engine, stages
from conversation_agent.nlu.providers.local import OfflineProvider
from conversation_agent.nlu.providers.provider import ProviderError
from conversation_agent.queue import jobs
from conversation_agent.stages.apply import advance_stage


def _canned_reply():
    '''The reply text the offline provider always returns.'''
    return json.loads(OfflineProvider().call([]))['reply']


def test_pipeline_happy_path(db, provider, toolbox):
    '''A clean turn delivers the reply, traces, stores messages and enqueues delivery.'''
    state = engine.TurnPipeline().handle(
        db, 'u1', 'What can you do for me?', provider=provider, toolbox=toolbox)
    assert state.outcome == 'ok'
    assert state.delivered == _canned_reply()
    assert state.stage_before == 'NEW' and state.stage_after == 'NEW'
    assert state.audit.passed is True
    trace = db.execute('SELECT * FROM turn_decisions').fetchall()
    assert len(trace) == 1
    assert trace[0]['outcome'] == 'ok'
    assert trace[0]['stage_to'] == 'NEW'
    messages = [row['role'] for row in db.execute('SELECT role FROM messages ORDER BY id')]
    assert messages == ['user', 'assistant']
    delivery = db.execute('SELECT * FROM outbound_queue').fetchone()
    assert json.loads(delivery['payload']) == {'text': state.delivered}
    assert delivery['status'] == 'pending'
    assert delivery['message_id'].startswith('msg/u1/turn-')


def test_pipeline_fallback_on_corrupted_provider(db, toolbox):
    '''A provider returning garbage yields the safe fallback text.'''
    provider = OfflineProvider(response='this is not json at all')
    state = engine.TurnPipeline().handle(db, 'u1', 'hello', provider=provider, toolbox=toolbox)
    assert state.outcome == 'fallback'
    assert state.delivered == engine.SAFE_FALLBACK_TEXT
    assert state.reading.parsed_ok is False


def test_pipeline_survives_provider_error(db):
    '''A raising provider is recorded and the turn still delivers something.'''
    class _ExplodingProvider:
        name = 'exploding'

        def call(self, messages, settings=None):
            raise ProviderError('unit-boom')

    state = engine.TurnPipeline().handle(db, 'u1', 'hello', provider=_ExplodingProvider())
    assert state.outcome == 'error'
    assert state.errors and 'nlu provider error' in state.errors[0]
    assert state.delivered == engine.SAFE_FALLBACK_TEXT
    count = db.execute('SELECT COUNT(*) AS n FROM turn_decisions').fetchone()['n']
    assert count >= 1


def test_pipeline_never_raises_on_broken_step(db):
    '''A step that raises is recorded with the outcome; nothing propagates.'''
    class _BoomStep:
        name = 'boomstep'

        def run(self, state, ctx):
            raise RuntimeError('kaboom')

    state = engine.TurnPipeline(steps=[_BoomStep()]).handle(db, 'u1', 'hello')
    assert state.outcome == 'error'
    assert state.errors[0].startswith('boomstep: RuntimeError')
    assert 'kaboom' in state.errors[0]


def test_process_jobs_drains_queue(db):
    '''process_jobs claims an enqueued job, handles it, and completes it.'''
    jobs.enqueue_job(db, 'jobuser', 'turn', {'text': 'please help'})
    assert engine.process_jobs(db, engine.TurnPipeline()) == 1
    assert db.execute('SELECT status FROM job_queue').fetchone()['status'] == 'done'
    roles = [
        row['role']
        for row in db.execute('SELECT role FROM messages WHERE user_id = ?', ('jobuser',))]
    assert roles == ['user', 'assistant']
    assert engine.process_jobs(db, engine.TurnPipeline()) == 0


def test_buy_intent_advances_evaluating_to_committed(db, toolbox):
    '''A scripted buy turn on an EVALUATING customer lands in COMMITTED.'''
    assert advance_stage(db, 'buyer', 'EVALUATING') == 'EVALUATING'
    payload = {
        'reading': {'intent': 'buy', 'confidence': 0.9, 'entities': {}, 'purchase_signal': 'buy'},
        'reply': 'Great choice. I can start that order for you right away.',
        'proposed_action': 'start_order',
        'topic': 'purchase',
    }
    provider = OfflineProvider(response=json.dumps(payload))
    state = engine.TurnPipeline().handle(
        db, 'buyer', 'I want to buy the sample widget now', provider=provider, toolbox=toolbox)
    assert state.proposal.target == 'COMMITTED'
    assert state.proposal.rule == 'R07'
    assert state.stage_after == 'COMMITTED'
    assert stages.stage_of(db, 'buyer') == 'COMMITTED'
    assert state.plan.tier == 'stage'
    assert state.plan.action == 'reply'
    assert state.plan.blocked == ()
    assert state.audit.passed is True
