'''Tool layer package: declarative specs, one runtime, breaker state, mock handlers.

The modules separate concerns deliberately: ``definitions`` holds what tools
ARE (frozen ``ToolSpec`` data plus pure lookup/list/validate helpers),
``runtime`` holds the single execution path through breaker and audit,
``breaker`` holds whether a tool is currently safe to call, and ``mocks``
holds the fictional toolbox-backed handlers the runtime dispatches to.
'''

from .breaker import CircuitBreaker
from .definitions import TOOL_SPECS, ToolSpec, list_tools, lookup, validate
from .mocks import MOCK_HANDLERS, Toolbox
from .runtime import GENERIC_FALLBACK, ToolRuntime

__all__ = [
    'GENERIC_FALLBACK',
    'MOCK_HANDLERS',
    'TOOL_SPECS',
    'CircuitBreaker',
    'Toolbox',
    'ToolRuntime',
    'ToolSpec',
    'list_tools',
    'lookup',
    'validate',
]
