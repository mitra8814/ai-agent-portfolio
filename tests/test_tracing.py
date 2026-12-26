'''Decision tracing: sessions, turn traces, step spans, tool audits, PII rule.'''

import json

from conversation_agent import trace_log


def test_begin_session_seeds_state_history(db):
    '''A new session row starts with the NEW stage in its history.'''
    session_id = trace_log.begin_session(db, 'u1')
    row = db.execute(
        'SELECT user_id, channel, state, state_history FROM sessions WHERE id = ?',
        (session_id,)).fetchone()
    assert row['user_id'] == 'u1'
    assert row['channel'] == 'web'
    assert row['state'] == 'NEW'
    assert json.loads(row['state_history']) == ['NEW']


def test_open_turn_trace_sanitizes_evidence(db):
    '''The reading is stored without its PII-bearing evidence key.'''
    session_id = trace_log.begin_session(db, 'u1')
    trace_id = trace_log.open_turn_trace(
        db, session_id, 1, stage_from='NEW',
        reading={'intent': 'buy', 'confidence': 0.8, 'evidence': 'SECRET-CARD-4111'},
        input_context={'budget': 3500},
    )
    row = db.execute('SELECT * FROM turn_decisions WHERE id = ?', (trace_id,)).fetchone()
    stored = json.loads(row['reading'])
    assert stored['intent'] == 'buy'
    assert 'evidence' not in stored
    assert 'SECRET-CARD-4111' not in row['reading']
    assert json.loads(row['input_context']) == {'budget': 3500}
    assert row['stage_from'] == 'NEW'
    assert row['seq'] == 1


def test_add_step_writes_turn_steps(db):
    '''Step spans land in turn_steps with JSON payloads.'''
    session_id = trace_log.begin_session(db, 'u1')
    trace_id = trace_log.open_turn_trace(db, session_id, 2)
    trace_log.add_step(db, trace_id, 'understanding', {'ms': 12})
    trace_log.add_step(db, trace_id, 'gate', {'ms': 1})
    rows = db.execute(
        'SELECT name, payload FROM turn_steps WHERE trace_id = ? ORDER BY id',
        (trace_id,)).fetchall()
    assert [row['name'] for row in rows] == ['understanding', 'gate']
    assert json.loads(rows[0]['payload']) == {'ms': 12}


def test_close_turn_trace_finalizes(db):
    '''Closing stores the action, rationale, tools, outcome and stage_to.'''
    session_id = trace_log.begin_session(db, 'u1')
    trace_id = trace_log.open_turn_trace(db, session_id, 3, stage_from='NEW')
    trace_log.close_turn_trace(
        db, trace_id, action='recommend', rationale='intent tier',
        stage_to='EXPLORING', tools=['find_product'], outcome='fallback')
    row = db.execute('SELECT * FROM turn_decisions WHERE id = ?', (trace_id,)).fetchone()
    assert json.loads(row['decision']) == {'action': 'recommend', 'rationale': 'intent tier'}
    assert json.loads(row['tools_used']) == ['find_product']
    assert row['outcome'] == 'fallback'
    assert row['stage_to'] == 'EXPLORING'


def test_audit_tool_call_writes_row(db):
    '''Tool calls are audited with args, ok flag, duration and error.'''
    session_id = trace_log.begin_session(db, 'u1')
    trace_log.audit_tool_call(
        db, 'find_product', session_id=session_id, args={'query': 'widget'}, ok=True, ms=7)
    row = db.execute('SELECT * FROM tool_audit').fetchone()
    assert row['name'] == 'find_product'
    assert row['session_id'] == session_id
    assert json.loads(row['args']) == {'query': 'widget'}
    assert row['ok'] == 1
    assert row['ms'] == 7
    trace_log.audit_tool_call(db, 'send_media', ok=False, error='tool_error')
    failed = db.execute('SELECT ok, error FROM tool_audit WHERE name = ?', ('send_media',)).fetchone()
    assert failed['ok'] == 0 and failed['error'] == 'tool_error'


def test_sanitizer_strips_evidence_from_rich_reading(db):
    '''The sanitizer strips evidence even when callers pass rich readings.'''
    session_id = trace_log.begin_session(db, 'u1')
    reading = {'intent': 'price_inquiry', 'confidence': 0.5, 'evidence': 'CUSTOMER-PHRASE-XYZ'}
    trace_log.open_turn_trace(db, session_id, 4, reading=reading)
    row = db.execute(
        'SELECT reading FROM turn_decisions ORDER BY id DESC LIMIT 1').fetchone()
    assert 'CUSTOMER-PHRASE-XYZ' not in row['reading']
