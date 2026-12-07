from dataclasses import dataclass

from service_core import require_id


@dataclass(frozen=True)
class Screening:
    screening: str


def ensure_screening_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS screenings (
            screening TEXT PRIMARY KEY NOT NULL
        )
    ''')


def get_screening(db, screening):
    require_id(screening, 'screening')
    row = db.execute(
        'SELECT screening FROM screenings WHERE screening = ?', (screening,)
    ).fetchone()
    return Screening(row['screening']) if row is not None else None


def get_or_register_screening(db, screening):
    require_id(screening, 'screening')
    db.execute('''
        INSERT INTO screenings (screening) VALUES (?)
        ON CONFLICT (screening) DO NOTHING
    ''', (screening,))
    return get_screening(db, screening)
