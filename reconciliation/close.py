from program.screenings import get_screening
from reconciliation.archive import get_screening_book, save_book
from reconciliation.coverage import screening_pending
from reconciliation.intake import list_verified_playbacks
from reconciliation.join import build_book_join_entries
from service_core import BusinessError, transaction


def close_screening(db, screening):
    with transaction(db):
        if get_screening(db, screening) is None:
            raise BusinessError('unknown_screening', status=404)
        book = get_screening_book(db, screening)
        if book is not None:
            return book
        pending = screening_pending(db, screening)
        if pending:
            raise BusinessError('pending_listeners', status=409, details=pending)
        records = list_verified_playbacks(db, screening)
        joins = build_book_join_entries(db, screening)
        return save_book(db, screening, records, joins)
