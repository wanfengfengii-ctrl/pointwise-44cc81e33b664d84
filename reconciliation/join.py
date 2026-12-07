"""Venue-desk side of sentence joining (接句).

``submit_join`` validates the two accepted original orders against the frozen
program and the audience snapshots, publishes one caliber (``combine`` or
``separate``) to the headset, and keeps the venue-side registration. Receipts
of join tasks are checked against the headset-saved first execution and the
actual playback segments using ``[实声序, 词位]`` references; only then are the
two original orders considered 核回 and the screening may be sealed.
"""

from dataclasses import dataclass
import json

from dispatch.orders import get_accepted_order
from dispatch.targets import load_order_targets
from join_common import (
    normalize_word_refs,
    parse_join_words,
    resolve_join_policy,
    words_to_text,
)
from playback.receipts import PlaybackReceipt, serialize_receipt
from program.freeze import get_frozen_cue
from reconciliation.archive import JoinBookEntry
from reconciliation.evidence import VerifiedPlayback
from service_core import BusinessError, require_id, require_object, transaction


# --------------------------------------------------------------------------- #
# Schema and rows
# --------------------------------------------------------------------------- #

def ensure_join_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS join_registrations (
            screening TEXT NOT NULL,
            join_id TEXT NOT NULL,
            first_dispatch TEXT NOT NULL,
            second_dispatch TEXT NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            policy TEXT NOT NULL CHECK (policy IN ('combine', 'separate')),
            first_cue INTEGER NOT NULL,
            second_cue INTEGER NOT NULL,
            first_words TEXT NOT NULL,
            second_words TEXT NOT NULL,
            PRIMARY KEY (screening, join_id)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS join_task_acceptances (
            screening TEXT NOT NULL,
            join_id TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            cue INTEGER NOT NULL,
            sequence INTEGER NOT NULL,
            word_refs TEXT NOT NULL,
            PRIMARY KEY (screening, join_id, dispatch_id, listener)
        )
    ''')
    db.execute('''
        CREATE INDEX IF NOT EXISTS idx_join_dispatch_member
        ON join_registrations (screening, first_dispatch)
    ''')
    db.execute('''
        CREATE INDEX IF NOT EXISTS idx_join_second_dispatch
        ON join_registrations (screening, second_dispatch)
    ''')


@dataclass(frozen=True)
class JoinRegistration:
    screening: str
    join_id: str
    first_dispatch: str
    second_dispatch: str
    listener: str
    receiver: str
    policy: str
    first_cue: int
    second_cue: int
    first_words: tuple
    second_words: tuple


@dataclass(frozen=True)
class JoinAcceptance:
    screening: str
    join_id: str
    dispatch_id: str
    listener: str
    receiver: str
    cue: int
    sequence: int
    word_refs: tuple


class JoinResult(dict):
    """The ``submit_join`` result.

    Works both as a mapping (``result['policy']``) and with attribute access
    (``result.policy``), matching the project's result objects.
    """

    def __init__(self, registration):
        super().__init__(
            screening=registration.screening,
            join_id=registration.join_id,
            first_dispatch=registration.first_dispatch,
            second_dispatch=registration.second_dispatch,
            listener=registration.listener,
            receiver=registration.receiver,
            policy=registration.policy,
        )

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _registration_from_row(row):
    return JoinRegistration(
        screening=row['screening'],
        join_id=row['join_id'],
        first_dispatch=row['first_dispatch'],
        second_dispatch=row['second_dispatch'],
        listener=row['listener'],
        receiver=row['receiver'],
        policy=row['policy'],
        first_cue=row['first_cue'],
        second_cue=row['second_cue'],
        first_words=tuple(json.loads(row['first_words'])),
        second_words=tuple(json.loads(row['second_words'])),
    )


def get_join_registration(db, screening, join_id):
    row = db.execute('''
        SELECT * FROM join_registrations WHERE screening = ? AND join_id = ?
    ''', (screening, join_id)).fetchone()
    return _registration_from_row(row) if row is not None else None


def list_join_registrations(db, screening):
    rows = db.execute('''
        SELECT * FROM join_registrations WHERE screening = ? ORDER BY rowid
    ''', (screening,)).fetchall()
    return tuple(_registration_from_row(row) for row in rows)


def find_join_for_dispatch(db, screening, dispatch_id, listener=None):
    sql = '''
        SELECT * FROM join_registrations
        WHERE screening = ? AND (first_dispatch = ? OR second_dispatch = ?)
    '''
    params = [screening, dispatch_id, dispatch_id]
    if listener is not None:
        sql += ' AND listener = ?'
        params.append(listener)
    sql += ' LIMIT 1'
    row = db.execute(sql, params).fetchone()
    return _registration_from_row(row) if row is not None else None


def save_join_registration(db, registration):
    db.execute('''
        INSERT INTO join_registrations (
            screening, join_id, first_dispatch, second_dispatch, listener,
            receiver, policy, first_cue, second_cue, first_words, second_words
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        registration.screening, registration.join_id,
        registration.first_dispatch, registration.second_dispatch,
        registration.listener, registration.receiver, registration.policy,
        registration.first_cue, registration.second_cue,
        json.dumps(registration.first_words, ensure_ascii=False),
        json.dumps(registration.second_words, ensure_ascii=False),
    ))


def get_join_acceptance(db, screening, join_id, dispatch_id, listener):
    row = db.execute('''
        SELECT * FROM join_task_acceptances
        WHERE screening = ? AND join_id = ? AND dispatch_id = ? AND listener = ?
    ''', (screening, join_id, dispatch_id, listener)).fetchone()
    if row is None:
        return None
    return JoinAcceptance(
        screening=row['screening'], join_id=row['join_id'],
        dispatch_id=row['dispatch_id'], listener=row['listener'],
        receiver=row['receiver'], cue=row['cue'], sequence=row['sequence'],
        word_refs=normalize_word_refs(json.loads(row['word_refs'])),
    )


def _save_join_acceptance(db, registration, dispatch_id, receipt, refs):
    existing = get_join_acceptance(
        db, registration.screening, registration.join_id, dispatch_id, registration.listener,
    )
    encoded = json.dumps([list(ref) for ref in refs], ensure_ascii=False)
    if existing is not None:
        if existing.word_refs != refs or existing.sequence != receipt.sequence:
            raise BusinessError('join_receipt_conflict', status=409)
        return existing
    db.execute('''
        INSERT INTO join_task_acceptances (
            screening, join_id, dispatch_id, listener, receiver, cue, sequence, word_refs
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        registration.screening, registration.join_id, dispatch_id, registration.listener,
        receipt.receiver, receipt.cue, receipt.sequence, encoded,
    ))
    return get_join_acceptance(
        db, registration.screening, registration.join_id, dispatch_id, registration.listener,
    )


def get_verified_by_sequence(db, screening, sequence):
    row = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM verified_playbacks WHERE screening = ? AND sequence = ?
    ''', (screening, sequence)).fetchone()
    return VerifiedPlayback(**dict(row)) if row is not None else None


# --------------------------------------------------------------------------- #
# submit_join
# --------------------------------------------------------------------------- #

def _build_registration(db, screening, join_id, first_dispatch, second_dispatch, listener, policy):
    if first_dispatch == second_dispatch:
        raise BusinessError('join_same_dispatch', status=409)

    first_order = get_accepted_order(db, screening, first_dispatch)
    if first_order is None:
        raise BusinessError('unknown_dispatch', status=404)
    second_order = get_accepted_order(db, screening, second_dispatch)
    if second_order is None:
        raise BusinessError('unknown_dispatch', status=404)

    # Adjacent frozen cue ordinals (a same-beat adjacent pair counts too),
    # with the first dispatch bound to the earlier (前句) cue.
    if second_order.cue != first_order.cue + 1:
        raise BusinessError('join_not_adjacent', status=409, details={
            'first_cue': first_order.cue, 'second_cue': second_order.cue,
        })

    first_targets = load_order_targets(db, screening, first_dispatch)
    second_targets = load_order_targets(db, screening, second_dispatch)
    first_target = next((target for target in first_targets if target.listener == listener), None)
    second_target = next((target for target in second_targets if target.listener == listener), None)
    if first_target is None or second_target is None:
        raise BusinessError('join_listener_not_target', status=409, details=listener)
    # The headset is the one fixed for this listener when each original order
    # was accepted; both snapshots must name the same receiver.
    if first_target.receiver != second_target.receiver:
        raise BusinessError('join_receiver_mismatch', status=409, details={
            'first_receiver': first_target.receiver,
            'second_receiver': second_target.receiver,
        })

    first_cue = get_frozen_cue(db, screening, first_order.cue)
    second_cue = get_frozen_cue(db, screening, second_order.cue)
    first_words = parse_join_words(first_cue.text)
    second_words = parse_join_words(second_cue.text)
    if first_words[-1] != second_words[0]:
        raise BusinessError('join_word_boundary', status=409, details={
            'first_last': first_words[-1], 'second_first': second_words[0],
        })

    # An original order can only take part in one join per screening; the task
    # runs one pair per screening. Same join_id replay is handled by caller.
    for other in list_join_registrations(db, screening):
        if other.join_id == join_id:
            continue
        members = (other.first_dispatch, other.second_dispatch)
        if first_dispatch in members or second_dispatch in members:
            raise BusinessError('join_dispatch_conflict', status=409)

    return JoinRegistration(
        screening=screening, join_id=join_id,
        first_dispatch=first_dispatch, second_dispatch=second_dispatch,
        listener=listener, receiver=first_target.receiver, policy=policy,
        first_cue=first_order.cue, second_cue=second_order.cue,
        first_words=first_words, second_words=second_words,
    )


def registration_payload(registration):
    return {
        'screening': registration.screening,
        'join_id': registration.join_id,
        'first_dispatch': registration.first_dispatch,
        'second_dispatch': registration.second_dispatch,
        'listener': registration.listener,
        'receiver': registration.receiver,
        'policy': registration.policy,
        'first_cue': registration.first_cue,
        'second_cue': registration.second_cue,
        'first_text': words_to_text(registration.first_words),
        'second_text': words_to_text(registration.second_words),
    }


def submit_join(db, client, screening, join_id, first_dispatch, second_dispatch, listener,
                policy=None):
    screening = require_id(screening, 'screening')
    join_id = require_id(join_id, 'join_id')
    first_dispatch = require_id(first_dispatch, 'first_dispatch')
    second_dispatch = require_id(second_dispatch, 'second_dispatch')
    listener = require_id(listener, 'listener')
    policy = resolve_join_policy(policy)

    with transaction(db):
        existing = get_join_registration(db, screening, join_id)
        if existing is not None:
            # Same number with changed parameters is a 409; identical params
            # continue the same acceptance (失答续办 / 重开重领).
            if (existing.first_dispatch, existing.second_dispatch, existing.listener,
                    existing.policy) != (first_dispatch, second_dispatch, listener, policy):
                raise BusinessError('join_conflict', status=409)
            registration = existing
        else:
            registration = _build_registration(
                db, screening, join_id, first_dispatch, second_dispatch, listener, policy,
            )

    # The headset acceptance is authoritative and must survive a later desk
    # disconnect: the join state lives in the headset database and the original
    # POST /tasks entry keeps applying it.
    client.register_join(registration_payload(registration))

    with transaction(db):
        current = get_join_registration(db, screening, join_id)
        if current is None:
            save_join_registration(db, registration)
        elif current != registration:
            raise BusinessError('join_conflict', status=409)

    return JoinResult(registration)


def get_join_view(db, screening, join_id):
    registration = get_join_registration(db, screening, join_id)
    if registration is None:
        raise BusinessError('unknown_join', status=404)
    view = JoinResult(registration)
    view['word_refs'] = {
        dispatch_id: (
            [list(ref) for ref in acceptance.word_refs]
            if (acceptance := get_join_acceptance(
                db, screening, join_id, dispatch_id, registration.listener,
            )) is not None else None
        )
        for dispatch_id in (registration.first_dispatch, registration.second_dispatch)
    }
    return view


def list_join_views(db, screening):
    return tuple(get_join_view(db, screening, reg.join_id)
                for reg in list_join_registrations(db, screening))


# --------------------------------------------------------------------------- #
# Receipt verification (词位 / 出声归属 / 实声先后)
# --------------------------------------------------------------------------- #

def store_verified_fact(db, fact):
    rows = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM verified_playbacks
        WHERE screening = ? AND (sequence = ? OR (cue = ? AND listener = ?))
    ''', (fact.screening, fact.sequence, fact.cue, fact.listener)).fetchall()
    if rows:
        if len(rows) == 1 and VerifiedPlayback(**dict(rows[0])) == fact:
            return fact
        raise BusinessError('receipt_conflict', status=409)
    db.execute('''
        INSERT INTO verified_playbacks (
            screening, sequence, cue, listener, receiver, text, first_dispatch
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        fact.screening, fact.sequence, fact.cue, fact.listener,
        fact.receiver, fact.text, fact.first_dispatch,
    ))
    return fact


def _validate_ref_shape(registration, dispatch_id, refs, segment):
    """Check the citation shape against the published caliber.

    Word-by-word matching alone can stitch a valid sentence from the wrong
    segments (the documented ``[[1,2],[3,2]]`` forgery); the citation layout
    must match one of the engine's exact realizations.
    """
    first_count = len(registration.first_words)
    second_count = len(registration.second_words)

    if registration.policy == 'combine':
        sequence = refs[0][0]
        if any(seq != sequence for seq, _pos in refs):
            raise BusinessError('join_ref_shape_conflict', status=409)
        if dispatch_id == registration.first_dispatch:
            expected = tuple((sequence, index + 1) for index in range(first_count))
        else:
            expected = tuple((sequence, first_count + index) for index in range(second_count))
        if refs != expected:
            raise BusinessError('join_ref_shape_conflict', status=409)
        if segment(sequence).text != words_to_text(
            tuple(registration.first_words) + tuple(registration.second_words[1:])
        ):
            raise BusinessError('join_ref_shape_conflict', status=409)
        return

    # separate
    if dispatch_id == registration.first_dispatch:
        sequence = refs[0][0]
        expected = tuple((sequence, index + 1) for index in range(first_count))
        if refs != expected:
            raise BusinessError('join_ref_shape_conflict', status=409)
        if segment(sequence).text != words_to_text(registration.first_words):
            raise BusinessError('join_ref_shape_conflict', status=409)
        return

    # Second order: either the complete sentence on its own segment...
    full_sequence = refs[0][0]
    full_expected = tuple((full_sequence, index + 1) for index in range(second_count))
    if all(seq == full_sequence for seq, _pos in refs) and refs == full_expected:
        if segment(full_sequence).text == words_to_text(registration.second_words):
            return

    # ...or the immediate continuation: shared boundary cites the first
    # segment's last word; the tail occupies the new segment at tail positions.
    first_sequence = refs[0][0]
    second_sequence = refs[1][0]
    immediate_expected = (
        ((first_sequence, first_count),)
        + tuple((second_sequence, index) for index in range(1, second_count))
    )
    if refs == immediate_expected and second_sequence > first_sequence:
        if (segment(first_sequence).text == words_to_text(registration.first_words)
                and segment(second_sequence).text == words_to_text(registration.second_words[1:])):
            return

    raise BusinessError('join_ref_shape_conflict', status=409)


def accept_join_receipt(db, client, screening, payload):
    data = require_object(payload)
    receipt = PlaybackReceipt.from_payload(data)
    if receipt.screening != screening:
        raise BusinessError('wrong_screening', status=409)

    join_id = require_id(data.get('join_id'), 'join_id')
    refs = normalize_word_refs(data.get('word_refs'))
    raw_dispatch = data.get('dispatch_id')
    dispatch_id = (
        require_id(raw_dispatch, 'dispatch_id')
        if raw_dispatch is not None else receipt.first_dispatch
    )

    registration = get_join_registration(db, screening, join_id)
    if registration is None:
        raise BusinessError('unknown_join', status=404)
    if dispatch_id not in (registration.first_dispatch, registration.second_dispatch):
        raise BusinessError('join_dispatch_mismatch', status=409)
    if receipt.listener != registration.listener or receipt.receiver != registration.receiver:
        raise BusinessError('join_identity_mismatch', status=409)

    role_words = (
        registration.first_words if dispatch_id == registration.first_dispatch
        else registration.second_words
    )
    if len(refs) != len(role_words):
        raise BusinessError('join_word_refs_mismatch', status=409)

    # Cross-check the receipt saved by the headset itself. A mutated citation
    # that merely reconstructs the same sentence is rejected here and by the
    # exact shape check below.
    saved = client.fetch_task_receipt(screening, dispatch_id, registration.listener)
    if saved is None:
        raise BusinessError('task_not_committed', status=404)
    saved_refs = normalize_word_refs(saved.get('word_refs'))
    if saved.get('join_id') != join_id or saved_refs != refs:
        raise BusinessError('join_receipt_conflict', status=409)

    segment_cache = {}

    def segment(sequence):
        if sequence not in segment_cache:
            canonical = client.fetch_playback(screening, sequence)
            if canonical is None:
                raise BusinessError('playback_not_found', status=404)
            segment_cache[sequence] = PlaybackReceipt.from_payload(canonical)
        return segment_cache[sequence]

    # Every cited [实声序, 词位] must name the expected word on a segment
    # owned by this listener and this fixed receiver.
    for index, (sequence, position) in enumerate(refs):
        actual = segment(sequence)
        if actual.listener != registration.listener or actual.receiver != registration.receiver:
            raise BusinessError('join_ownership_mismatch', status=409)
        spoken_words = actual.text.split(' ')
        if position > len(spoken_words) or spoken_words[position - 1] != role_words[index]:
            raise BusinessError('join_word_position_mismatch', status=409)

    _validate_ref_shape(registration, dispatch_id, refs, segment)

    canonical_self = client.fetch_playback(screening, receipt.sequence)
    if canonical_self is None or PlaybackReceipt.from_payload(canonical_self) != receipt:
        raise BusinessError('unverified_receipt', status=409)

    fact = VerifiedPlayback(**serialize_receipt(receipt))
    with transaction(db):
        store_verified_fact(db, fact)
        _save_join_acceptance(db, registration, dispatch_id, receipt, refs)
    return fact


# --------------------------------------------------------------------------- #
# Coverage and book
# --------------------------------------------------------------------------- #

def join_order_coverage(db, order, targets, facts):
    """Coverage for an order that is a designated join member.

    Returns ``(verified, pending, basis)`` or ``None`` when the order is not a
    join member (caller falls back to the ordinary cue/listener index).
    """
    registration = find_join_for_dispatch(db, order.screening, order.dispatch_id)
    if registration is None:
        return None

    verified_by_sequence = {}
    pending = []
    basis = []
    for target in targets:
        if target.listener != registration.listener:
            fact = facts.get((order.cue, target.listener))
            if fact is None:
                pending.append(target.listener)
            else:
                verified_by_sequence[fact.sequence] = fact
            continue

        acceptance = get_join_acceptance(
            db, order.screening, registration.join_id, order.dispatch_id, target.listener,
        )
        if acceptance is None:
            pending.append(target.listener)
            continue
        basis.append(acceptance)
        for sequence, _position in acceptance.word_refs:
            if sequence not in verified_by_sequence:
                fact = get_verified_by_sequence(db, order.screening, sequence)
                if fact is not None:
                    verified_by_sequence[sequence] = fact

    verified = tuple(verified_by_sequence[seq] for seq in sorted(verified_by_sequence))
    return verified, tuple(pending), tuple(basis)


def build_book_join_entries(db, screening):
    entries = []
    for registration in list_join_registrations(db, screening):
        word_refs = {}
        for dispatch_id in (registration.first_dispatch, registration.second_dispatch):
            acceptance = get_join_acceptance(
                db, screening, registration.join_id, dispatch_id, registration.listener,
            )
            word_refs[dispatch_id] = (
                [list(ref) for ref in acceptance.word_refs] if acceptance is not None else []
            )
        entries.append(JoinBookEntry(
            join_id=registration.join_id,
            screening=screening,
            listener=registration.listener,
            receiver=registration.receiver,
            policy=registration.policy,
            first_dispatch=registration.first_dispatch,
            second_dispatch=registration.second_dispatch,
            word_refs=word_refs,
        ))
    return tuple(entries)
