'''Configuration discipline for the assistant infrastructure.

Pattern demonstrated: environment-driven configuration with read-at-call-time
semantics. Every tunable (mode, model endpoint, budgets, database location)
arrives from process environment variables and is read inside ``env_settings()``
each time it is requested, never at module import time. That keeps the import
side effect free (no network, no filesystem), lets tests set or override
variables freely, and means a running process always observes current values
deterministically.

Rules enforced here:
- No secrets in code: API keys only ever pass through from the environment.
- Safe defaults: every variable has a conservative fallback (shadow mode, stub
  provider, modest budgets) so an unconfigured process still behaves sanely.
- Coercion at the boundary: invalid enum values fall back to the default and
  numeric variables are parsed defensively, so malformed environment input cannot
  crash the agent at startup.
'''

import os
from pathlib import Path

_ALLOWED_MODES = ('shadow', 'live')
_ALLOWED_PROVIDERS = ('stub', 'openai_compat')


def repo_root() -> Path:
    '''Return the repository root (the parent of ``src/``).

    ``configuration.py`` lives at ``<repo>/src/conversation_agent/configuration.py``,
    so the root is exactly ``parents[2]`` of this file.
    '''
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    '''Return the data directory (``AGENT_DATA_DIR`` override or ``<repo>/data``).'''
    override = (os.getenv('AGENT_DATA_DIR') or '').strip()
    if override:
        return Path(override)
    return repo_root() / 'data'


def _as_int(raw, default: int) -> int:
    '''Parse an integer defensively, returning ``default`` on any failure.'''
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _choice(raw, allowed: tuple, default: str) -> str:
    '''Coerce ``raw`` to one of ``allowed`` (case-insensitive) or ``default``.'''
    value = str(raw or '').strip().lower()
    return value if value in allowed else default


def env_settings() -> dict:
    '''Collect the effective configuration from the environment.

    Read at call time (never at import time) so tests and long-running workers
    always see the current environment. Returns a dict with the keys ``mode``,
    ``llm_provider``, ``llm_base_url``, ``llm_api_key``, ``llm_model``,
    ``llm_max_tokens``, ``daily_reply_budget``, ``db_path`` and ``log_level``.
    '''
    db_override = (os.getenv('AGENT_DB_PATH') or '').strip()
    return {
        'mode': _choice(os.getenv('AGENT_MODE'), _ALLOWED_MODES, 'shadow'),
        'llm_provider': _choice(os.getenv('LLM_PROVIDER'), _ALLOWED_PROVIDERS, 'stub'),
        'llm_base_url': (os.getenv('LLM_BASE_URL') or '').strip(),
        'llm_api_key': os.getenv('LLM_API_KEY') or '',
        'llm_model': (os.getenv('LLM_MODEL') or '').strip() or 'stub-model',
        'llm_max_tokens': _as_int(os.getenv('LLM_MAX_TOKENS'), 1024),
        'daily_reply_budget': _as_int(os.getenv('DAILY_REPLY_BUDGET'), 200),
        'db_path': db_override if db_override else str(data_dir() / 'agent.db'),
        'log_level': (os.getenv('LOG_LEVEL') or 'INFO').strip().upper() or 'INFO',
    }
