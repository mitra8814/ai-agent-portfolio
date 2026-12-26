'''Mock tool handlers: the seam where proposed actions become results.

Pattern demonstrated: the model proposes, the server disposes. A language
model may emit a tool call, but execution only happens after the declarative
spec layer (``definitions``) validates the arguments and ``runtime.ToolRuntime``
runs the call with timing, failure classification and the circuit breaker.
This module keeps the handlers themselves: pure in-memory mocks over obviously
fictional sample data (``Toolbox.seeded``) — no I/O, no network, no real
business data — so this repository runs and tests safely while a real
production implementation can be swapped in behind the same contract.

Design note: ``ToolRuntime`` is the ONLY execution path for a tool call —
handlers are never invoked directly, so the circuit breaker, the timing and
the audit hook cannot be bypassed. Keeping exactly one executor makes that
guarantee checkable at a glance.
'''

from dataclasses import dataclass, field


@dataclass
class Toolbox:
    '''In-memory backing data for the mock handlers of one conversation.'''

    user_id: str = 'SAMPLE-USER-1'
    catalog: dict = field(default_factory=dict)
    faqs: list = field(default_factory=list)
    profiles: dict = field(default_factory=dict)
    orders: dict = field(default_factory=dict)
    media: dict = field(default_factory=dict)
    concerns: list = field(default_factory=list)

    @classmethod
    def seeded(cls) -> 'Toolbox':
        '''Return a toolbox filled with obviously fictional sample data.'''
        return cls(
            user_id='SAMPLE-USER-1',
            catalog={
                'SAMPLE-ITEM-1': {
                    'item_id': 'SAMPLE-ITEM-1',
                    'name': 'Sample Widget',
                    'description': 'A fictional demo product: a small widget for everyday use.',
                    'price_tier': 'mid',
                },
                'SAMPLE-ITEM-2': {
                    'item_id': 'SAMPLE-ITEM-2',
                    'name': 'Sample Gadget',
                    'description': 'A fictional demo product: a compact gadget with basic features.',
                    'price_tier': 'budget',
                },
            },
            faqs=[
                {
                    'topic': 'shipping',
                    'question': 'How long does shipping take?',
                    'answer': 'The shop ships standard orders within a few business days;'
                              ' exact timing depends on the destination.',
                    'keywords': ('shipping', 'ship', 'deliver', 'delivery', 'arrive'),
                },
                {
                    'topic': 'returns',
                    'question': 'What is the return policy?',
                    'answer': 'The shop accepts returns of unused items within the return'
                              ' window shown on the order screen.',
                    'keywords': ('return', 'returns', 'refund', 'exchange'),
                },
                {
                    'topic': 'warranty',
                    'question': 'Do items come with a warranty?',
                    'answer': 'Most items include a limited warranty against defects;'
                              ' the exact terms are shown on the item page.',
                    'keywords': ('warranty', 'guarantee', 'defect', 'broken'),
                },
            ],
            profiles={
                'SAMPLE-USER-1': {
                    'user_id': 'SAMPLE-USER-1',
                    'name': 'Sample Customer',
                    'stage': 'EXPLORING',
                    'notes': 'Fictional demo profile with no real personal data.',
                },
            },
            orders={
                'SAMPLE-USER-1': [
                    {'order_id': 'SAMPLE-ORDER-1', 'item_id': 'SAMPLE-ITEM-1',
                     'quantity': 1, 'status': 'processing'},
                ],
            },
            media={
                'SAMPLE-ITEM-1': {
                    'photo': ('SAMPLE-ITEM-1-photo-1', 'SAMPLE-ITEM-1-photo-2'),
                    'video': ('SAMPLE-ITEM-1-video-1',),
                },
                'SAMPLE-ITEM-2': {
                    'photo': ('SAMPLE-ITEM-2-photo-1',),
                    'video': (),
                },
            },
            concerns=[],
        )


def _mock_find_product(args, box):
    '''Match one exact item id or free-text search the fictional catalog.'''
    item_id = str(args.get('item_id') or '')
    query = str(args.get('query') or '')
    items = []
    if item_id:
        item = box.catalog.get(item_id)
        if item is not None:
            items.append(item)
    elif query.strip():
        needle = query.strip().lower()
        items = [
            item for item in box.catalog.values()
            if needle in str(item.get('name', '')).lower()
            or needle in str(item.get('description', '')).lower()
        ]
    return {'found': bool(items), 'count': len(items), 'items': items, 'query': query or item_id}


def _mock_search_faq(args, box):
    '''Pick the FAQ whose keywords match the question best (first wins ties).'''
    question = str(args.get('question') or '').strip().lower()
    best = None
    best_score = 0
    for faq in box.faqs:
        score = sum(1 for keyword in faq.get('keywords', ()) if str(keyword).lower() in question)
        if score > best_score:
            best, best_score = faq, score
    if best is None:
        return {'found': False, 'question': question, 'topic': '', 'answer': ''}
    return {
        'found': True,
        'question': question,
        'topic': best.get('topic', ''),
        'answer': best.get('answer', ''),
    }


def _mock_fetch_profile(args, box):
    '''Return the fictional profile for one customer id, or a not-found marker.'''
    user_id = str(args.get('user_id') or '')
    profile = box.profiles.get(user_id)
    return {'found': profile is not None, 'user_id': user_id, 'profile': profile or {}}


def _mock_check_order(args, box):
    '''List the fictional orders recorded for one customer id.'''
    user_id = str(args.get('user_id') or '')
    orders = list(box.orders.get(user_id, ()))
    return {'user_id': user_id, 'count': len(orders), 'orders': orders}


def _mock_start_order(args, box):
    '''Open a draft order in the in-memory orders dict (nothing is charged).'''
    user_id = str(args.get('user_id') or '')
    item_id = str(args.get('item_id') or '')
    try:
        quantity = int(args.get('quantity') or 1)
    except (TypeError, ValueError):
        quantity = 1
    if quantity < 1:
        quantity = 1
    if item_id not in box.catalog:
        return {'created': False, 'reason': 'unknown_item', 'item_id': item_id}
    bucket = box.orders.setdefault(user_id, [])
    order_number = sum(len(existing) for existing in box.orders.values()) + 1
    order = {
        'order_id': f'SAMPLE-ORDER-{order_number}',
        'item_id': item_id,
        'quantity': quantity,
        'status': 'draft',
    }
    bucket.append(order)
    return {
        'created': True,
        'order_id': order['order_id'],
        'item_id': item_id,
        'quantity': quantity,
        'status': 'draft',
    }


def _mock_escalate_to_human(args, box):
    '''Acknowledge an escalation request; the orchestrator builds the brief.'''
    reason = str(args.get('reason') or '')
    return {'queued': True, 'brief_ref': f'escalation:{box.user_id}', 'reason': reason}


def _mock_record_concern(args, box):
    '''Append one concern to the in-memory concern list.'''
    kind = str(args.get('kind') or 'other')
    note = str(args.get('note') or '')
    box.concerns.append({'kind': kind, 'note': note, 'user_id': box.user_id})
    return {'recorded': True, 'kind': kind, 'open_concerns': len(box.concerns)}


def _mock_send_media(args, box):
    '''Return opaque media references for one item (never real URLs).'''
    item_id = str(args.get('item_id') or '')
    kind = str(args.get('kind') or 'photo')
    refs = list(box.media.get(item_id, {}).get(kind, ()))
    return {'found': bool(refs), 'item_id': item_id, 'kind': kind, 'refs': refs}


MOCK_HANDLERS = {
    'find_product': _mock_find_product,
    'search_faq': _mock_search_faq,
    'fetch_profile': _mock_fetch_profile,
    'check_order': _mock_check_order,
    'start_order': _mock_start_order,
    'escalate_to_human': _mock_escalate_to_human,
    'record_concern': _mock_record_concern,
    'send_media': _mock_send_media,
}
