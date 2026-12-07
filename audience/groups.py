from dataclasses import dataclass

from audience.eligibility import eligible_listeners
from audience.listeners import register_listeners
from audience.receivers import ReceiverAssignment, save_assignments, validate_assignments
from program.screenings import get_screening
from service_core import BusinessError, require_id, require_object, transaction


@dataclass(frozen=True)
class GroupMember:
    listener: str
    position: int


def ensure_group_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS audience_groups (
            screening TEXT NOT NULL REFERENCES screenings (screening),
            group_id TEXT NOT NULL,
            PRIMARY KEY (screening, group_id)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS group_members (
            screening TEXT NOT NULL,
            group_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (screening, group_id, listener),
            UNIQUE (screening, group_id, position),
            FOREIGN KEY (screening, group_id) REFERENCES audience_groups (screening, group_id),
            FOREIGN KEY (screening, listener) REFERENCES audience_listeners (screening, listener)
        )
    ''')


def _parse_members(members):
    if not isinstance(members, (list, tuple)):
        raise BusinessError('invalid_group_members')
    seen = set()
    assignments = []
    for value in members:
        member = require_object(value)
        listener = require_id(member.get('listener'), 'listener')
        receiver = require_id(member.get('receiver'), 'receiver')
        active = member.get('active', True)
        if type(active) is not bool:
            raise BusinessError('invalid_field', details='active')
        if listener in seen:
            raise BusinessError('duplicate_listener', status=409, details=listener)
        seen.add(listener)
        assignments.append(ReceiverAssignment(listener, receiver, active))
    return tuple(assignments)


def set_group(db, screening, group_id, members):
    require_id(group_id, 'group_id')
    assignments = _parse_members(members)
    with transaction(db):
        if get_screening(db, screening) is None:
            raise BusinessError('unknown_screening', status=404)
        validate_assignments(db, screening, assignments)
        register_listeners(db, screening, (entry.listener for entry in assignments))
        save_assignments(db, screening, assignments)
        db.execute('''
            INSERT INTO audience_groups (screening, group_id) VALUES (?, ?)
            ON CONFLICT (screening, group_id) DO NOTHING
        ''', (screening, group_id))
        db.execute('DELETE FROM group_members WHERE screening = ? AND group_id = ?', (screening, group_id))
        db.executemany('''
            INSERT INTO group_members (screening, group_id, listener, position)
            VALUES (?, ?, ?, ?)
        ''', (
            (screening, group_id, entry.listener, position)
            for position, entry in enumerate(assignments, start=1)
        ))
        return get_group_targets(db, screening, group_id)


def get_group_members(db, screening, group_id):
    require_id(screening, 'screening')
    require_id(group_id, 'group_id')
    rows = db.execute('''
        SELECT member.listener, member.position
        FROM audience_groups AS audience_group
        LEFT JOIN group_members AS member USING (screening, group_id)
        WHERE audience_group.screening = ? AND audience_group.group_id = ?
        ORDER BY member.position
    ''', (screening, group_id)).fetchall()
    if not rows:
        return None
    return tuple(GroupMember(**dict(row)) for row in rows if row['listener'] is not None)


def get_group_targets(db, screening, group_id):
    members = get_group_members(db, screening, group_id)
    return eligible_listeners(db, screening, members or ())
