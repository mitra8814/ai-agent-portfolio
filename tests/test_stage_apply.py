'''Stage persistence: stage_of reads, advance_stage is the audited write path.'''

import json

from conversation_agent import stages, trace_log


def test_stage_of_defaults_to_new(db):
    '''An unknown customer reads as NEW.'''
    assert stages.stage_of(db, 'nobody') == 'NEW'


def test_stage_of_empty_profile_stage_reads_new(db):
    '''A profile row with an empty stage still reads as NEW.'''
    db.execute('INSERT INTO profiles (user_id, stage) VALUES (?, ?)', ('u-empty', ''))
    assert stages.stage_of(db, 'u-empty') == 'NEW'


def test_advance_stage_writes_profile_activity_and_session(db, frozen_now):
    '''A valid upgrade writes the profile, an activity row, and session history.'''
    session_id = trace_log.begin_session(db, 'u1')
    assert stages.advance_stage(db, 'u1', 'EXPLORING', note='said hello') == 'EXPLORING'
    assert stages.stage_of(db, 'u1') == 'EXPLORING'
    profile = db.execute('SELECT stage, updated_at FROM profiles WHERE user_id = ?', ('u1',)).fetchone()
    assert profile['stage'] == 'EXPLORING'
    assert profile['updated_at'] == frozen_now
    activity = db.execute(
        'SELECT kind, detail FROM activity_log WHERE user_id = ? AND kind = ?',
        ('u1', 'stage_change'),
    ).fetchall()
    assert len(activity) == 1
    detail = json.loads(activity[0]['detail'])
    assert detail == {'from': 'NEW', 'to': 'EXPLORING', 'note': 'said hello'}
    session = db.execute(
        'SELECT state, state_history FROM sessions WHERE id = ?', (session_id,)).fetchone()
    assert session['state'] == 'EXPLORING'
    history = json.loads(session['state_history'])
    assert history == ['NEW', {'from': 'NEW', 'to': 'EXPLORING', 'at': frozen_now}]


def test_advance_stage_rejects_backward_move(db):
    '''A backward target returns None and writes nothing at all.'''
    trace_log.begin_session(db, 'u1')
    assert stages.advance_stage(db, 'u1', 'EXPLORING') == 'EXPLORING'
    activities_before = db.execute('SELECT COUNT(*) AS n FROM activity_log').fetchone()['n']
    history_before = db.execute('SELECT state_history FROM sessions').fetchone()['state_history']
    assert stages.advance_stage(db, 'u1', 'NEW') is None
    assert stages.stage_of(db, 'u1') == 'EXPLORING'
    assert db.execute('SELECT COUNT(*) AS n FROM activity_log').fetchone()['n'] == activities_before
    history_after = db.execute('SELECT state_history FROM sessions').fetchone()['state_history']
    assert history_after == history_before


def test_advance_stage_rejects_unknown_target(db):
    '''An unknown target stage is declined without any write.'''
    trace_log.begin_session(db, 'u1')
    assert stages.advance_stage(db, 'u1', 'BOGUS') is None
    assert db.execute('SELECT COUNT(*) AS n FROM profiles').fetchone()['n'] == 0


def test_advance_stage_same_stage_is_noop(db):
    '''Same-stage returns the current stage and performs no writes.'''
    trace_log.begin_session(db, 'u1')
    assert stages.advance_stage(db, 'u1', 'EXPLORING') == 'EXPLORING'
    activities = db.execute('SELECT COUNT(*) AS n FROM activity_log').fetchone()['n']
    history = db.execute('SELECT state_history FROM sessions').fetchone()['state_history']
    assert stages.advance_stage(db, 'u1', 'EXPLORING') == 'EXPLORING'
    assert db.execute('SELECT COUNT(*) AS n FROM activity_log').fetchone()['n'] == activities
    assert db.execute('SELECT state_history FROM sessions').fetchone()['state_history'] == history


def test_advance_stage_without_session_still_writes_profile(db):
    '''Advancing with no session row still records the profile and activity.'''
    assert stages.advance_stage(db, 'u2', 'EVALUATING') == 'EVALUATING'
    assert stages.stage_of(db, 'u2') == 'EVALUATING'
