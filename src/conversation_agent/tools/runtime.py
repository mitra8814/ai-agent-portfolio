'''Tool runtime — one executor for validated tool calls.

Design idea: one class owns the whole call path. ``ToolRuntime`` bundles the
spec table,
the circuit breaker and the audit hook into a single injectable object, so
callers (the turn engine, workers, tests) construct one runtime with the
dependencies they want and every call flows through the same pipeline:
lookup in the spec table, argument validation, breaker fail-fast, handler
dispatch against the toolbox-backed ``MOCK_HANDLERS``, timing, and outcome
folding. Handler exceptions are classified (``tool_error``), counted by the
breaker and answered with the spec's canned fallback sentence — a failing
tool degrades the turn, it never crashes it.

Every call returns the same outcome dict:
``{'ok', 'result', 'fallback_message', 'error', 'elapsed_ms'}``.
'''

from __future__ import annotations

import time

from .breaker import CircuitBreaker
from .definitions import TOOL_SPECS, ToolSpec, validate
from .mocks import MOCK_HANDLERS

GENERIC_FALLBACK = 'Sorry, that action is unavailable right now - please try again shortly.'


def _elapsed(started: float) -> int:
    '''Elapsed milliseconds since ``started`` as an int.'''
    return int(round((time.perf_counter() - started) * 1000))


def _fallback_for(spec) -> str:
    '''The spec's canned fallback sentence, or a generic one when unknown.'''
    if isinstance(spec, ToolSpec):
        return spec.fallback_message
    return GENERIC_FALLBACK


def _outcome(ok, result, fallback, error, started) -> dict:
    '''Fold one call outcome into the uniform result dict.'''
    return {
        'ok': bool(ok),
        'result': result,
        'fallback_message': fallback,
        'error': error,
        'elapsed_ms': _elapsed(started),
    }


class ToolRuntime:
    '''Validate, run and audit one tool call against the toolbox-backed mocks.'''

    def __init__(self, specs=None, breaker=None, audit=None):
        self._specs = dict(specs) if specs is not None else dict(TOOL_SPECS)
        self._breaker = breaker
        self._audit = audit

    @property
    def breaker(self) -> CircuitBreaker:
        '''The runtime's breaker, created lazily when none was injected.'''
        if self._breaker is None:
            self._breaker = CircuitBreaker()
        return self._breaker

    def blocked(self, name) -> bool:
        '''True while the circuit trips callers fast for ``name``.'''
        return self.breaker.blocks(name)

    def run(self, name, args, toolbox, session_id=None) -> dict:
        '''Run one tool call and return the uniform outcome dict.

        The pipeline is fixed: spec lookup, argument validation, breaker
        fail-fast, handler dispatch, timing. ``session_id`` is accepted for
        call-site correlation (audit wrappers may close over it); the audit
        callback, when present, is invoked with the fixed positional
        signature ``(name, args, ok, elapsed_ms, error)``.
        '''
        started = time.perf_counter()
        args = args if isinstance(args, dict) else {}
        spec = self._specs.get(name)

        check = validate(spec, args) if spec is not None else {'ok': False, 'errors': (f'unknown tool: {name}',)}
        if not check['ok']:
            error = 'unknown_tool' if spec is None else 'invalid_arguments'
            outcome = _outcome(False, {'errors': list(check['errors'])}, _fallback_for(spec), error, started)
        elif self.breaker.blocks(name):
            outcome = _outcome(False, {}, _fallback_for(spec), 'breaker_open', started)
        else:
            handler = MOCK_HANDLERS.get(name)
            if handler is None:
                outcome = _outcome(False, {}, _fallback_for(spec), 'unimplemented', started)
            else:
                try:
                    result = handler(args, toolbox)
                except Exception as error:
                    self.breaker.record_failure(name)
                    outcome = _outcome(False, {'error_type': type(error).__name__},
                                       _fallback_for(spec), 'tool_error', started)
                else:
                    self.breaker.record_success(name)
                    outcome = _outcome(True, result, '', '', started)

        if self._audit is not None:
            self._audit(name, args, outcome['ok'], outcome['elapsed_ms'], outcome['error'])
        return outcome
