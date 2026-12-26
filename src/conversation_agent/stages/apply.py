'''Stage persistence — the only database-touching stage code.

Design idea: one narrow write path for stage state. The pure halves of the
stage system (``lifecycle`` data and inference, ``rules`` proposals) never
open a transaction; this module is the single place where a stage is read
from or written to storage. ``stage_of`` reads tolerantly (a missing or
empty profile row is ``NEW``); ``advance_stage`` is the ONLY function that
writes stage state, so every change lands with its audit trail — an
``activity_log`` row and a ``sessions`` history entry — inside one
transaction.

The ``storage`` seam is imported lazily inside the write path so the pure
parts of the package import cleanly without it.
'''

from __future__ import annotations

import json

from .lifecycle import STAGE_DEPTH, can_advance

_DEFAULT_STAGE = 'NEW'


def stage_of(c, user_id) -> str:
    '''Read the stored stage for a customer; missing or empty data reads as NEW.'''
    row = c.execute('SELECT stage FROM profiles WHERE user_id = ?', (user_id,)).fetchone()
    if row is None:
        return _DEFAULT_STAGE
    stage = row[0]
    if not stage:
        return _DEFAULT_STAGE
    return str(stage)


def advance_stage(c, user_id, target, note: str = '') -> str | None:
    '''Apply a stage change, or decline it.

    Returns the new stage on a valid advance, the unchanged stage on a
    same-stage no-op, and None (with no write) on an invalid or unknown move.
    The forward-only check comes from ``lifecycle.can_advance``; the profile
    upsert, the ``stage_change`` activity row and the latest ``sessions``
    history entry are written in one transaction.
    '''
    from .. import storage

    if target not in STAGE_DEPTH:
        return None
    current = stage_of(c, user_id)
    if not can_advance(current, target):
        return None
    if target == current:
        return current

    moment = storage.now()
    detail = json.dumps({'from': current, 'to': target, 'note': note}, ensure_ascii=False)
    with storage.transaction(c):
        c.execute(
            'INSERT INTO profiles(user_id, stage, updated_at) VALUES (?, ?, ?) '
            'ON CONFLICT(user_id) DO UPDATE SET stage = excluded.stage, updated_at = excluded.updated_at',
            (user_id, target, moment),
        )
        storage.log_activity(c, user_id, 'stage_change', detail)
        _append_session_history(c, user_id, current, target, moment)
    return target


def _append_session_history(c, user_id, previous, target, moment) -> None:
    '''Append the move to the latest sessions row of the customer, if any.'''
    row = c.execute(
        'SELECT id, state_history FROM sessions WHERE user_id = ? ORDER BY id DESC LIMIT 1',
        (user_id,),
    ).fetchone()
    if row is None:
        return
    session_id, raw_history = row[0], row[1]
    try:
        history = json.loads(raw_history) if raw_history else []
    except (TypeError, ValueError):
        history = []
    if not isinstance(history, list):
        history = []
    history.append({'from': previous, 'to': target, 'at': moment})
    c.execute(
        'UPDATE sessions SET state = ?, state_history = ?, updated_at = ? WHERE id = ?',
        (target, json.dumps(history, ensure_ascii=False), moment, session_id),
    )
