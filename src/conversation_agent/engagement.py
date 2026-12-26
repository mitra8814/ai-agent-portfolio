'''Deterministic engagement scoring kept outside the language model.

Pattern demonstrated: cheap, reproducible feature scoring. The conversation brain
may estimate intent with a model, but the decision to push toward an order, share
media, or keep replying is computed here from simple integer signals with fixed
weights, a fixed sigmoid, and fixed thresholds. Identical inputs always produce
identical outputs, the scoring is testable without any model, and the weights
live in one auditable place instead of inside a prompt.

``signals_from_text`` derives those signals from a customer message by counting
generic English marker words (word-boundary prefix match, so simple inflections
count). ``score_engagement`` is pure: it never touches the database or the clock.
'''

import math
import re

ENGAGEMENT_VERSION = 1
K = 0.15
CENTER = 10.0
START_ORDER_THRESHOLD = 25
SEND_MEDIA_THRESHOLD = 12

WEIGHTS = {
    'price_mentions': 3,
    'buy_mentions': 8,
    'media_requests': 6,
    'urgency': 5,
    'recency': 5,
}

PRICE_MARKERS = ('price', 'cost', 'discount', 'expensive', 'cheap')
BUY_MARKERS = ('buy', 'order')
URGENCY_MARKERS = ('today', 'tomorrow', 'urgent')
MEDIA_MARKERS = ('picture', 'photo', 'video')

_FEATURE_MARKERS = {
    'price_mentions': PRICE_MARKERS,
    'buy_mentions': BUY_MARKERS,
    'urgency': URGENCY_MARKERS,
    'media_requests': MEDIA_MARKERS,
}


def signals_from_text(text: str) -> dict:
    '''Count generic English markers in ``text`` and return the feature dict.

    Matching is a case-insensitive word-boundary prefix match, so 'order' also
    matches 'ordered'. The ``recency`` feature is time based and is supplied by
    the caller, never derived from message text.
    '''
    lowered = (text or '').lower()
    signals = {feature: 0 for feature in _FEATURE_MARKERS}
    signals['recency'] = 0
    for feature, markers in _FEATURE_MARKERS.items():
        for marker in markers:
            signals[feature] += len(re.findall(r'\b' + re.escape(marker), lowered))
    return signals


def _signal_count(value) -> float:
    '''Coerce a raw signal value into a non-negative count.

    Numbers count directly, booleans count as 0 or 1, non-empty strings (for
    example a recency label like 'today') count as 1, and collections count by
    length. Anything else counts as 0.
    '''
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else 0.0
    if isinstance(value, str):
        return 1.0 if value.strip() else 0.0
    if isinstance(value, (list, tuple, set)):
        return float(len(value))
    return 0.0


def score_engagement(signals: dict) -> dict:
    '''Score the feature dict and pick the next best action.

    Returns ``{'version', 'score', 'probability', 'next_best_action'}`` where
    the action is 'start_order' at a score of 25 or more, 'send_media' from 12,
    and 'reply' below that. The probability is a fixed sigmoid over the score
    (k=0.15, center=10), rounded to four decimals.
    '''
    signals = signals or {}
    total = 0.0
    for feature, weight in WEIGHTS.items():
        total += weight * _signal_count(signals.get(feature, 0))
    score = int(total) if float(total).is_integer() else total
    probability = 1.0 / (1.0 + math.exp(-K * (score - CENTER)))
    if score >= START_ORDER_THRESHOLD:
        action = 'start_order'
    elif score >= SEND_MEDIA_THRESHOLD:
        action = 'send_media'
    else:
        action = 'reply'
    return {
        'version': ENGAGEMENT_VERSION,
        'score': score,
        'probability': round(probability, 4),
        'next_best_action': action,
    }
