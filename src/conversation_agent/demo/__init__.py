'''Demo layer — runnable showcase entry points for the conversation engine.

Two entry points live here, both fully offline, deterministic and stdlib-only:

- ``channel``: an interactive console channel adapter (the 'channel' layer of
  the architecture). It normalizes stdin lines, enqueues free text as durable
  turn jobs, processes them through the engine pipeline and drains the
  idempotent delivery outbox to stdout via its own sender.
- ``run_demo``: a scripted demo that walks one fictional customer through the
  whole lifecycle (NEW -> EXPLORING -> EVALUATING -> COMMITTED -> ORDERING ->
  SERVICED) plus the corrupted-provider safe-fallback path, printing a
  readable narrative of every pipeline step.

This package adds no engine logic: it only composes public seams that the
rest of ``conversation_agent`` already exports.
'''
