'''File-backed prompt modules and the system-prompt composer.'''

import pytest

from conversation_agent import prompts
from conversation_agent.prompts import library


def test_all_module_files_exist():
    '''Every declared prompt module exists as a non-empty file on disk.'''
    for name, meta in library.MODULES.items():
        path = library.modules_dir() / meta['file']
        assert path.is_file(), name
        assert path.read_text(encoding='utf-8').strip()


def test_load_persona_has_slot():
    '''The persona module declares the {persona_json} slot.'''
    assert '{persona_json}' in prompts.load('persona')


def test_load_unknown_module_raises():
    '''Unknown module names raise KeyError.'''
    with pytest.raises(KeyError):
        prompts.load('nonexistent')


def _module_text(name, slot_values):
    '''The module text with its declared slots substituted (compose semantics).'''
    text = prompts.load(name)
    for slot in library.MODULES[name]['slots']:
        text = text.replace('{' + slot + '}', str(slot_values.get(slot, '')))
    return text


def test_compose_default_order_and_version():
    '''compose() assembles safety, persona, contract and format in order.'''
    slots = {'persona_json': '{"name": "Ada"}'}
    result = prompts.compose(persona_json=slots['persona_json'])
    assert result['version'] == prompts.PROMPTSET_VERSION
    assert result['modules'] == list(prompts.COMPOSE_ORDER)
    system = result['system']
    positions = [system.index(_module_text(name, slots)) for name in prompts.COMPOSE_ORDER]
    assert positions == sorted(positions)
    assert '{"name": "Ada"}' in system
    assert '{persona_json}' not in system


def test_compose_manager_instruction_prefixed():
    '''A manager instruction is prepended before the module texts.'''
    result = prompts.compose(state={'manager_instruction': 'Be terse today.'})
    assert result['system'].startswith('Be terse today.')
    assert result['system'].index('Be terse today.') < result['system'].index(prompts.load('safety'))
