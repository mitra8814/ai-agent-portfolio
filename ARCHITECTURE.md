# Architecture

This document describes the design of the **conversation agent engine** in this
repository. It is written from scratch for this portfolio: the goal is to show
*how the pieces fit together and why*, not to document any specific product.

---

## 1. Design stance

> **The LLM is a reasoning engine over language, not the brain of the system.**
>
> Decisions (which stage the conversation is in, which actions are permitted,
> what to do on failure) live in deterministic code: a stage lifecycle with a
> declarative transition-rule table, a permission matrix with veto guards, and
> an action-selection ladder. The model's job is to produce a *structured*
> reading of the user's message plus candidate reply text — and every output it
> produces is audited before anything is delivered.

This stance drives five practical properties:

| Property | Mechanism |
|---|---|
| Traceability | every turn writes a decision trace (`turn_decisions` + step spans) |
| Testability | decision code is pure and deterministic; LLM access is injectable |
| Safety | pre-delivery audit + fixed safe fallbacks; amounts never come from model text |
| Honesty | dynamic facts only via tools; "I don't know" + tool call instead of guessing |
| Replaceability | provider, channel, tools and memory sources are injected seams |

## 2. Layers

```
┌────────────────────────────────────────────────────────────────────┐
│ Channel adapter (demo console)                                      │
│   normalizes input lines, enqueues jobs, prints deliveries          │
├────────────────────────────────────────────────────────────────────┤
│ Queue & workers                                                     │
│   jobs: claim/execute/acknowledge with stale recovery               │
│   deliveries: deterministic ids, coalescing, retry classes          │
│   workers: poll loops driven by run_once (no hidden threads)        │
├────────────────────────────────────────────────────────────────────┤
│ TurnPipeline (engine/) — one turn as composable steps               │
│   LoadContext → Interpret → Gate → SelectAction → RunTools →        │
│   Audit → ProposeStage → RecordTrace → Deliver                      │
├───────────────────┬───────────────────┬────────────────────────────┤
│ nlu/              │ guard/            │ tools/                      │
│ IntentSignal +    │ permission matrix │ ToolSpec data + ToolRuntime │
│ reply (provider   │ + veto guards     │ + CircuitBreaker + mocks    │
│ DI)               │                   │                             │
├───────────────────┴───────────────────┼────────────────────────────┤
│ memory/ (sources, composer, digests,  │ audit/ (pre-delivery        │
│ masking)                              │ guardrails)                 │
├───────────────────────────────────────┴────────────────────────────┤
│ stages/ (lifecycle, rule table, apply)         │ trace_log.py       │
└───────────────────────────────────────────────────────────────────┘
```

## 3. One turn, step by step

1. **Intake.** The channel adapter enqueues a `jobs` row. The `AgentWorker`
   claims the oldest pending job inside a `BEGIN IMMEDIATE` transaction — safe
   with multiple workers.
2. **LoadContext.** `memory.compose.ContextComposer` renders the turn's context
   from pluggable `ContextSource` objects (persona, profile, digest, knowledge,
   concern playbook, safety) under a hard character budget with a documented
   drop order. The raw transcript never enters the prompt.
3. **Interpret.** `nlu.interpret_turn` makes **one** LLM call that returns a
   merged JSON: a `IntentSignal` reading (intent, confidence, entities,
   concern kind, …) plus candidate `reply` and `proposed_action`. The prompt is
   composed from versioned prompt modules. The provider is injected (offline
   deterministic stub for demo/tests, HTTP client for a real provider).
4. **Gate.** `guard.gate.decide` starts from the per-stage permission matrix
   and subtracts veto guards (low confidence, concern-first, human-requested,
   off-topic). Anything left in `Decision.permitted` is actionable.
5. **SelectAction.** `engine.actions.select_action` picks the primary action
   through an explicit ladder — safety → intent → stage → default — and names
   the winning tier as the `rationale`, with `required tools` attached.
6. **RunTools.** `tools.runtime.ToolRuntime` validates arguments against the
   declarative `ToolSpec`, fails fast when the circuit breaker is open, executes
   the mock handler, records latency via the audit hook, and returns the tool's
   fallback message on any failure.
7. **Audit.** `audit.auditor.audit_turn` runs deterministic checks *before*
   delivery: non-empty reply, no amount-like digit runs, no PII patterns, plan
   sanity, context budget. On a blocking finding the turn falls back to a
   **safe reply**: the affected tool's fallback message, or one fixed
   engine-level safe text.
8. **ProposeStage.** The engine derives a `TurnFacts` snapshot and
   `stages.rules.propose_stage` walks a declarative `TRANSITION_RULES` table
   (first match wins; holds keep their rule id). `stages.apply.advance_stage`
   re-validates the forward-only invariant and is the **only** writer of stage
   changes.
9. **RecordTrace.** `trace_log` persists one decision row with step spans and
   timings (context / interpret / gate / plan / tools / audit / facts), the
   chosen action, tools used, and the outcome (`ok` / `fallback`). **PII rule:
   no customer message text, no signal evidence.**
10. **Deliver.** The delivered text goes to the `deliveries` queue with a
    deterministic id (`kind/user_id/seq`). Repeats are ignored; `coalesce=True`
    patches replace pending payloads. The `OutboxWorker` sends and classifies
    results as `delivered/discard/retry/abort` with exponential backoff
    (`1, 3, 9, … capped at 90s`).

## 4. Data model (SQLite, additive & idempotent)

| Table | Purpose |
|---|---|
| `settings` | flat key/value store merged over defaults |
| `customers`, `messages` | minimal conversation records |
| `profiles` | authoritative stage + structured attributes |
| `sessions` | per-conversation session with stage history |
| `turn_decisions`, `turn_steps` | decision trace spine + step spans |
| `tool_audit` | tool calls (name, args, ok, latency) |
| `jobs` | inbound work with claim/stale-recovery semantics |
| `deliveries` (`outbound_queue`) | idempotent outbound messages with retry state |
| `digests` | versioned rolling conversation digests |
| `concerns` | concern lifecycle (open count feeds the stage facts) |
| `activity_log` | timeline events (`stage_change`, `escalation`, …) |

## 5. Invariants

1. **Forward-only stages.** A conversation may advance, hold, or stay — never
   silently regress. Holds keep their rule id for observability.
2. **Vetoes are absolute.** A vetoed action is unavailable this turn, whatever
   the matrix or the model says.
3. **No customer text in traces.** The trace log carries codes, counts and
   metadata only; message text lives solely in `messages`.
4. **Model text carries no amounts.** Digit-run checks fail the turn into a
   safe fallback; numbers come from tool results.
5. **One writer per concept.** Stage writes only via `stages.apply.advance_stage`;
   delivery state only via `apply_outcome`; breaker state only via the breaker.
6. **Deterministic side effects.** Every delivery row is keyed by a
   deterministic id; queue retries are idempotent by construction.

## 6. Design decision record (condensed)

| # | Decision | Rationale |
|---|---|---|
| 1 | Permission matrix + veto guards instead of an accumulating rule engine | permissions are readable as one table; vetoes stay small and composable |
| 2 | Declarative transition-rule table instead of an if/elif resolver | the whole conversation grammar is one inspectable data structure |
| 3 | Turn engine as composable steps over a mutable `TurnState` | each concern is testable in isolation; the pipeline never raises |
| 4 | One merged LLM call (reading + reply in one JSON) | one round-trip in the common case; one retry on parse failure |
| 5 | Provider plugin registry with an offline deterministic provider | everything runs offline; a real provider plugs in with zero code changes |
| 6 | Declarative `ToolSpec` + single `ToolRuntime` | static capability data, runtime failure state, and audit in one place |
| 7 | Pluggable memory sources with weighted budgets | predictable token cost; explicit drop order under pressure |
| 8 | Versioned file-based prompt modules with a fixed compose order | prompts are reviewable artifacts, not inline strings |
| 9 | SQLite with additive idempotent schema | zero-dependency portfolio; thin storage layer keeps swap options open |
| 10 | Retry classification `delivered/discard/retry/abort` | separates success, permanent rejection, transient failure, and fatal auth/config errors |
| 11 | Safe-reply precedence: tool fallback → engine fixed text | degradation is explicit, never improvised |
| 12 | Workers driven by `run_once` | the same code path runs in tests (no threads) and in production loops |

## 7. Extension points

- **New provider**: implement `LLMProvider.call`, register via
  `nlu.providers.register_provider`, select it at construction time.
- **New tool**: add a `ToolSpec` to `tools.definitions.TOOL_SPECS`, a handler in
  `tools.mocks.MOCK_HANDLERS`, and (optionally) stage coverage in the matrix.
- **New stage rule**: append a `TransitionRule` entry to the table in
  `stages.rules` — no resolver code changes.
- **New memory source**: implement the `ContextSource` protocol and pass it to
  the `ContextComposer`.
- **New channel**: implement the small adapter surface used by `demo/channel.py`
  (enqueue jobs, drain the delivery queue) — nothing else changes.

## 8. Testing strategy

See `tests/`:

- **No-network guard** (`conftest.py`): any real HTTP/socket use fails the test.
- **Fresh DB + injectable clocks** for determinism.
- **Golden transition matrix** over the full stage × facts grid.
- **Gate tests** proving veto absoluteness and unknown-stage rejection.
- **Tool tests** including time-traveled half-open circuit recovery.
- **Queue tests**: dedup, coalesce, classification table, backoff caps, abort.
- **Worker tests** with fake senders (no threads, injectable sleep).
- **End-to-end pipeline tests** over the offline provider: the happy path writes
  the full trace and advances the stage; a corrupted model response produces the
  safe fallback and a `fallback` outcome in the trace.
