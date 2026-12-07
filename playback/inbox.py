from dataclasses import dataclass

from service_core import require_id, require_object, require_ordinal, require_text


@dataclass(frozen=True)
class PlaybackTask:
    screening: str
    dispatch_id: str
    listener: str
    cue: int
    receiver: str
    text: str


@dataclass(frozen=True)
class TaskResult:
    task: PlaybackTask
    sequence: int


def ensure_inbox_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS playback_task_results (
            screening TEXT NOT NULL,
            dispatch_id TEXT NOT NULL,
            listener TEXT NOT NULL,
            cue INTEGER NOT NULL,
            receiver TEXT NOT NULL,
            text TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            PRIMARY KEY (screening, dispatch_id, listener),
            FOREIGN KEY (screening, sequence) REFERENCES playback_history (screening, sequence)
        )
    ''')


def parse_task(payload):
    data = require_object(payload)
    return PlaybackTask(
        screening=require_id(data.get('screening'), 'screening'),
        dispatch_id=require_id(data.get('dispatch_id'), 'dispatch_id'),
        listener=require_id(data.get('listener'), 'listener'),
        cue=require_ordinal(data.get('cue'), 'cue'),
        receiver=require_id(data.get('receiver'), 'receiver'),
        text=require_text(data.get('text'), 'text'),
    )


def get_task_result(db, screening, dispatch_id, listener):
    row = db.execute('''
        SELECT cue, receiver, text, sequence FROM playback_task_results
        WHERE screening = ? AND dispatch_id = ? AND listener = ?
    ''', (screening, dispatch_id, listener)).fetchone()
    if row is None:
        return None
    task = PlaybackTask(screening, dispatch_id, listener, row['cue'], row['receiver'], row['text'])
    return TaskResult(task, row['sequence'])


def record_task_result(db, task, sequence):
    db.execute('''
        INSERT INTO playback_task_results (screening, dispatch_id, listener, cue, receiver, text, sequence)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (task.screening, task.dispatch_id, task.listener, task.cue, task.receiver, task.text, sequence))
