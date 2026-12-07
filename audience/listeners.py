from dataclasses import dataclass


@dataclass(frozen=True)
class Listener:
    screening: str
    listener: str


def ensure_listener_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS audience_listeners (
            screening TEXT NOT NULL REFERENCES screenings (screening),
            listener TEXT NOT NULL,
            PRIMARY KEY (screening, listener)
        )
    ''')


def register_listeners(db, screening, listeners):
    db.executemany('''
        INSERT INTO audience_listeners (screening, listener) VALUES (?, ?)
        ON CONFLICT (screening, listener) DO NOTHING
    ''', ((screening, listener) for listener in listeners))


def get_listener(db, screening, listener):
    row = db.execute('''
        SELECT screening, listener FROM audience_listeners
        WHERE screening = ? AND listener = ?
    ''', (screening, listener)).fetchone()
    return Listener(**dict(row)) if row is not None else None
