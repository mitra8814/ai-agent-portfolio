'''Provider plugin registry — how the agent reaches any LLM backend.

Architecture pattern demonstrated: a plugin registry. Providers register a
factory under a short name; callers resolve providers through
``create_provider`` and inject them into services, so conversation code
never imports a backend directly. The two built-ins are pre-registered so
the package works offline out of the box, and new backends join by calling
``register_provider`` without touching any call site.
'''

from .local import OfflineProvider
from .openai_provider import OpenAICompatProvider
from .provider import LLMProvider, ProviderError

_REGISTRY = {}


def register_provider(name, factory):
    '''Register (or replace) a provider factory under ``name``.'''
    _REGISTRY[str(name)] = factory


def create_provider(name, settings=None):
    '''Instantiate the provider registered under ``name``.

    Unknown names raise ValueError; the factory receives the settings map.
    '''
    factory = _REGISTRY.get(str(name))
    if factory is None:
        raise ValueError(f'unknown provider: {name}')
    return factory(settings)


def _offline_factory(settings=None):
    '''Build the deterministic offline provider.'''
    return OfflineProvider()


def _openai_compat_factory(settings=None):
    '''Build the OpenAI-compatible HTTP provider with call settings.'''
    return OpenAICompatProvider(settings=settings)


register_provider('offline', _offline_factory)
register_provider('openai_compat', _openai_compat_factory)

__all__ = [
    'LLMProvider',
    'OfflineProvider',
    'OpenAICompatProvider',
    'ProviderError',
    'create_provider',
    'register_provider',
]
