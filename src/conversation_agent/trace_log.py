'''Traceable decisions: an audit trail that answers "why did the assistant reply like this".

Pattern demonstrated: decision logging as a first-class subsystem. Every
conversational turn opens a session row, a turn-decision row (the trace spine),
any number of step spans (understanding, policy, planning, ...), and one audit
row per tool call. The record stores the reading, the input context, the chosen
action with its rationale, the stage transition, the tools used, and the
model/agent/prompt versions - enough to reconstruct a turn and to diff behaviour
across versions.

PII RULE: customer message text is never persisted here. The one key that
routinely carries it in readings, ``evidence``, is stripped by the private
``_sanitize_reading`` helper before anything is written; callers must also avoid
passing raw message text in ``input_context`` or tool arguments.
'''

import json

from . import storage


def begin_session(c, user_id, channel: str = 'web', state: str = 'NEW') -> int:
    '''Open a session row and return its id.

    ``state_history`` starts as a JSON list containing the initial stage so the
    orchestrator can append transitions to a complete history.
    '''
    moment = storage.now()
    cur = c.execute(
        'INSERT INTO sessions (user_id, channel, state, state_history, started_at, updated_at)'
        ' VALUES (?, ?, ?, ?, ?, ?)',
        (user_id, channel, state, json.dumps([state]), moment, moment),
    )
    return cur.lastrowid


def _sanitize_reading(reading) -> dict:
    '''Return a copy of ``reading`` without the PII-bearing evidence key.

    The PII rule for this module: customer message text must never be persisted.
    Readings routinely want to cite the phrase that triggered them; that citation
    belongs to the ``evidence`` key, which is stripped here before anything is
    written to the database.
    '''
    if not reading:
        return {}
    clean = dict(reading)
    clean.pop('evidence', None)
    return clean


def open_turn_trace(c, session_id, seq, stage_from=None, reading=None, input_context=None,
                    model: str = '', agent_version: str = '', prompt_versions=None) -> int:
    '''Open a turn-decision row (the trace spine) and return its id.

    ``reading`` is sanitized (evidence stripped) before storage; ``stage_from``
    records where the turn started, and the remaining fields freeze the
    configuration that produced the decision.
    '''
    cur = c.execute(
        'INSERT INTO turn_decisions (session_id, seq, stage_from, stage_to, reading, input_context,'
        ' decision, tools_used, model, agent_version, prompt_versions, outcome, created)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            session_id,
            int(seq),
            '' if stage_from is None else str(stage_from),
            '',
            json.dumps(_sanitize_reading(reading), ensure_ascii=False),
            json.dumps(input_context or {}, ensure_ascii=False),
            '{}',
            '[]',
            model or '',
            agent_version or '',
            json.dumps(prompt_versions or {}, ensure_ascii=False),
            'ok',
            storage.now(),
        ),
    )
    return cur.lastrowid


def add_step(c, trace_id, name, payload=None) -> int:
    '''Append one step span (for example 'understanding') to the trace.'''
    cur = c.execute(
        'INSERT INTO turn_steps (trace_id, name, payload, created) VALUES (?, ?, ?, ?)',
        (trace_id, name, json.dumps(payload or {}, ensure_ascii=False), storage.now()),
    )
    return cur.lastrowid


def close_turn_trace(c, trace_id, action, rationale: str = '', stage_to=None, tools=None,
                     outcome: str = 'ok') -> None:
    '''Finalize a turn trace with the chosen action, rationale, and outcome.'''
    payload = {'action': action, 'rationale': rationale}
    assignments = ['decision = ?', 'tools_used = ?', 'outcome = ?']
    values = [
        json.dumps(payload, ensure_ascii=False),
        json.dumps(list(tools or []), ensure_ascii=False),
        outcome,
    ]
    if stage_to is not None:
        assignments.append('stage_to = ?')
        values.append(str(stage_to))
    values.append(trace_id)
    c.execute(f'UPDATE turn_decisions SET {", ".join(assignments)} WHERE id = ?', values)


def audit_tool_call(c, name, session_id=None, args=None, ok: bool = True, ms: int = 0,
                    error: str = '') -> None:
    '''Append one tool-call audit row.

    Tool arguments here are operational inputs (ids, kinds, short notes); they
    must not contain customer message text, mirroring the module PII rule.
    '''
    c.execute(
        'INSERT INTO tool_audit (name, session_id, args, ok, ms, error, created)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (name, session_id, json.dumps(args or {}, ensure_ascii=False), 1 if ok else 0,
         int(ms), error or '', storage.now()),
    )
