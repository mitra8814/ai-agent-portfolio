'''Workers: the outbox loop and the agent job loop, without real threads.'''


from conversation_agent.queue import deliveries, jobs
from conversation_agent.queue.workers import AgentWorker, OutboxWorker


class _FakeStopEvent:
    '''Fake stop event: is_set() returns False once, then always True.'''

    def __init__(self):
        self.calls = 0

    def is_set(self):
        self.calls += 1
        return self.calls > 1


def test_outbox_worker_marks_delivered(db):
    '''A 200 verdict marks the row sent with no error.'''
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/ok', {'text': 'hello'})
    worker = OutboxWorker(sender=lambda payload: {'ok': True, 'status_code': 200}, connection=db)
    assert worker.run_once(now_ts=1000.0) == 1
    row = db.execute(
        'SELECT status, error FROM outbound_queue WHERE message_id = ?', ('msg/u1/ok',)).fetchone()
    assert row['status'] == 'sent'
    assert row['error'] == ''


def test_outbox_worker_discards_client_error(db):
    '''A 404 verdict marks the row dropped.'''
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/gone', {'text': 'hello'})
    worker = OutboxWorker(sender=lambda payload: {'ok': False, 'status_code': 404}, connection=db)
    assert worker.run_once(now_ts=1000.0) == 1
    row = db.execute('SELECT status FROM outbound_queue').fetchone()
    assert row['status'] == 'dropped'


def test_outbox_worker_retries_with_backoff(db):
    '''A 500 verdict bumps attempts and schedules the next try.'''
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/retry', {'text': 'hello'})
    worker = OutboxWorker(sender=lambda payload: {'ok': False, 'status_code': 500}, connection=db)
    assert worker.run_once(now_ts=1000.0) == 1
    row = db.execute('SELECT status, attempts, next_try FROM outbound_queue').fetchone()
    assert row['status'] == 'pending'
    assert row['attempts'] == 1
    assert row['next_try'] == 1001.0


def test_outbox_worker_sender_exception_retries(db):
    '''A raising sender is classified as a retryable failure.'''
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/raise', {'text': 'hello'})

    def broken_sender(payload):
        raise RuntimeError('smtp down')

    worker = OutboxWorker(sender=broken_sender, connection=db)
    worker.run_once(now_ts=1000.0)
    row = db.execute('SELECT status, attempts FROM outbound_queue').fetchone()
    assert row['status'] == 'pending'
    assert row['attempts'] == 1


def test_outbox_worker_abort_stops_batch(db):
    '''An abort marks the row failed, calls on_abort once, and stops the batch.'''
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/first', {'text': 'a'})
    deliveries.enqueue_outbound(db, 'u1', 'message', 'msg/u1/second', {'text': 'b'})
    aborted = []
    worker = OutboxWorker(
        sender=lambda payload: {'ok': False, 'status_code': 401},
        on_abort=aborted.append, connection=db)
    assert worker.run_once(now_ts=1000.0) == 1
    states = {
        row['message_id']: row['status']
        for row in db.execute('SELECT message_id, status FROM outbound_queue')}
    assert states['msg/u1/first'] == 'failed'
    assert states['msg/u1/second'] == 'pending'
    assert len(aborted) == 1
    assert aborted[0]['message_id'] == 'msg/u1/first'


def test_outbox_worker_run_exits_on_stop_event(db):
    '''run() loops run_once plus injected sleep until the stop event is set.'''
    sleeps = []
    worker = OutboxWorker(
        sender=lambda payload: {'ok': True}, connection=db,
        poll_interval=0.25, sleep=lambda seconds: sleeps.append(seconds))
    worker.run(_FakeStopEvent())
    assert sleeps == [0.25]


def test_agent_worker_completes_job(db):
    '''AgentWorker claims one job, runs the pipeline callable, completes it.'''
    jobs.enqueue_job(db, 'u1', 'turn', {'text': 'hi'})
    seen = []

    def pipeline(conn, job):
        seen.append(job['payload']['text'])

    worker = AgentWorker(pipeline=pipeline, connection=db)
    assert worker.run_once() is True
    assert seen == ['hi']
    assert db.execute('SELECT status FROM job_queue').fetchone()['status'] == 'done'


def test_agent_worker_fails_poisoned_job(db):
    '''A raising pipeline marks the job failed with the error recorded.'''
    jobs.enqueue_job(db, 'u1', 'turn', {'text': 'hi'})

    def pipeline(conn, job):
        raise RuntimeError('pipeline exploded')

    worker = AgentWorker(pipeline=pipeline, connection=db)
    assert worker.run_once() is True
    row = db.execute('SELECT status, error FROM job_queue').fetchone()
    assert row['status'] == 'error'
    assert 'pipeline exploded' in row['error']


def test_agent_worker_empty_queue(db):
    '''An empty queue yields a False run_once.'''
    worker = AgentWorker(pipeline=lambda conn, job: None, connection=db)
    assert worker.run_once() is False


def test_agent_worker_run_exits_on_stop_event(db):
    '''run() stops after the fake stop event flips; only injected sleep runs.'''
    sleeps = []
    worker = AgentWorker(
        pipeline=lambda conn, job: None, connection=db,
        poll_interval=0.1, sleep=lambda seconds: sleeps.append(seconds))
    worker.run(_FakeStopEvent())
    assert sleeps == [0.1]
