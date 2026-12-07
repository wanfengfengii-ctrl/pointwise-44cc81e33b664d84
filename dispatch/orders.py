from dataclasses import dataclass

from dispatch.delivery import stage_order_tasks
from dispatch.targets import resolve_targets, save_order_targets
from program.freeze import get_frozen_cue
from service_core import BusinessError, require_id, require_ordinal, transaction


@dataclass(frozen=True)
class DispatchOrder:
    screening: str
    dispatch_id: str
    cue: int
    group_id: str


def ensure_order_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS dispatch_orders (
            screening TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            cue INTEGER NOT NULL,
            group_id TEXT NOT NULL,
            PRIMARY KEY (screening, dispatch_id),
            FOREIGN KEY (screening, cue) REFERENCES frozen_cues (screening, cue),
            FOREIGN KEY (screening, group_id) REFERENCES audience_groups (screening, group_id)
        )
    ''')


def get_accepted_order(db, screening, dispatch_id):
    row = db.execute('''
        SELECT screening, dispatch_id, cue, group_id FROM dispatch_orders
        WHERE screening = ? AND dispatch_id = ?
    ''', (screening, dispatch_id)).fetchone()
    return DispatchOrder(**dict(row)) if row is not None else None


def list_accepted_orders(db, screening):
    rows = db.execute('''
        SELECT screening, dispatch_id, cue, group_id FROM dispatch_orders
        WHERE screening = ? ORDER BY rowid
    ''', (screening,))
    return tuple(DispatchOrder(**dict(row)) for row in rows)


def dispatch_order(db, screening, cue, dispatch_id, group_id, *, is_closed, read_order):
    require_id(screening, 'screening')
    require_id(dispatch_id, 'dispatch_id')
    require_id(group_id, 'group_id')
    require_ordinal(cue, 'cue')
    with transaction(db):
        existing = get_accepted_order(db, screening, dispatch_id)
        if existing is not None:
            if (existing.cue, existing.group_id) != (cue, group_id):
                raise BusinessError('dispatch_conflict', status=409)
            return read_order(db, screening, dispatch_id)
        if is_closed(db, screening):
            raise BusinessError('screening_closed', status=409)
        get_frozen_cue(db, screening, cue)
        targets = resolve_targets(db, screening, group_id)
        if not targets:
            raise BusinessError('empty_targets', status=409)
        db.execute('''
            INSERT INTO dispatch_orders (screening, dispatch_id, cue, group_id)
            VALUES (?, ?, ?, ?)
        ''', (screening, dispatch_id, cue, group_id))
        save_order_targets(db, screening, dispatch_id, targets)
        stage_order_tasks(db, screening, dispatch_id, targets)
        return read_order(db, screening, dispatch_id)
