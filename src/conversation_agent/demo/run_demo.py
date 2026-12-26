'''Scripted, fully offline demo of the whole conversation engine.

Design idea: a deterministic walk-through instead of a live conversation. The
demo composes the real public seams — storage, configuration, tools, queue,
engine, audit, stages, trace — over a throwaway SQLite database in a fresh
temp directory, then replays seven scripted customer turns through
``TurnPipeline.handle``:

1. a greeting (NEW holds via R13);
2. a product plus use-case question (NEW -> EXPLORING via R12);
3. a price question (EXPLORING -> EVALUATING via R09);
4. an explicit buy intent (EVALUATING -> COMMITTED via R07);
5. an ``order_facts={'active_order': True}`` override (COMMITTED -> ORDERING
   via R05, with the recommend plan running the find_product/search_faq
   tools through the mock toolbox);
6. an ``order_facts={'completed_order': True}`` override (ORDERING ->
   SERVICED via R04, with the quote_price plan running find_product);
7. one turn served by a deliberately corrupted provider (an OfflineProvider
   holding a response that is not JSON) so the safe-fallback path is visible:
   the parse degrades, the guard vetoes commercial actions, and the turn
   delivers ``engine.SAFE_FALLBACK_TEXT`` with ``outcome='fallback'``.

Understanding runs without any model: every scripted turn injects an
``nlu.providers.local.OfflineProvider`` constructed with that turn's canned
merged-JSON response — the provider constructor is the documented dependency
injection seam. Replies are generic and clearly fictional (sample items only,
no real products, prices or brands).

Determinism: no randomness, no network, no threads; the outbox is drained
only through ``OutboxWorker.run_once``. Two machine-dependent values are
therefore rendered deterministically: per-step timings print as the list of
measured step keys (the millisecond values themselves vary run to run), and
the temp database prints as its file name inside a fresh temp directory that
is deleted when the demo ends.

Runs both ways:
- ``PYTHONPATH=src python -m conversation_agent.demo.run_demo``
- ``python src/conversation_agent/demo/run_demo.py`` — the tiny documented
  bootstrap below puts the repo's ``src`` directory on ``sys.path`` first.
'''

import json
import shutil
import sys
import tempfile
from pathlib import Path

# Direct-run bootstrap (2 lines, documented): when this file is executed as a
# plain script the package is not importable yet, so the repo's src directory
# (two levels above this file) is added to sys.path before the imports below.
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from conversation_agent import storage
from conversation_agent.engine import SAFE_FALLBACK_TEXT, TurnPipeline
from conversation_agent.nlu.providers.local import OfflineProvider
from conversation_agent.queue.workers import OutboxWorker
from conversation_agent.tools import Toolbox

USER_ID = 'demo-user-1'
SEPARATOR = '=' * 68

_CORRUPTED_RESPONSE = 'this response is deliberately not valid json - the parser must fall back safely'


def _canned_response(reading, reply, proposed_action):
    '''Build one canned merged-JSON provider response for a scripted turn.'''
    return json.dumps({
        'reading': {
            'intent': reading['intent'],
            'confidence': reading['confidence'],
            'entities': dict(reading.get('entities') or {}),
            'goal_hint': reading.get('goal_hint', ''),
            'tone': reading.get('tone', ''),
            'urgency': reading.get('urgency', 'normal'),
            'purchase_signal': reading.get('purchase_signal', ''),
            'concern': reading.get('concern', ''),
            'evidence': '',
        },
        'reply': reply,
        'proposed_action': proposed_action,
        'topic': '',
    }, ensure_ascii=False)


# The scripted conversation: one dict per turn. ``reading`` feeds the canned
# provider response; ``order_facts`` is the mock seam for order state; the
# corrupted turn skips the canned reading entirely.
_SCRIPT = (
    {
        'label': 'greeting',
        'text': 'Hello, I am new here.',
        'reading': {
            'intent': 'greeting', 'confidence': 0.9, 'entities': {},
            'goal_hint': 'start the conversation', 'tone': 'friendly',
        },
        'reply': 'Hello and welcome - I am your sample shop assistant, happy to help.',
        'proposed_action': 'reply',
    },
    {
        'label': 'product plus use-case question',
        'text': 'I am looking for something to keep my desk tidy; what would you suggest?',
        'reading': {
            'intent': 'product_question', 'confidence': 0.85,
            'entities': {'product': 'sample item', 'use_case': 'keep a desk tidy'},
            'goal_hint': 'find a suitable item', 'tone': 'curious',
        },
        'reply': 'Our sample item is a small everyday gadget made for tidy desks; I can share more details whenever you like.',
        'proposed_action': 'reply',
    },
    {
        'label': 'price question',
        'text': 'What does the sample item cost?',
        'reading': {
            'intent': 'price_inquiry', 'confidence': 0.85,
            'entities': {'product': 'sample item'},
            'goal_hint': 'learn the price', 'tone': 'practical',
        },
        'reply': 'The sample item sits in the mid price tier; the exact figure appears on the order screen.',
        'proposed_action': 'quote_price',
    },
    {
        'label': 'explicit buy intent',
        'text': 'Good, I want to buy it today.',
        'reading': {
            'intent': 'buy', 'confidence': 0.9,
            'entities': {'product': 'sample item'},
            'goal_hint': 'complete a purchase', 'tone': 'decided',
            'purchase_signal': 'ready to buy',
        },
        'reply': 'Happy to hear that - I can open a sample order for the item right here.',
        'proposed_action': 'start_order',
    },
    {
        'label': 'active order (order_facts override)',
        'text': 'While my sample order is being prepared, what else helps me keep my desk tidy?',
        'reading': {
            'intent': 'product_question', 'confidence': 0.85,
            'entities': {'product': 'sample item'},
            'goal_hint': 'find a companion item', 'tone': 'curious',
        },
        'reply': 'While the sample order is prepared, many customers pair the item with a small desk tray.',
        'proposed_action': 'recommend',
        'order_facts': {'active_order': True},
    },
    {
        'label': 'completed order (order_facts override)',
        'text': 'The parcel arrived; what would a second sample item cost?',
        'reading': {
            'intent': 'price_inquiry', 'confidence': 0.85,
            'entities': {'product': 'sample item'},
            'goal_hint': 'price a repeat purchase', 'tone': 'practical',
        },
        'reply': 'A second sample item stays in the same mid tier; the order screen shows current figures.',
        'proposed_action': 'quote_price',
        'order_facts': {'completed_order': True},
    },
    {
        'label': 'corrupted provider (safe fallback)',
        'text': 'One more thing, if you can read this.',
        'corrupted': True,
    },
)


def _provider_for(turn):
    '''Build the injected provider for one scripted turn.

    Normal turns get an OfflineProvider primed with their canned merged JSON;
    the corrupted turn gets an OfflineProvider whose stored response is not
    JSON at all, exercising the tolerant parser and the safe fallback.
    '''
    if turn.get('corrupted'):
        return OfflineProvider(response=_CORRUPTED_RESPONSE)
    return OfflineProvider(response=_canned_response(
        turn['reading'], turn['reply'], turn['proposed_action']))


def _silent_sender(payload):
    '''Quiet delivery sender: accept the payload and classify it delivered.

    The demo prints the delivered text from the turn state, so the sender only
    reports success (ok plus a 2xx status) exactly like a healthy channel.
    '''
    return {'ok': True, 'status_code': 200}


def _report_turn(number, turn, state):
    '''Print the readable narrative for one finished turn.'''
    print('-' * 68)
    print(f'turn {number}: {turn["label"]}')
    print(f'customer : {turn["text"]}')
    reading = state.reading
    if reading is None:
        print('provider : (no reading produced)')
        signal = None
    else:
        issues = '; '.join(reading.issues) if reading.issues else 'none'
        print(f'provider : {reading.provider} parsed_ok={reading.parsed_ok} issues={issues}')
        signal = reading.reading
    if signal is not None:
        entity_keys = ', '.join(sorted(signal.entities)) if signal.entities else ''
        print(f'intent   : {signal.intent} confidence={signal.confidence} entities=[{entity_keys}]')
    proposal = state.proposal
    if proposal is not None and proposal.target and proposal.target != state.stage_before:
        print(f'stage    : {state.stage_before} -> {proposal.target} (rule {proposal.rule}: {proposal.note})')
    elif proposal is not None:
        print(f'stage    : {state.stage_before} -> {state.stage_after} (hold via {proposal.rule}: {proposal.note})')
    else:
        print(f'stage    : {state.stage_before} -> {state.stage_after} (no proposal)')
    decision = state.decision
    if decision is not None:
        permitted = ', '.join(sorted(decision.permitted)) or 'none'
        if decision.vetoes:
            vetoes = '; '.join(f'{guard}: {reason}' for guard, reason in decision.vetoes)
        else:
            vetoes = 'none'
        print(f'gate     : permitted=[{permitted}] vetoes={vetoes}')
    plan = state.plan
    if plan is not None:
        tools = ', '.join(plan.tools) if plan.tools else 'none'
        print(f'plan     : action={plan.action} tier={plan.tier} confidence={plan.confidence} tools=[{tools}]')
        print(f'           rationale: {plan.rationale}')
    if state.tool_results:
        for name, outcome in state.tool_results.items():
            fallback = 'yes' if outcome.get('fallback_message') else 'no'
            error = outcome.get('error') or '-'
            print(f'tool     : {name} ok={outcome["ok"]} error={error} fallback={fallback}')
    else:
        print('tool     : none required')
    audit = state.audit
    if audit is not None:
        print(f'audit    : passed={audit.passed} blockers={len(audit.blockers)} advisories={len(audit.advisories)}')
    else:
        print('audit    : (not evaluated)')
    print(f'delivered: {state.delivered}')
    if turn.get('corrupted'):
        matches = state.delivered == SAFE_FALLBACK_TEXT
        print(f'fallback : delivered text equals engine.SAFE_FALLBACK_TEXT -> {matches}')
    print(f'outcome  : {state.outcome}')
    for error in state.errors:
        print(f'error    : {error}')
    keys = ' '.join(name[:-3] if name.endswith('_ms') else name for name in state.timings)
    print(f'timings  : {keys} (step keys only; millisecond values are machine-dependent)')


def _print_summary(c, journey, db_path):
    '''Print the closing summary: journey, trace rows, deliveries, db location.'''
    print(SEPARATOR)
    print('demo summary')
    deduped = [stage for index, stage in enumerate(journey)
               if index == 0 or stage != journey[index - 1]]
    print('stage journey : ' + ' -> '.join(deduped))
    trace_rows = c.execute('SELECT COUNT(*) AS n FROM turn_decisions').fetchone()['n']
    step_rows = c.execute('SELECT COUNT(*) AS n FROM turn_steps').fetchone()['n']
    print(f'trace rows    : {trace_rows} turn_decisions, {step_rows} turn_steps')
    rows = c.execute('SELECT status FROM outbound_queue ORDER BY id').fetchall()
    counts = {}
    for row in rows:
        counts[row['status']] = counts.get(row['status'], 0) + 1
    rendered = ', '.join(f'{status} x{count}' for status, count in sorted(counts.items())) or 'none'
    print(f'deliveries    : {len(rows)} rows [{rendered}]')
    print(f'database      : {Path(db_path).name} inside a fresh temp directory (removed after this run)')


def main():
    '''Run the scripted demo end to end and clean up the temp database.'''
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    tmpdir = tempfile.mkdtemp(prefix='conversation_agent_demo_')
    db_path = str(Path(tmpdir) / 'demo.db')
    c = storage.connect(db_path)
    storage.set_setting(c, 'assistant_name', 'Sample Shop Assistant')
    storage.set_setting(c, 'assistant_role', 'Fictional shop helper for demo runs')
    storage.set_setting(
        c, 'knowledge_about',
        'The sample shop sells fictional sample items only; every fact in this demo is invented.')
    toolbox = Toolbox.seeded()
    pipeline = TurnPipeline()
    outbox = OutboxWorker(sender=_silent_sender, connection=c)
    stored = storage.settings(c)
    print(SEPARATOR)
    print('conversation_agent scripted demo - fully offline, deterministic, stdlib only')
    print(f'customer user : {USER_ID} | turns scripted: {len(_SCRIPT)}')
    print(f'settings seeded: assistant_name={stored["assistant_name"]!r} assistant_role={stored["assistant_role"]!r}')
    print(f'knowledge_about: {stored["knowledge_about"]!r}')
    journey = []
    for number, turn in enumerate(_SCRIPT, start=1):
        state = pipeline.handle(
            c, USER_ID, turn['text'],
            provider=_provider_for(turn), toolbox=toolbox,
            order_facts=turn.get('order_facts'))
        outbox.run_once()
        journey.append(state.stage_after)
        _report_turn(number, turn, state)
    _print_summary(c, journey, db_path)
    c.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    print(f'temp db removed: {not Path(tmpdir).exists()}')


if __name__ == '__main__':
    main()
