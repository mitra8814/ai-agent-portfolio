'''Guard package — permission matrix plus veto guards for one turn.

The seam separates the static from the dynamic:

- ``permissions``: the matrix-as-data baseline of what each stage may do.
- ``vetoes``: pure, single-purpose guards that can only take actions away.
- ``gate``: one pass that folds matrix minus vetoes into an immutable
  ``Decision``.

Re-exports the sealed seam: ``decide``, ``Decision``, ``STAGE_PERMISSIONS``,
``ACTIONS``, ``Veto`` and ``VETO_GUARDS``.
'''

from .gate import Decision, decide
from .permissions import ACTIONS, STAGE_PERMISSIONS
from .vetoes import VETO_GUARDS, Veto

__all__ = [
    'ACTIONS',
    'STAGE_PERMISSIONS',
    'VETO_GUARDS',
    'Veto',
    'Decision',
    'decide',
]
