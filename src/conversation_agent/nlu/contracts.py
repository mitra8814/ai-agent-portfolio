'''Immutable understanding contracts.

Architecture pattern demonstrated: immutable value objects at the boundary.
``IntentSignal`` and ``ParsedTurn`` are frozen dataclasses, so no downstream
module can mutate a reading after parsing; ``from_dict`` is tolerant on
purpose — it accepts partial, messy or partially wrong payloads, keeps only
known keys and never raises, because parsing failures must degrade to
defaults, not crash the turn.
'''

from dataclasses import asdict, dataclass, field

READING_DEFAULTS = {
    'intent': 'unknown',
    'confidence': 0.0,
    'entities': {},
    'goal_hint': '',
    'tone': '',
    'urgency': 'normal',
    'purchase_signal': '',
    'concern': '',
    'evidence': '',
}

KNOWN_INTENTS = ('greeting', 'product_question', 'price_inquiry', 'buy', 'objection', 'human_request', 'off_topic', 'unknown')
CONCERN_KINDS = ('price', 'availability', 'trust', 'timing', 'other')


@dataclass(frozen=True)
class IntentSignal:
    '''Immutable structured reading of one customer message.'''

    intent: str = 'unknown'
    confidence: float = 0.0
    entities: dict = field(default_factory=dict)
    goal_hint: str = ''
    tone: str = ''
    urgency: str = 'normal'
    purchase_signal: str = ''
    concern: str = ''
    evidence: str = ''

    def to_dict(self):
        '''Return the plain-dict form of the reading.'''
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        '''Build an IntentSignal from a dict, keeping known keys only and never raising.'''
        values = {}
        if isinstance(data, dict):
            for key, default in READING_DEFAULTS.items():
                if key not in data:
                    continue
                value = data[key]
                if key == 'entities':
                    values[key] = dict(value) if isinstance(value, dict) else dict(default)
                elif key == 'confidence':
                    try:
                        values[key] = float(value)
                    except (TypeError, ValueError):
                        values[key] = default
                else:
                    values[key] = '' if value is None else str(value)
        return cls(**values)


@dataclass(frozen=True)
class ParsedTurn:
    '''Immutable outcome of one understanding pass.'''

    reading: IntentSignal
    reply: str = ''
    proposed_action: str = 'reply'
    topic: str = ''
    parsed_ok: bool = True
    issues: tuple = ()
    provider: str = 'offline'
    elapsed_ms: dict = field(default_factory=dict)

    def to_dict(self):
        '''Return the plain-dict form of the result, reading included.'''
        return asdict(self)
