'''Memory package — pluggable context sources, a composer, and rolling digests.

The seam separates the two halves of conversational memory:

- bounded context assembly: ``sources`` are small renderers, ``compose``'s
  ``ContextComposer`` folds them into a clipped, accounted ``ContextBundle``;
- rolling digests: ``digest`` masks sensitive data before any model call and
  keeps a compact per-customer summary in storage.

Re-exports the sealed seam: the bundle and composer contracts, the builtin
sources, and the digest helpers and constants.
'''

from .compose import CONTEXT_VERSION, DEFAULT_BUDGET, ContextBundle, ContextComposer
from .digest import (
    DIGEST_MAX_CHARS,
    DIGEST_VERSION,
    TURNS_BEFORE_SUMMARY,
    TURNS_IN_WINDOW,
    DigestResult,
    digest_transcript,
    latest_digest,
    mask_sensitive,
    store_digest,
    summary_due,
)
from .sources import (
    BUILTIN_SOURCES,
    ConcernPlaybookSource,
    ContextSource,
    DigestSource,
    KnowledgeSource,
    PersonaSource,
    ProfileSource,
    SafetySource,
)

__all__ = [
    'ContextBundle',
    'ContextComposer',
    'ContextSource',
    'PersonaSource',
    'ProfileSource',
    'DigestSource',
    'KnowledgeSource',
    'ConcernPlaybookSource',
    'SafetySource',
    'DigestResult',
    'digest_transcript',
    'latest_digest',
    'store_digest',
    'mask_sensitive',
    'summary_due',
    'DEFAULT_BUDGET',
    'CONTEXT_VERSION',
]
