'''Support seams: engagement scoring, concern lifecycle, escalation briefs.'''

import json

from conversation_agent import concerns, engagement, escalation


def test_score_engagement_bands():
    '''Scores land in the three documented next-best-action bands.'''
    assert engagement.score_engagement({})['next_best_action'] == 'reply'
    assert engagement.score_engagement({'media_requests': 2})['next_best_action'] == 'send_media'
    result = engagement.score_engagement({'buy_mentions': 3, 'price_mentions': 1})
    assert result['next_best_action'] == 'start_order'


def test_score_engagement_probability_and_version():
    '''The probability is a bounded sigmoid and the version is present.'''
    result = engagement.score_engagement({'buy_mentions': 1})
    assert result['version'] == engagement.ENGAGEMENT_VERSION
    assert result['score'] == engagement.WEIGHTS['buy_mentions']
    assert 0.0 < result['probability'] < 1.0


def test_signals_from_text_counts_markers():
    '''Marker counts feed the scorer; recency stays a caller concern.'''
    signals = engagement.signals_from_text('The price and cost today? Send a picture!')
    assert signals['price_mentions'] == 2
    assert signals['urgency'] == 1
    assert signals['media_requests'] == 1
    assert signals['recency'] == 0


def test_concern_lifecycle_roundtrip(db):
    '''log/open/count/close roundtrips a concern with an audit event.'''
    concern_id = concerns.log_concern(db, 'u1', 'price', evidence='too expensive')
    assert concerns.open_concerns(db, 'u1') == 1
    assert concerns.count_attempt(db, concern_id) == 1
    assert concerns.count_attempt(db, concern_id) == 2
    assert concerns.close_concern(db, concern_id, closed_by='agent') is True
    assert concerns.open_concerns(db, 'u1') == 0
    # Closing an unknown concern id is the only False outcome.
    assert concerns.close_concern(db, 999) is False
    row = db.execute(
        'SELECT detail FROM activity_log WHERE user_id = ? AND kind = ?',
        ('u1', 'concern_closed')).fetchone()
    assert json.loads(row['detail']) == {'concern_id': concern_id, 'closed_by': 'agent'}


def test_escalation_brief_bounds(frozen_now):
    '''The brief caps messages to ten 200-char snippets and the profile to 500.'''
    messages = [{'role': 'user', 'text': 'm' * 300} for _ in range(15)]
    brief = escalation.build_escalation_brief(
        user_id='u1', stage='ORDERING', profile_text='p' * 900,
        recent_messages=messages,
        concerns=[{'kind': 'price', 'evidence': 'c' * 300}])
    assert brief['version'] == escalation.BRIEF_VERSION
    assert len(brief['recent']) == 10
    for snippet in brief['recent']:
        assert snippet.startswith('user: ')
        assert len(snippet.split(': ', 1)[1]) <= 200
    assert len(brief['profile']) == 500
    assert brief['concerns'] == ['price: ' + 'c' * 160]
    assert brief['built_at'] == frozen_now


def test_log_escalation_writes_activity_row(db):
    '''log_escalation persists the brief as an activity_log row.'''
    brief = escalation.build_escalation_brief(user_id='u1', stage='NEW')
    escalation.log_escalation(db, 'u1', brief)
    row = db.execute(
        'SELECT kind, detail FROM activity_log WHERE user_id = ?', ('u1',)).fetchone()
    assert row['kind'] == 'escalation'
    stored = json.loads(row['detail'])
    assert stored['user_id'] == 'u1'
    assert stored['stage'] == 'NEW'
