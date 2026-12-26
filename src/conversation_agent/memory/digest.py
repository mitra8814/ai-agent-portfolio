'''Rolling digest layer with sensitive-data masking before any model call.

Architecture pattern demonstrated: bounded conversational memory. Long
conversations never re-enter the prompt wholesale; a compact per-customer
digest is masked, generated and stored instead. Masking happens BEFORE any
provider call, so card-like number groups, IBAN-like tokens and other long
digit runs never leave the process. Without a provider the layer is fully
deterministic (a rule-based digest), which keeps tests and shadow runs
offline; with a provider, any failure falls back to the same rule-based
digest instead of raising.

The infrastructure seam ``storage`` is imported lazily inside the write path
so the pure parts of this package import cleanly without it.
'''

import re
from dataclasses import dataclass, field
from time import perf_counter

from ..prompts import library

DIGEST_VERSION = '1'
TURNS_BEFORE_SUMMARY = 6
DIGEST_MAX_CHARS = 350
TURNS_IN_WINDOW = 40

_MASK_TOKEN = '[REDACTED]'
# IBAN-like tokens go first so the letter prefix is masked together with the
# digits; card-like groups allow single spaces or dashes between digits.
_IBAN_TOKEN = re.compile(r'\b[A-Z]{2}\d{10,}\b')
_CARD_GROUP = re.compile(r'\d(?:[ -]?\d){12,18}')
_LONG_DIGIT_RUN = re.compile(r'\d{7,}')

_USER_TEXT_LIMIT = 120
_LINE_LIMIT = 300
_PROVIDER_PROMPT_LIMIT = 4000
_RULE_DIGEST_USER_TURNS = 3


def mask_sensitive(text) -> str:
    '''Return text with card-like, IBAN-like and long digit runs replaced.'''
    value, _count = _mask_counted(text)
    return value


def _mask_counted(text):
    '''Mask and count replacements; the count feeds digest metrics.'''
    value = '' if text is None else str(text)
    count = 0
    for pattern in (_IBAN_TOKEN, _CARD_GROUP, _LONG_DIGIT_RUN):
        value, hits = pattern.subn(_MASK_TOKEN, value)
        count += hits
    return value, count


def summary_due(turns, force=False) -> bool:
    '''True once the turn count crosses the threshold, or when forced.'''
    if force:
        return True
    try:
        return int(turns) >= TURNS_BEFORE_SUMMARY
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class DigestResult:
    '''Immutable outcome of one digest pass.'''

    digest: str
    version: str = DIGEST_VERSION
    turns_counted: int = 0
    provider: str = 'rule'
    masked: int = 0
    elapsed_ms: dict = field(default_factory=dict)


def digest_transcript(transcript, provider=None, settings_map=None) -> DigestResult:
    '''Digest an ordered transcript of {'role', 'text'} turns.

    The transcript is capped to the most recent ``TURNS_IN_WINDOW`` turns and
    every text is masked before use. Without a provider the digest is
    rule-based and deterministic; with one, any failure falls back to the
    rule-based digest with the error captured in ``elapsed_ms``.
    '''
    turns = _normalize_transcript(transcript)[-TURNS_IN_WINDOW:]
    masked = 0
    masked_turns = []
    for turn in turns:
        text, hits = _mask_counted(turn['text'])
        masked += hits
        masked_turns.append({'role': turn['role'], 'text': text})

    started = perf_counter()
    issues = ()
    if provider is None:
        digest_text = _rule_based_digest(masked_turns)
        provider_name = 'rule'
    else:
        try:
            raw = provider.call(_digest_messages(masked_turns), settings=settings_map)
            digest_text = str(raw or '').strip()[:DIGEST_MAX_CHARS]
            if not digest_text:
                raise ValueError('provider returned an empty digest')
            provider_name = getattr(provider, 'name', 'custom')
        except Exception as exc:
            digest_text = _rule_based_digest(masked_turns)
            provider_name = 'rule'
            issues = (f'{type(exc).__name__}: {exc}',)

    elapsed = {'digest_ms': round((perf_counter() - started) * 1000.0, 3)}
    if issues:
        elapsed['issues'] = issues
    return DigestResult(
        digest=digest_text,
        version=DIGEST_VERSION,
        turns_counted=len(turns),
        provider=provider_name,
        masked=masked,
        elapsed_ms=elapsed,
    )


def _normalize_transcript(transcript):
    '''Coerce a transcript into [{'role': str, 'text': str}] without raising.'''
    turns = []
    if not transcript:
        return turns
    try:
        items = list(transcript)
    except TypeError:
        return turns
    for item in items:
        if isinstance(item, dict):
            turns.append({
                'role': str(item.get('role') or 'unknown'),
                'text': '' if item.get('text') is None else str(item.get('text')),
            })
        else:
            turns.append({'role': 'unknown', 'text': str(item)})
    return turns


def _rule_based_digest(turns):
    '''Deterministic digest built from the last few user texts; never raises.'''
    user_texts = [turn['text'] for turn in turns if turn['role'] == 'user']
    user_count = sum(1 for turn in turns if turn['role'] == 'user')
    assistant_count = sum(1 for turn in turns if turn['role'] == 'assistant')
    parts = [text[:_USER_TEXT_LIMIT].strip() for text in user_texts[-_RULE_DIGEST_USER_TURNS:]]
    parts = [part for part in parts if part]
    if parts:
        digest = f'Customer asked about {" | ".join(parts)} ({user_count} user turns, {assistant_count} assistant turns)'
    else:
        digest = f'Customer conversation so far ({user_count} user turns, {assistant_count} assistant turns)'
    return digest[:DIGEST_MAX_CHARS]


def _digest_messages(turns):
    '''Build the digest messages: versioned prompt module + bounded transcript.'''
    lines = [f'{turn["role"]}: {turn["text"][:_LINE_LIMIT]}' for turn in turns]
    transcript_text = '\n'.join(lines)[:_PROVIDER_PROMPT_LIMIT]
    return [
        {'role': 'system', 'content': library.load('digest')},
        {'role': 'user', 'content': transcript_text},
    ]


def latest_digest(c, user_id) -> str:
    '''Return the newest stored digest for a customer; an empty string when none exists.'''
    row = c.execute(
        'SELECT summary FROM digests WHERE user_id = ? ORDER BY id DESC LIMIT 1',
        (user_id,),
    ).fetchone()
    if row is None or not row[0]:
        return ''
    return str(row[0])


def store_digest(c, user_id, digest, version, turns):
    '''Store the rolling digest for a customer: update the existing row, else insert one.

    The digests table carries no unique constraint on ``user_id``, so this
    updates the newest row for the customer and inserts a fresh row only
    when none exists — inside one storage transaction.
    '''
    from .. import storage

    now = storage.now()
    digest_text = str(digest or '')
    turns_value = int(turns or 0)
    with storage.transaction(c):
        row = c.execute(
            'SELECT id FROM digests WHERE user_id = ? ORDER BY id DESC LIMIT 1',
            (user_id,),
        ).fetchone()
        if row is None:
            c.execute(
                'INSERT INTO digests(user_id, summary, summary_version, turns_counted, created, updated) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (user_id, digest_text, version, turns_value, now, now),
            )
        else:
            c.execute(
                'UPDATE digests SET summary = ?, summary_version = ?, turns_counted = ?, updated = ? WHERE id = ?',
                (digest_text, version, turns_value, now, row[0]),
            )
