# AI Conversation Agent — Architecture Portfolio

An educational, standalone Python project that implements a **production-style conversational AI agent engine** with the patterns used in real assistant systems:

- **Conversation state machine** — forward-only lifecycle with a declarative transition-rule table
- **Permission gate** — what is allowed is decided *outside* the LLM (per-stage permission matrix + veto guards)
- **Action selection** with an explicit tier ladder and named rationale
- **Tool calling** — declarative tool specs, a single runtime, a circuit breaker, mock handlers
- **Memory layer** — pluggable context sources, budgeted composition, rolling digests, PII masking
- **Intent detection** — a structured "reading" contract parsed from one merged LLM call
- **Prompt pipeline** — file-based, versioned prompt modules
- **Queue design** — idempotent job queue and delivery queue with retry classification
- **Worker pattern** — claim/execute/acknowledge loops with backoff and abort semantics
- **Retry logic** — exponential backoff, Retry-After awareness, circuit breaker
- **Plugin architecture** — swappable LLM providers, declarative tool specs, composable context sources
- **Testing strategy** — no-network test guard, golden stage-transition matrix, queue/worker tests, end-to-end turn tests

> **What this repository is and is not**
>
> This is a **personal learning portfolio**. It contains **no proprietary code, no
> employer or client data, no internal infrastructure details, no real prompts,
> no real endpoints, and no real business rules**. All sample data (catalog
> items, FAQs, profiles) is fictional. The domain is a deliberately generic
> "shop assistant for an unnamed online store" so the engineering patterns stay
> the focus. Nothing here reflects any real product, company, or customer.

---

## Quick start

Requirements: **Python 3.10+** (no third-party runtime dependencies).

```bash
# run the test suite
pip install -e .[dev]     # or: just ensure pytest>=7 is available
pytest

# run the offline scripted demo (uses the deterministic offline provider)
python -m conversation_agent.demo.run_demo

# interactive console demo
python -m conversation_agent.demo.channel
```

The demo and tests run **fully offline**: the default provider is a deterministic
stub LLM, the tool handlers are in-memory mocks, and the database is a local
SQLite file created under `data/` (git-ignored).

To connect a real LLM provider, select the `openai_compat` provider and point
its base URL at **your own** endpoint (see `.env.example`). No endpoint or key
is hardcoded anywhere.

---

## Architecture at a glance

```
                 ┌────────────────────────────────────────────┐
 customer text → │ channel adapter (demo console)             │
                 │   → job queue (SQLite, claim semantics)    │
                 └───────────────┬────────────────────────────┘
                                 ▼
                 ┌────────────────────────────────────────────┐
                 │ TurnPipeline — one turn, composable steps  │
                 │  1. LoadContext  (budgeted memory sources) │
                 │  2. Interpret    (one merged LLM call)     │
                 │  3. Gate         (permission matrix+vetoes)│
                 │  4. SelectAction (tier ladder, rationale)  │
                 │  5. RunTools     (runtime + breaker)       │
                 │  6. Audit        (pre-delivery guardrails) │
                 │  7. ProposeStage (declarative rule table)  │
                 │  8. RecordTrace  (PII-free decision log)   │
                 │  9. Deliver      (safe fallback precedence)│
                 └───────────────┬────────────────────────────┘
                                 ▼
                 ┌────────────────────────────────────────────┐
                 │ delivery worker — send/retry/discard/abort │
                 └────────────────────────────────────────────┘
```

## Module tour

| Skill demonstrated | Where |
|---|---|
| Agent architecture / turn pipeline | `src/conversation_agent/engine/` |
| Conversation intake & delivery queues | `src/conversation_agent/queue/` |
| State machine (forward-only, rule table) | `src/conversation_agent/stages/` |
| Permission gate (matrix + vetoes) | `src/conversation_agent/guard/` |
| Action selection (tier ladder) | `src/conversation_agent/engine/actions.py` |
| Tool calling (specs + runtime + mocks) | `src/conversation_agent/tools/` |
| Retry logic & circuit breaker | `tools/breaker.py`, `queue/deliveries.py`, `nlu/providers/openai_provider.py` |
| Queue design (dedup, coalesce, classify) | `src/conversation_agent/queue/deliveries.py` |
| Worker pattern | `src/conversation_agent/queue/workers.py` |
| Memory layer (sources, composer, digests) | `src/conversation_agent/memory/` |
| Intent detection (structured reading) | `src/conversation_agent/nlu/` |
| Prompt pipeline (versioned modules) | `src/conversation_agent/prompts/` |
| Plugin architecture (providers, tools, sources) | `nlu/providers/`, `tools/definitions.py`, `memory/sources.py` |
| Output audit guardrails | `src/conversation_agent/audit/` |
| Decision tracing (traceable turns, PII-free) | `src/conversation_agent/trace_log.py` |
| Testing strategy | `tests/` |

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full walkthrough, invariants, and
design-decision record.

## Design principles

1. **The LLM is a language engine, not the decision maker.** Stage transitions,
   permitted actions, and fallbacks are decided by deterministic code (lifecycle
   rules + permission gate + action ladder); the model proposes, the engine disposes.
2. **Every turn is traceable.** Each run writes a decision trace with pipeline
   step timings and outcomes — and never stores customer message text.
3. **Fail safe, fail honest.** When a model output fails the audit, the turn
   falls back to a fixed safe text or the affected tool's fallback message — never
   to improvised content.
4. **Dynamic data only via tools.** The model is never asked to recall data it
   does not have; unknown facts mean "call a tool" or "say you don't know".
5. **Bounded context.** Memory enters the prompt through composable, weighted,
   clipped sources — never as a raw transcript dump.
6. **Idempotent side effects.** Outbound messages carry deterministic delivery
   ids; repeats are ignored, patches coalesce, retries are classified
   (`delivered/discard/retry/abort`) and backed off exponentially.

## Testing strategy

- `tests/conftest.py` **blocks all real network access** in tests — an accidental
  HTTP call fails loudly instead of passing silently.
- A **fresh SQLite database per test** and injectable clocks make behavior deterministic.
- The stage-transition test is a **golden matrix** over the declarative rule table.
- Queue tests cover **dedup by delivery id, coalescing, retry classification, backoff, and abort**.
- Worker tests use fake senders and injectable sleep — no real threads needed.
- An **end-to-end pipeline test** runs a full turn (happy path and the
  audit-failure fallback path) against the offline provider.

## License

[MIT](LICENSE) — © 2026 mitra8814
