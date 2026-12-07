from dataclasses import dataclass
import json

from playback.receipts import serialize_receipt
from reconciliation.evidence import VerifiedPlayback
from service_core import BusinessError, require_id


@dataclass(frozen=True)
class ScreeningBook:
    book_id: str
    screening: str
    records: tuple[VerifiedPlayback, ...]


def ensure_book_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS screening_books (
            book_id TEXT PRIMARY KEY NOT NULL,
            screening TEXT NOT NULL UNIQUE REFERENCES screenings (screening),
            records TEXT NOT NULL
        )
    ''')


def save_book(db, screening, records):
    records = tuple(sorted(records, key=lambda fact: fact.sequence))
    book_id = 'book-' + screening
    content = json.dumps([serialize_receipt(fact) for fact in records], ensure_ascii=False)
    db.execute('''
        INSERT INTO screening_books (book_id, screening, records) VALUES (?, ?, ?)
    ''', (book_id, screening, content))
    return ScreeningBook(book_id, screening, records)


def _read_book(row):
    records = tuple(VerifiedPlayback.from_payload(entry) for entry in json.loads(row['records']))
    return ScreeningBook(row['book_id'], row['screening'], records)


def get_book(db, book_id):
    require_id(book_id, 'book_id')
    row = db.execute('''
        SELECT book_id, screening, records FROM screening_books WHERE book_id = ?
    ''', (book_id,)).fetchone()
    if row is None:
        raise BusinessError('unknown_book', status=404)
    return _read_book(row)


def get_screening_book(db, screening):
    row = db.execute('''
        SELECT book_id, screening, records FROM screening_books WHERE screening = ?
    ''', (screening,)).fetchone()
    return _read_book(row) if row is not None else None
