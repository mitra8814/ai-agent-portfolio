'''Runtime failure state for tools, kept apart from the static catalog.

Pattern demonstrated: the circuit breaker. A catalog entry says what a tool can
do; this class says whether it is currently safe to try. Consecutive failures per
tool are counted; at ``fail_threshold`` the circuit opens and callers fail fast
with the tool's canned fallback instead of piling latency onto an ailing
dependency. After ``open_seconds`` the circuit becomes half-open: ``blocks()``
lets a trial call through, and the next outcome decides - success closes the
circuit, failure re-opens it with a fresh window. The clock is injectable so
tests can travel in time without sleeping.
'''

import threading
import time


class CircuitBreaker:
    '''Track consecutive tool failures and open/close per-tool circuits.'''

    def __init__(self, fail_threshold: int = 4, open_seconds: float = 120, clock=time.time):
        self.fail_threshold = int(fail_threshold)
        self.open_seconds = float(open_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = {}
        self._opened_at = {}

    @property
    def state(self) -> str:
        '''Aggregate breaker state: 'open', 'half-open', or 'closed'.

        'open' wins when any circuit is tripped, 'half-open' when at least one
        open window has expired without a success yet, 'closed' otherwise.
        '''
        with self._lock:
            moment = self._clock()
            states = [
                'open' if (moment - opened_at) < self.open_seconds else 'half-open'
                for opened_at in self._opened_at.values()
            ]
        if 'open' in states:
            return 'open'
        if 'half-open' in states:
            return 'half-open'
        return 'closed'

    def record_failure(self, name: str) -> int:
        '''Count one failure; open (or re-open) the circuit at the threshold.

        Returns the new consecutive failure count. A failure during the
        half-open trial re-opens the circuit with a fresh window.
        '''
        with self._lock:
            count = int(self._failures.get(name, 0)) + 1
            self._failures[name] = count
            opened_at = self._opened_at.get(name)
            if opened_at is not None and (self._clock() - opened_at) < self.open_seconds:
                return count
            if count >= self.fail_threshold:
                self._opened_at[name] = self._clock()
            return count

    def record_success(self, name: str) -> None:
        '''Reset the failure streak for ``name`` after a successful call.'''
        with self._lock:
            self._failures.pop(name, None)
            self._opened_at.pop(name, None)

    def blocks(self, name: str) -> bool:
        '''Return True while the circuit trips callers fast for ``name``.

        An expired open window does not block (half-open): the next call is a
        trial whose outcome closes or re-opens the circuit.
        '''
        with self._lock:
            opened_at = self._opened_at.get(name)
            if opened_at is None:
                return False
            return (self._clock() - opened_at) < self.open_seconds

    def _circuit_state(self, name: str, moment: float) -> str:
        '''Per-circuit state string without mutating any recorded state.'''
        opened_at = self._opened_at.get(name)
        if opened_at is None:
            return 'closed'
        if (moment - opened_at) < self.open_seconds:
            return 'open'
        return 'half-open'

    def snapshot(self) -> dict:
        '''Return a plain-dict view of every tracked circuit (read-only probe).'''
        with self._lock:
            moment = self._clock()
            circuits = {}
            for name in sorted(set(self._failures) | set(self._opened_at)):
                opened_at = self._opened_at.get(name)
                remaining = 0.0
                if opened_at is not None:
                    remaining = max(0.0, self.open_seconds - (moment - opened_at))
                circuits[name] = {
                    'failures': int(self._failures.get(name, 0)),
                    'open': self._circuit_state(name, moment) == 'open',
                    'state': self._circuit_state(name, moment),
                    'opened_at': opened_at,
                    'open_seconds_remaining': round(remaining, 3),
                }
            return {
                'fail_threshold': self.fail_threshold,
                'open_seconds': self.open_seconds,
                'circuits': circuits,
            }
