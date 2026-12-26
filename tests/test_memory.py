'''Bounded context composition, masking, and rolling digests.'''

from conversation_agent import memory
from conversation_agent.memory.compose import CONTEXT_DROP_ORDER, ContextComposer

FULL_CONTEXT = dict(
    persona_text='{"name": "Sample Assistant"}',
    profile_text='Profile: likes widgets.',
    digest_text='Earlier: asked about shipping.',
    knowledge_text='The shop sells sample widgets.',
    concern_playbook_text='Acknowledge, then resolve.',
    safety_text='Never invent prices.',
)


def test_compose_full_budget_includes_all_blocks():
    '''A comfortable budget keeps all six blocks within the budget.'''
    composer = ContextComposer()
    bundle = composer.compose(**FULL_CONTEXT)
    assert set(bundle.blocks) == {
        'persona', 'profile', 'digest', 'knowledge', 'concern_playbook', 'safety'}
    assert all(bundle.blocks.values())
    assert bundle.used_chars <= composer.budget
    assert bundle.clipped == ()
    assert bundle.budget == memory.DEFAULT_BUDGET


def test_compose_huge_safety_never_clipped():
    '''Safety text is never clipped even when it dwarfs the budget.'''
    composer = ContextComposer(budget=1000)
    context = dict(FULL_CONTEXT, safety_text='S' * 20000, persona_text='P' * 10000)
    bundle = composer.compose(**context)
    assert bundle.blocks['safety'] == 'S' * 20000
    assert 'safety' not in bundle.clipped
    assert bundle.blocks['persona'] == 'P' * 150
    assert 'persona' in bundle.clipped
    assert bundle.used_chars >= 20000


def test_compose_small_budget_drops_in_documented_order():
    '''A 160-char budget drops the lowest-share sources; safety is never dropped.'''
    texts = {name: 'x' * 100 for name in (
        'persona_text', 'profile_text', 'digest_text',
        'knowledge_text', 'concern_playbook_text', 'safety_text')}
    composer = ContextComposer(budget=160)
    bundle = composer.compose(**texts)
    dropped = {name for name, value in bundle.blocks.items() if not value}
    # Sources whose rounded share of the budget falls under MIN_SOURCE_CHARS.
    assert dropped == {'persona', 'concern_playbook', 'digest'}
    assert 'knowledge' not in dropped and 'profile' not in dropped
    assert set(bundle.clipped) == {'profile', 'knowledge'}
    assert bundle.blocks['profile'] == 'x' * 40
    assert bundle.blocks['knowledge'] == 'x' * 40
    assert bundle.blocks['safety'] == 'x' * 100


def test_compose_tiny_budget_drops_every_weighted_source():
    '''A 100-char budget drops all five weighted sources but keeps safety.'''
    texts = {name: 'x' * 100 for name in (
        'persona_text', 'profile_text', 'digest_text',
        'knowledge_text', 'concern_playbook_text', 'safety_text')}
    bundle = ContextComposer(budget=100).compose(**texts)
    dropped = {name for name, value in bundle.blocks.items() if not value}
    assert dropped == {'persona', 'profile', 'digest', 'knowledge', 'concern_playbook'}
    assert bundle.blocks['safety'] == 'x' * 100
    assert bundle.clipped == ()
    assert CONTEXT_DROP_ORDER == ('digest', 'knowledge', 'concern_playbook', 'profile', 'persona')
    assert 'safety' not in CONTEXT_DROP_ORDER


def test_mask_sensitive_card_group():
    '''Card-like digit groups (spaces or dashes) become [REDACTED].'''
    masked = memory.mask_sensitive('pay with 4111 1111 1111 1111 today')
    assert '4111' not in masked
    assert '[REDACTED]' in masked
    assert memory.mask_sensitive('card 4111-1111-1111-1111 works') == 'card [REDACTED] works'


def test_mask_sensitive_iban():
    '''IBAN-like tokens are masked including their letter prefix.'''
    masked = memory.mask_sensitive('send to DE89370400440532013000 please')
    assert 'DE89' not in masked
    assert '[REDACTED]' in masked


def test_mask_sensitive_long_digit_runs():
    '''Digit runs of 7+ are masked; short numbers stay readable.'''
    assert memory.mask_sensitive('order 1234567 shipped') == 'order [REDACTED] shipped'
    assert memory.mask_sensitive('order 123456 shipped') == 'order 123456 shipped'


def test_mask_sensitive_normal_text_untouched():
    '''Plain sentences pass through unchanged.'''
    sentence = 'The widget ships in three days and costs a bit.'
    assert memory.mask_sensitive(sentence) == sentence


def test_summary_due_threshold_and_force():
    '''Summaries are due at TURNS_BEFORE_SUMMARY turns or when forced.'''
    assert memory.TURNS_BEFORE_SUMMARY == 6
    assert memory.summary_due(5) is False
    assert memory.summary_due(6) is True
    assert memory.summary_due(9) is True
    assert memory.summary_due(2, force=True) is True
    assert memory.summary_due('nonsense') is False


def test_digest_transcript_rule_based_deterministic():
    '''Without a provider the digest is the deterministic rule-based summary.'''
    transcript = [
        {'role': 'user', 'text': 'hello there'},
        {'role': 'assistant', 'text': 'hi, need anything?'},
    ]
    first = memory.digest_transcript(transcript)
    second = memory.digest_transcript(transcript)
    assert first.digest == second.digest
    assert first.provider == second.provider == 'rule'
    assert first.masked == second.masked == 0
    assert first.turns_counted == 2
    assert first.version == memory.DIGEST_VERSION
    assert first.digest == 'Customer asked about hello there (1 user turns, 1 assistant turns)'


def test_digest_transcript_masks_before_digesting():
    '''Sensitive data is masked before it can reach any digest.'''
    transcript = [{'role': 'user', 'text': 'my card is 4111 1111 1111 1111'}]
    result = memory.digest_transcript(transcript)
    assert result.masked >= 1
    assert '[REDACTED]' in result.digest
    assert '4111' not in result.digest


class _ScriptedProvider:
    '''Provider double returning one fixed response (or raising).'''

    name = 'scripted'

    def __init__(self, response):
        self._response = response

    def call(self, messages, settings=None):
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_digest_with_provider_clamped_to_max_chars():
    '''A provider digest is clamped to DIGEST_MAX_CHARS.'''
    provider = _ScriptedProvider('A' * 1000)
    result = memory.digest_transcript([{'role': 'user', 'text': 'hello'}], provider=provider)
    assert result.provider == 'scripted'
    assert result.digest == 'A' * memory.DIGEST_MAX_CHARS


def test_digest_provider_failure_falls_back_to_rule():
    '''A failing provider falls back to the rule digest with an issue recorded.'''
    result = memory.digest_transcript(
        [{'role': 'user', 'text': 'hello'}], provider=_ScriptedProvider(RuntimeError('down')))
    assert result.provider == 'rule'
    assert result.digest.startswith('Customer asked about hello')
    assert result.elapsed_ms['issues']


def test_digest_store_and_latest_roundtrip(db):
    '''store_digest then latest_digest roundtrips the summary.'''
    memory.store_digest(db, 'u1', 'weekly summary', '1', 5)
    assert memory.latest_digest(db, 'u1') == 'weekly summary'


def test_store_digest_updates_not_duplicates(db):
    '''A second store updates the existing row instead of adding one.'''
    memory.store_digest(db, 'u1', 'first', '1', 3)
    memory.store_digest(db, 'u1', 'second', '1', 6)
    assert memory.latest_digest(db, 'u1') == 'second'
    count = db.execute(
        'SELECT COUNT(*) AS n FROM digests WHERE user_id = ?', ('u1',)).fetchone()['n']
    assert count == 1


def test_latest_digest_empty_for_unknown_user(db):
    '''No stored digest reads as an empty string.'''
    assert memory.latest_digest(db, 'ghost') == ''
