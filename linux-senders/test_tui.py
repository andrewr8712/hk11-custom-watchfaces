"""Textual TUI tests using App.run_test with a fake session stub."""
import importlib.util
import unittest
from types import SimpleNamespace

from hk11_protocol import READ_NAVIGATION_STATUS


def _textual_available():
    return importlib.util.find_spec('textual') is not None


class FakeDeviceInfo:
    def __init__(self, address, name='HK11 PRO'):
        self.address = address
        self.name = name


class FakeNavigationReply:
    def __init__(self, raw, fields):
        self.raw = raw
        self.fields = fields


class FakeHk11Session:
    """Minimal stub of the Hk11Session contract interface for TUI tests."""

    def __init__(self):
        self.scan_calls = 0
        self.scan_devices = [FakeDeviceInfo('AA:BB:CC:DD:EE:FF')]
        self.connect_calls = []
        self.find_device_calls = 0
        self.clock_calls = []
        self.battery_callback = None
        self.serial = '26062300000000'
        self.close_calls = 0
        self.notifications = []

    async def send_notification(self, title: str, text: str, *, slot: int = 0x21):
        self.notifications.append((title, text, slot))
        return SimpleNamespace(writes=2, truncated=0)

    async def scan(self, timeout: float = 8.0):
        self.scan_calls += 1
        return self.scan_devices

    async def connect(self, address, **kwargs):
        self.connect_calls.append(address)

    async def start_battery_listener(self, callback):
        self.battery_callback = callback

    async def read_serial(self, *, reply_timeout: float = 8.0):
        return self.serial

    async def navigation_status(self, *, reply_timeout: float = 8.0):
        raw = bytes.fromhex('ea 00 08 00 09 01 00 01 40 01 81')
        return FakeNavigationReply(raw, raw[6:])

    async def find_device(self):
        self.find_device_calls += 1

    async def clock_format(self, twelve_hour: bool):
        self.clock_calls.append(twelve_hour)

    async def close(self):
        self.close_calls += 1


@unittest.skipUnless(_textual_available(), 'textual not installed')
class TestHk11Tui(unittest.IsolatedAsyncioTestCase):
    def _make_app(self, address='AA:BB:CC:DD:EE:FF'):
        from hk11_tui import Hk11Tui
        session = FakeHk11Session()
        app = Hk11Tui(session_factory=lambda: session, address=address)
        return app, session

    async def test_address_prefilled(self):
        from textual.widgets import Input
        app, _session = self._make_app()
        async with app.run_test() as pilot:
            self.assertEqual(app.query_one('#address-input', Input).value,
                             'AA:BB:CC:DD:EE:FF')

    async def test_notify_button_sends_one_notification(self):
        from textual.widgets import Input, Label
        app, session = self._make_app()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            app.query_one('#notify-text', Input).value = 'hello from the tui'
            self.assertTrue(await pilot.click('#notify-btn'))
            await pilot.pause()
            self.assertEqual(session.notifications, [('PC', 'hello from the tui', 0x21)])
            self.assertIn('2 writes', str(app.query_one('#notify-status', Label).render()))
            self.assertEqual(app.query_one('#notify-text', Input).value, '')

    async def test_scan_pick_connect_uses_device_address(self):
        """Regression: connect after scanning picks the scanned address
        (RadioButton.label is a Content object in Textual >= 8)."""
        app, session = self._make_app(address='')
        async with app.run_test() as pilot:
            await pilot.click('#scan-btn')
            await pilot.pause()
            self.assertTrue(await pilot.click('#scan-results RadioButton'))
            await pilot.pause()
            await pilot.click('#connect-btn')
            await pilot.pause()
            self.assertEqual(session.connect_calls,
                             ['AA:BB:CC:DD:EE:FF'])

    async def test_rescan_requires_a_new_pick(self):
        from textual.widgets import Label, RadioSet
        for next_devices in ([], [FakeDeviceInfo('AA:BB:CC:DD:EE:01')]):
            with self.subTest(next_devices=len(next_devices)):
                app, session = self._make_app(address='')
                async with app.run_test() as pilot:
                    self.assertTrue(await pilot.click('#scan-btn'))
                    self.assertTrue(await pilot.click('#scan-results RadioButton'))
                    await pilot.pause()
                    self.assertIsNotNone(app.query_one('#scan-results', RadioSet).pressed_button)

                    session.scan_devices = next_devices
                    self.assertTrue(await pilot.click('#scan-btn'))
                    await pilot.pause()
                    self.assertTrue(await pilot.click('#connect-btn'))
                    await pilot.pause()
                    self.assertEqual(session.scan_calls, 2)
                    self.assertEqual(session.connect_calls, [])
                    self.assertIsNone(app.query_one('#scan-results', RadioSet).pressed_button)
                    status = app.query_one('#connect-status', Label)
                    self.assertIn('Enter an address or scan and pick one.', str(status.render()))

    async def test_rescan_pick_connect_uses_new_device_address(self):
        app, session = self._make_app(address='')
        async with app.run_test() as pilot:
            self.assertTrue(await pilot.click('#scan-btn'))
            self.assertTrue(await pilot.click('#scan-results RadioButton'))
            await pilot.pause()

            session.scan_devices = [FakeDeviceInfo('AA:BB:CC:DD:EE:01'),
                                    FakeDeviceInfo('AA:BB:CC:DD:EE:02')]
            self.assertTrue(await pilot.click('#scan-btn'))
            await pilot.pause()
            self.assertTrue(await pilot.click('#scan-results RadioButton:last-child'))
            await pilot.pause()
            self.assertTrue(await pilot.click('#connect-btn'))
            await pilot.pause()
            self.assertEqual(session.scan_calls, 2)
            self.assertEqual(session.connect_calls, ['AA:BB:CC:DD:EE:02'])

    async def test_connect_ignores_a_detached_scan_pick(self):
        from textual.widgets import RadioSet
        app, session = self._make_app(address='')
        async with app.run_test() as pilot:
            self.assertTrue(await pilot.click('#scan-btn'))
            self.assertTrue(await pilot.click('#scan-results RadioButton'))
            await pilot.pause()
            radio_set = app.query_one('#scan-results', RadioSet)
            picked = radio_set.pressed_button
            self.assertIsNotNone(picked)
            await picked.remove()
            self.assertTrue(await pilot.click('#connect-btn'))
            await pilot.pause()
            self.assertEqual(session.connect_calls, [])

    async def test_typed_address_takes_priority_over_scan_pick(self):
        from textual.widgets import RadioSet
        app, session = self._make_app(address='')
        async with app.run_test() as pilot:
            self.assertTrue(await pilot.click('#scan-btn'))
            self.assertTrue(await pilot.click('#scan-results RadioButton'))
            await pilot.pause()
            self.assertIsNotNone(app.query_one('#scan-results', RadioSet).pressed_button)
            self.assertTrue(await pilot.click('#address-input'))
            await pilot.press(*'typed-address')
            self.assertTrue(await pilot.click('#connect-btn'))
            await pilot.pause()
            self.assertEqual(session.connect_calls, ['typed-address'])

    async def test_find_button_calls_session(self):
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            await pilot.click('#find-btn')
            await pilot.pause()
            self.assertEqual(session.find_device_calls, 1)
            self.assertIn('Find-device command submitted',
                          app.query_one('#log').lines[-1])

    async def test_battery_callback_updates_widget(self):
        from textual.widgets import Label
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            self.assertEqual(session.connect_calls, ['AA:BB:CC:DD:EE:FF'])
            self.assertIsNotNone(session.battery_callback)
            self.assertIn('listening',
                          str(app.query_one('#battery-status', Label).render()))
            session.battery_callback(73)
            await pilot.pause()
            self.assertIn('73', str(app.query_one('#battery-status', Label).render()))

    async def test_serial_redaction_and_reveal(self):
        from textual.widgets import Label
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            await pilot.pause()
            serial_label = app.query_one('#serial-label', Label)
            redacted = str(serial_label.render())
            self.assertIn('…0000', redacted)
            self.assertNotIn('26062300000000', redacted)
            await pilot.click('#serial-toggle')
            await pilot.pause()
            revealed = str(serial_label.render())
            self.assertIn('26062300000000', revealed)
            await pilot.click('#serial-toggle')
            await pilot.pause()
            self.assertNotIn('26062300000000',
                             str(serial_label.render()))

    async def test_navigation_reply_and_caveat(self):
        from textual.widgets import Label
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            await pilot.click('#nav-btn')
            await pilot.pause()
            reply = str(app.query_one('#nav-reply', Label).render())
            self.assertIn('ea 00 08 00 09 01 00 01 40 01 81', reply)
            caveat = str(app.query_one('#nav-caveat', Label).render())
            self.assertIn('undecoded', caveat)
            self.assertIn('route guidance', caveat)

    async def test_clock_format_submission(self):
        from textual.widgets import RadioButton, RadioSet
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            radio_set = app.query_one('#clock-format', RadioSet)
            buttons = list(radio_set.query(RadioButton))
            buttons[0].value = True  # 12-hour
            await pilot.pause()
            self.assertEqual(session.clock_calls, [True])
            self.assertIn('verify on the watch face',
                          str(app.query_one('#clock-status').render()))

    async def test_q_disconnects_and_quits(self):
        app, session = self._make_app()
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            await pilot.press('q')
            await pilot.pause()
            self.assertEqual(session.close_calls, 1)
            self.assertTrue(app._exit or not app.is_running)

    async def test_session_error_logged_not_raised(self):
        app, session = self._make_app()
        async def boom():
            raise RuntimeError('device vanished')
        session.find_device = boom
        async with app.run_test() as pilot:
            await pilot.click('#connect-btn')
            await pilot.pause()
            await pilot.click('#find-btn')
            await pilot.pause()
            joined = '\n'.join(app.query_one('#log').lines)
            self.assertIn('find device failed', joined)
            self.assertIn('device vanished', joined)


if __name__ == '__main__':
    unittest.main()
