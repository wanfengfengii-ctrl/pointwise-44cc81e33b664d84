from dataclasses import dataclass

from dispatch.http_client import TransportUnknown
from service_core import BusinessError, transaction


@dataclass(frozen=True)
class DeliveryTask:
    screening: str
    dispatch_id: str
    listener: str
    cue: int
    receiver: str
    text: str
    state: str
    attempts: int

    def payload(self):
        return {
            'screening': self.screening,
            'dispatch_id': self.dispatch_id,
            'listener': self.listener,
            'cue': self.cue,
            'receiver': self.receiver,
            'text': self.text,
        }


def ensure_delivery_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS delivery_tasks (
            screening TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'unknown', 'returned', 'rejected', 'confirmed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (screening, dispatch_id, listener),
            FOREIGN KEY (screening, dispatch_id, listener)
                REFERENCES order_targets (screening, dispatch_id, listener)
        )
    ''')


def stage_order_tasks(db, screening, dispatch_id, targets):
    db.executemany('''
        INSERT INTO delivery_tasks (screening, dispatch_id, listener) VALUES (?, ?, ?)
    ''', ((screening, dispatch_id, target.listener) for target in targets))


def list_delivery_tasks(db, screening, dispatch_id):
    rows = db.execute('''
        SELECT task.screening, task.dispatch_id, task.listener, dispatch.cue,
               target.receiver, cue.text, task.state, task.attempts
        FROM delivery_tasks AS task
        JOIN order_targets AS target USING (screening, dispatch_id, listener)
        JOIN dispatch_orders AS dispatch
             ON dispatch.screening = task.screening AND dispatch.dispatch_id = task.dispatch_id
        JOIN frozen_cues AS cue ON cue.screening = dispatch.screening AND cue.cue = dispatch.cue
        WHERE task.screening = ? AND task.dispatch_id = ?
        ORDER BY target.position
    ''', (screening, dispatch_id))
    return tuple(DeliveryTask(**dict(row)) for row in rows)


def get_delivery_task(db, screening, dispatch_id, listener):
    for task in list_delivery_tasks(db, screening, dispatch_id):
        if task.listener == listener:
            return task
    raise BusinessError('unknown_task', status=404)


def _record_state(db, task, state):
    with transaction(db):
        db.execute('''
            UPDATE delivery_tasks SET state = ?
            WHERE screening = ? AND dispatch_id = ? AND listener = ?
              AND state != 'confirmed'
              AND (state != 'returned' OR ? = 'confirmed')
        ''', (state, task.screening, task.dispatch_id, task.listener, state))


def confirm_delivery(db, task):
    _record_state(db, task, 'confirmed')


def deliver_task(db, client, task):
    with transaction(db):
        db.execute('''
            UPDATE delivery_tasks SET attempts = attempts + 1
            WHERE screening = ? AND dispatch_id = ? AND listener = ?
        ''', (task.screening, task.dispatch_id, task.listener))
    try:
        receipt = client.send_task(task.payload())
    except TransportUnknown:
        _record_state(db, task, 'unknown')
        raise
    except BusinessError:
        _record_state(db, task, 'rejected')
        raise
    _record_state(db, task, 'returned')
    return receipt
