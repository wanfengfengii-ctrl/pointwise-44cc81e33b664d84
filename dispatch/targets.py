from dataclasses import dataclass

from audience.groups import get_group_targets


@dataclass(frozen=True)
class OrderTarget:
    listener: str
    receiver: str


def ensure_target_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS order_targets (
            screening TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (screening, dispatch_id, listener),
            UNIQUE (screening, dispatch_id, position),
            FOREIGN KEY (screening, dispatch_id) REFERENCES dispatch_orders (screening, dispatch_id),
            FOREIGN KEY (screening, listener) REFERENCES audience_listeners (screening, listener)
        )
    ''')


def resolve_targets(db, screening, group_id):
    return tuple(
        OrderTarget(entry.listener, entry.receiver)
        for entry in get_group_targets(db, screening, group_id)
    )


def save_order_targets(db, screening, dispatch_id, targets):
    db.executemany('''
        INSERT INTO order_targets (screening, dispatch_id, listener, receiver, position)
        VALUES (?, ?, ?, ?, ?)
    ''', (
        (screening, dispatch_id, target.listener, target.receiver, position)
        for position, target in enumerate(targets, start=1)
    ))


def load_order_targets(db, screening, dispatch_id):
    rows = db.execute('''
        SELECT listener, receiver FROM order_targets
        WHERE screening = ? AND dispatch_id = ? ORDER BY position
    ''', (screening, dispatch_id))
    return tuple(OrderTarget(**dict(row)) for row in rows)
