import unittest

from hk11_protocol import (
    FIND_DEVICE, READ_SERIAL, NotificationApp, Reminder, TimedReminder,
    clock_format, notification_content, notification_switch, parse_battery,
    reminder_switches, timed_reminder, truncate_notification,
    READ_NAVIGATION_STATUS, navigation_status_payload,
)


class ControlFramesTest(unittest.TestCase):
    def test_pc_clock_find_and_identity(self):
        self.assertEqual(clock_format(True), bytes.fromhex('ab 00 04 ff 7c 80 01'))
        self.assertEqual(clock_format(False), bytes.fromhex('ab 00 04 ff 7c 80 00'))
        self.assertEqual(FIND_DEVICE, bytes.fromhex('ab 00 03 ff 71 80'))
        self.assertEqual(READ_SERIAL, bytes.fromhex('ab 00 03 ff aa 80'))

    def test_all_notification_switches(self):
        samples = {'PHONE': '01', 'SMS': '03', 'WHATSAPP': '0a', 'WEARFIT': '22',
                   'INSTAGRAM': '12', 'GMAIL': '0b', 'FACEBOOK': '10', 'OTHER': '21'}
        self.assertEqual(set(samples), set(NotificationApp.__members__))
        for name, app_id in samples.items():
            for enabled, ctrl in ((False, '00'), (True, '01')):
                with self.subTest(name=name, enabled=enabled):
                    self.assertEqual(notification_switch(NotificationApp[name], enabled),
                                     bytes.fromhex(f'ab 00 05 ff 72 80 {app_id} {ctrl}'))
        with self.assertRaises(ValueError):
            notification_switch(0xff, True)
        with self.assertRaises(TypeError):
            clock_format(1)

    def test_combined_reminder_run(self):
        masks = (Reminder.MEDICINE, Reminder.MEDICINE | Reminder.BOOK_READING,
                 Reminder.BOOK_READING, 0)
        for mask, observed in zip(masks, ('20', '60', '40', '00'), strict=True):
            self.assertEqual(reminder_switches(mask), bytes.fromhex(f'ab 00 05 ff a0 80 {observed} 10'))
        for invalid in (0x04, -1, 256, True, 1.5):
            with self.assertRaises(ValueError):
                reminder_switches(invalid)

    def test_timed_reminders(self):
        self.assertEqual(timed_reminder(TimedReminder.MEDICINE, True, 8, 0),
                         bytes.fromhex('ab 00 08 ff 9e 01 00 01 08 00 80'))
        self.assertEqual(timed_reminder(TimedReminder.BOOK_READING, False, 8, 0),
                         bytes.fromhex('ab 00 08 ff 9e 02 00 00 08 00 80'))
        with self.assertRaises(ValueError):
            timed_reminder(TimedReminder.TRIP, False, 24, 0)

    def test_battery_matches_full_header(self):
        frame = bytes.fromhex('ab 00 05 ff 91 80 00 3d')
        self.assertEqual(parse_battery(frame), 61)
        self.assertEqual(parse_battery(bytearray(frame)), 61)
        for invalid in (frame + b'\0', frame[:-1], frame[:-1] + b'\xff',
                        bytes.fromhex('ab 00 05 ff 91 80 01 3d')):
            self.assertIsNone(parse_battery(invalid))

    def test_navigation_status(self):
        self.assertEqual(READ_NAVIGATION_STATUS, bytes.fromhex('ea 00 03 00 09 01'))
        observed = bytes.fromhex('ea 00 08 00 09 01 00 01 40 01 81')
        self.assertEqual(navigation_status_payload(observed), bytes.fromhex('00 01 40 01 81'))
        self.assertIsNone(navigation_status_payload(observed[:-1]))
        self.assertIsNone(navigation_status_payload(bytes.fromhex('ea 00 08 00 09 02 00 01 40 01 81')))

    def test_notification_content_short_matches_toggle_header(self):
        writes = notification_content(0x21, 'ab')
        self.assertEqual(writes, [bytes.fromhex('ab 00 07 ff 72 80 21 02 61 62')])
        # The switch frame is the same builder with an empty body and type 0/1.
        self.assertEqual(notification_switch(NotificationApp.OTHER, False),
                         bytes.fromhex('ab 00 05 ff 72 80 21 00'))

    def test_notification_content_fragments_at_twenty_bytes(self):
        for length in (12, 13, 31, 32, 70):
            body = ''.join(chr(0x41 + index % 26) for index in range(length))
            writes = notification_content(0x21, body)
            with self.subTest(length=length):
                self.assertTrue(all(len(write) <= 20 for write in writes))
                self.assertEqual(len(writes[0]), 8 + min(length, 12))
                header = writes[0][:8]
                self.assertEqual(header[:1], b'\xab')
                self.assertEqual(int.from_bytes(header[1:3], 'big'), 5 + length)
                self.assertEqual(header[3:8], bytes.fromhex('ff72802102'))
                for index, block in enumerate(writes[1:], start=1):
                    self.assertEqual(block[0], index - 1)
                    self.assertLessEqual(len(block), 20)
                joined = writes[0][8:] + b''.join(block[1:] for block in writes[1:])
                self.assertEqual(joined.decode('utf-8'), body)

    def test_truncate_notification_at_watch_limit(self):
        self.assertEqual(truncate_notification('a' * 200), ('a' * 200, 0))
        text, dropped = truncate_notification('b' * 204)
        self.assertEqual(len(text), 200)
        self.assertEqual(dropped, 4)
        with self.assertRaises(TypeError):
            truncate_notification(b'bytes')

    def test_notification_limit_preserves_complete_utf8_characters(self):
        prefix = 'é' * 90 + '[A]' + 'é' * 8
        source = prefix + 'é' * 7 + '[END]'
        self.assertEqual(len(prefix.encode('utf-8')), 199)
        self.assertEqual(truncate_notification(source), (prefix, 12))
        self.assertEqual(truncate_notification('a' * 198 + 'é' + 'b'), ('a' * 198 + 'é', 1))

    def test_notification_content_rejects_bad_arguments(self):
        for slot in (-1, 256, True, 1.5, 'x'):
            with self.assertRaises((ValueError, TypeError)):
                notification_content(slot, 'x')
        with self.assertRaises(TypeError):
            notification_content(0x21, b'x')


if __name__ == '__main__':
    unittest.main()
