'''Idempotent, additive database schema shared as a sealed contract.

Pattern demonstrated: schema-as-code without a migration framework. Every table
and index is created with ``CREATE ... IF NOT EXISTS`` so any process - web
handler, worker, or one-off script - can call ``create_all`` at startup without
coordination, and re-running it is always safe. The schema evolves additively by
discipline: new tables, new columns with defaults, new indexes; never renames or
drops, so an existing database keeps working across releases.

The exact table and column names below are a sealed contract relied on by the
conversation brain modules, the orchestrator, and the queue workers:
``settings``, ``customers``, ``messages``, ``profiles``, ``sessions``,
``turn_decisions``, ``turn_steps``, ``tool_audit``, ``job_queue``,
``outbound_queue``, ``digests``, ``concerns``, ``activity_log``.
'''

SCHEMA_SQL = '''
-- Configuration key/value store merged over built-in defaults.
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Customers known to the shop (minimal, generic identity fields).
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    created TEXT,
    updated TEXT
);

-- Raw conversation transcript (the only table allowed to hold message text).
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    role TEXT,
    text TEXT,
    created TEXT
);

-- Derived per-customer profile kept by the memory/understanding layer.
CREATE TABLE IF NOT EXISTS profiles (
    user_id TEXT PRIMARY KEY,
    stage TEXT DEFAULT 'NEW',
    attributes TEXT DEFAULT '{}',
    confidence REAL DEFAULT 0,
    updated_at TEXT
);

-- One row per assistant session, with the lifecycle stage and its history.
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    channel TEXT DEFAULT 'web',
    state TEXT DEFAULT 'NEW',
    state_history TEXT DEFAULT '[]',
    started_at TEXT,
    updated_at TEXT
);

-- Decision trace spine: one row per conversational turn.
CREATE TABLE IF NOT EXISTS turn_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    seq INTEGER,
    stage_from TEXT DEFAULT '',
    stage_to TEXT DEFAULT '',
    reading TEXT DEFAULT '{}',
    input_context TEXT DEFAULT '{}',
    decision TEXT DEFAULT '{}',
    tools_used TEXT DEFAULT '[]',
    model TEXT DEFAULT '',
    agent_version TEXT DEFAULT '',
    prompt_versions TEXT DEFAULT '{}',
    outcome TEXT DEFAULT 'ok',
    created TEXT
);

-- Stage spans inside one turn trace (understanding, policy, planning, ...).
CREATE TABLE IF NOT EXISTS turn_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id INTEGER,
    name TEXT,
    payload TEXT DEFAULT '{}',
    created TEXT
);

-- Tool-call audit rows (no customer message text, per the trace_log PII rule).
CREATE TABLE IF NOT EXISTS tool_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    session_id INTEGER,
    args TEXT DEFAULT '{}',
    ok INTEGER DEFAULT 1,
    ms INTEGER DEFAULT 0,
    error TEXT DEFAULT '',
    created TEXT
);

-- Durable work queue with claim semantics and bounded retries.
CREATE TABLE IF NOT EXISTS job_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    kind TEXT,
    payload TEXT DEFAULT '{}',
    status TEXT DEFAULT 'pending',
    attempts INTEGER DEFAULT 0,
    version INTEGER DEFAULT 1,
    error TEXT DEFAULT '',
    created TEXT,
    updated TEXT
);

-- Idempotent outbound message queue; message_id is the dedup contract.
CREATE TABLE IF NOT EXISTS outbound_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    kind TEXT,
    message_id TEXT UNIQUE,
    payload TEXT,
    status TEXT DEFAULT 'pending',
    attempts INTEGER DEFAULT 0,
    next_try REAL DEFAULT 0,
    error TEXT DEFAULT '',
    created TEXT,
    updated TEXT
);

-- Rolling conversation digests maintained by the memory layer.
CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    summary TEXT DEFAULT '',
    summary_version INTEGER DEFAULT 0,
    turns_counted INTEGER DEFAULT 0,
    created TEXT,
    updated TEXT
);

-- Structured customer concerns feeding the learning loop.
CREATE TABLE IF NOT EXISTS concerns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    kind TEXT,
    evidence TEXT DEFAULT '',
    resolved INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 0,
    last_attempt_at TEXT,
    created TEXT
);

-- Generic append-only activity log (escalation briefs, closures, milestones).
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    kind TEXT,
    detail TEXT DEFAULT '',
    created TEXT
);

CREATE INDEX IF NOT EXISTS idx_messages_user_id_id ON messages (user_id, id);
CREATE INDEX IF NOT EXISTS idx_job_queue_status_id ON job_queue (status, id);
CREATE INDEX IF NOT EXISTS idx_outbound_queue_status_next_try_id ON outbound_queue (status, next_try, id);
CREATE INDEX IF NOT EXISTS idx_turn_decisions_session_id_seq ON turn_decisions (session_id, seq);
CREATE INDEX IF NOT EXISTS idx_turn_steps_trace_id ON turn_steps (trace_id);
CREATE INDEX IF NOT EXISTS idx_tool_audit_name_created ON tool_audit (name, created);
CREATE INDEX IF NOT EXISTS idx_concerns_user_id_created ON concerns (user_id, created);
CREATE INDEX IF NOT EXISTS idx_digests_user_id_created ON digests (user_id, created);
'''


def create_all(conn) -> None:
    '''Apply the whole schema idempotently (safe to call on every startup).

    Uses ``executescript``, which is acceptable here because startup calls this
    outside any explicit transaction.
    '''
    conn.executescript(SCHEMA_SQL)
