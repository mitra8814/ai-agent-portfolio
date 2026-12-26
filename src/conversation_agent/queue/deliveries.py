'''Idempotent delivery queue with outcome classification and capped backoff.

Pattern demonstrated: at-least-once delivery made safe by idempotency. Every
outbound message carries a caller-built ``message_id`` (``kind/user_id/dedup``);
that id IS the dedup contract - inserting the same id again is a no-op, so a
crash between send and acknowledge can never double-send. Failed sends are
classified (``delivered`` / ``discard`` / ``retry`` / ``abort``): permanent
client errors are discarded, authentication failures abort the worker for
operator attention, and everything else retries with exponential backoff capped
at 90 seconds. A ``coalesce`` enqueue replaces a still-pending payload instead of
piling up duplicates (newest wins).
'''

import json
import time

from .. import storage

_RETRY_CAP_SECONDS = 90.0


def build_message_id(kind: str, user_id: str, dedup) -> str:
    '''Build the dedup id ``{kind}/{user_id}/{dedup}``.'''
    return f'{kind}/{user_id}/{dedup}'


def _dump(value) -> str:
    '''Serialize a payload to JSON text (strings pass through unchanged).'''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def enqueue_outbound(c, user_id, kind: str, message_id: str, payload, coalesce: bool = False):
    '''Insert a delivery row; return ``message_id`` or None when ignored.

    A repeated ``message_id`` is ignored (the id is the dedup contract). With
    ``coalesce=True`` a still-pending row's payload is replaced and its
    ``attempts``/``next_try`` reset, so rapid edits collapse into one send.
    '''
    moment = storage.now()
    existing = c.execute(
        'SELECT status FROM outbound_queue WHERE message_id = ?',
        (message_id,),
    ).fetchone()
    if existing is not None:
        if coalesce and existing['status'] == 'pending':
            c.execute(
                'UPDATE outbound_queue SET payload = ?, attempts = 0, next_try = 0,'
                ' status = ?, updated = ? WHERE message_id = ? AND status = ?',
                (_dump(payload), 'pending', moment, message_id, 'pending'),
            )
            return message_id
        return None
    cur = c.execute(
        'INSERT OR IGNORE INTO outbound_queue'
        ' (user_id, kind, message_id, payload, status, attempts, next_try, error, created, updated)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (user_id, kind, message_id, _dump(payload), 'pending', 0, 0, '', moment, moment),
    )
    return message_id if cur.rowcount and cur.rowcount > 0 else None


def classify_outcome(ok: bool, status_code) -> str:
    '''Classify a send attempt as delivered, discard, retry, or abort.

    Status codes drive the verdict when present (2xx delivered; 400/404/409
    discard; 401/403 abort; everything else retry). Without a status code the
    ``ok`` flag decides: success is delivered, failure is retryable.
    '''
    if status_code is None:
        return 'delivered' if ok else 'retry'
    code = int(status_code)
    if 200 <= code < 300:
        return 'delivered'
    if code in (400, 404, 409):
        return 'discard'
    if code in (401, 403):
        return 'abort'
    return 'retry'


def next_delay(attempts: int) -> float:
    '''Exponential backoff for the given attempt count: 1, 3, 9, ... capped at 90s.'''
    ordinal = max(1, int(attempts))
    return float(min(_RETRY_CAP_SECONDS, 3 ** (ordinal - 1)))


def claim_due(c, now_ts=None, limit: int = 20) -> list:
    '''Return due pending rows (``next_try <= now``) oldest first, as dicts.'''
    moment = time.time() if now_ts is None else float(now_ts)
    rows = c.execute(
        'SELECT * FROM outbound_queue WHERE status = ? AND next_try <= ? ORDER BY id LIMIT ?',
        ('pending', moment, int(limit)),
    ).fetchall()
    return [dict(row) for row in rows]


def apply_outcome(c, row, verdict: str, now_ts=None) -> None:
    '''Apply the classification verdict for one claimed row.

    ``delivered`` marks the row sent, ``discard`` drops it, ``abort`` fails it
    with error ``aborted`` (the worker stops and alerts), and ``retry``
    schedules the next attempt: attempts+1 and
    ``next_try = now + next_delay(attempts + 1)`` while staying ``pending``.
    '''
    if verdict not in ('delivered', 'discard', 'retry', 'abort'):
        raise ValueError(f'unknown verdict: {verdict}')
    moment = time.time() if now_ts is None else float(now_ts)
    row_id = row['id']
    now_text = storage.now()
    if verdict == 'delivered':
        c.execute(
            'UPDATE outbound_queue SET status = ?, error = ?, updated = ? WHERE id = ?',
            ('sent', '', now_text, row_id),
        )
    elif verdict == 'discard':
        c.execute(
            'UPDATE outbound_queue SET status = ?, updated = ? WHERE id = ?',
            ('dropped', now_text, row_id),
        )
    elif verdict == 'abort':
        c.execute(
            'UPDATE outbound_queue SET status = ?, error = ?, updated = ? WHERE id = ?',
            ('failed', 'aborted', now_text, row_id),
        )
    else:
        attempts = int(row['attempts'] or 0) + 1
        c.execute(
            'UPDATE outbound_queue SET status = ?, attempts = ?, next_try = ?, updated = ?'
            ' WHERE id = ?',
            ('pending', attempts, moment + next_delay(attempts), now_text, row_id),
        )
