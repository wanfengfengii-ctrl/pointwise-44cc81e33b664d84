from dataclasses import dataclass


@dataclass(frozen=True)
class PlaybackRecord:
    screening: str
    sequence: int
    cue: int
    listener: str
    receiver: str
    text: str
    first_dispatch: str


def ensure_history_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS playback_history (
            screening TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            cue INTEGER NOT NULL,
            listener TEXT NOT NULL,
            receiver TEXT NOT NULL,
            text TEXT NOT NULL,
            first_dispatch TEXT NOT NULL,
            PRIMARY KEY (screening, sequence),
            UNIQUE (screening, cue, listener)
        )
    ''')


def find_playback(db, screening, cue, listener):
    row = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM playback_history WHERE screening = ? AND cue = ? AND listener = ?
    ''', (screening, cue, listener)).fetchone()
    return PlaybackRecord(**dict(row)) if row is not None else None


def append_playback(db, task):
    row = db.execute('''
        SELECT COALESCE(MAX(sequence), 0) AS last FROM playback_history WHERE screening = ?
    ''', (task.screening,)).fetchone()
    event = PlaybackRecord(
        task.screening, row['last'] + 1, task.cue, task.listener,
        task.receiver, task.text, task.dispatch_id,
    )
    db.execute('''
        INSERT INTO playback_history (screening, sequence, cue, listener, receiver, text, first_dispatch)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (event.screening, event.sequence, event.cue, event.listener, event.receiver, event.text, event.first_dispatch))
    return event


def get_playback_by_sequence(db, screening, sequence):
    row = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM playback_history WHERE screening = ? AND sequence = ?
    ''', (screening, sequence)).fetchone()
    return PlaybackRecord(**dict(row)) if row is not None else None


def list_playbacks(db, screening):
    rows = db.execute('''
        SELECT screening, sequence, cue, listener, receiver, text, first_dispatch
        FROM playback_history WHERE screening = ? ORDER BY sequence
    ''', (screening,))
    return tuple(PlaybackRecord(**dict(row)) for row in rows)
