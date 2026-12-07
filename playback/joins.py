"""Headset (playback service) side of sentence joining.

The headset is the authoritative place where actual sounds are appended and
where join rendering is decided. A join is registered through ``POST /joins``
and persisted in the same SQLite database as ``playback_history``; after that
the original ``POST /tasks`` entry keeps working even if the venue desk is
unreachable.

Two calibers are supported:

* ``combine`` -- when the first sentence's task is first broadcast, both
  sentences are spoken as one merged segment and the shared boundary word
  sounds once. Both original task results are bound to that one sequence.
* ``separate`` -- the first sentence is spoken whole. The second sentence
  omits its shared first word only when its segment is the next actual sound
  on this listener's fixed receiver; a same-headset interruption forces the
  complete second sentence. Sounds belonging to other listeners/receivers
  never count as an interruption.
"""

import json
from dataclasses import dataclass

from join_common import (
    combine_word_refs,
    combined_text,
    normalize_word_refs,
    parse_join_words,
    resolve_join_policy,
    separate_full_refs,
    separate_immediate_refs,
    words_to_text,
)
from playback.history import append_playback, get_playback_by_sequence
from playback.inbox import PlaybackTask, get_task_result, record_task_result
from playback.receipts import make_receipt, serialize_receipt
from service_core import BusinessError, require_id, require_object, require_ordinal, require_text, transaction


class JoinWaitingFirst(BusinessError):
    """The second sentence arrived before the first sentence had sounded.

    Reported to HTTP clients as ``402``-style business status 202: the request
    is not committed and the original task stays continuable.
    """

    def __init__(self, join, *, dispatch_id=None):
        details = {
            'join_id': join.join_id,
            'screening': join.screening,
            'first_dispatch': join.first_dispatch,
            'second_dispatch': join.second_dispatch,
            'listener': join.listener,
        }
        if dispatch_id is not None:
            details['dispatch_id'] = dispatch_id
        super().__init__('join_waiting_first', status=202, details=details)


@dataclass(frozen=True)
class PlaybackJoin:
    screening: str
    join_id: str
    first_dispatch: str
    second_dispatch: str
    listener: str
    receiver: str
    policy: str
    first_cue: int
    second_cue: int
    first_text: str
    second_text: str
    first_words: tuple
    second_words: tuple


def ensure_join_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS playback_joins (
            screening TEXT NOT NULL,
            join_id TEXT NOT NULL,
            first_dispatch TEXT NOT NULL,
            second_dispatch TEXT NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            policy TEXT NOT NULL CHECK (policy IN ('combine', 'separate')),
            first_cue INTEGER NOT NULL,
            second_cue INTEGER NOT NULL,
            first_text TEXT NOT NULL,
            second_text TEXT NOT NULL,
            first_words TEXT NOT NULL,
            second_words TEXT NOT NULL,
            PRIMARY KEY (screening, join_id)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS playback_join_refs (
            screening TEXT NOT NULL,
            join_id TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('first', 'second')),
            sequence INTEGER NOT NULL,
            word_refs TEXT NOT NULL,
            PRIMARY KEY (screening, dispatch_id, listener),
            FOREIGN KEY (screening, join_id) REFERENCES playback_joins (screening, join_id)
        )
    ''')


def _join_from_row(row):
    return PlaybackJoin(
        screening=row['screening'],
        join_id=row['join_id'],
        first_dispatch=row['first_dispatch'],
        second_dispatch=row['second_dispatch'],
        listener=row['listener'],
        receiver=row['receiver'],
        policy=row['policy'],
        first_cue=row['first_cue'],
        second_cue=row['second_cue'],
        first_text=row['first_text'],
        second_text=row['second_text'],
        first_words=tuple(json.loads(row['first_words'])),
        second_words=tuple(json.loads(row['second_words'])),
    )


def get_join(db, screening, join_id):
    row = db.execute('''
        SELECT * FROM playback_joins WHERE screening = ? AND join_id = ?
    ''', (screening, join_id)).fetchone()
    return _join_from_row(row) if row is not None else None


def find_join_for_task(db, task):
    row = db.execute('''
        SELECT * FROM playback_joins
        WHERE screening = ? AND listener = ?
          AND (first_dispatch = ? OR second_dispatch = ?)
        LIMIT 1
    ''', (task.screening, task.listener, task.dispatch_id, task.dispatch_id)).fetchone()
    return _join_from_row(row) if row is not None else None


def join_summary(join):
    return {
        'screening': join.screening,
        'join_id': join.join_id,
        'first_dispatch': join.first_dispatch,
        'second_dispatch': join.second_dispatch,
        'listener': join.listener,
        'receiver': join.receiver,
        'policy': join.policy,
    }


def register_join(db, payload):
    """Persist a join at the headset. Idempotent for the same original number."""
    data = require_object(payload)
    screening = require_id(data.get('screening'), 'screening')
    join_id = require_id(data.get('join_id'), 'join_id')
    first_dispatch = require_id(data.get('first_dispatch'), 'first_dispatch')
    second_dispatch = require_id(data.get('second_dispatch'), 'second_dispatch')
    listener = require_id(data.get('listener'), 'listener')
    receiver = require_id(data.get('receiver'), 'receiver')
    policy = resolve_join_policy(data.get('policy'))
    first_cue = require_ordinal(data.get('first_cue'), 'first_cue')
    second_cue = require_ordinal(data.get('second_cue'), 'second_cue')
    first_text = require_text(data.get('first_text'), 'first_text')
    second_text = require_text(data.get('second_text'), 'second_text')
    first_words = parse_join_words(first_text)
    second_words = parse_join_words(second_text)
    if second_cue != first_cue + 1:
        raise BusinessError('join_not_adjacent', status=409)
    if first_words[-1] != second_words[0]:
        raise BusinessError('join_word_boundary', status=409)

    candidate = PlaybackJoin(
        screening, join_id, first_dispatch, second_dispatch, listener, receiver,
        policy, first_cue, second_cue, first_text, second_text,
        first_words, second_words,
    )
    with transaction(db):
        existing = get_join(db, screening, join_id)
        if existing is not None:
            if existing != candidate:
                raise BusinessError('join_conflict', status=409)
            return join_summary(existing)
        for cue in (first_cue, second_cue):
            played = db.execute('''
                SELECT 1 FROM playback_history
                WHERE screening = ? AND cue = ? AND listener = ? LIMIT 1
            ''', (screening, cue, listener)).fetchone()
            if played is not None:
                raise BusinessError(
                    'join_already_played', status=409,
                    details={'cue': cue, 'listener': listener},
                )
        db.execute('''
            INSERT INTO playback_joins (
                screening, join_id, first_dispatch, second_dispatch, listener,
                receiver, policy, first_cue, second_cue, first_text, second_text,
                first_words, second_words
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            screening, join_id, first_dispatch, second_dispatch, listener,
            receiver, policy, first_cue, second_cue, first_text, second_text,
            json.dumps(first_words, ensure_ascii=False),
            json.dumps(second_words, ensure_ascii=False),
        ))
    return join_summary(candidate)


def _insert_join_refs(db, join, role, dispatch_id, sequence, word_refs):
    db.execute('''
        INSERT INTO playback_join_refs (
            screening, join_id, dispatch_id, listener, role, sequence, word_refs
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        join.screening, join.join_id, dispatch_id, join.listener, role,
        sequence, json.dumps([list(ref) for ref in word_refs], ensure_ascii=False),
    ))


def _get_join_refs(db, screening, dispatch_id, listener):
    row = db.execute('''
        SELECT join_id, word_refs FROM playback_join_refs
        WHERE screening = ? AND dispatch_id = ? AND listener = ?
    ''', (screening, dispatch_id, listener)).fetchone()
    if row is None:
        return None
    return row['join_id'], normalize_word_refs(json.loads(row['word_refs']))


def build_task_receipt_dict(db, record, dispatch_id, listener):
    """Standard receipt fields plus the join ``join_id``/``dispatch_id``/``word_refs``."""
    payload = serialize_receipt(make_receipt(record))
    refs = _get_join_refs(db, record.screening, dispatch_id, listener)
    if refs is not None:
        join_id, word_refs = refs
        payload['join_id'] = join_id
        payload['dispatch_id'] = dispatch_id
        payload['word_refs'] = [list(ref) for ref in word_refs]
    return payload


def task_receipt_for_query(db, screening, dispatch_id, listener):
    """``GET /receipts/task`` payload, augmented for join tasks."""
    result = get_task_result(db, screening, dispatch_id, listener)
    if result is None:
        return None
    record = get_playback_by_sequence(db, screening, result.sequence)
    if record is None:
        return None
    return build_task_receipt_dict(db, record, dispatch_id, listener)


def _role_of(join, task):
    if task.dispatch_id == join.first_dispatch:
        return 'first', join.first_cue, join.first_text, join.first_words
    if task.dispatch_id == join.second_dispatch:
        return 'second', join.second_cue, join.second_text, join.second_words
    raise BusinessError('join_dispatch_mismatch', status=409)


def _assert_task_matches_role(task, join, role_cue, role_text):
    if task.cue != role_cue or task.text != role_text or task.receiver != join.receiver:
        # Same dispatch number with different parameters is the original 409 rule.
        raise BusinessError('task_conflict', status=409)


def perform_join_task(db, join, task):
    """Render one ``POST /tasks`` call that belongs to a registered join.

    The caller has already handled committed task results (redelivery never
    replays). Returns the augmented receipt dict for this task.
    """
    role, role_cue, role_text, role_words = _role_of(join, task)
    _assert_task_matches_role(task, join, role_cue, role_text)

    if join.policy == 'combine':
        return _perform_combine(db, join, task, role)
    return _perform_separate(db, join, task, role)


def _perform_combine(db, join, task, role):
    if role == 'second':
        # The later sentence arrives before the first sentence has sounded.
        raise JoinWaitingFirst(join, dispatch_id=task.dispatch_id)

    merged = combined_text(join.first_words, join.second_words)
    anchor = PlaybackTask(
        screening=join.screening,
        dispatch_id=join.first_dispatch,
        listener=join.listener,
        cue=join.first_cue,
        receiver=join.receiver,
        text=merged,
    )
    event = append_playback(db, anchor)
    sequence = event.sequence

    first_refs, second_refs = combine_word_refs(
        join.first_words, join.second_words, sequence,
    )
    # The arriving first task keeps its original (frozen) parameters in the
    # inbox binding; the history segment carries the actual merged speech.
    record_task_result(db, task, sequence)
    second_task = PlaybackTask(
        screening=join.screening,
        dispatch_id=join.second_dispatch,
        listener=join.listener,
        cue=join.second_cue,
        receiver=join.receiver,
        text=join.second_text,
    )
    # The first broadcast cashes both sentences: the second task's first
    # execution is queryable immediately even though its early POST got 202.
    record_task_result(db, second_task, sequence)
    _insert_join_refs(db, join, 'first', join.first_dispatch, sequence, first_refs)
    _insert_join_refs(db, join, 'second', join.second_dispatch, sequence, second_refs)
    return build_task_receipt_dict(db, event, join.first_dispatch, join.listener)


def _perform_separate(db, join, task, role):
    if role == 'first':
        event = append_playback(db, task)
        sequence = event.sequence
        first_refs = tuple((sequence, index + 1) for index in range(len(join.first_words)))
        record_task_result(db, task, sequence)
        _insert_join_refs(db, join, 'first', join.first_dispatch, sequence, first_refs)
        return build_task_receipt_dict(db, event, join.first_dispatch, join.listener)

    # Second sentence. It must wait for the first sentence's actual sound.
    first_bound = get_task_result(db, join.screening, join.first_dispatch, join.listener)
    first_ref_row = _get_join_refs(db, join.screening, join.first_dispatch, join.listener)
    if first_bound is None or first_ref_row is None:
        raise JoinWaitingFirst(join, dispatch_id=task.dispatch_id)
    first_sequence = first_bound.sequence

    # Immediacy is measured on THIS listener's fixed receiver only. Every row
    # in playback_history is an actual sound on some headset; other listeners
    # and other receivers never intervene for this join.
    last_row = db.execute('''
        SELECT sequence FROM playback_history
        WHERE screening = ? AND listener = ? AND receiver = ?
        ORDER BY sequence DESC LIMIT 1
    ''', (join.screening, join.listener, join.receiver)).fetchone()
    immediate = last_row is not None and last_row['sequence'] == first_sequence

    if immediate:
        tail_words = tuple(join.second_words[1:])
        tail_text = words_to_text(tail_words)
        spoken = PlaybackTask(
            screening=join.screening,
            dispatch_id=join.second_dispatch,
            listener=join.listener,
            cue=join.second_cue,
            receiver=join.receiver,
            text=tail_text,
        )
        event = append_playback(db, spoken)
        second_sequence = event.sequence
        refs = separate_immediate_refs(
            join.first_words, join.second_words, first_sequence, second_sequence,
        )
    else:
        # A same-headset sound intervened: speak the complete second sentence.
        event = append_playback(db, task)
        second_sequence = event.sequence
        refs = separate_full_refs(join.second_words, second_sequence)

    record_task_result(db, task, second_sequence)
    _insert_join_refs(db, join, 'second', join.second_dispatch, second_sequence, refs)
    return build_task_receipt_dict(db, event, join.second_dispatch, join.listener)
