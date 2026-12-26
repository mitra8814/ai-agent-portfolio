'''Workers: the poll-claim-execute-acknowledge loop, without hidden threads.

Pattern demonstrated: the worker pattern for background processing. Each worker
is a plain object whose ``run_once`` performs exactly one poll cycle, so tests
drive everything deterministically without real threads; ``run(stop_event)`` is
only the convenience long loop around ``run_once`` plus a small (injectable)
sleep. ``OutboxWorker`` drains due delivery rows through an injected sender,
classifies every outcome, applies capped-backoff retries, and implements
stop-and-alert semantics: an ``abort`` verdict (for example an authentication
failure) marks the row failed, notifies ``on_abort`` once, and abandons the rest
of the batch. ``AgentWorker`` claims queued jobs and hands them to an injected
pipeline, acknowledging success or recording the failure.
'''

import json
import time

from .. import storage
from . import deliveries, jobs


def _parse_payload(raw):
    '''Parse a delivery payload column into a dict for the sender.'''
    if raw is None or raw == '':
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {'raw': raw}
    return parsed if isinstance(parsed, dict) else {'raw': parsed}


class OutboxWorker:
    '''Drain due delivery rows through an injected sender callable.'''

    def __init__(self, sender, poll_interval: float = 0.5, on_abort=None, clock=time.time,
                 sleep=time.sleep, connection=None):
        self._sender = sender
        self._poll_interval = float(poll_interval)
        self._on_abort = on_abort
        self._clock = clock
        self._sleep = sleep
        self._connection = connection

    def run_once(self, now_ts=None) -> int:
        '''Process one batch of due rows; return how many were processed.

        Opens its own connection unless one was injected. On an ``abort`` verdict
        the row is marked failed, ``on_abort(row)`` runs once, and the remaining
        batch is left untouched.
        '''
        moment = self._clock() if now_ts is None else float(now_ts)
        owned = self._connection is None
        c = self._connection if self._connection is not None else storage.connect()
        try:
            processed = 0
            for row in deliveries.claim_due(c, now_ts=moment):
                payload = _parse_payload(row.get('payload'))
                try:
                    result = self._sender(payload) or {}
                except Exception:
                    result = {'ok': False, 'status_code': None}
                verdict = deliveries.classify_outcome(
                    bool(result.get('ok', False)), result.get('status_code'))
                deliveries.apply_outcome(c, row, verdict, now_ts=moment)
                processed += 1
                if verdict == 'abort':
                    if self._on_abort is not None:
                        self._on_abort(row)
                    return processed
            return processed
        finally:
            if owned:
                c.close()

    def run(self, stop_event) -> None:
        '''Long-loop convenience: run_once plus a small sleep until stopped.'''
        while not stop_event.is_set():
            self.run_once()
            self._sleep(self._poll_interval)


class AgentWorker:
    '''Claim queued jobs and hand them to an injected pipeline callable.'''

    def __init__(self, pipeline, poll_interval: float = 0.5, sleep=time.sleep, connection=None):
        self._pipeline = pipeline
        self._poll_interval = float(poll_interval)
        self._sleep = sleep
        self._connection = connection

    def run_once(self) -> bool:
        '''Claim and process at most one job; return True when a job was handled.

        Opens its own connection unless one was injected. Pipeline exceptions
        are acknowledged with ``fail_job`` so one poisoned job cannot kill the
        worker.
        '''
        owned = self._connection is None
        c = self._connection if self._connection is not None else storage.connect()
        try:
            job = jobs.claim_job(c)
            if job is None:
                return False
            try:
                self._pipeline(c, job)
            except Exception as error:
                jobs.fail_job(c, job['id'], error=str(error))
            else:
                jobs.complete_job(c, job['id'])
            return True
        finally:
            if owned:
                c.close()

    def run(self, stop_event) -> None:
        '''Long-loop convenience: run_once plus a small sleep until stopped.'''
        while not stop_event.is_set():
            self.run_once()
            self._sleep(self._poll_interval)
