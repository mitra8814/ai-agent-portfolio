'''NLU package — signal extraction behind pluggable LLM providers.

Re-exports the sealed seam: ``IntentSignal``, ``ParsedTurn``,
``interpret_turn``, ``parse_model_json`` and ``create_provider``, plus the
supporting contracts and provider classes.
'''

from .contracts import CONCERN_KINDS, KNOWN_INTENTS, READING_DEFAULTS, IntentSignal, ParsedTurn
from .interpret import build_nlu_prompt, interpret_turn
from .parser import parse_model_json
from .providers import (
    LLMProvider,
    OfflineProvider,
    OpenAICompatProvider,
    ProviderError,
    create_provider,
    register_provider,
)

__all__ = [
    'CONCERN_KINDS',
    'KNOWN_INTENTS',
    'READING_DEFAULTS',
    'IntentSignal',
    'ParsedTurn',
    'LLMProvider',
    'OfflineProvider',
    'OpenAICompatProvider',
    'ProviderError',
    'build_nlu_prompt',
    'create_provider',
    'interpret_turn',
    'parse_model_json',
    'register_provider',
]
