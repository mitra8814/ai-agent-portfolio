'''Queue layer package: durable job queue, idempotent delivery queue, and workers.

``jobs`` moves deferred work between components with claim semantics,
``deliveries`` sends customer-visible messages exactly once with outcome
classification and capped backoff, and ``workers`` ties them to the worker
pattern (poll, claim, execute, acknowledge) without hidden threads.
'''

from .deliveries import apply_outcome, build_message_id, claim_due, classify_outcome, enqueue_outbound, next_delay
from .jobs import cancel_job, claim_job, complete_job, enqueue_job, fail_job, requeue_stale
from .workers import AgentWorker, OutboxWorker

__all__ = [
    'AgentWorker',
    'OutboxWorker',
    'apply_outcome',
    'build_message_id',
    'cancel_job',
    'claim_due',
    'claim_job',
    'classify_outcome',
    'complete_job',
    'enqueue_job',
    'enqueue_outbound',
    'fail_job',
    'next_delay',
    'requeue_stale',
]
