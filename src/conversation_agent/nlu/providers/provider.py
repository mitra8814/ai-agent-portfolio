'''Provider seam between the agent and any LLM backend.

Architecture pattern demonstrated: a provider-agnostic port. Services depend
on the tiny ``LLMProvider`` shape (a ``name`` and a ``call`` method) and on
``ProviderError`` carrying a short machine-readable ``code``; concrete
backends plug in behind it, so swapping models or vendors never touches
conversation logic.
'''


class ProviderError(Exception):
    '''Failure raised by providers; ``code`` is a short machine-readable reason.'''

    def __init__(self, code):
        self.code = code
        super().__init__(str(code))


class LLMProvider:
    '''Protocol-style base for LLM providers; subclasses return reply text.'''

    name = 'provider'

    def call(self, messages, settings=None):
        '''Send one message list and return the raw text response of the model.'''
        raise NotImplementedError
