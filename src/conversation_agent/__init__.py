'''conversation_agent — production-style conversational agent building blocks.

This package holds the conversation brain of a generic text shop assistant,
organized as a pipeline engine over small, sealed seams. Module map of the
layout:

- ``stages/``: the conversation lifecycle — pure stage data and inference
  (``lifecycle``), the declarative transition-rule table over immutable turn
  facts (``rules``), and the only database-touching stage code (``apply``).
- ``guard/``: permission matrix plus veto guards, folded into one immutable
  decision per turn (``permissions``, ``vetoes``, ``gate``).
- ``nlu/``: signal extraction behind pluggable LLM providers.
- ``prompts/``: file-based, versioned prompt modules.
- ``memory/``: pluggable context sources, the bounded-context composer, and
  rolling, masked digests.
- ``tools/``: declarative ``ToolSpec`` definitions, one ``ToolRuntime``,
  circuit breaker, and mock handlers.
- ``queue/``: durable job queue, idempotent delivery queue, and workers.
- ``audit/``: deterministic output guardrails evaluated before delivery.
- ``engine/``: the pipeline-of-steps turn engine that composes everything
  above; a ``demo/`` placeholder for showcase scripts is owned by a later
  stage of the project and intentionally absent here.

Standard library only. The infrastructure seam (``storage``) is imported
lazily inside the functions that need it, so the pure parts of this package
import cleanly on their own.
'''

__version__ = '0.1.0'
