'''Durable job queue and idempotent delivery queue semantics.'''

import json

import pytest

from conversation_agent.queue import deliveries, jobs


def test_enqueue_and_claim_oldest_first(db):
    '''Claims hand out pending jobs oldest first and mark them running.'''
    first = jobs.enqueue_job(db, 'u1', 'turn', {'text': 'one'})
    second = jobs.enqueue_job(db, 'u2', 'turn', {'text': 'two'})
    claimed = jobs.claim_job(db)
    assert claimed['id'] == first
    assert claimed['status'] == 'running'
    assert claimed['payload'] == {'text': 'one'}
    assert jobs.claim_job(db)['id'] == second
    assert jobs.claim_job(db) is None


def test_job_acknowledgements(db):
    '''complete, fail and cancel write their statuses and error notes.'''
    done_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    fail_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    cancel_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    jobs.complete_job(db, done_id)
    jobs.fail_job(db, fail_id, error='it broke')
    jobs.cancel_job(db, cancel_id, reason='not needed')
    rows = {row['id']: row for row in db.execute('SELECT * FROM job_queue')}
    assert rows[done_id]['status'] == 'done'
    assert rows[fail_id]['status'] == 'error' and rows[fail_id]['error'] == 'it broke'
    assert rows[cancel_id]['status'] == 'cancelled' and rows[cancel_id]['error'] == 'not needed'


def test_requeue_stale_moves_old_running_back_to_pending(db):
    '''A stale running job returns to pending with attempts+1.'''
    job_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    jobs.claim_job(db)
    db.execute('UPDATE job_queue SET updated = ? WHERE id = ?', ('2020-01-01T00:00:00Z', job_id))
    assert jobs.requeue_stale(db, older_than_seconds=60) == 1
    row = db.execute('SELECT status, attempts FROM job_queue WHERE id = ?', (job_id,)).fetchone()
    assert row['status'] == 'pending'
    assert row['attempts'] == 1


def test_requeue_stale_errors_beyond_max_attempts(db):
    '''A stale job past max_attempts moves to error with a note.'''
    job_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    jobs.claim_job(db)
    db.execute(
        'UPDATE job_queue SET updated = ?, attempts = ? WHERE id = ?',
        ('2020-01-01T00:00:00Z', 5, job_id),
    )
    assert jobs.requeue_stale(db, older_than_seconds=60, max_attempts=5) == 1
    row = db.execute(
        'SELECT status, attempts, error FROM job_queue WHERE id = ?', (job_id,)).fetchone()
    assert row['status'] == 'error'
    assert row['attempts'] == 6
    assert 'max attempts' in row['error']


def test_requeue_stale_ignores_fresh_rows(db):
    '''A running row updated "in the future" is never considered stale.'''
    job_id = jobs.enqueue_job(db, 'u1', 'turn', {})
    jobs.claim_job(db)
    db.execute('UPDATE job_queue SET updated = ? WHERE id = ?', ('2099-01-01T00:00:00Z', job_id))
    assert jobs.requeue_stale(db, older_than_seconds=60) == 0
    row = db.execute('SELECT status FROM job_queue WHERE id = ?', (job_id,)).fetchone()
    assert row['status'] == 'running'


def test_build_message_id_format():
    '''Message ids are kind/user/dedup triples.'''
    assert deliveries.build_message_id('msg', 'u1', 'turn-1') == 'msg/u1/turn-1'


def test_enqueue_outbound_dedup(db):
    '''Re-inserting the same message id is ignored.'''
    first = deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/1', {'text': 'a'})
    again = deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/1', {'text': 'b'})
    assert first == 'msg/u1/1'
    assert again is None
    count = db.execute('SELECT COUNT(*) AS n FROM outbound_queue').fetchone()['n']
    assert count == 1


def test_enqueue_outbound_coalesce_replaces_pending(db):
    '''Coalescing a pending row replaces its payload and resets attempts.'''
    message_id = 'msg/u1/coalesce'
    deliveries.enqueue_outbound(db, 'u1', 'message', message_id, {'text': 'v1'})
    row = deliveries.claim_due(db, now_ts=100.0)[0]
    deliveries.apply_outcome(db, row, 'retry', now_ts=100.0)
    result = deliveries.enqueue_outbound(
        db, 'u1', 'message', message_id, {'text': 'v2'}, coalesce=True)
    assert result == message_id
    row = db.execute(
        'SELECT payload, attempts, next_try FROM outbound_queue WHERE message_id = ?',
        (message_id,)).fetchone()
    assert json.loads(row['payload']) == {'text': 'v2'}
    assert row['attempts'] == 0
    assert row['next_try'] == 0
    count = db.execute('SELECT COUNT(*) AS n FROM outbound_queue').fetchone()['n']
    assert count == 1


def test_classify_outcome_table():
    '''2xx delivered; 400/404/409 discard; 401/403 abort; everything else retries.'''
    assert deliveries.classify_outcome(True, 200) == 'delivered'
    assert deliveries.classify_outcome(True, 204) == 'delivered'
    assert deliveries.classify_outcome(False, 400) == 'discard'
    assert deliveries.classify_outcome(False, 404) == 'discard'
    assert deliveries.classify_outcome(False, 409) == 'discard'
    assert deliveries.classify_outcome(False, 401) == 'abort'
    assert deliveries.classify_outcome(False, 403) == 'abort'
    assert deliveries.classify_outcome(False, 500) == 'retry'
    assert deliveries.classify_outcome(False, 503) == 'retry'
    assert deliveries.classify_outcome(True, None) == 'delivered'
    assert deliveries.classify_outcome(False, None) == 'retry'


def test_next_delay_sequence():
    '''Backoff is 1, 3, 9, 27, 81 then capped at 90 seconds.'''
    delays = [deliveries.next_delay(attempt) for attempt in range(1, 8)]
    assert delays == [1.0, 3.0, 9.0, 27.0, 81.0, 90.0, 90.0]


def test_claim_due_respects_next_try(db):
    '''claim_due returns only pending rows whose next_try is due, oldest first.'''
    early = deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/early', {'text': 'e'})
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/late', {'text': 'l'})
    db.execute('UPDATE outbound_queue SET next_try = ? WHERE message_id = ?', (2000.0, 'msg/u1/late'))
    due = deliveries.claim_due(db, now_ts=1000.0)
    assert [row['message_id'] for row in due] == ['msg/u1/early']
    assert due[0]['message_id'] == early


def test_apply_outcome_transitions(db):
    '''Each verdict writes its documented row state, including retry backoff.'''
    for suffix in ('delivered', 'dropped', 'aborted', 'retried'):
        deliveries.enqueue_outbound(db, 'u1', 'message', f'msg/u1/{suffix}', {'text': suffix})
    rows = {row['message_id']: row for row in deliveries.claim_due(db, now_ts=1000.0)}
    deliveries.apply_outcome(db, rows['msg/u1/delivered'], 'delivered', now_ts=1000.0)
    deliveries.apply_outcome(db, rows['msg/u1/dropped'], 'discard', now_ts=1000.0)
    deliveries.apply_outcome(db, rows['msg/u1/aborted'], 'abort', now_ts=1000.0)
    deliveries.apply_outcome(db, rows['msg/u1/retried'], 'retry', now_ts=1000.0)
    states = {row['message_id']: row for row in db.execute('SELECT * FROM outbound_queue')}
    assert states['msg/u1/delivered']['status'] == 'sent'
    assert states['msg/u1/dropped']['status'] == 'dropped'
    assert states['msg/u1/aborted']['status'] == 'failed'
    assert states['msg/u1/aborted']['error'] == 'aborted'
    retried = states['msg/u1/retried']
    assert retried['status'] == 'pending'
    assert retried['attempts'] == 1
    assert retried['next_try'] == 1001.0
    with pytest.raises(ValueError):
        deliveries.apply_outcome(db, rows['msg/u1/retried'], 'explode', now_ts=1000.0)
