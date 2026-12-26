'''Context composer — weighted sources folded into one bounded bundle.

Design idea: a context window accountant built from pluggable sources. The
composer owns a list of ``ContextSource`` objects and a total character
budget; ``compose`` renders every source, then allocates each weighted source
a share of the budget (``round(budget * weight)``) and clips it, reporting
exactly what was clipped in the immutable ``ContextBundle``. Sources with
``weight None`` (safety) are never clipped and never dropped — guardrail text
always reaches the model intact.

Under a small budget a weighted source whose computed share falls below
``MIN_SOURCE_CHARS`` is dropped entirely — a clipped fragment shorter than
that would be noise, not context. Dropping is therefore driven by the weight
shares: with the built-in weights the lighter sources (``persona`` and
``concern_playbook`` at 0.15) fall below the floor first, then ``digest``
(0.20), and the heaviest (``knowledge``, ``profile`` at 0.25) last.
``CONTEXT_DROP_ORDER`` records that de-facto priority for callers that need
the sequence explicitly. A dropped source contributes an empty block and is
NOT counted as clipped.

The composer is the single entry point for context assembly: a thin wrapper
function would hide the budget parameter from callers, so context assembly
always goes through an explicit ``ContextComposer``. The module-level
constants are kept for callers that inspect the allocation policy.
'''

from dataclasses import dataclass, field

from .sources import BUILTIN_SOURCES, ContextSource

CONTEXT_VERSION = '1'
DEFAULT_BUDGET = 3500

# Weighted share of the budget per block; they sum to 1.0. The safety block
# is intentionally absent: it is never clipped.
CONTEXT_WEIGHTS = {source.name: source.weight for source in BUILTIN_SOURCES if source.weight is not None}
CONTEXT_BLOCKS = tuple(source.name for source in BUILTIN_SOURCES)

# Lowest-value sources first, for callers that shrink the budget dynamically.
# Safety is absent: it is never dropped.
CONTEXT_DROP_ORDER = ('digest', 'knowledge', 'concern_playbook', 'profile', 'persona')

# Below this many characters a source's share is noise, so the composer drops
# the source instead of shipping a useless fragment.
MIN_SOURCE_CHARS = 40


@dataclass(frozen=True)
class ContextBundle:
    '''Immutable bounded context for one turn: clipped blocks and accounting.'''

    version: str = CONTEXT_VERSION
    budget: int = DEFAULT_BUDGET
    used_chars: int = 0
    clipped: tuple = ()
    blocks: dict = field(default_factory=dict)


def _clip(text, limit):
    '''Clip text to ``limit`` characters; return (clipped, was_clipped).'''
    value = '' if text is None else str(text)
    if limit is None or limit <= 0:
        return '', bool(value)
    if len(value) <= limit:
        return value, False
    return value[:int(limit)], True


def _clean(text) -> str:
    '''Coerce a rendered source text to a string; None becomes ''.'''
    return '' if text is None else str(text)


class ContextComposer:
    '''Assemble the bounded context bundle from a list of context sources.'''

    def __init__(self, sources=None, budget: int = DEFAULT_BUDGET):
        self.sources = tuple(sources) if sources is not None else BUILTIN_SOURCES
        try:
            budget_value = DEFAULT_BUDGET if budget is None else int(budget)
        except (TypeError, ValueError):
            budget_value = DEFAULT_BUDGET
        self.budget = max(0, budget_value)

    def compose(self, **context) -> ContextBundle:
        '''Render the sources and fold them into one bounded bundle.

        Keyword arguments carry each source's raw text (``persona_text``,
        ``profile_text``, ``digest_text``, ``knowledge_text``,
        ``concern_playbook_text``, ``safety_text``); sources tolerate absent
        keywords and contribute empty blocks. Weighted sources are clipped to
        their budget share after the small-budget drop pass; unweighted
        sources pass through untouched.
        '''
        rendered = {source.name: _clean(source.render(**context)) for source in self.sources}
        dropped = self._drop_set(rendered)

        blocks = {}
        clipped = []
        for source in self.sources:
            text = rendered[source.name]
            if source.weight is None:
                value, was_clipped = text, False
            elif source.name in dropped:
                value, was_clipped = '', False
            else:
                value, was_clipped = _clip(text, int(round(self.budget * source.weight)))
            blocks[source.name] = value
            if was_clipped:
                clipped.append(source.name)
        return ContextBundle(
            version=CONTEXT_VERSION,
            budget=self.budget,
            used_chars=sum(len(value) for value in blocks.values()),
            clipped=tuple(clipped),
            blocks=blocks,
        )

    def _drop_set(self, rendered) -> set:
        '''Return the weighted source names to drop under a small budget.

        Sources are walked in ``CONTEXT_DROP_ORDER``; a source whose share of
        the budget falls below ``MIN_SOURCE_CHARS`` is dropped. Unweighted
        sources (safety) are never dropped, and unknown names are ignored so
        custom source lists stay safe.
        '''
        dropped = set()
        for name in CONTEXT_DROP_ORDER:
            source = self._weighted_source(name)
            if source is None or name in dropped:
                continue
            if int(round(self.budget * source.weight)) < MIN_SOURCE_CHARS:
                dropped.add(name)
        return dropped

    def _weighted_source(self, name):
        '''Find the weighted source with ``name``, or None when absent.'''
        for source in self.sources:
            if source.name == name and source.weight is not None:
                return source
        return None
