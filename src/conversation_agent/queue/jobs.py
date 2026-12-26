'''Database-backed job queue with claim semantics and bounded retries.

Pattern demonstrated: a durable work queue in plain SQLite. Claims run inside a
``BEGIN IMMEDIATE`` transaction (select oldest pending row, flip it to running),
which is single-worker-safe even with several processes polling the same file:
only one claimer can hold the write lock at a time. Completion and failure are
explicit acknowledgements, and ``requeue_stale`` recovers rows whose worker died
mid-flight: they return to pending with attempts+1, or move to error once they
would exceed ``max_attempts`` - bounded retries without infinite poison loops.
'''

import json
from datetime import datetime, timedelta, timezone

from .. import storage


def _dump(value) -> str:
    '''Serialize a payload to JSON text (strings pass through unchanged).'''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _load(value):
    '''Parse a stored JSON payload; unparseable values pass through unchanged.'''
    if value is None or value == '':
        return {}
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _iso_cutoff(seconds: float) -> str:
    '''UTC timestamp string ``seconds`` ago, comparable with ``storage.now()``.'''
    moment = datetime.now(timezone.utc) - timedelta(seconds=float(seconds))
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def enqueue_job(c, user_id, kind: str, payload, version: int = 1) -> int:
    '''Append one job and return its id.'''
    moment = storage.now()
    cur = c.execute(
        'INSERT INTO job_queue (user_id, kind, payload, status, attempts, version, error,'
        ' created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (user_id, kind, _dump(payload), 'pending', 0, int(version), '', moment, moment),
    )
    return cur.lastrowid


def claim_job(c):
    '''Claim the oldest pending job inside an immediate transaction.

    Returns the job as a dict with ``payload`` parsed and ``status`` already
    flipped to ``running``, or None when the queue is empty. The claimed row is
    marked ``running`` before the lock is released.
    '''
    with storage.transaction(c):
        row = c.execute(
            'SELECT * FROM job_queue WHERE status = ? ORDER BY id LIMIT 1',
            ('pending',),
        ).fetchone()
        if row is None:
            return None
        c.execute(
            'UPDATE job_queue SET status = ?, updated = ? WHERE id = ?',
            ('running', storage.now(), row['id']),
        )
    job = dict(row)
    job['status'] = 'running'
    job['payload'] = _load(job.get('payload'))
    return job


def complete_job(c, job_id) -> None:
    '''Acknowledge successful processing.'''
    c.execute(
        'UPDATE job_queue SET status = ?, error = ?, updated = ? WHERE id = ?',
        ('done', '', storage.now(), job_id),
    )


def fail_job(c, job_id, error: str = '') -> None:
    '''Acknowledge failed processing with an error note.'''
    c.execute(
        'UPDATE job_queue SET status = ?, error = ?, updated = ? WHERE id = ?',
        ('error', str(error or ''), storage.now(), job_id),
    )


def cancel_job(c, job_id, reason: str = '') -> None:
    '''Cancel a job; the reason is kept in the error column for forensics.'''
    c.execute(
        'UPDATE job_queue SET status = ?, error = ?, updated = ? WHERE id = ?',
        ('cancelled', str(reason or ''), storage.now(), job_id),
    )


def requeue_stale(c, older_than_seconds: float, max_attempts: int = 5) -> int:
    '''Requeue ``running`` rows older than the cutoff; return the moved count.

    A stale row goes back to ``pending`` with attempts+1, or to ``error`` when
    the next attempt would exceed ``max_attempts``.
    '''
    cutoff = _iso_cutoff(older_than_seconds)
    moved = 0
    with storage.transaction(c):
        rows = c.execute(
            'SELECT id, attempts FROM job_queue WHERE status = ? AND updated < ? ORDER BY id',
            ('running', cutoff),
        ).fetchall()
        for row in rows:
            attempts = int(row['attempts'] or 0) + 1
            if attempts > int(max_attempts):
                c.execute(
                    'UPDATE job_queue SET status = ?, attempts = ?, error = ?, updated = ?'
                    ' WHERE id = ?',
                    ('error', attempts, 'stale job exceeded max attempts', storage.now(), row['id']),
                )
            else:
                c.execute(
                    'UPDATE job_queue SET status = ?, attempts = ?, updated = ? WHERE id = ?',
                    ('pending', attempts, storage.now(), row['id']),
                )
            moved += 1
    return moved
