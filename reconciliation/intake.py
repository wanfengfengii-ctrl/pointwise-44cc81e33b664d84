from reconciliation.evidence import VerifiedPlayback, verify_receipt
from reconciliation.join import accept_join_receipt, find_join_for_dispatch
from service_core import BusinessError, require_object, transaction


def ensure_receipt_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS verified_playbacks (
            screening TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            cue INTEGER NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            text TEXT NOT NULL,
            first_dispatch TEXT NOT NULL,
            PRIMARY KEY (screening, sequence),
            UNIQUE (screening, cue, listener),
            FOREIGN KEY (screening, cue) REFERENCES frozen_cues (screening, cue),
            FOREIGN KEY (screening, first_dispatch, listener)
                REFERENCES order_targets (screening, dispatch_id, listener)
        )
    ''')


def _is_join_receipt(db, screening, payload):
    if not isinstance(payload, dict):
        return False
    if 'word_refs' in payload or 'join_id' in payload:
        return True
    dispatch_id = payload.get('dispatch_id')
    listener = payload.get('listener')
    if not isinstance(dispatch_id, str) or not isinstance(listener, str):
        return False
    return find_join_for_dispatch(db, screening, dispatch_id, listener) is not None


def accept_receipt(db, client, screening, payload):
    if _is_join_receipt(db, screening, payload):
        return accept_join_receipt(db, client, screening, payload)

    fact = verify_receipt(db, client, screening, payload)
    # Provenance is immutable. The remote read can finish before taking the venue write lock.
    with transaction(db):
        rows = db.execute('''
            SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
            FROM verified_playbacks
            WHERE screening = ? AND (sequence = ? OR (cue = ? AND listener = ?))
        ''', (screening, fact.sequence, fact.cue, fact.listener)).fetchall()
        if rows:
            if len(rows) == 1 and VerifiedPlayback(**dict(rows[0])) == fact:
                return fact
            raise BusinessError('receipt_conflict', status=409)
        db.execute('''
            INSERT INTO verified_playbacks (screening, sequence, cue, listener, receiver, text, first_dispatch)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (fact.screening, fact.sequence, fact.cue, fact.listener, fact.receiver, fact.text, fact.first_dispatch))
        return fact


def list_verified_playbacks(db, screening):
    rows = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM verified_playbacks WHERE screening = ? ORDER BY sequence
    ''', (screening,))
    return tuple(VerifiedPlayback(**dict(row)) for row in rows)
