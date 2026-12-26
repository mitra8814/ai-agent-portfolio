'''Thin persistence kernel shared by every layer of the assistant.

Pattern demonstrated: a small, boring data-access kernel that the rest of the
system builds on. It owns just four concerns:

- canonical UTC timestamps (``now``) so every row sorts and compares correctly;
- connection construction (``connect``) with ``row_factory = sqlite3.Row``, so
  callers read rows like read-only mappings instead of positional tuples - fewer
  indexing bugs and self-documenting query results;
- explicit transactions (``transaction``) using ``BEGIN IMMEDIATE``, which takes
  the write lock up front and makes claim-style operations safe even with several
  workers polling one database file;
- a handful of tiny helpers (settings, activity log, transcript messages) used
  everywhere else.

Connections open in autocommit mode (``isolation_level = None``): single
statements persist immediately, and multi-statement invariants are expressed by
wrapping the block in ``storage.transaction``. The helpers in this module only
execute statements, so they participate correctly in either style.
'''

import contextlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import configuration, tables

DEFAULTS = {
    'assistant_name': 'Sample Assistant',
    'assistant_role': 'Shop Assistant',
    'knowledge_about': '',
    'daily_reply_budget': '200',
}


def now() -> str:
    '''Return the current UTC time as ``YYYY-MM-DDTHH:MM:SSZ``.'''
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def connect(path=None, initialize: bool = True) -> sqlite3.Connection:
    '''Open a SQLite connection with rows readable by column name.

    ``path`` defaults to the configured database path (``:memory:`` is honoured).
    When ``initialize`` is true the idempotent schema is applied. The parent
    directory is created when missing so first runs do not fail on an absent
    ``data/`` folder.
    '''
    if path is None:
        path = configuration.env_settings()['db_path']
    parent = Path(path).parent
    if str(parent) not in ('', '.'):
        parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None
    if initialize:
        tables.create_all(conn)
    return conn


@contextlib.contextmanager
def transaction(c):
    '''Run a block inside one ``BEGIN IMMEDIATE`` transaction.

    Commits on normal exit, rolls back and re-raises on error. Requires a
    connection without a pending implicit transaction (use ``storage.connect``).
    '''
    c.execute('BEGIN IMMEDIATE')
    try:
        yield c
    except BaseException:
        c.rollback()
        raise
    else:
        c.commit()


def settings(c) -> dict:
    '''Return the effective settings: the ``settings`` table over ``DEFAULTS``.'''
    merged = dict(DEFAULTS)
    for row in c.execute('SELECT key, value FROM settings'):
        merged[row['key']] = row['value']
    return merged


def set_setting(c, key, value) -> None:
    '''Upsert one setting row (values are stored as TEXT).'''
    c.execute(
        'INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)',
        (key, '' if value is None else str(value)),
    )


def log_activity(c, user_id, kind, detail: str = '') -> int:
    '''Append one activity-log row and return the activity id.'''
    cur = c.execute(
        'INSERT INTO activity_log (user_id, kind, detail, created) VALUES (?, ?, ?, ?)',
        (user_id, kind, detail or '', now()),
    )
    return cur.lastrowid


def add_message(c, user_id, role, text) -> int:
    '''Append one transcript message row and return the message id.'''
    cur = c.execute(
        'INSERT INTO messages (user_id, role, text, created) VALUES (?, ?, ?, ?)',
        (user_id, role, text or '', now()),
    )
    return cur.lastrowid


def recent_messages(c, user_id, limit: int = 12) -> list:
    '''Return the last ``limit`` messages for a user, oldest first, as dicts.'''
    rows = c.execute(
        'SELECT id, user_id, role, text, created FROM messages WHERE user_id = ?'
        ' ORDER BY id DESC LIMIT ?',
        (user_id, int(limit)),
    ).fetchall()
    return [dict(row) for row in reversed(rows)]
