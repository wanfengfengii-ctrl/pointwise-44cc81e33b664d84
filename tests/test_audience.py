from audience.listeners import get_listener
from audience.receivers import get_assignment
from tests.support import VenueTestCase, members


class AudienceTests(VenueTestCase):
    def test_receiver_conflict(self):
        self.prepare()
        original_alpha = self.desk.group_targets('S', 'alpha')
        original_beta = self.desk.group_targets('S', 'beta')
        self.business_error('receiver_conflict', self.desk.set_group, 'S', 'beta', [
            {'listener': '3', 'receiver': 'R4'},
            {'listener': '4', 'receiver': 'R1'},
        ])
        self.assertEqual(self.desk.group_targets('S', 'alpha'), original_alpha)
        self.assertEqual(self.desk.group_targets('S', 'beta'), original_beta)
        self.assertEqual(get_assignment(self.desk.db, 'S', '3').receiver, 'R3')
        self.assertIsNone(get_listener(self.desk.db, 'S', '4'))
        order = self.desk.submit('S', 1, 'A', 'alpha')
        self.assertEqual([(target.listener, target.receiver) for target in order.targets], [('1', 'R1'), ('2', 'R2')])

    def test_duplicate_member(self):
        self.prepare()
        original = self.desk.group_members('S', 'alpha')
        self.business_error('duplicate_listener', self.desk.set_group, 'S', 'alpha', members('1', '1'))
        self.assertEqual(self.desk.group_members('S', 'alpha'), original)

    def test_shared_listener(self):
        self.prepare()
        self.desk.set_group('S', 'alpha', [
            {'listener': '2', 'receiver': 'R7'},
            {'listener': '1', 'receiver': 'R8', 'active': False},
        ])
        self.assertEqual([member.listener for member in self.desk.group_members('S', 'alpha')], ['2', '1'])
        self.assertEqual([(target.listener, target.receiver) for target in self.desk.group_targets('S', 'alpha')], [('2', 'R7')])
        self.assertEqual([(target.listener, target.receiver) for target in self.desk.group_targets('S', 'beta')], [('2', 'R7'), ('3', 'R3')])
        self.reopen()
        self.assertEqual([target.listener for target in self.desk.group_targets('S', 'beta')], ['2', '3'])
