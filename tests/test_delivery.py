from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from dispatch.http_client import TransportUnknown
from reconciliation.intake import list_verified_playbacks
from tests.support import VenueTestCase, members


class DeliverTests(VenueTestCase):
    def test_single_group(self):
        self.prepare()
        order = self.desk.submit('S', 1, 'A', 'alpha')
        self.assertEqual(order.pending, ('1', '2'))
        receipts = self.desk.resume('S', 'A')
        self.assertEqual([(row['listener'], row['sequence']) for row in receipts], [('1', 1), ('2', 2)])
        self.assertTrue(self.desk.get_order('S', 'A').complete)
        self.assertEqual(self.desk.resume('S', 'A'), ())
        self.desk.set_group('S', 'overflow', members('3'))
        self.desk.submit('S', 1, 'C', 'overflow')
        self.desk.deliver('S', 'C', '3')
        self.assertTrue(self.desk.get_order('S', 'C').complete)
        self.assertEqual([(row.listener, row.first_dispatch) for row in self.history()], [('1', 'A'), ('2', 'A'), ('3', 'C')])

    def test_order_replay(self):
        self.prepare()
        accepted = self.desk.submit('S', 1, 'A', 'alpha')
        self.desk.set_group('S', 'alpha', [
            {'listener': '1', 'receiver': 'R9'}, {'listener': '3', 'receiver': 'R3'},
        ])
        self.assertEqual(self.desk.submit('S', 1, 'A', 'alpha'), accepted)
        self.business_error('dispatch_conflict', self.desk.submit, 'S', 1, 'A', 'beta')
        self.business_error('dispatch_conflict', self.desk.submit, 'S', 2, 'A', 'alpha')
        self.assertEqual([(task.listener, task.receiver) for task in self.desk.list_tasks('S', 'A')], [('1', 'R1'), ('2', 'R2')])
        self.assertEqual(self.desk.deliver('S', 'A', '1')['receiver'], 'R1')
        replay = self.desk.submit('S', 1, 'A', 'alpha')
        self.assertEqual(replay.targets, accepted.targets)
        self.assertEqual(replay.pending, ('2',))
        new_order = self.desk.submit('S', 1, 'B', 'alpha')
        self.assertEqual([(target.listener, target.receiver) for target in new_order.targets], [('1', 'R9'), ('3', 'R3')])

    def test_rejected_order_leaves_original_number_available(self):
        self.prepare()
        self.business_error('unknown_cue', self.desk.submit, 'S', 99, 'A', 'alpha')
        self.desk.set_group('S', 'empty', [])
        self.assertEqual(self.desk.group_members('S', 'empty'), ())
        self.business_error('empty_targets', self.desk.submit, 'S', 1, 'A', 'empty')
        self.desk.set_group('S', 'inactive', [{'listener': '4', 'receiver': 'R4', 'active': False}])
        self.business_error('empty_targets', self.desk.submit, 'S', 1, 'A', 'inactive')
        self.business_error('unknown_dispatch', self.desk.get_order, 'S', 'A')
        self.assertEqual(self.desk.list_tasks('S', 'A'), ())
        self.assertEqual(self.desk.submit('S', 1, 'A', 'alpha').pending, ('1', '2'))

    def test_sealed_replay(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        self.desk.resume('S', 'A')
        self.desk.close_screening('S')
        self.reopen()
        self.assertTrue(self.desk.submit('S', 1, 'A', 'alpha').complete)
        self.business_error('dispatch_conflict', self.desk.submit, 'S', 2, 'A', 'alpha')
        self.business_error('screening_closed', self.desk.submit, 'S', 1, 'B', 'alpha')
        self.assertEqual(self.desk.list_tasks('S', 'B'), ())

    def test_partial_overlap(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        self.relay.next_post = 'after'
        with self.assertRaises(TransportUnknown):
            self.desk.deliver('S', 'A', '1')
        self.assertEqual(self.desk.get_order('S', 'A').pending, ('1', '2'))
        self.assertEqual([(row.listener, row.first_dispatch) for row in self.history()], [('1', 'A')])
        self.desk.submit('S', 1, 'B', 'beta')
        one = self.desk.deliver('S', 'B', '1', reconcile=False)
        two = self.desk.deliver('S', 'B', '2', reconcile=False)
        three = self.desk.deliver('S', 'B', '3', reconcile=False)
        self.assertEqual((one['sequence'], one['first_dispatch']), (1, 'A'))
        self.assertEqual(one, self.desk.recover('S', 'A', '1', reconcile=False))
        self.assertEqual((two['sequence'], two['first_dispatch']), (2, 'B'))
        self.assertEqual((three['sequence'], three['first_dispatch']), (3, 'B'))
        for receipt in (one, three):
            self.desk.accept_receipt('S', receipt)
        alpha = self.desk.get_order('S', 'A')
        beta = self.desk.get_order('S', 'B')
        self.assertEqual(alpha.pending, ('2',))
        self.assertEqual(beta.pending, ('2',))
        self.assertEqual([(row.listener, row.sequence) for row in alpha.verified], [('1', 1)])
        self.assertEqual([(row.listener, row.sequence) for row in beta.verified], [('1', 1), ('3', 3)])
        blocked = self.business_error('pending_listeners', self.desk.close_screening, 'S')
        self.assertEqual(blocked.details, {'A': ('2',), 'B': ('2',)})
        self.business_error('unknown_book', self.desk.get_book, 'book-S')
        verified_two = self.desk.accept_receipt('S', two)
        self.assertEqual(self.desk.accept_receipt('S', two), verified_two)
        for dispatch_id in ('A', 'B'):
            coverage = self.desk.get_order('S', dispatch_id)
            self.assertTrue(coverage.complete)
            self.assertEqual(coverage.verified[1], verified_two)
        expected = [('1', 1, 'A'), ('2', 2, 'B'), ('3', 3, 'B')]
        self.assertEqual([(row.listener, row.sequence, row.first_dispatch) for row in self.history()], expected)
        book = self.desk.close_screening('S')
        self.assertEqual([(row.listener, row.sequence, row.first_dispatch) for row in book.records], expected)

    def test_commit_order(self):
        for first, second in (('A', 'B'), ('B', 'A')):
            with self.subTest(first=first):
                screening = 'first-' + first
                self.prepare(screening)
                self.desk.submit(screening, 1, 'A', 'alpha')
                self.desk.deliver(screening, 'A', '1', reconcile=False)
                self.desk.submit(screening, 1, 'B', 'beta')
                winner = self.desk.deliver(screening, first, '2', reconcile=False)
                self.reopen()
                late = self.desk.deliver(screening, second, '2', reconcile=False)
                self.assertEqual(late, winner)
                self.assertEqual((winner['sequence'], winner['first_dispatch']), (2, first))
                self.desk.recover(screening, 'A', '1')
                self.desk.recover(screening, second, '2')
                self.desk.deliver(screening, 'B', '3')
                for dispatch_id in ('A', 'B'):
                    coverage = self.desk.get_order(screening, dispatch_id)
                    self.assertTrue(coverage.complete)
                    self.assertEqual(coverage.verified[1].first_dispatch, first)
                self.assertEqual([row.listener for row in self.history(screening)], ['1', '2', '3'])
                book = self.desk.close_screening(screening)
                self.reopen()
                self.assertEqual(self.desk.get_book(book.book_id), book)

    def test_competing_http_requests(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        self.desk.submit('S', 1, 'B', 'beta')
        tasks = [self.desk.list_tasks('S', dispatch_id)[0] for dispatch_id in ('A', 'B')]
        barrier = Barrier(2, timeout=3)

        def send(task):
            barrier.wait()
            return self.direct.send_task(task.payload())

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(send, tasks)
        self.assertEqual(first, second)
        self.assertIn(first['first_dispatch'], ('A', 'B'))
        self.assertEqual([(row.listener, row.sequence) for row in self.history()], [('1', 1)])
        self.assertEqual(self.direct.fetch_task_receipt('S', 'A', '1'), first)
        self.assertEqual(self.direct.fetch_task_receipt('S', 'B', '1'), first)

    def test_retry_after_reopen(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        for listener, mode in (('1', 'before'), ('2', 'after')):
            self.relay.next_post = mode
            with self.assertRaises(TransportUnknown):
                self.desk.deliver('S', 'A', listener)
        self.assertEqual([task.state for task in self.desk.list_tasks('S', 'A')], ['unknown', 'unknown'])
        self.assertEqual([row.listener for row in self.history()], ['2'])
        self.reopen()
        self.assertIsNone(self.desk.recover('S', 'A', '1', reconcile=False))
        old = self.desk.recover('S', 'A', '2', reconcile=False)
        self.assertEqual((old['sequence'], old['first_dispatch']), (1, 'A'))
        self.assertEqual(self.desk.get_order('S', 'A').pending, ('1', '2'))
        receipts = self.desk.resume('S', 'A')
        self.assertEqual([(row['listener'], row['sequence']) for row in receipts], [('1', 2), ('2', 1)])
        self.assertEqual(receipts[1], old)
        self.assertEqual([row.listener for row in self.history()], ['2', '1'])
        self.assertEqual([(task.state, task.attempts) for task in self.desk.list_tasks('S', 'A')], [('confirmed', 2), ('confirmed', 1)])
        self.assertTrue(self.desk.get_order('S', 'A').complete)

    def test_task_parameter_conflict(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        task = self.desk.list_tasks('S', 'A')[0].payload()
        self.business_error('invalid_field', self.direct.send_task, dict(task, cue=True))
        self.assertEqual(self.history(), ())
        original = self.direct.send_task(task)
        self.business_error('task_conflict', self.direct.send_task, dict(task, receiver='R9'))
        self.assertEqual(self.direct.fetch_task_receipt('S', 'A', '1'), original)
        self.assertEqual(len(self.history()), 1)

    def test_wrong_screening_receipt(self):
        for screening in ('S', 'T'):
            self.prepare(screening)
            self.desk.submit(screening, 1, 'A', 'alpha')
        foreign = self.desk.deliver('T', 'A', '1')
        self.business_error('wrong_screening', self.desk.accept_receipt, 'S', foreign)
        self.assertEqual(self.desk.get_order('S', 'A').pending, ('1', '2'))
        self.assertEqual(list_verified_playbacks(self.desk.db, 'S'), ())
        self.assertEqual(self.desk.get_order('T', 'A').pending, ('2',))
        self.assertEqual(self.history('S'), ())

    def test_unknown_cue_receipt(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        task = self.desk.list_tasks('S', 'A')[0].payload()
        receipt = self.direct.send_task(dict(task, cue=99))
        self.business_error('unknown_cue', self.desk.accept_receipt, 'S', receipt)
        self.assertEqual(self.desk.get_order('S', 'A').pending, ('1', '2'))
        self.assertEqual(list_verified_playbacks(self.desk.db, 'S'), ())

    def test_conflicting_fact(self):
        self.prepare()
        self.desk.submit('S', 1, 'A', 'alpha')
        self.desk.submit('S', 1, 'B', 'beta')
        receipt = self.desk.deliver('S', 'A', '1')
        original = self.desk.get_order('S', 'A')
        self.business_error('unverified_receipt', self.desk.accept_receipt, 'S', dict(receipt, first_dispatch='B'))
        self.business_error('unverified_receipt', self.desk.accept_receipt, 'S', dict(receipt, sequence=99))
        self.assertEqual(self.desk.get_order('S', 'A'), original)
        self.assertEqual(len(list_verified_playbacks(self.desk.db, 'S')), 1)

    def test_same_words_two_cues(self):
        self.prepare()
        self.desk.set_group('S', 'single', members('1'))
        for cue, dispatch_id in ((1, 'A'), (3, 'B')):
            self.desk.submit('S', cue, dispatch_id, 'single')
            self.assertEqual(self.desk.deliver('S', dispatch_id, '1')['text'], 'Zulu')
        self.assertEqual([(row.cue, row.sequence) for row in self.history()], [(1, 1), (3, 2)])
        self.assertEqual([row.first_dispatch for row in self.desk.close_screening('S').records], ['A', 'B'])
