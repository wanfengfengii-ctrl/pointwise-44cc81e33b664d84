from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from reconciliation.desk import VenueDesk
from service_core import BusinessError
from tests.support import VenueTestCase, members


class ClosingTests(VenueTestCase):
    def test_missing_then_reopen(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        self.desk.deliver('S', 'A', '1')
        rejected = self.business_error('pending_listeners', self.desk.close_screening, 'S')
        self.assertEqual(rejected.details, {'A': ('2',)})
        self.business_error('unknown_book', self.desk.get_book, 'book-S')
        self.reopen()
        self.desk.resume('S', 'A')
        book = self.desk.close_screening('S')
        self.assertEqual(book.book_id, 'book-S')
        self.assertEqual([(row.listener, row.sequence, row.first_dispatch) for row in book.records], [('1', 1, 'A'), ('2', 2, 'A')])
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id), book)
        self.assertEqual(self.desk.close_screening('S'), book)

    def test_all_orders_and_play_sequence(self):
        self.prepare()
        self.desk.set_group('S', 'one', members('1'))
        self.desk.set_group('S', 'two', members('2'))
        self.desk.submit('S', 1, 'earlier', 'one')
        self.desk.submit('S', 1, 'later', 'two')
        first = self.desk.deliver('S', 'earlier', '1', reconcile=False)
        second = self.desk.deliver('S', 'later', '2')
        self.assertEqual((first['sequence'], second['sequence']), (1, 2))
        self.assertTrue(self.desk.get_order('S', 'later').complete)
        rejected = self.business_error('pending_listeners', self.desk.close_screening, 'S')
        self.assertEqual(rejected.details, {'earlier': ('1',)})
        self.business_error('unknown_book', self.desk.get_book, 'book-S')
        self.desk.accept_receipt('S', first)
        book = self.desk.close_screening('S')
        self.assertEqual([(row.sequence, row.first_dispatch) for row in book.records], [(1, 'earlier'), (2, 'later')])
        self.reopen()
        self.assertEqual(self.desk.get_book('book-S').records, book.records)

    def test_empty_screening_book(self):
        self.prepare()
        self.business_error('unknown_screening', self.desk.close_screening, 'missing')
        book = self.desk.close_screening('S')
        self.assertEqual(book.records, ())
        self.assertEqual(self.desk.get_book(book.book_id), book)

    def test_close_and_new_order_serialize(self):
        self.prepare()
        barrier = Barrier(2, timeout=3)

        def run(operation):
            with VenueDesk(self.venue_db, self.direct) as desk:
                barrier.wait()
                try:
                    return operation(desk)
                except BusinessError as error:
                    return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            closing = pool.submit(run, lambda desk: desk.close_screening('S'))
            submitting = pool.submit(run, lambda desk: desk.submit('S', 1, 'A', 'alpha'))
            close_result = closing.result()
            submit_result = submitting.result()
        if submit_result == 'screening_closed':
            self.assertEqual(close_result.records, ())
            self.assertEqual(self.desk.list_tasks('S', 'A'), ())
        else:
            self.assertEqual(close_result, 'pending_listeners')
            self.assertEqual(submit_result.pending, ('1', '2'))
            self.business_error('unknown_book', self.desk.get_book, 'book-S')
