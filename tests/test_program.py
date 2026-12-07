from program.screenings import get_screening
from tests.support import SCRIPT, VenueTestCase


class ProgramTests(VenueTestCase):
    def test_freeze_order_and_repeat(self):
        manifest = self.desk.freeze('S', SCRIPT)
        self.assertEqual(
            [(cue.cue, cue.beat, cue.source_position, cue.text) for cue in manifest.cues],
            [(1, 0, 2, 'Zulu'), (2, 0, 3, 'Alpha'), (3, 7, 4, 'Zulu'), (4, 8, 1, '尾声。')],
        )
        self.assertEqual(self.desk.freeze('S', [dict(line) for line in SCRIPT]), manifest)
        self.business_error('manifest_conflict', self.desk.freeze, 'S', SCRIPT[1:] + SCRIPT[:1])
        self.business_error('manifest_conflict', self.desk.freeze, 'S', [{'beat': 0, 'text': '勘误'}])
        self.reopen()
        self.assertEqual(self.desk.get_manifest('S'), manifest)

    def test_invalid_beat(self):
        original = self.desk.freeze('S', SCRIPT)
        cases = [
            ('empty_script', []),
            ('invalid_beat', [{'beat': -1, 'text': 'x'}]),
            ('invalid_beat', [{'beat': True, 'text': 'x'}]),
            ('invalid_beat', [{'beat': '1', 'text': 'x'}]),
            ('invalid_beat', [{'text': 'x'}]),
            ('invalid_field', [{'beat': 0, 'text': ' \t'}]),
        ]
        for code, script in cases:
            with self.subTest(code=code, script=script):
                self.business_error(code, self.desk.freeze, 'fresh', script)
                self.business_error(code, self.desk.freeze, 'S', script)
                self.assertIsNone(get_screening(self.desk.db, 'fresh'))
                self.assertIsNone(self.desk.get_manifest('fresh'))
                self.assertEqual(self.desk.get_manifest('S'), original)
