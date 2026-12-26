'''Permission matrix — what each lifecycle stage may do, as plain data.

Design idea: matrix-as-data. Instead of accumulating permit/deny opinions
from rule functions, the baseline capability surface is one literal mapping:
``STAGE_PERMISSIONS`` maps every lifecycle stage to the frozenset of actions
allowed there. The matrix is the reviewable source of truth — a reader sees
the whole permission surface in one screen, and new actions or stages join by
editing data, not control flow. Baseline permissions are deliberately
permissive-within-stage; the dynamic restrictions live in ``vetoes`` as
explicit veto guards, and ``gate.decide`` combines matrix minus vetoes.

Conversational safety valves (``reply``, ``clarify``, ``record_concern``,
``escalate``) are permitted in every stage; commercial actions unlock as the
conversation deepens.
'''

from ..stages.lifecycle import LIFECYCLE

ACTIONS = ('reply', 'clarify', 'recommend', 'quote_price', 'start_order', 'escalate', 'record_concern', 'send_media')

# Stages per action: the action vocabulary with the stage reach of each entry.
_STAGES_BY_ACTION = {
    'reply': LIFECYCLE,
    'clarify': LIFECYCLE,
    'record_concern': LIFECYCLE,
    'escalate': LIFECYCLE,
    'recommend': ('EXPLORING', 'EVALUATING', 'COMMITTED'),
    'quote_price': ('EVALUATING', 'COMMITTED', 'ORDERING'),
    'send_media': ('EXPLORING', 'EVALUATING', 'COMMITTED', 'ORDERING'),
    'start_order': ('COMMITTED', 'ORDERING'),
}

# The permission matrix: one frozenset of permitted actions per stage.
STAGE_PERMISSIONS = {
    stage: frozenset(action for action, stages in _STAGES_BY_ACTION.items() if stage in stages)
    for stage in LIFECYCLE
}
