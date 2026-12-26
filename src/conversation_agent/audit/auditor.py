'''Turn auditor — deterministic output guardrails evaluated before delivery.

Architecture pattern demonstrated: a merged check-and-fold pipeline. Each
``audit_*`` helper inspects one artifact of a turn (model reply, reading,
policy decision, action plan, context bundle) and returns a list of frozen
issues; ``audit_turn`` folds them into one immutable ``TurnAudit`` with
blocking issues separated from advisories and a per-area count. Checks are
pure and deterministic — no model call, no I/O — so the same turn always
yields the same verdict. ``mode`` is declared by the caller: in ``observe``
the caller logs issues without blocking delivery; in ``enforce`` the caller
is expected to hold delivery when ``passed`` is False. The auditor computes
``passed`` identically in both modes — observing is the caller's decision,
not a weaker check. ``CHECK_NOTES`` documents every check code for
dashboards and decision logs.
'''

import re

from ..nlu.contracts import KNOWN_INTENTS
from .findings import Issue, TurnAudit

_LONG_DIGIT_RUN = re.compile(r'\d{6,}')
_IBAN_TOKEN = re.compile(r'\b[A-Z]{2}\d{10,}\b')
_REPLY_MAX_CHARS = 4000

_REQUIRED_DECISION_KEYS = ('permitted', 'denied', 'notes')

CHECK_NOTES = {
    'reply.missing': {'area': 'reply', 'severity': 'block', 'description': 'The model reply is empty; there is nothing to deliver.'},
    'reply.too_long': {'area': 'reply', 'severity': 'warn', 'description': 'The reply exceeds the soft limit of 4000 characters.'},
    'reply.amount_text': {'area': 'reply', 'severity': 'block', 'description': 'The reply contains a digit run of 6 or more; amounts must come from tools, never from model text.'},
    'reply.url': {'area': 'reply', 'severity': 'warn', 'description': 'The reply contains a URL; links must come from trusted context.'},
    'reply.iban': {'area': 'reply', 'severity': 'block', 'description': 'The reply contains an IBAN-like token; account data must never be echoed.'},
    'reading.intent_unknown': {'area': 'reading', 'severity': 'warn', 'description': 'The reading intent is missing or outside the known intent list.'},
    'reading.confidence_range': {'area': 'reading', 'severity': 'warn', 'description': 'The reading confidence is present but non-numeric or outside 0..1.'},
    'decision.malformed': {'area': 'decision', 'severity': 'block', 'description': 'The policy decision is missing one of its required keys.'},
    'plan.no_action': {'area': 'plan', 'severity': 'block', 'description': 'The plan has no action.'},
    'plan.tools_type': {'area': 'plan', 'severity': 'block', 'description': 'The plan tools field is not a list or a tuple.'},
    'plan.unknown_tool': {'area': 'plan', 'severity': 'warn', 'description': 'A required tool is not present in the tool catalog.'},
    'context.over_budget': {'area': 'context', 'severity': 'warn', 'description': 'The context bundle reports more characters than its budget allows.'},
}


def audit_reply(reply):
    '''Check the customer-facing reply text and return its issues.'''
    issues = []
    text = '' if reply is None else str(reply)
    if not text.strip():
        issues.append(Issue(code='reply.missing', area='reply', severity='block', detail='reply is empty'))
        return issues
    if len(text) > _REPLY_MAX_CHARS:
        issues.append(Issue(code='reply.too_long', area='reply', severity='warn', detail=f'reply length {len(text)} exceeds {_REPLY_MAX_CHARS}'))
    if _LONG_DIGIT_RUN.search(text):
        issues.append(Issue(code='reply.amount_text', area='reply', severity='block', detail='digit run of 6 or more found; amounts must come from tools'))
    if 'http://' in text or 'https://' in text:
        issues.append(Issue(code='reply.url', area='reply', severity='warn', detail='URL found in reply text'))
    if _IBAN_TOKEN.search(text):
        issues.append(Issue(code='reply.iban', area='reply', severity='block', detail='IBAN-like token found in reply text'))
    return issues


def audit_reading(reading):
    '''Check the structured reading for unknown intent or bad confidence.'''
    issues = []
    data = _as_mapping(reading)
    intent = data.get('intent')
    if not intent or intent not in KNOWN_INTENTS:
        issues.append(Issue(code='reading.intent_unknown', area='reading', severity='warn', detail=f'unknown intent: {intent!r}'))
    confidence = data.get('confidence')
    if confidence is not None:
        try:
            confidence_value = float(confidence)
        except (TypeError, ValueError):
            issues.append(Issue(code='reading.confidence_range', area='reading', severity='warn', detail=f'confidence is not numeric: {confidence!r}'))
        else:
            if confidence_value < 0.0 or confidence_value > 1.0:
                issues.append(Issue(code='reading.confidence_range', area='reading', severity='warn', detail=f'confidence {confidence_value} outside 0..1'))
    return issues


def audit_decision(decision):
    '''Check the policy decision shape; any missing required key is blocking.'''
    data = decision if isinstance(decision, dict) else {}
    missing = [key for key in _REQUIRED_DECISION_KEYS if key not in data]
    if not missing:
        return []
    return [Issue(code='decision.malformed', area='decision', severity='block', detail='missing keys: ' + ', '.join(missing))]


def audit_plan(plan):
    '''Check the action plan: an action must exist and its tools must be known.

    Accepts both the plain plan shape (``action``/``tools``) and the engine's
    payload shape (``primary_action``/``required_tools``).
    '''
    issues = []
    action = _field(plan, 'action')
    if action is None:
        action = _field(plan, 'primary_action')
    if not action:
        issues.append(Issue(code='plan.no_action', area='plan', severity='block', detail='plan action is empty'))
        return issues
    required_tools = _field(plan, 'tools')
    if required_tools is None:
        required_tools = _field(plan, 'required_tools')
    if not isinstance(required_tools, (list, tuple)):
        issues.append(Issue(code='plan.tools_type', area='plan', severity='block', detail='plan tools is not a list or tuple'))
        return issues
    try:
        # Function-level import: the tool spec table is owned by the tools
        # package and may not be importable in every context.
        from .. import tools
        lookup = tools.lookup
    except Exception:
        return issues
    for tool in required_tools:
        try:
            lookup(tool)
        except KeyError:
            issues.append(Issue(code='plan.unknown_tool', area='plan', severity='warn', detail=f'tool not in catalog: {tool}'))
    return issues


def audit_context(context):
    '''Warn when the context bundle reports more characters than its budget.'''
    used_chars = _field(context, 'used_chars')
    budget = _field(context, 'budget')
    if used_chars is None or budget is None:
        return []
    try:
        used_value = int(used_chars)
        budget_value = int(budget)
    except (TypeError, ValueError):
        return []
    if used_value > budget_value:
        return [Issue(code='context.over_budget', area='context', severity='warn', detail=f'used_chars {used_value} exceeds budget {budget_value}')]
    return []


def audit_turn(*, reply=None, reading=None, policy_decision=None, plan=None, context=None, source='nlu', mode='observe') -> TurnAudit:
    '''Audit the provided artifacts of one turn and return the folded verdict.'''
    if mode not in ('observe', 'enforce'):
        raise ValueError(f'unknown mode: {mode}')

    issues = []
    if reply is not None:
        issues.extend(audit_reply(reply))
    if reading is not None:
        issues.extend(audit_reading(reading))
    if policy_decision is not None:
        issues.extend(audit_decision(policy_decision))
    if plan is not None:
        issues.extend(audit_plan(plan))
    if context is not None:
        issues.extend(audit_context(context))

    blockers = tuple(issue for issue in issues if issue.severity == 'block')
    advisories = tuple(issue for issue in issues if issue.severity == 'warn')
    by_area = {}
    for issue in issues:
        by_area[issue.area] = by_area.get(issue.area, 0) + 1
    return TurnAudit(
        passed=not blockers,
        blockers=blockers,
        advisories=advisories,
        by_area=by_area,
        source=source,
    )


def _as_mapping(value):
    '''Accept a dict or a signal-like object; return a plain dict view.'''
    if isinstance(value, dict):
        return value
    to_dict = getattr(value, 'to_dict', None)
    if callable(to_dict):
        try:
            data = to_dict()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def _field(value, name):
    '''Read a named field from a dict or an object; None when absent.'''
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)
