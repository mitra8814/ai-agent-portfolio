'''Turn pipeline — run the steps, never raise; plus the job-processing loop.

Design idea: orchestration as an ordered list of step objects. ``TurnPipeline``
owns the step order (load context, interpret, gate, select action, run tools,
audit, propose stage, record trace, deliver) and one public entry point,
``handle``, which builds the per-turn state and the ``ctx`` service dict and
then runs every step. Each step is wrapped individually: a failing step is
recorded on the state (``errors`` plus ``outcome='error'``) and the remaining
steps still run, so a turn always ends with something delivered — a reply
when every check passed, a safe fallback sentence otherwise. The pipeline
never raises.

``process_jobs`` ties the pipeline to the durable job queue: claim, run,
acknowledge (complete or fail), bounded by ``limit`` claims per call, so a
worker loop can drain the queue in batches without hidden threads.
'''

from __future__ import annotations

from ..queue.jobs import claim_job, complete_job, fail_job
from .state import TurnState
from .steps import (
    AuditStep,
    DeliverStep,
    GateStep,
    InterpretStep,
    LoadContextStep,
    ProposeStageStep,
    RecordTraceStep,
    RunToolsStep,
    SelectActionStep,
)

# The default step order; each entry is a stateless step instance, safe to
# share across turns because all per-turn data lives on the TurnState.
DEFAULT_STEPS = (
    LoadContextStep(),
    InterpretStep(),
    GateStep(),
    SelectActionStep(),
    RunToolsStep(),
    AuditStep(),
    ProposeStageStep(),
    RecordTraceStep(),
    DeliverStep(),
)


class TurnPipeline:
    '''Compose the step objects and run them in order for every turn.'''

    def __init__(self, steps=None):
        self.steps = tuple(steps) if steps is not None else DEFAULT_STEPS

    def handle(self, c, user_id, text, provider=None, toolbox=None, order_facts=None,
               audit_mode: str = 'enforce', retry_parse: bool = True) -> TurnState:
        '''Run one conversational turn end to end and return the final state.

        ``order_facts`` is the mock seam for order state (``active_order``,
        ``completed_order``, ``cancelled_order``) until an order store exists;
        ``audit_mode`` selects observe vs enforce for the auditor; the
        pipeline itself never raises.
        '''
        state = TurnState(user_id=str(user_id or ''), text=str(text or ''))
        ctx = {
            'c': c,
            'provider': provider,
            'toolbox': toolbox,
            'order_facts': order_facts,
            'audit_mode': audit_mode,
            'retry_parse': retry_parse,
        }
        for step in self.steps:
            step_name = getattr(step, 'name', type(step).__name__)
            try:
                step.run(state, ctx)
            except Exception as error:
                state.errors.append(f'{step_name}: {type(error).__name__}: {error}')
                state.outcome = 'error'
        return state


def process_jobs(c, pipeline, limit: int = 10, provider=None, toolbox=None,
                 order_facts=None, audit_mode: str = 'enforce',
                 retry_parse: bool = True) -> int:
    '''Claim and process up to ``limit`` queued jobs through the pipeline.

    Each claimed job carries ``{'user_id', 'payload': {'text': ...}}``; the
    pipeline (which never raises) handles the turn, and the job is then
    acknowledged — completed on success, failed with the error otherwise.
    The keyword arguments are the same injection seams ``handle`` accepts, so
    callers (e.g. the channel adapter) keep full control of the provider and
    toolbox for queued turns.
    Returns how many jobs were processed; an empty queue returns 0.
    '''
    processed = 0
    for _ in range(max(0, int(limit))):
        job = claim_job(c)
        if job is None:
            break
        payload = job.get('payload')
        payload = payload if isinstance(payload, dict) else {}
        try:
            pipeline.handle(
                c, user_id=str(job.get('user_id') or ''),
                text=str(payload.get('text') or ''),
                provider=provider, toolbox=toolbox, order_facts=order_facts,
                audit_mode=audit_mode, retry_parse=retry_parse,
            )
        except Exception as error:  # defensive: handle() itself never raises
            fail_job(c, job['id'], error=str(error))
        else:
            complete_job(c, job['id'])
        processed += 1
    return processed
