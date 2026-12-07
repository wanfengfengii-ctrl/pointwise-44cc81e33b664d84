from dataclasses import dataclass
import json

from playback.receipts import serialize_receipt
from reconciliation.evidence import VerifiedPlayback
from service_core import BusinessError, require_id


class JoinBookEntry(dict):
    """The citations of one registered join attached to a sealed book.

    A mapping view that also allows attribute access (``entry.word_refs``), so
    both ``entry['word_refs']`` and ``entry.word_refs`` style reads work and
    the entry compares equal to a plain result dictionary.
    """

    def __init__(self, *, join_id, screening, listener, receiver, policy,
                 first_dispatch, second_dispatch, word_refs=None):
        super().__init__(
            join_id=join_id,
            screening=screening,
            listener=listener,
            receiver=receiver,
            policy=policy,
            first_dispatch=first_dispatch,
            second_dispatch=second_dispatch,
            word_refs=word_refs or {},
        )

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def to_dict(self):
        return {
            'join_id': self['join_id'],
            'screening': self['screening'],
            'listener': self['listener'],
            'receiver': self['receiver'],
            'policy': self['policy'],
            'first_dispatch': self['first_dispatch'],
            'second_dispatch': self['second_dispatch'],
            'word_refs': {
                dispatch_id: [list(ref) for ref in refs]
                for dispatch_id, refs in self['word_refs'].items()
            },
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            join_id=data['join_id'],
            screening=data['screening'],
            listener=data['listener'],
            receiver=data['receiver'],
            policy=data['policy'],
            first_dispatch=data['first_dispatch'],
            second_dispatch=data['second_dispatch'],
            word_refs={
                dispatch_id: [list(ref) for ref in refs]
                for dispatch_id, refs in data.get('word_refs', {}).items()
            },
        )


@dataclass(frozen=True)
class ScreeningBook:
    book_id: str
    screening: str
    records: tuple[VerifiedPlayback, ...]
    joins: tuple[JoinBookEntry, ...] = ()

    def __getitem__(self, key):
        if key == 'records':
            return self.records
        if key == 'joins':
            return self.joins
        try:
            return getattr(self, key)
        except AttributeError as exc:
            raise KeyError(key) from exc


def ensure_book_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS screening_books (
            book_id TEXT PRIMARY KEY NOT NULL,
            screening TEXT NOT NULL UNIQUE REFERENCES screenings (screening),
            records TEXT NOT NULL
        )
    ''')


def save_book(db, screening, records, joins=()):
    records = tuple(sorted(records, key=lambda fact: fact.sequence))
    joins = tuple(joins)
    book_id = 'book-' + screening
    if joins:
        content = json.dumps({
            'format': 'qinghe-join-book-v2',
            'records': [serialize_receipt(fact) for fact in records],
            'joins': [entry.to_dict() for entry in joins],
        }, ensure_ascii=False)
    else:
        # Ordinary screenings keep the original on-disk book format exactly.
        content = json.dumps([serialize_receipt(fact) for fact in records], ensure_ascii=False)
    db.execute('''
        INSERT INTO screening_books (book_id, screening, records) VALUES (?, ?, ?)
    ''', (book_id, screening, content))
    return ScreeningBook(book_id, screening, records, joins)


def _read_book(row):
    payload = json.loads(row['records'])
    if isinstance(payload, dict):
        records = tuple(VerifiedPlayback.from_payload(entry) for entry in payload.get('records', ()))
        joins = tuple(JoinBookEntry.from_dict(entry) for entry in payload.get('joins', ()))
    else:
        # Old books are a bare list of receipts and read in the original shape.
        records = tuple(VerifiedPlayback.from_payload(entry) for entry in payload)
        joins = ()
    return ScreeningBook(row['book_id'], row['screening'], records, joins)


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
