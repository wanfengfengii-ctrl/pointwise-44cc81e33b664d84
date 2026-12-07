import unittest

from dispatch.http_client import TransportUnknown
from tests.support import VenueTestCase, members


class JoinFixture(VenueTestCase):
    def prepare_case(self, *, screening="S", interrupter="L"):
        script = [
            {"beat": 1, "text": "沿 蓝线"},
            {"beat": 2, "text": "蓝线 前行"},
            {"beat": 3, "text": "暂候"},
        ]
        self.desk.freeze(screening, script)
        self.desk.set_group(screening, "pair-target", members("L"))
        self.desk.set_group(screening, "interrupter", members(interrupter))
        orders = [(1, "A", "pair-target"), (2, "B", "pair-target"), (3, "C", "interrupter")]
        for cue, dispatch_id, group in orders:
            self.desk.submit(screening, cue, dispatch_id, group)
        return {
            dispatch_id: self.desk.list_tasks(screening, dispatch_id)[0].payload()
            for _, dispatch_id, _ in orders
        }

    def test_ordinary_adjacent(self):
        self.prepare_case()
        for dispatch_id in ("A", "B", "C"):
            self.desk.deliver("S", dispatch_id, "L")
        book = self.desk.close_screening("S")
        self.assertEqual(
            [(row.sequence, row.first_dispatch, row.text) for row in book.records],
            [(1, "A", "沿 蓝线"), (2, "B", "蓝线 前行"), (3, "C", "暂候")],
        )

    def test_ordinary_interrupted_after_lost_reply(self):
        packets = self.prepare_case()
        self.relay.next_post = "after"
        with self.assertRaises(TransportUnknown):
            self.desk.deliver("S", "A", "L")
        self.desk.deliver("S", "C", "L")
        self.reopen()
        recovered = self.desk.recover("S", "A", "L")
        self.assertEqual(recovered["sequence"], 1)
        landed = self.direct.send_task(packets["B"])
        self.assertEqual(self.desk.recover("S", "B", "L"), landed)
        self.assertEqual(self.direct.send_task(packets["B"]), landed)
        book = self.desk.close_screening("S")
        self.assertEqual(
            [(row.sequence, row.first_dispatch, row.text) for row in book.records],
            [(1, "A", "沿 蓝线"), (2, "C", "暂候"), (3, "B", "蓝线 前行")],
        )
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id), book)


if __name__ == "__main__":
    unittest.main()
