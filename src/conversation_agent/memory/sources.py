'''Context sources — pluggable renderers for one bounded bundle.

Design idea: context assembly as a list of small objects instead of one
monolithic builder function. Each ``ContextSource`` knows two things: its
``name`` (the key it fills in the bundle's ``blocks``) and its ``weight``
(its share of the character budget, or ``None`` for never-clipped safety
text). Its ``render(**context)`` pulls its own text from the context
keywords passed by the composer and returns ``''`` when absent — a source
that finds nothing simply contributes nothing, and callers never special-case
missing blocks.

New context kinds join by appending a source object to the composer's list;
the composer, the bundle and the callers stay untouched.
'''


class ContextSource:
    '''Protocol-style base for one bounded-context contributor.

    Subclasses set ``name`` and a default ``weight`` and implement
    ``render``. A ``weight`` of ``None`` marks text that must never be
    clipped (the safety guardrails).
    '''

    name = 'source'
    weight = None

    def render(self, **context) -> str:
        '''Return this source's text from the context, or '' when absent.'''
        raise NotImplementedError


def _text(value) -> str:
    '''Coerce a context value to text; None and absence become ''.'''
    return '' if value is None else str(value)


class PersonaSource(ContextSource):
    '''Renders the assistant persona JSON from ``persona_text``.'''

    name = 'persona'

    def __init__(self, weight: float = 0.15):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('persona_text'))


class ProfileSource(ContextSource):
    '''Renders the derived customer profile from ``profile_text``.'''

    name = 'profile'

    def __init__(self, weight: float = 0.25):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('profile_text'))


class DigestSource(ContextSource):
    '''Renders the rolling masked digest from ``digest_text``.'''

    name = 'digest'

    def __init__(self, weight: float = 0.20):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('digest_text'))


class KnowledgeSource(ContextSource):
    '''Renders the shop knowledge paragraph from ``knowledge_text``.'''

    name = 'knowledge'

    def __init__(self, weight: float = 0.25):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('knowledge_text'))


class ConcernPlaybookSource(ContextSource):
    '''Renders the concern-handling playbook from ``concern_playbook_text``.'''

    name = 'concern_playbook'

    def __init__(self, weight: float = 0.15):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('concern_playbook_text'))


class SafetySource(ContextSource):
    '''Renders the safety guardrails from ``safety_text``.

    Special by design: ``weight`` is ``None``, meaning the composer never
    clips and never drops this source — guardrail text must always reach the
    model intact.
    '''

    name = 'safety'

    def __init__(self, weight=None):
        self.weight = weight

    def render(self, **context) -> str:
        return _text(context.get('safety_text'))


# The default source list, in composer order (also the block order of a
# bundle). The weights sum to 1.0 across the weighted sources; safety is
# deliberately unweighted.
BUILTIN_SOURCES = (
    PersonaSource(),
    ProfileSource(),
    DigestSource(),
    KnowledgeSource(),
    ConcernPlaybookSource(),
    SafetySource(),
)
