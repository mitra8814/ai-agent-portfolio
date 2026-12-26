'''Package-level smoke: version and the documented module map.'''

import conversation_agent


def test_version():
    '''The package version is 0.1.0.'''
    assert conversation_agent.__version__ == '0.1.0'


def test_module_map_mentions_subpackages():
    '''The package docstring maps every subpackage of the seam.'''
    doc = conversation_agent.__doc__ or ''
    for fragment in ('stages/', 'guard/', 'nlu/', 'prompts/', 'memory/', 'tools/', 'queue/', 'audit/', 'engine/'):
        assert fragment in doc
