from dataclasses import dataclass

from service_core import BusinessError


@dataclass(frozen=True)
class ReceiverAssignment:
    listener: str
    receiver: str
    active: bool


def ensure_receiver_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS receiver_assignments (
            screening TEXT NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            active INTEGER NOT NULL CHECK (active IN (0, 1)),
            PRIMARY KEY (screening, listener),
            UNIQUE (screening, receiver),
            FOREIGN KEY (screening, listener) REFERENCES audience_listeners (screening, listener)
        )
    ''')


def validate_assignments(db, screening, assignments):
    rows = db.execute('''
        SELECT listener, receiver FROM receiver_assignments WHERE screening = ?
    ''', (screening,))
    proposed = {row['listener']: row['receiver'] for row in rows}
    proposed.update((entry.listener, entry.receiver) for entry in assignments)
    owners = {}
    for listener, receiver in proposed.items():
        if receiver in owners:
            raise BusinessError('receiver_conflict', status=409, details=receiver)
        owners[receiver] = listener


def save_assignments(db, screening, assignments):
    # Remove involved bindings together so a valid exchange can be applied atomically.
    db.executemany('''
        DELETE FROM receiver_assignments WHERE screening = ? AND listener = ?
    ''', ((screening, entry.listener) for entry in assignments))
    db.executemany('''
        INSERT INTO receiver_assignments (screening, listener, receiver, active)
        VALUES (?, ?, ?, ?)
    ''', ((screening, entry.listener, entry.receiver, entry.active) for entry in assignments))


def get_assignment(db, screening, listener):
    row = db.execute('''
        SELECT listener, receiver, active FROM receiver_assignments
        WHERE screening = ? AND listener = ?
    ''', (screening, listener)).fetchone()
    if row is None:
        return None
    return ReceiverAssignment(row['listener'], row['receiver'], bool(row['active']))
