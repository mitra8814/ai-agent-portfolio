'''Shared fixtures for the conversation_agent test suite.

Fixtures provided here:

- ``block_real_network`` (autouse): the socket and urllib entry points a test
  could use are replaced with an assertion error, registered through
  ``monkeypatch`` so every patch is undone automatically after each test.
- ``env_isolation`` (autouse): pins ``AGENT_MODE``/``LLM_PROVIDER`` and removes
  database-path overrides so ``configuration.env_settings()`` is deterministic
  per test (a function-scoped fixture, because session-scoped monkeypatching
  would leak between tests).
- ``db``: a fresh initialized SQLite connection inside ``tmp_path``.
- ``toolbox``: an empty in-memory ``tools.Toolbox``.
- ``provider``: the deterministic offline provider.
- ``frozen_now``: pins ``storage.now`` to a fixed UTC timestamp.
'''

import socket
import urllib.request

import pytest

from conversation_agent import storage, tools
from conversation_agent.nlu.providers import local as nlu_local

FROZEN_NOW = '2026-01-15T10:00:00Z'


def _refuse_network(*args, **kwargs):
    '''Raise instead of touching the network; used for every blocked syscall.'''
    raise AssertionError('real network attempted in test')


@pytest.fixture(autouse=True)
def block_real_network(monkeypatch):
    '''Block real network access for every test (sockets and urllib).'''
    monkeypatch.setattr(socket.socket, 'connect', _refuse_network)
    monkeypatch.setattr(socket, 'create_connection', _refuse_network)
    monkeypatch.setattr(urllib.request, 'urlopen', _refuse_network)
    yield


@pytest.fixture(autouse=True)
def env_isolation(monkeypatch):
    '''Pin the environment so configuration.env_settings() is deterministic.'''
    monkeypatch.setenv('AGENT_MODE', 'shadow')
    monkeypatch.setenv('LLM_PROVIDER', 'offline')
    monkeypatch.delenv('AGENT_DB_PATH', raising=False)
    monkeypatch.delenv('AGENT_DATA_DIR', raising=False)
    yield


@pytest.fixture()
def db(tmp_path):
    '''Fresh initialized SQLite database per test, closed on teardown.'''
    conn = storage.connect(tmp_path / 'agent.db')
    yield conn
    conn.close()


@pytest.fixture()
def toolbox():
    '''Empty in-memory toolbox backing the mock tool handlers.'''
    return tools.Toolbox()


@pytest.fixture()
def provider():
    '''Deterministic offline provider replaying its canned response.'''
    return nlu_local.OfflineProvider()


@pytest.fixture()
def frozen_now(monkeypatch):
    '''Pin storage.now to a fixed UTC instant; returns the frozen string.'''
    monkeypatch.setattr(storage, 'now', lambda: FROZEN_NOW)
    return FROZEN_NOW
