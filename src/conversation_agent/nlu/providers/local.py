'''Offline provider — a deterministic stand-in for tests and shadow runs.

Architecture pattern demonstrated: a fake backend behind the LLMProvider
port. It always returns the same canned merged-JSON response (reading plus
reply plus proposed action plus topic), so understanding runs behave
identically without any network, any key or any cost, and downstream modules
can be exercised end to end offline.
'''

import json

from .provider import LLMProvider

_CANNED_PAYLOAD = {
    'reading': {
        'intent': 'product_question',
        'confidence': 0.6,
        'entities': {},
        'goal_hint': 'find a suitable item',
        'tone': 'neutral',
        'urgency': 'normal',
        'purchase_signal': '',
        'concern': '',
        'evidence': '',
    },
    'reply': 'I can help with product questions, availability and orders. What are you looking for today?',
    'proposed_action': 'reply',
    'topic': '',
}

_CANNED_RESPONSE = json.dumps(_CANNED_PAYLOAD, ensure_ascii=False)


class OfflineProvider(LLMProvider):
    '''Deterministic provider that replays one stored response.'''

    name = 'offline'

    def __init__(self, response=None):
        self._response = _CANNED_RESPONSE if response is None else response

    def call(self, messages, settings=None):
        '''Return the stored response, ignoring messages and settings.'''
        return self._response
