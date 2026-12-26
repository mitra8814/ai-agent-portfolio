'''Prompts package — versioned, file-based prompt modules.'''

from . import library
from .library import COMPOSE_ORDER, MODULES, PROMPTSET_VERSION, compose, load, modules_dir

__all__ = [
    'COMPOSE_ORDER',
    'MODULES',
    'PROMPTSET_VERSION',
    'compose',
    'library',
    'load',
    'modules_dir',
]
