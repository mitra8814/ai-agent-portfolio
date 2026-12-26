'''Tolerant parsing, the offline provider, and the understanding service.'''

import json

import pytest

from conversation_agent import nlu
from conversation_agent.memory import ContextComposer
from conversation_agent.nlu import providers as providers_registry
from conversation_agent.nlu.providers.local import OfflineProvider


def test_parse_model_json_clean_payload():
    '''A clean merged-JSON payload parses with no issues.'''
    raw = json.dumps({
        'reading': {'intent': 'price_inquiry', 'confidence': 0.9},
        'reply': 'Sure, here is the price.',
        'proposed_action': 'quote_price',
        'topic': 'pricing',
    })
    parsed = nlu.parse_model_json(raw)
    assert parsed['parsed_ok'] is True
    assert parsed['issues'] == ()
    assert parsed['reading'].intent == 'price_inquiry'
    assert parsed['reading'].confidence == 0.9
    assert parsed['reply'] == 'Sure, here is the price.'
    assert parsed['proposed_action'] == 'quote_price'
    assert parsed['topic'] == 'pricing'


def test_parse_model_json_fenced_block():
    '''A ```json fenced payload parses after the fences are stripped.'''
    raw = '```json\n{"reading": {"intent": "greeting"}, "reply": "hi", "proposed_action": "reply"}\n```'
    parsed = nlu.parse_model_json(raw)
    assert parsed['parsed_ok'] is True
    assert parsed['reading'].intent == 'greeting'


def test_parse_model_json_embedded_in_prose():
    '''JSON embedded in surrounding prose is still found.'''
    raw = 'The model answered: {"reading": {"intent": "off_topic"}, "reply": "ok"} end of answer.'
    parsed = nlu.parse_model_json(raw)
    assert parsed['parsed_ok'] is True
    assert parsed['reading'].intent == 'off_topic'


def test_parse_model_json_garbage_degrades():
    '''Garbage without JSON degrades to a failed parse with an issue string.'''
    parsed = nlu.parse_model_json('no structure here at all')
    assert parsed['parsed_ok'] is False
    assert parsed['issues'] and 'no json object found' in parsed['issues'][0]
    assert parsed['reading'] == nlu.IntentSignal()
    assert parsed['proposed_action'] == 'reply'


def test_parse_model_json_invalid_json_degrades():
    '''Broken JSON degrades instead of raising.'''
    parsed = nlu.parse_model_json('{"reading": {"intent": }}')
    assert parsed['parsed_ok'] is False
    assert parsed['issues'][0].startswith('invalid json')


def test_parse_model_json_unknown_action_coerced():
    '''An unknown proposed_action is coerced to reply and recorded as an issue.'''
    raw = json.dumps({'reading': {'intent': 'buy'}, 'reply': 'ok', 'proposed_action': 'dance'})
    parsed = nlu.parse_model_json(raw)
    assert parsed['proposed_action'] == 'reply'
    assert any('unknown action' in issue for issue in parsed['issues'])


def test_parse_model_json_missing_fields_defaulted():
    '''An empty object still yields a usable reply-shaped result.'''
    parsed = nlu.parse_model_json('{}')
    assert parsed['parsed_ok'] is True
    assert parsed['reading'].intent == 'unknown'
    assert parsed['reply'] == ''
    assert parsed['proposed_action'] == 'reply'
    assert len(parsed['issues']) == 2


def test_intent_signal_from_dict_tolerant():
    '''from_dict keeps known keys, coerces types and never raises.'''
    signal = nlu.IntentSignal.from_dict(
        {'intent': 'buy', 'confidence': '0.7', 'entities': {'item': 'x'}})
    assert signal.intent == 'buy'
    assert signal.confidence == 0.7
    assert signal.entities == {'item': 'x'}
    broken = nlu.IntentSignal.from_dict({'confidence': 'nope', 'entities': 'nope', 'mystery': 1})
    assert broken.confidence == 0.0
    assert broken.entities == {}
    assert nlu.IntentSignal.from_dict(None) == nlu.IntentSignal()
    assert nlu.IntentSignal.from_dict({'intent': None}).intent == ''


def test_offline_provider_deterministic_and_valid():
    '''The offline provider replays one valid merged-JSON response forever.'''
    first = json.loads(OfflineProvider().call([{'role': 'user', 'content': 'hi'}]))
    second = json.loads(OfflineProvider().call([{'role': 'user', 'content': 'hi'}]))
    assert first == second
    assert {'reading', 'reply', 'proposed_action', 'topic'} <= set(first)
    assert first['reading']['intent'] == 'product_question'
    assert first['reply']


def test_interpret_turn_end_to_end(provider):
    '''interpret_turn returns an immutable ParsedTurn with provider and timings.'''
    bundle = ContextComposer().compose(
        persona_text='{"name": "Sample"}', safety_text='Never invent prices.')
    parsed = nlu.interpret_turn(
        text='What can you do?', stage='NEW', context_bundle=bundle, provider=provider)
    assert isinstance(parsed, nlu.ParsedTurn)
    assert isinstance(parsed.reading, nlu.IntentSignal)
    assert parsed.reading.intent == 'product_question'
    assert parsed.parsed_ok is True
    assert parsed.provider == 'offline'
    assert 'interpret_ms' in parsed.elapsed_ms
    assert parsed.elapsed_ms['interpret_ms'] >= 0
    assert parsed.reply


def test_build_nlu_prompt_shape():
    '''The prompt builder composes the system message first, customer text second.'''
    bundle = ContextComposer().compose(safety_text='Guardrail text.')
    messages = nlu.build_nlu_prompt(stage='EVALUATING', text='how much?', context_bundle=bundle)
    assert messages[0]['role'] == 'system'
    assert messages[1] == {'role': 'user', 'content': 'how much?'}
    assert 'Current stage: EVALUATING' in messages[0]['content']
    assert 'Conversation context:' in messages[0]['content']
    assert len(nlu.build_nlu_prompt(stage='NEW', text='')) == 1


def test_provider_registry_roundtrip(monkeypatch):
    '''Providers resolve through the registry; unknown names raise ValueError.'''
    monkeypatch.setattr(providers_registry, '_REGISTRY', dict(providers_registry._REGISTRY))
    assert isinstance(providers_registry.create_provider('offline'), OfflineProvider)
    providers_registry.register_provider('testname', lambda settings=None: OfflineProvider())
    assert isinstance(providers_registry.create_provider('testname'), OfflineProvider)
    with pytest.raises(ValueError):
        providers_registry.create_provider('missing-provider')
