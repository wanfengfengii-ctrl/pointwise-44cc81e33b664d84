"""End-to-end coverage for the headset sentence-joining feature (JOIN.md).

These tests reuse ``join_fixture.JoinFixture.prepare_case`` (A=任次1「沿 蓝线」,
B=任次2「蓝线 前行」, C=任次3「暂候」) and the loopback relay/direct harness from
``tests.support``.
"""

import copy
import json
import os
from pathlib import Path
from unittest.mock import patch

from dispatch.http_client import TransportUnknown
from join_common import resolve_join_policy
from join_fixture import JoinFixture
from reconciliation.archive import JoinBookEntry
from service_core import BusinessError
from tests.support import members


class JoinContractTests(JoinFixture):
    # ------------------------------------------------------------------ #
    # Result shape and policy
    # ------------------------------------------------------------------ #

    def test_submit_result_contract(self):
        self.prepare_case()
        result = self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.assertEqual(
            set(result.keys()),
            {'screening', 'join_id', 'first_dispatch', 'second_dispatch',
             'listener', 'receiver', 'policy'},
        )
        self.assertEqual(result['screening'], 'S')
        self.assertEqual(result['join_id'], 'J')
        self.assertEqual(result['first_dispatch'], 'A')
        self.assertEqual(result['second_dispatch'], 'B')
        self.assertEqual(result['listener'], 'L')
        self.assertEqual(result['receiver'], 'RL')
        self.assertEqual(result['policy'], 'combine')
        # Attribute access works as well.
        self.assertEqual(result.policy, 'combine')
        self.assertEqual(self.desk.get_join('S', 'J')['policy'], 'combine')

    def test_policy_resolution_knobs(self):
        self.assertEqual(resolve_join_policy('separate'), 'separate')
        with patch.dict(os.environ, {'QINGHE_JOIN_POLICY': 'separate'}, clear=False):
            self.assertEqual(resolve_join_policy(None), 'separate')
        with patch.dict(os.environ, {'JOIN_POLICY': 'combine'}, clear=False):
            self.assertEqual(resolve_join_policy(None), 'combine')
        with self.assertRaises(BusinessError) as error:
            resolve_join_policy('both')
        self.assertEqual(error.exception.status, 400)

    def test_constructor_policy_is_the_published_caliber(self):
        self.prepare_case()
        other_venue = Path(self.venue_db).parent / 'venue-policy.sqlite3'
        desk2 = self.desk.__class__(other_venue, self.direct, join_policy='separate')
        try:
            desk2.freeze('P', [
                {'beat': 1, 'text': '沿 蓝线'},
                {'beat': 2, 'text': '蓝线 前行'},
            ])
            desk2.set_group('P', 'pair', members('L'))
            desk2.submit('P', 1, 'A', 'pair')
            desk2.submit('P', 2, 'B', 'pair')
            result = desk2.submit_join('P', 'J', 'A', 'B', 'L')
            self.assertEqual(result['policy'], 'separate')
            b_error = None
            try:
                desk2.deliver('P', 'B', 'L')
            except BusinessError as exc:
                b_error = exc
            self.assertEqual(b_error.status, 202)
            a = desk2.deliver('P', 'A', 'L', reconcile=False)
            b = desk2.deliver('P', 'B', 'L', reconcile=False)
            self.assertEqual(b['word_refs'], [[1, 2], [2, 1]])
            desk2.accept_receipt('P', a)
            desk2.accept_receipt('P', b)
            book = desk2.close_screening('P')
            self.assertEqual([r.text for r in book.records], ['沿 蓝线', '前行'])
        finally:
            desk2.close()

    # ------------------------------------------------------------------ #
    # The two canonical worked examples from JOIN.md
    # ------------------------------------------------------------------ #

    def test_combine_worked_example(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')

        # Second sentence first: HTTP 202 with no sound, readable as BusinessError.
        with self.assertRaises(BusinessError) as early:
            self.desk.deliver('S', 'B', 'L')
        self.assertEqual(early.exception.status, 202)
        self.assertEqual(early.exception.code, 'join_waiting_first')
        self.assertEqual(self.history(), ())

        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)

        self.assertEqual((a['sequence'], a['text'], a['cue'], a['first_dispatch']),
                         (1, '沿 蓝线 前行', 1, 'A'))
        self.assertEqual(a['join_id'], 'J')
        self.assertEqual(a['dispatch_id'], 'A')
        self.assertEqual(a['word_refs'], [[1, 1], [1, 2]])
        self.assertEqual((b['sequence'], b['text'], b['first_dispatch']),
                         (1, '沿 蓝线 前行', 'A'))
        self.assertEqual(b['dispatch_id'], 'B')
        self.assertEqual(b['word_refs'], [[1, 2], [1, 3]])

        # Only A's receipt is handed to the venue: B stays pending.
        self.desk.accept_receipt('S', a)
        self.assertTrue(self.desk.get_order('S', 'A').complete)
        self.assertEqual(self.desk.get_order('S', 'B').pending, ('L',))

        self.desk.accept_receipt('S', b)
        self.assertTrue(self.desk.get_order('S', 'B').complete)

        # C was accepted as an ordinary order and must also be reconciled.
        self.desk.deliver('S', 'C', 'L')
        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.cue, row.text, row.first_dispatch) for row in book.records],
            [(1, 1, '沿 蓝线 前行', 'A'), (2, 3, '暂候', 'C')],
        )
        self.assertEqual(len({row.sequence for row in book.records}), len(book.records))
        self.assertEqual(len(book.joins), 1)
        entry = book.joins[0]
        self.assertIsInstance(entry, JoinBookEntry)
        self.assertEqual(entry.join_id, 'J')
        self.assertEqual(entry.policy, 'combine')
        self.assertEqual(entry.word_refs['A'], [[1, 1], [1, 2]])
        self.assertEqual(entry.word_refs['B'], [[1, 2], [1, 3]])
        self.assertEqual(book['joins'][0]['word_refs']['B'], [[1, 2], [1, 3]])

        self.reopen()
        reread = self.desk.get_book(book.book_id)
        self.assertEqual(reread, book)
        self.assertEqual(
            self.desk.get_book('book-S').joins[0].word_refs,
            {'A': [[1, 1], [1, 2]], 'B': [[1, 2], [1, 3]]},
        )

    def test_separate_worked_example(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')

        with self.assertRaises(BusinessError) as early:
            self.desk.deliver('S', 'B', 'L', reconcile=False)
        self.assertEqual(early.exception.status, 202)

        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)
        self.assertEqual((a['sequence'], a['text']), (1, '沿 蓝线'))
        self.assertEqual(a['word_refs'], [[1, 1], [1, 2]])
        self.assertEqual((b['sequence'], b['cue'], b['text'], b['first_dispatch']),
                         (2, 2, '前行', 'B'))
        self.assertEqual(b['word_refs'], [[1, 2], [2, 1]])

        for receipt in (a, b):
            self.desk.accept_receipt('S', receipt)
        self.desk.deliver('S', 'C', 'L')
        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.cue, row.text, row.first_dispatch) for row in book.records],
            [(1, 1, '沿 蓝线', 'A'), (2, 2, '前行', 'B'), (3, 3, '暂候', 'C')],
        )
        self.assertEqual(book.joins[0].policy, 'separate')
        self.assertEqual(book.joins[0].word_refs,
                         {'A': [[1, 1], [1, 2]], 'B': [[1, 2], [2, 1]]})
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id), book)

    def test_same_beat_adjacent_cues_can_join(self):
        self.desk.freeze('beat', [
            {'beat': 0, 'text': '沿 蓝线'},
            {'beat': 0, 'text': '蓝线 前行'},
        ])
        self.desk.set_group('beat', 'pair', members('L'))
        self.desk.submit('beat', 1, 'A', 'pair')
        self.desk.submit('beat', 2, 'B', 'pair')
        manifest = self.desk.get_manifest('beat')
        self.assertEqual([cue.cue for cue in manifest.cues], [1, 2])
        result = self.desk.submit_join('beat', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(result['policy'], 'separate')
        a = self.desk.deliver('beat', 'A', 'L', reconcile=False)
        b = self.desk.deliver('beat', 'B', 'L', reconcile=False)
        self.assertEqual(b['word_refs'], [[1, 2], [2, 1]])
        self.desk.accept_receipt('beat', a)
        self.desk.accept_receipt('beat', b)
        book = self.desk.close_screening('beat')
        self.assertEqual([row.text for row in book.records], ['沿 蓝线', '前行'])

    # ------------------------------------------------------------------ #
    # Delivery ordering, interruption and other listeners
    # ------------------------------------------------------------------ #

    def test_combine_a_c_b_shares_one_actual_sound_and_replays(self):
        packets = self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        c = self.desk.deliver('S', 'C', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)

        self.assertEqual(a['word_refs'], [[1, 1], [1, 2]])
        self.assertEqual(a['text'], '沿 蓝线 前行')
        self.assertEqual((c['sequence'], c['text']), (2, '暂候'))
        # The first broadcast already cashed B's two sentences.
        self.assertEqual(b['sequence'], 1)
        self.assertEqual(b['word_refs'], [[1, 2], [1, 3]])

        # Redelivery through the original entry reclaims the same first receipt;
        # no new sound is appended.
        replay = self.direct.send_task(packets['B'])
        self.assertEqual(replay, b)
        self.assertEqual(
            [(row.sequence, row.text, row.first_dispatch) for row in self.history()],
            [(1, '沿 蓝线 前行', 'A'), (2, '暂候', 'C')],
        )
        saved_b = self.direct.fetch_task_receipt('S', 'B', 'L')
        self.assertEqual(saved_b['word_refs'], [[1, 2], [1, 3]])

        for receipt in (a, c, b):
            self.desk.accept_receipt('S', receipt)
        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.text) for row in book.records],
            [(1, '沿 蓝线 前行'), (2, '暂候')],
        )

    def test_separate_same_headset_interruption_speaks_full_second(self):
        self.prepare_case(interrupter='L')
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        c = self.desk.deliver('S', 'C', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)

        self.assertEqual([(r['sequence'], r['text']) for r in (a, c, b)],
                         [(1, '沿 蓝线'), (2, '暂候'), (3, '蓝线 前行')])
        self.assertEqual(a['word_refs'], [[1, 1], [1, 2]])
        self.assertEqual(b['word_refs'], [[3, 1], [3, 2]])

        # The stitchable but wrong citation must be refused even though it
        # reconstructs the same sentence. Original verified facts stay intact.
        forged = copy.deepcopy(b)
        forged['word_refs'] = [[1, 2], [3, 2]]
        with self.assertRaises(BusinessError) as error:
            self.desk.accept_receipt('S', forged)
        self.assertEqual(error.exception.status, 409)
        self.assertFalse(self.desk.get_order('S', 'B').complete)

        self.desk.accept_receipt('S', a)
        self.desk.accept_receipt('S', c)
        accepted_b = self.desk.accept_receipt('S', b)
        self.assertEqual((accepted_b.sequence, accepted_b.text), (3, '蓝线 前行'))
        self.assertTrue(self.desk.get_order('S', 'B').complete)

        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.listener, row.text, row.first_dispatch) for row in book.records],
            [(1, 'L', '沿 蓝线', 'A'), (2, 'L', '暂候', 'C'), (3, 'L', '蓝线 前行', 'B')],
        )
        self.assertEqual(book.joins[0].word_refs,
                         {'A': [[1, 1], [1, 2]], 'B': [[3, 1], [3, 2]]})
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id), book)

    def test_separate_other_listener_sound_does_not_interrupt(self):
        self.prepare_case(interrupter='M')
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        c = self.desk.deliver('S', 'C', 'M', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)

        self.assertEqual((a['sequence'], a['listener'], a['receiver']), (1, 'L', 'RL'))
        self.assertEqual((c['sequence'], c['listener'], c['receiver'], c['text']),
                         (2, 'M', 'RM', '暂候'))
        self.assertEqual((b['sequence'], b['listener'], b['receiver'], b['text']),
                         (3, 'L', 'RL', '前行'))
        self.assertEqual(b['word_refs'], [[1, 2], [3, 1]])

        for receipt in (a, c, b):
            self.desk.accept_receipt('S', receipt)
        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.listener, row.receiver, row.text) for row in book.records],
            [(1, 'L', 'RL', '沿 蓝线'), (2, 'M', 'RM', '暂候'), (3, 'L', 'RL', '前行')],
        )
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id), book)

    def test_separate_redelivery_after_play_is_idempotent(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        self.desk.deliver('S', 'A', 'L')
        first_b = self.desk.deliver('S', 'B', 'L')
        self.assertEqual(first_b['sequence'], 2)
        second_b = self.desk.deliver('S', 'B', 'L')
        self.assertEqual(second_b, first_b)
        self.assertEqual([row.sequence for row in self.history('S')], [1, 2])
        self.assertTrue(self.desk.get_order('S', 'B').complete)

    # ------------------------------------------------------------------ #
    # 202 / disconnect / resume / reopen
    # ------------------------------------------------------------------ #

    def test_join_acceptance_reply_loss_resumes_with_same_number(self):
        packets = self.prepare_case()
        # The headset commits POST /joins but the relay drops the 200 reply.
        self.relay.next_post = 'after'
        with self.assertRaises(TransportUnknown):
            self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')

        # Same join number and parameters continue the acceptance.
        result = self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.assertEqual(result['join_id'], 'J')
        self.assertEqual(result['policy'], 'combine')

        # The original entry to the headset applies the join without the desk.
        with self.assertRaises(BusinessError) as early:
            self.direct.send_task(packets['B'])
        self.assertEqual(early.exception.status, 202)
        a = self.direct.send_task(packets['A'])
        self.assertEqual(a['word_refs'], [[1, 1], [1, 2]])
        b_saved = self.direct.fetch_task_receipt('S', 'B', 'L')
        self.assertEqual(b_saved['word_refs'], [[1, 2], [1, 3]])

        # Re-registering after a reopen is the same acceptance basis.
        self.reopen()
        replayed = self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.assertEqual(dict(replayed), dict(result))
        self.assertEqual(
            self.desk.recover('S', 'A', 'L')['word_refs'], [[1, 1], [1, 2]],
        )
        self.assertEqual(
            self.desk.recover('S', 'B', 'L')['word_refs'], [[1, 2], [1, 3]],
        )
        self.desk.deliver('S', 'C', 'L')
        book = self.desk.close_screening('S')
        self.assertEqual([row.text for row in book.records], ['沿 蓝线 前行', '暂候'])

    def test_reopen_reclaims_join_first_receipts(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        with self.assertRaises(BusinessError):
            self.desk.deliver('S', 'B', 'L', reconcile=False)
        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)
        c = self.desk.deliver('S', 'C', 'L', reconcile=False)

        self.reopen()
        recovered_a = self.desk.recover('S', 'A', 'L')
        recovered_b = self.desk.recover('S', 'B', 'L')
        recovered_c = self.desk.recover('S', 'C', 'L')
        self.assertEqual(recovered_a['word_refs'], [[1, 1], [1, 2]])
        self.assertEqual(recovered_b['word_refs'], [[1, 2], [2, 1]])
        self.assertNotIn('word_refs', recovered_c)
        self.assertTrue(self.desk.get_order('S', 'A').complete)
        self.assertTrue(self.desk.get_order('S', 'B').complete)
        self.assertTrue(self.desk.get_order('S', 'C').complete)
        book = self.desk.close_screening('S')
        self.assertEqual(
            [(row.sequence, row.text) for row in book.records],
            [(1, '沿 蓝线'), (2, '前行'), (3, '暂候')],
        )
        self.reopen()
        self.assertEqual(self.desk.get_book('book-S'), book)

    def test_close_gate_waits_for_both_join_orders(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        with self.assertRaises(BusinessError):
            self.desk.deliver('S', 'B', 'L', reconcile=False)
        a = self.desk.deliver('S', 'A', 'L', reconcile=False)
        b = self.desk.deliver('S', 'B', 'L', reconcile=False)
        self.desk.accept_receipt('S', a)
        self.desk.deliver('S', 'C', 'L')

        blocked = self.business_error('pending_listeners', self.desk.close_screening, 'S')
        self.assertEqual(blocked.status, 409)
        self.assertEqual(blocked.details, {'B': ('L',)})
        self.business_error('unknown_book', self.desk.get_book, 'book-S')

        self.desk.accept_receipt('S', b)
        book = self.desk.close_screening('S')
        self.assertEqual(book.book_id, 'book-S')

    def test_resume_continues_after_202(self):
        # Separate: the waiting second task is delivered on resume and gets
        # the immediate-continuation citation.
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        with self.assertRaises(BusinessError) as early:
            self.desk.deliver('S', 'B', 'L')
        self.assertEqual(early.exception.status, 202)
        self.desk.deliver('S', 'A', 'L')
        receipts = self.desk.resume('S', 'B', 'L')
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]['text'], '前行')
        self.assertEqual(receipts[0]['word_refs'], [[1, 2], [2, 1]])
        self.assertTrue(self.desk.get_order('S', 'B').complete)
        self.assertEqual([row.text for row in self.history('S')], ['沿 蓝线', '前行'])

        # Combine: after A's first broadcast B's first execution is already
        # queryable, so resume reclaims the bound receipt without a new POST.
        self.desk.freeze('C2', [
            {'beat': 1, 'text': '沿 蓝线'},
            {'beat': 2, 'text': '蓝线 前行'},
        ])
        self.desk.set_group('C2', 'pair', members('L'))
        self.desk.submit('C2', 1, 'A', 'pair')
        self.desk.submit('C2', 2, 'B', 'pair')
        self.desk.submit_join('C2', 'J', 'A', 'B', 'L', policy='combine')
        with self.assertRaises(BusinessError):
            self.desk.deliver('C2', 'B', 'L')
        self.desk.deliver('C2', 'A', 'L')
        receipts = self.desk.resume('C2', 'B', 'L')
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]['sequence'], 1)
        self.assertEqual(receipts[0]['word_refs'], [[1, 2], [1, 3]])
        self.assertEqual(len(self.history('C2')), 1)

    # ------------------------------------------------------------------ #
    # Validation, conflicts and disqualification
    # ------------------------------------------------------------------ #

    def _custom_pair(self, screening, script, *, group='pair', listener='L',
                     receiver='RL', cue_a=1, cue_b=2, dispatch_a='A', dispatch_b='B'):
        self.desk.freeze(screening, script)
        self.desk.set_group(screening, group, [{'listener': listener, 'receiver': receiver}])
        self.desk.submit(screening, cue_a, dispatch_a, group)
        self.desk.submit(screening, cue_b, dispatch_b, group)

    def test_invalid_join_arguments_are_400_or_404(self):
        self.prepare_case()
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('', 'J', 'A', 'B', 'L')
        self.assertEqual(error.exception.code, 'invalid_field')
        self.assertEqual(error.exception.status, 400)
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'NOPE', 'B', 'L', policy='combine')
        self.assertEqual(error.exception.code, 'unknown_dispatch')
        self.assertEqual(error.exception.status, 404)
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'A', 'B', 'NOBODY', policy='combine')
        self.assertEqual(error.exception.status, 409)

    def test_non_adjacent_cues_rejected(self):
        self.prepare_case()
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'A', 'C', 'L', policy='combine')
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.code, 'join_not_adjacent')

    def test_word_rules_rejected(self):
        # Fewer than two words.
        self._custom_pair('few', [
            {'beat': 1, 'text': '独句'},
            {'beat': 2, 'text': '句子 未完'},
        ])
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('few', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.code, 'join_word_format')

        # Empty word from a double separator.
        self.desk.freeze('space', [
            {'beat': 1, 'text': '沿  蓝线'},
            {'beat': 2, 'text': '蓝线 前行'},
        ])
        self.desk.set_group('space', 'pair', members('L'))
        self.desk.submit('space', 1, 'A', 'pair')
        self.desk.submit('space', 2, 'B', 'pair')
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('space', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(error.exception.status, 409)

        # Boundary word mismatch.
        self._custom_pair('bound', [
            {'beat': 1, 'text': '沿 蓝线'},
            {'beat': 2, 'text': '白线 前行'},
        ])
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('bound', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.code, 'join_word_boundary')

    def test_receiver_snapshot_mismatch_rejected(self):
        self.desk.freeze('R', [
            {'beat': 1, 'text': '沿 蓝线'},
            {'beat': 2, 'text': '蓝线 前行'},
        ])
        self.desk.set_group('R', 'g1', members('L'))
        self.desk.submit('R', 1, 'A', 'g1')
        # The listener's current headset changes before B is accepted; B's
        # snapshot therefore fixes a different receiver than A's.
        self.desk.set_group('R', 'g2', [{'listener': 'L', 'receiver': 'R2'}])
        self.desk.submit('R', 2, 'B', 'g2')
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('R', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(error.exception.code, 'join_receiver_mismatch')
        self.assertEqual(error.exception.status, 409)

    def test_already_played_disqualifies_but_ordinary_receipt_remains(self):
        self.prepare_case()
        ordinary = self.desk.deliver('S', 'A', 'L')
        self.assertEqual(ordinary['sequence'], 1)
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.code, 'join_already_played')
        # A's ordinary first execution is still reclaimable.
        recovered = self.desk.recover('S', 'A', 'L')
        self.assertEqual((recovered['sequence'], recovered['text']), (1, '沿 蓝线'))
        self.assertNotIn('word_refs', recovered)

    def test_same_join_number_param_change_is_409_and_replay_is_idempotent(self):
        self.prepare_case()
        first = self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        same = self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.assertEqual(dict(same), dict(first))
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'A', 'C', 'L', policy='combine')
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.code, 'join_conflict')
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='separate')
        self.assertEqual(error.exception.status, 409)
        # The original registration remains the combine caliber.
        self.assertEqual(self.desk.get_join('S', 'J')['policy'], 'combine')

    def test_dispatch_cannot_join_two_pairs(self):
        self.desk.freeze('chain', [
            {'beat': 1, 'text': '甲 乙'},
            {'beat': 2, 'text': '乙 丙'},
            {'beat': 3, 'text': '丙 丁'},
        ])
        self.desk.set_group('chain', 'pair', members('L'))
        for cue, dispatch in ((1, 'A'), (2, 'B'), (3, 'C')):
            self.desk.submit('chain', cue, dispatch, 'pair')
        self.desk.submit_join('chain', 'J1', 'A', 'B', 'L', policy='separate')
        with self.assertRaises(BusinessError) as error:
            self.desk.submit_join('chain', 'J2', 'B', 'C', 'L', policy='separate')
        self.assertEqual(error.exception.status, 409)

    # ------------------------------------------------------------------ #
    # Books and ordinary behavior
    # ------------------------------------------------------------------ #

    def test_book_join_entry_is_mapping_and_dict_equal(self):
        self.prepare_case()
        self.desk.submit_join('S', 'J', 'A', 'B', 'L', policy='combine')
        self.desk.deliver('S', 'A', 'L')
        self.desk.deliver('S', 'B', 'L')
        self.desk.deliver('S', 'C', 'L')
        book = self.desk.close_screening('S')
        entry = book.joins[0]
        self.assertEqual(entry['join_id'], 'J')
        self.assertEqual(set(entry.keys()), {
            'join_id', 'screening', 'listener', 'receiver', 'policy',
            'first_dispatch', 'second_dispatch', 'word_refs',
        })
        self.assertEqual(entry.get('missing', 'd'), 'd')
        self.assertEqual(
            dict(entry)['word_refs'],
            {'A': [[1, 1], [1, 2]], 'B': [[1, 2], [1, 3]]},
        )
        # Re-read after reopen yields an equal mapping.
        self.reopen()
        reread = self.desk.get_book('book-S')
        self.assertEqual(reread.joins[0], entry)
        self.assertEqual(reread, book)

    def test_ordinary_screening_book_remains_legacy_format(self):
        self.prepare_case()
        for dispatch_id in ('A', 'B', 'C'):
            self.desk.deliver('S', dispatch_id, 'L')
        book = self.desk.close_screening('S')
        self.assertEqual(book.joins, ())
        self.assertEqual(
            [(row.sequence, row.first_dispatch, row.text) for row in book.records],
            [(1, 'A', '沿 蓝线'), (2, 'B', '蓝线 前行'), (3, 'C', '暂候')],
        )
        raw = self.desk.db.execute(
            'SELECT records FROM screening_books WHERE book_id = ?', ('book-S',),
        ).fetchone()['records']
        self.assertIsInstance(json.loads(raw), list)
        self.reopen()
        self.assertEqual(self.desk.get_book('book-S'), book)

    def test_two_screenings_publish_independent_pairs_and_calibers(self):
        for screening, policy in (('S1', 'combine'), ('S2', 'separate')):
            self.desk.freeze(screening, [
                {'beat': 1, 'text': '沿 蓝线'},
                {'beat': 2, 'text': '蓝线 前行'},
            ])
            self.desk.set_group(screening, 'pair', members('L'))
            self.desk.submit(screening, 1, 'A', 'pair')
            self.desk.submit(screening, 2, 'B', 'pair')
            self.desk.submit_join(screening, 'J', 'A', 'B', 'L', policy=policy)
            a = self.desk.deliver(screening, 'A', 'L', reconcile=False)
            b = self.desk.deliver(screening, 'B', 'L', reconcile=False)
            self.desk.accept_receipt(screening, a)
            self.desk.accept_receipt(screening, b)
            book = self.desk.close_screening(screening)
            self.assertEqual(book.joins[0].policy, policy)
            if policy == 'combine':
                self.assertEqual([r.text for r in book.records], ['沿 蓝线 前行'])
                self.assertEqual(book.joins[0].word_refs['B'], [[1, 2], [1, 3]])
            else:
                self.assertEqual([r.text for r in book.records], ['沿 蓝线', '前行'])
                self.assertEqual(book.joins[0].word_refs['B'], [[1, 2], [2, 1]])
        self.reopen()
        self.assertEqual(self.desk.get_book('book-S1').joins[0].policy, 'combine')
        self.assertEqual(self.desk.get_book('book-S2').joins[0].policy, 'separate')


if __name__ == '__main__':
    import unittest
    unittest.main()
