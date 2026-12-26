'''Customer concern lifecycle as learning-loop input.

Pattern demonstrated: treating customer concerns as structured, resolvable
records instead of free text to forget. ``log_concern`` opens one row per concern
kind with its evidence; ``open_concerns`` tells the policy layer how much
resistance is still standing; ``count_attempt`` marks that the assistant tried
(again) to address it, with a timestamp for recency-aware strategies; and
``close_concern`` closes the loop. Closures are additionally written to the
activity log (the sealed schema has no ``closed_by`` column, so the closer is
recorded as an audit event) - the pattern turns conversations into measurable
feedback.
'''

import json

from . import storage


def log_concern(c, user_id, kind, evidence: str = '') -> int:
    '''Insert one open concern row and return its id.'''
    cur = c.execute(
        'INSERT INTO concerns (user_id, kind, evidence, resolved, attempts, last_attempt_at, created)'
        ' VALUES (?, ?, ?, 0, 0, NULL, ?)',
        (user_id, kind, evidence or '', storage.now()),
    )
    return cur.lastrowid


def open_concerns(c, user_id) -> int:
    '''Count unresolved concerns for one customer.'''
    row = c.execute(
        'SELECT COUNT(*) AS open_concerns FROM concerns WHERE user_id = ? AND resolved = 0',
        (user_id,),
    ).fetchone()
    return int(row['open_concerns'])


def close_concern(c, concern_id, closed_by: str = '') -> bool:
    '''Mark one concern resolved; record who closed it as an activity event.'''
    row = c.execute('SELECT user_id FROM concerns WHERE id = ?', (concern_id,)).fetchone()
    if row is None:
        return False
    c.execute('UPDATE concerns SET resolved = 1 WHERE id = ?', (concern_id,))
    detail = json.dumps({'concern_id': int(concern_id), 'closed_by': closed_by}, ensure_ascii=False)
    storage.log_activity(c, row['user_id'], 'concern_closed', detail)
    return True


def count_attempt(c, concern_id) -> int:
    '''Count one handling attempt against a concern; return the new count.'''
    c.execute(
        'UPDATE concerns SET attempts = attempts + 1, last_attempt_at = ? WHERE id = ?',
        (storage.now(), concern_id),
    )
    row = c.execute('SELECT attempts FROM concerns WHERE id = ?', (concern_id,)).fetchone()
    return int(row['attempts']) if row is not None else 0
