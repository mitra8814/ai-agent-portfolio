'''Pipeline steps — one class per turn stage, each doing exactly one job.

Design idea: a pipeline of small step objects. Each step has a ``name`` and a
``run(self, state, ctx) -> None`` method: it reads what it needs from the
mutable ``TurnState`` and the ``ctx`` service dict (the db connection ``c``,
the provider, the toolbox, the runtime, and per-turn extras) and writes its
outputs back onto the state. Steps never call each other and never raise past
the pipeline — the pipeline records step errors on the state — so reordering
or replacing a step is a local change.

The step order is owned by ``turn.TurnPipeline``: load context, interpret,
gate, select action, run tools, audit, propose stage, record trace, deliver.
Two steps collaborate through ``ctx`` without importing each other:
``RecordTraceStep`` publishes the trace ids and the per-turn sequence, and
``DeliverStep`` finalizes the trace with the true stage transition and
outcome after delivery — the record step closes with its best prediction
(computed with the same forward-only check ``advance_stage`` applies), so the
trace stays sensible even if delivery fails, and PII discipline holds
throughout: the reading's ``evidence`` key is stripped before persistence.
'''

from __future__ import annotations

import json
import re
from time import perf_counter

from .. import configuration, storage
from ..audit import audit_turn
from ..concerns import open_concerns
from ..engagement import signals_from_text
from ..guard import decide
from ..memory import ContextComposer, latest_digest
from ..nlu import ProviderError, interpret_turn
from ..nlu.contracts import CONCERN_KINDS
from ..prompts import library
from ..queue.deliveries import build_message_id, enqueue_outbound
from ..stages.apply import advance_stage, stage_of
from ..stages.lifecycle import can_advance
from ..stages.rules import TurnFacts, propose_stage
from ..tools.definitions import TOOL_SPECS
from ..tools.runtime import ToolRuntime
from ..trace_log import add_step, begin_session, close_turn_trace, open_turn_trace
from .actions import select_action
from .state import ms

# A failed or blocked turn still deserves a precise, honest sentence.
SAFE_FALLBACK_TEXT = 'I am not certain about that — let me connect you with a colleague who can help precisely.'

# Payment mention detection for the ``asks_payment`` fact (word-boundary match).
_PAYMENT_MARKER = re.compile(r'\b(pay|pays|paying|payment|invoice)\b')

_ENTITY_KEYS = ('product', 'item', 'item_id', 'sku')

_RECENT_MESSAGES_FOR_FACTS = 12


def _signal_of(state):
    '''Return the reading's inner signal (ParsedTurn.reading) or the reading itself.'''
    reading = state.reading
    if reading is None:
        return None
    if hasattr(reading, 'reading'):
        return getattr(reading, 'reading')
    return reading


def _reading_dict(signal) -> dict:
    '''Return the plain-dict form of a signal, tolerating dicts and None.'''
    if signal is None:
        return {}
    if isinstance(signal, dict):
        return dict(signal)
    to_dict = getattr(signal, 'to_dict', None)
    if callable(to_dict):
        data = to_dict()
        return data if isinstance(data, dict) else {}
    return {}


def _first_entity(entities) -> str:
    '''First non-empty entity value among the known product-ish keys.'''
    for key in _ENTITY_KEYS:
        value = entities.get(key)
        if value:
            return str(value)
    return ''


def _fallback_text_for(plan) -> str:
    '''The first required tool's canned fallback, or the engine's safe sentence.'''
    if plan is not None and plan.tools:
        spec = TOOL_SPECS.get(plan.tools[0])
        if spec is not None:
            return spec.fallback_message
    return SAFE_FALLBACK_TEXT


def _next_seq(c) -> int:
    '''Next trace sequence number: the highest stored seq plus one.'''
    row = c.execute('SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM turn_decisions').fetchone()
    return int(row['next_seq'])


def _profile_text(c, user_id) -> str:
    '''Render the stored profile attributes JSON as bounded text.'''
    row = c.execute('SELECT attributes FROM profiles WHERE user_id = ?', (user_id,)).fetchone()
    if row is None:
        return ''
    raw = row[0]
    if not raw:
        return ''
    try:
        attributes = json.loads(raw)
    except (TypeError, ValueError):
        return str(raw)
    if not isinstance(attributes, dict):
        return str(raw)
    return json.dumps(attributes, ensure_ascii=False)


def _price_mentions(c, user_id, current_text) -> int:
    '''Count price markers in the current text plus recent stored user messages.'''
    count = signals_from_text(current_text or '')['price_mentions']
    for message in storage.recent_messages(c, user_id, _RECENT_MESSAGES_FOR_FACTS):
        if message.get('role') == 'user':
            count += signals_from_text(message.get('text') or '')['price_mentions']
    return count


def _tool_args(tool, state, item_id, concern) -> dict:
    '''Derive generic, tolerant tool arguments.

    The base keys cover every handler's needs; handlers and validation
    tolerate the extra keys. Concern-like fields are sanitized to the known
    vocabulary so enum validation cannot fail on free text.
    '''
    args = {
        'user_id': state.user_id,
        'query': (state.text or '')[:200],
        'question': (state.text or '')[:200],
        'item_id': item_id,
        'category': concern or 'other',
        'reason': concern or 'customer_request',
    }
    if tool == 'record_concern':
        args['kind'] = concern if concern in CONCERN_KINDS else 'other'
        args['note'] = ''
    elif tool == 'send_media':
        args['kind'] = 'photo'
    elif tool == 'start_order':
        args['quantity'] = 1
    return args


class LoadContextStep:
    '''Build the settings map and the bounded context bundle for the turn.'''

    name = 'load_context'

    def run(self, state, ctx) -> None:
        clock = perf_counter()
        c = ctx['c']
        if not state.settings_map:
            state.settings_map = {**configuration.env_settings(), **storage.settings(c)}
        settings = state.settings_map
        persona_json = json.dumps(
            {
                'name': settings.get('assistant_name') or '',
                'role': settings.get('assistant_role') or '',
            },
            ensure_ascii=False,
        )
        state.bundle = ContextComposer().compose(
            persona_text=persona_json,
            profile_text=_profile_text(c, state.user_id),
            digest_text=latest_digest(c, state.user_id),
            knowledge_text=str(settings.get('knowledge_about') or ''),
            concern_playbook_text='',
            safety_text=library.load('safety'),
        )
        state.timings['context_ms'] = ms(clock)


class InterpretStep:
    '''Read the stored stage and run one understanding pass over the text.'''

    name = 'interpret'

    def run(self, state, ctx) -> None:
        c = ctx['c']
        state.stage_before = stage_of(c, state.user_id)
        clock = perf_counter()
        try:
            parsed = interpret_turn(
                text=(state.text or '')[:1800],
                stage=state.stage_before,
                context_bundle=state.bundle,
                provider=ctx.get('provider'),
                settings_map=state.settings_map,
            )
        except ProviderError as error:
            state.errors.append(f'nlu provider error: {error}')
            state.timings['nlu_ms'] = ms(clock)
            return
        if not parsed.parsed_ok and ctx.get('retry_parse'):
            parsed = interpret_turn(
                text=(state.text or '')[:1800],
                stage=state.stage_before,
                context_bundle=state.bundle,
                provider=ctx.get('provider'),
                settings_map=state.settings_map,
            )
        state.reading = parsed
        state.timings['nlu_ms'] = ms(clock)


class GateStep:
    '''Fold the stage matrix and veto guards into one immutable decision.'''

    name = 'gate'

    def run(self, state, ctx) -> None:
        clock = perf_counter()
        signal = _signal_of(state)
        state.decision = decide(state.stage_before, signal, None)
        state.timings['gate_ms'] = ms(clock)


class SelectActionStep:
    '''Run the action ladder over the decision and store the plan.'''

    name = 'select_action'

    def run(self, state, ctx) -> None:
        clock = perf_counter()
        state.plan = select_action(state.stage_before, state.decision, state.reading)
        state.timings['plan_ms'] = ms(clock)


class RunToolsStep:
    '''Run the plan's required tools through the tool runtime.'''

    name = 'run_tools'

    def run(self, state, ctx) -> None:
        clock = perf_counter()
        plan = state.plan
        if plan is None or not plan.tools:
            state.timings['tools_ms'] = ms(clock)
            return
        runtime = ctx.get('runtime') or ToolRuntime()
        toolbox = ctx.get('toolbox')
        signal = _signal_of(state)
        entities = dict(getattr(signal, 'entities', {}) or {}) if signal is not None else {}
        concern = str(getattr(signal, 'concern', '') or '') if signal is not None else ''
        item_id = _first_entity(entities)
        for tool in plan.tools:
            args = _tool_args(str(tool), state, item_id, concern)
            state.tool_results[str(tool)] = runtime.run(str(tool), args, toolbox, session_id=None)
        state.timings['tools_ms'] = ms(clock)


class AuditStep:
    '''Evaluate the deterministic pre-delivery guardrails.'''

    name = 'audit'

    def run(self, state, ctx) -> None:
        clock = perf_counter()
        if state.reading is None:
            state.audit = None
            state.timings['audit_ms'] = ms(clock)
            return
        signal = _signal_of(state)
        plan_payload = None
        if state.plan is not None:
            plan_payload = {'primary_action': state.plan.action, 'required_tools': list(state.plan.tools)}
        context_payload = None
        if state.bundle is not None:
            context_payload = {'budget': state.bundle.budget, 'total_chars': state.bundle.used_chars}
        state.audit = audit_turn(
            reply=state.reading.reply,
            reading=_reading_dict(signal),
            policy_decision=None,
            plan=plan_payload,
            context=context_payload,
            source='engine',
            mode=ctx.get('audit_mode', 'enforce'),
        )
        state.timings['audit_ms'] = ms(clock)


class ProposeStageStep:
    '''Derive the turn facts and propose the next stage from the rule table.'''

    name = 'propose_stage'

    def run(self, state, ctx) -> None:
        c = ctx['c']
        clock = perf_counter()
        signal = _signal_of(state)
        intent = str(getattr(signal, 'intent', '') or '') if signal is not None else ''
        entities = dict(getattr(signal, 'entities', {}) or {}) if signal is not None else {}
        concern = str(getattr(signal, 'concern', '') or '') if signal is not None else ''
        lowered = (state.text or '').lower()
        order_facts = ctx.get('order_facts') if isinstance(ctx.get('order_facts'), dict) else {}
        facts = TurnFacts(
            intent=intent,
            mentions_price=_price_mentions(c, state.user_id, state.text),
            product_known=bool(entities.get('product')),
            use_case_known=bool(entities.get('use_case')),
            budget_known=bool(entities.get('budget')),
            asks_payment=bool(intent == 'price_inquiry' and _PAYMENT_MARKER.search(lowered)),
            open_concerns=open_concerns(c, state.user_id),
            wants_human=bool(intent == 'human_request'),
            active_order=bool(order_facts.get('active_order')),
            completed_order=bool(order_facts.get('completed_order')),
            cancelled_order=bool(order_facts.get('cancelled_order')),
            off_topic=bool(intent == 'off_topic'),
            repeat_interest=bool(state.stage_before == 'SERVICED' and intent == 'price_inquiry'),
            confirmed_interest=bool(intent == 'buy'),
        )
        state.proposal = propose_stage(state.stage_before, facts)
        state.timings['facts_ms'] = ms(clock)


class RecordTraceStep:
    '''Open the session, the turn trace spine and the step spans; close with the prediction.'''

    name = 'record_trace'

    def run(self, state, ctx) -> None:
        c = ctx['c']
        clock = perf_counter()
        session_id = begin_session(c, state.user_id)
        seq = _next_seq(c)
        signal = _signal_of(state)
        reading = _reading_dict(signal)
        reading.pop('evidence', None)  # PII rule: message text never persists here
        input_context = {}
        if state.bundle is not None:
            input_context = {'budget': state.bundle.budget}
        trace_id = open_turn_trace(
            c, session_id, seq,
            stage_from=state.stage_before,
            reading=reading,
            input_context=input_context,
        )
        for key, value in list(state.timings.items()):
            step_name = key[:-3] if key.endswith('_ms') else key
            add_step(c, trace_id, step_name, {'ms': value})
        plan = state.plan
        predicted_to = state.stage_before
        if (
            state.proposal is not None
            and state.proposal.target
            and state.proposal.target != state.stage_before
            and can_advance(state.stage_before, state.proposal.target)
        ):
            predicted_to = state.proposal.target
        close_turn_trace(
            c, trace_id,
            action=plan.action if plan is not None else 'error',
            rationale=plan.rationale if plan is not None else 'pipeline error before planning',
            stage_to=predicted_to,
            tools=list(plan.tools) if plan is not None else [],
            outcome=state.outcome,
        )
        ctx['trace_seq'] = seq
        ctx['trace_id'] = trace_id
        state.timings['trace_ms'] = ms(clock)


class DeliverStep:
    '''Apply the audit verdict, enqueue the reply, store messages, advance the stage.'''

    name = 'deliver'

    def run(self, state, ctx) -> None:
        c = ctx['c']
        clock = perf_counter()
        parsed_ok = bool(getattr(state.reading, 'parsed_ok', False)) if state.reading is not None else False
        audit_blocks = state.audit is not None and not bool(state.audit.passed)
        if state.reading is None or not parsed_ok or audit_blocks:
            state.delivered = _fallback_text_for(state.plan)
            if state.outcome == 'ok':
                state.outcome = 'fallback'
        else:
            state.delivered = state.reading.reply

        seq = ctx.get('trace_seq') or _next_seq(c)
        message_id = build_message_id('msg', state.user_id, f'turn-{seq}')
        enqueue_outbound(c, state.user_id, 'message', message_id, {'text': state.delivered})
        storage.add_message(c, state.user_id, 'user', state.text or '')
        storage.add_message(c, state.user_id, 'assistant', state.delivered)

        if (
            state.proposal is not None
            and state.proposal.target
            and state.proposal.target != state.stage_before
        ):
            moved = advance_stage(c, state.user_id, state.proposal.target, note=state.proposal.note)
            state.stage_after = moved if moved is not None else state.stage_before
        else:
            state.stage_after = state.stage_before

        # Finalize the trace opened by RecordTraceStep with the true outcome.
        trace_id = ctx.get('trace_id')
        if trace_id is not None and state.plan is not None:
            close_turn_trace(
                c, trace_id,
                action=state.plan.action,
                rationale=state.plan.rationale,
                stage_to=state.stage_after,
                tools=list(state.plan.tools),
                outcome=state.outcome,
            )
        state.timings['deliver_ms'] = ms(clock)
