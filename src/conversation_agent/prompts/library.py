'''Versioned prompt library — file-based prompt modules composed by order.

Architecture pattern demonstrated: a file-backed template library. Prompt
text lives in markdown files under ``prompts/modules`` (never inline in
code); each module declares which slots it accepts; ``compose`` assembles
the system prompt from ``COMPOSE_ORDER`` with slot substitution, optionally
prefixed by a manager-provided instruction. The promptset version lets
downstream decision logs record exactly which prompt generation produced a
given turn.
'''

import pathlib

PROMPTSET_VERSION = '1'

MODULES = {
    'persona': {'file': 'persona.md', 'slots': ('persona_json',)},
    'safety': {'file': 'safety.md', 'slots': ()},
    'nlu_contract': {'file': 'nlu_contract.md', 'slots': ()},
    'response_format': {'file': 'response_format.md', 'slots': ()},
    'digest': {'file': 'digest.md', 'slots': ()},
}

COMPOSE_ORDER = ('safety', 'persona', 'nlu_contract', 'response_format')


def modules_dir():
    '''Return the directory holding the prompt module files.'''
    return pathlib.Path(__file__).resolve().parent / 'modules'


def load(module):
    '''Load one prompt module text; unknown module names raise KeyError.'''
    if module not in MODULES:
        raise KeyError(f'unknown prompt module: {module}')
    path = modules_dir() / MODULES[module]['file']
    return path.read_text(encoding='utf-8').strip()


def compose(state=None, **slots):
    '''Compose the system prompt text from COMPOSE_ORDER modules.

    When ``state`` carries a non-empty ``manager_instruction`` it is
    prepended verbatim; every module then follows in ``COMPOSE_ORDER`` with
    its declared slots replaced from the merged state and slot values.
    '''
    state_map = state if isinstance(state, dict) else {}
    merged = dict(state_map)
    merged.update(slots)
    parts = []
    used = []
    instruction = str(state_map.get('manager_instruction') or '')
    if instruction:
        parts.append(instruction)
    for name in COMPOSE_ORDER:
        text = load(name)
        for slot in MODULES[name]['slots']:
            text = text.replace('{' + slot + '}', str(merged.get(slot, '')))
        parts.append(text)
        used.append(name)
    return {'version': PROMPTSET_VERSION, 'modules': used, 'system': '\n\n'.join(parts)}
