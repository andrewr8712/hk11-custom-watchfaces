import unittest

from hk11_protocol import (
    FIND_DEVICE, READ_SERIAL, NotificationApp, Reminder, TimedReminder,
    clock_format, notification_switch, parse_battery, reminder_switches,
    timed_reminder,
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


if __name__ == '__main__':
    unittest.main()
