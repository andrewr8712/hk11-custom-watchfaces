"""Session-behaviour tests against the fake transport (no bleak required).

Runs under python3 -m unittest discover -s linux-senders -v without bleak or
textual installed. Bleak-dependent import checks are skipped when bleak is
missing.
"""
import asyncio
import importlib
import importlib.util
import unittest

from hk11_fake_transport import FakeHk11Session
from hk11_protocol import (
    FIND_DEVICE,
    READ_NAVIGATION_STATUS,
    READ_SERIAL,
    clock_format,
    navigation_status_payload,
)
from hk11_transport import (
    DeviceInfo,
    DeviceNotFound,
    NavigationReply,
    NoControlCharacteristic,
    ReplyTimeout,
    SessionError,
    serial_decoder,
)

FAKE_SERIAL = '26062300000000'
SERIAL_REPLY = bytes.fromhex('ab 00 11 ff aa 80') + FAKE_SERIAL.encode('ascii')
NAV_REPLY = bytes.fromhex('ea 00 08 00 09 01 00 01 40 01 81')


def instant_sleep(_seconds):
    return asyncio.sleep(0)


class ScanFilterTest(unittest.IsolatedAsyncioTestCase):
    async def test_scan_applies_name_filter(self):
        session = FakeHk11Session(advertisements=[
            ('11:11:11:11:11:11', 'HK11 PRO Watch'),
            ('22:22:22:22:22:22', 'HK11 PRO Call'),
            ('33:33:33:33:33:33', 'Other Band'),
            ('44:44:44:44:44:44', None),
        ])
        found = await session.scan(timeout=0.1)
        self.assertEqual([device.address for device in found], ['11:11:11:11:11:11'])
        self.assertEqual(found[0].name, 'HK11 PRO Watch')
        self.assertIn(('scan',), session.calls)

    async def test_scan_can_be_configured_to_raise(self):
        session = FakeHk11Session(raise_on={'scan': DeviceNotFound('gone')})
        with self.assertRaises(DeviceNotFound):
            await session.scan()


class ConnectTest(unittest.IsolatedAsyncioTestCase):
    async def test_connect_succeeds_when_notify_available(self):
        session = FakeHk11Session()
        await session.connect('00:11:22:33:44:55', settle_seconds=10.0)
        self.assertTrue(session.connected)
        self.assertEqual(session.settle_count(), 0)

    async def test_connect_settles_once_then_raises_without_notify(self):
        session = FakeHk11Session(notify_available=False, settle_sleeper=instant_sleep)
        with self.assertRaises(NoControlCharacteristic):
            await session.connect('00:11:22:33:44:55',
                                  connect_attempts=3, settle_seconds=10.0)
        self.assertEqual(session.settle_count(), 1)
        self.assertIn(('settle', 10.0), session.calls)
        # one settle, then the next attempt must fail, not settle again
        attempts = [call for call in session.calls if call[0] == 'connect_attempt']
        self.assertEqual(len(attempts), 2)
        self.assertFalse(session.connected)

    async def test_connect_raises_device_not_found_when_invisible(self):
        session = FakeHk11Session(device_visible=False)
        with self.assertRaises(DeviceNotFound):
            await session.connect('00:11:22:33:44:55', connect_attempts=3)

    async def test_connect_can_be_configured_to_raise(self):
        session = FakeHk11Session(raise_on={'connect': SessionError('boom')})
        with self.assertRaises(SessionError):
            await session.connect('00:11:22:33:44:55')


class SubscribeBeforeWriteTest(unittest.IsolatedAsyncioTestCase):
    async def assert_subscribe_first(self, session):
        kinds = [call[0] for call in session.calls]
        self.assertLess(kinds.index('subscribe'), kinds.index('write'))

    async def test_read_serial_subscribes_before_writing(self):
        session = FakeHk11Session(serial_reply=SERIAL_REPLY)
        await session.connect('00:11:22:33:44:55')
        serial = await session.read_serial(reply_timeout=1.0)
        self.assertEqual(serial, FAKE_SERIAL)
        await self.assert_subscribe_first(session)
        self.assertIn(('write', READ_SERIAL), session.calls)

    async def test_navigation_status_subscribes_before_writing(self):
        session = FakeHk11Session(navigation_reply=NAV_REPLY)
        await session.connect('00:11:22:33:44:55')
        reply = await session.navigation_status(reply_timeout=1.0)
        await self.assert_subscribe_first(session)
        self.assertIn(('write', READ_NAVIGATION_STATUS), session.calls)
        self.assertIsInstance(reply, NavigationReply)
        self.assertEqual(reply.raw, NAV_REPLY)
        self.assertEqual(reply.fields, navigation_status_payload(NAV_REPLY))


class NoRetryAfterSubmitTest(unittest.IsolatedAsyncioTestCase):
    async def test_read_serial_timeout_submits_exactly_once(self):
        session = FakeHk11Session(serial_reply=None)
        await session.connect('00:11:22:33:44:55')
        with self.assertRaises(ReplyTimeout):
            await session.read_serial(reply_timeout=0.05)
        serial_writes = [payload for payload in session.writes() if payload == READ_SERIAL]
        self.assertEqual(len(serial_writes), 1, 'a timed-out write must never be re-sent')

    async def test_slow_reply_still_times_out_without_retry(self):
        session = FakeHk11Session(serial_reply=SERIAL_REPLY,
                                  reply_delay=0.2, settle_sleeper=instant_sleep)
        await session.connect('00:11:22:33:44:55')
        with self.assertRaises(ReplyTimeout):
            await session.read_serial(reply_timeout=0.05)
        self.assertEqual(len([w for w in session.writes() if w == READ_SERIAL]), 1)


class FireAndForgetWritesTest(unittest.IsolatedAsyncioTestCase):
    async def test_find_device_writes_without_subscribing(self):
        session = FakeHk11Session()
        await session.connect('00:11:22:33:44:55')
        await session.find_device()
        self.assertEqual(session.writes(), [FIND_DEVICE])
        self.assertNotIn('subscribe', [call[0] for call in session.calls])

    async def test_clock_format_writes_encoded_frame(self):
        session = FakeHk11Session()
        await session.connect('00:11:22:33:44:55')
        await session.clock_format(True)
        self.assertEqual(session.writes(), [clock_format(True)])
        self.assertTrue(session.clock_submitted)
        await session.clock_format(False)
        self.assertEqual(session.writes()[-1], clock_format(False))


class BatteryListenerTest(unittest.IsolatedAsyncioTestCase):
    async def test_battery_listener_invokes_callback_and_never_writes(self):
        received = []
        session = FakeHk11Session(battery_reports=[87], reply_delay=0.01)
        await session.connect('00:11:22:33:44:55')
        await session.start_battery_listener(received.append)
        await asyncio.sleep(0.1)
        self.assertEqual(received, [87])
        self.assertEqual(session.writes(), [], 'battery listener must not send a request')
        self.assertIn(('battery_listen',), session.calls)
        self.assertIn('subscribe', [call[0] for call in session.calls])


class ErrorAndLifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_each_error_class_is_configurable(self):
        cases = {
            'read_serial': ReplyTimeout('scripted'),
            'navigation_status': SessionError('scripted'),
            'find_device': SessionError('scripted'),
            'clock_format': SessionError('scripted'),
            'close': SessionError('scripted'),
        }
        for method, error in cases.items():
            with self.subTest(method=method):
                session = FakeHk11Session(raise_on={method: error})
                await session.connect('00:11:22:33:44:55')
                if method == 'read_serial':
                    invoke = lambda: session.read_serial(reply_timeout=0.1)
                elif method == 'navigation_status':
                    invoke = lambda: session.navigation_status(reply_timeout=0.1)
                elif method == 'clock_format':
                    invoke = lambda: session.clock_format(True)
                else:
                    invoke = getattr(session, method)
                with self.assertRaises(type(error)):
                    await invoke()

    async def test_queries_without_connect_raise_session_error(self):
        session = FakeHk11Session()
        for method, kwargs in (('read_serial', {}), ('navigation_status', {}),
                               ('find_device', {}), ('clock_format', {'twelve_hour': True}),
                               ('start_battery_listener', {'callback': lambda pct: None})):
            with self.subTest(method=method):
                with self.assertRaises(SessionError):
                    await getattr(session, method)(**kwargs)

    async def test_close_is_idempotent(self):
        session = FakeHk11Session()
        await session.connect('00:11:22:33:44:55')
        await session.close()
        await session.close()
        self.assertTrue(session.closed)
        self.assertFalse(session.connected)
        self.assertEqual(len([call for call in session.calls if call[0] == 'close']), 2)


class SerialDecoderTest(unittest.TestCase):
    def test_decoder_accepts_well_formed_aa_reply(self):
        self.assertEqual(serial_decoder(SERIAL_REPLY), FAKE_SERIAL)
        self.assertEqual(serial_decoder(bytearray(SERIAL_REPLY)), FAKE_SERIAL)

    def test_decoder_rejects_other_frames(self):
        for frame in (NAV_REPLY, SERIAL_REPLY[:-1], SERIAL_REPLY + b'\x00',
                      bytes.fromhex('ab 00 03 ff 71 80')):
            self.assertIsNone(serial_decoder(frame))


class TransportImportTest(unittest.TestCase):
    def test_hk11_transport_imports_without_bleak(self):
        module = importlib.import_module('hk11_transport')
        self.assertTrue(hasattr(module, 'Hk11Session'))
        self.assertTrue(hasattr(module, 'DeviceInfo'))
        self.assertTrue(hasattr(module, 'NavigationReply'))

    @unittest.skipUnless(importlib.util.find_spec('bleak'),
                         'bleak is not installed on this machine')
    def test_bleak_transport_is_instantiable(self):
        from hk11_transport import Hk11Session
        self.assertIsInstance(Hk11Session(), Hk11Session)


if __name__ == '__main__':
    unittest.main()
