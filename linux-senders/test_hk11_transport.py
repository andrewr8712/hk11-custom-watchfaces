"""Offline tests of the real session against a one-callback Bleak backend."""
import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from hk11_protocol import CONTROL_NOTIFY, CONTROL_WRITE, READ_NAVIGATION_STATUS, READ_SERIAL
from hk11_transport import Hk11Session, NavigationReply, ReplyTimeout, SessionError

ADDRESS = 'offline-fixture'
SERIAL = '26062300000000'
SERIAL_FRAME = bytes.fromhex('ab 00 11 ff aa 80') + SERIAL.encode('ascii')
NAV_FRAME = bytes.fromhex('ea 00 05 00 09 01 00 02')
BATTERY_FRAME = bytes.fromhex('ab 00 05 ff 91 80 00 4b')


class MockBleakClient:
    """Only the latest callback for the characteristic receives frames."""

    def __init__(self):
        self.is_connected = False
        self.services = SimpleNamespace(get_characteristic=lambda uuid: uuid == CONTROL_NOTIFY)
        self.calls = []
        self.notify_entered = asyncio.Event()
        self.notify_release = asyncio.Event()
        self.notify_release.set()
        self.writes = asyncio.Queue()
        self.write_hook: Callable[[bytes], Awaitable[None]] | None = None
        self.stop_hook: Callable[[], Awaitable[None]] | None = None
        self.disconnect_hook: Callable[[], Awaitable[None]] | None = None
        self.callback: Callable[[object, bytearray], None] | None = None

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, uuid, callback):
        self.calls.append(('start', uuid))
        self.callback = callback
        self.notify_entered.set()
        await self.notify_release.wait()
        self.calls.append(('ready', uuid))

    async def stop_notify(self, uuid):
        self.calls.append(('stop', uuid))
        if self.stop_hook is not None:
            await self.stop_hook()
        self.callback = None

    async def disconnect(self):
        self.calls.append(('disconnect',))
        if self.disconnect_hook is not None:
            await self.disconnect_hook()
        self.is_connected = False
        self.callback = None

    async def write_gatt_char(self, uuid, data, *, response):
        self.calls.append(('write', uuid, data, response))
        self.writes.put_nowait(data)
        if self.write_hook is not None:
            await self.write_hook(data)

    def emit(self, data):
        if self.callback is not None:
            self.callback(None, bytearray(data))


class Hk11TransportTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = MockBleakClient()
        self.bleak_client = Mock(return_value=self.client)
        device = SimpleNamespace(address=ADDRESS)
        bleak = SimpleNamespace(
            BleakScanner=SimpleNamespace(find_device_by_address=AsyncMock(return_value=device)),
            BleakClient=self.bleak_client,
        )
        loader = patch('hk11_transport._load_bleak', return_value=bleak)
        loader.start()
        self.addCleanup(loader.stop)
        self.session = Hk11Session()
        await self.session.connect(ADDRESS, connect_attempts=1)
        self.addAsyncCleanup(self.session.close)

    async def next_write(self):
        return await asyncio.wait_for(self.client.writes.get(), 1)

    async def test_notification_fragments_in_order(self):
        result = await self.session.send_notification('PC', 'hello from linux')
        self.assertEqual(result.writes, 2)
        self.assertEqual(result.truncated, 0)
        first = await self.next_write()
        second = await self.next_write()
        self.assertEqual(first[:8], bytes.fromhex('ab 00 18 ff 72 80 21 02'.replace(' ', '')))
        self.assertEqual(first[8:], b'PC:hello fro')
        self.assertEqual(second, b'\x00m linux')
        self.assertTrue(self.client.writes.empty())

    async def test_notification_trims_text_at_watch_limit(self):
        result = await self.session.send_notification('PC', 'x' * 250)
        self.assertEqual(result.truncated, 50)
        first = await self.next_write()
        self.assertEqual(int.from_bytes(first[1:3], 'big'), 5 + 203)   # 'PC:' + 200 chars
        self.assertEqual(result.writes, 1 + -(-(203 - 12) // 19))
        for _ in range(result.writes - 1):
            await self.next_write()
        self.assertTrue(self.client.writes.empty())

    async def test_notification_uses_requested_slot_and_requires_connection(self):
        await self.session.send_notification('T', 'b', slot=0x03)
        frame = await self.next_write()
        self.assertEqual(frame[6], 0x03)
        await self.session.close()
        with self.assertRaises(SessionError):
            await self.session.send_notification('PC', 'x')

    async def test_battery_first_concurrent_startup_and_queries(self):
        self.client.notify_release.clear()
        received = []
        battery = asyncio.create_task(self.session.start_battery_listener(received.append))
        await asyncio.wait_for(self.client.notify_entered.wait(), 1)
        serial = asyncio.create_task(self.session.read_serial(reply_timeout=1))
        nav = asyncio.create_task(self.session.navigation_status(reply_timeout=1))
        await asyncio.sleep(0)
        self.assertEqual(self.client.calls, [('start', CONTROL_NOTIFY)])
        self.client.emit(BATTERY_FRAME)  # startup delivery is not lost
        self.client.notify_release.set()
        await asyncio.wait_for(battery, 1)
        self.assertEqual(await self.next_write(), READ_SERIAL)
        self.client.emit(NAV_FRAME)  # wrong opcode for the current request
        self.client.emit(BATTERY_FRAME)
        await asyncio.sleep(0)
        self.assertFalse(serial.done())
        self.assertTrue(self.client.writes.empty())
        self.client.emit(SERIAL_FRAME)
        self.assertEqual(await asyncio.wait_for(serial, 1), SERIAL)
        self.assertEqual(await self.next_write(), READ_NAVIGATION_STATUS)
        self.client.emit(NAV_FRAME)
        self.assertEqual(await asyncio.wait_for(nav, 1), NavigationReply(NAV_FRAME, b'\x00\x02'))
        self.client.emit(BATTERY_FRAME)
        self.assertEqual(received, [75, 75, 75])
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('ready', CONTROL_NOTIFY),
            ('write', CONTROL_WRITE, READ_SERIAL, False),
            ('write', CONTROL_WRITE, READ_NAVIGATION_STATUS, False),
        ])

    async def test_query_first_startup_with_battery_and_inline_reply(self):
        self.client.notify_release.clear()

        async def reply_while_writing(_request):
            self.client.emit(BATTERY_FRAME)
            self.client.emit(SERIAL_FRAME)

        self.client.write_hook = reply_while_writing
        serial = asyncio.create_task(self.session.read_serial(reply_timeout=1))
        await asyncio.wait_for(self.client.notify_entered.wait(), 1)
        received = []
        battery = asyncio.create_task(self.session.start_battery_listener(received.append))
        await asyncio.sleep(0)
        self.assertFalse(battery.done())
        self.assertEqual(self.client.calls, [('start', CONTROL_NOTIFY)])
        self.client.notify_release.set()
        await asyncio.wait_for(battery, 1)
        self.assertEqual(await asyncio.wait_for(serial, 1), SERIAL)
        duplicate = Mock()
        await self.session.start_battery_listener(duplicate)
        self.client.emit(BATTERY_FRAME)
        duplicate.assert_not_called()
        self.assertEqual(received, [75, 75])
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('ready', CONTROL_NOTIFY),
            ('write', CONTROL_WRITE, READ_SERIAL, False),
        ])

    async def test_reply_timeout_writes_once_and_next_query_still_works(self):
        received = []
        await self.session.start_battery_listener(received.append)
        with self.assertRaises(ReplyTimeout):
            await self.session.read_serial(reply_timeout=0)
        self.assertEqual(await self.next_write(), READ_SERIAL)
        self.assertTrue(self.client.writes.empty())
        self.client.emit(SERIAL_FRAME)  # no query is waiting now
        self.client.emit(BATTERY_FRAME)
        nav = asyncio.create_task(self.session.navigation_status(reply_timeout=1))
        self.assertEqual(await self.next_write(), READ_NAVIGATION_STATUS)
        self.client.emit(NAV_FRAME)
        self.assertEqual((await asyncio.wait_for(nav, 1)).raw, NAV_FRAME)
        self.assertEqual(received, [75])
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('ready', CONTROL_NOTIFY),
            ('write', CONTROL_WRITE, READ_SERIAL, False),
            ('write', CONTROL_WRITE, READ_NAVIGATION_STATUS, False),
        ])

    async def test_write_timeout_does_not_retry_submission(self):
        self.session.WRITE_GUARD_SECONDS = 0.01

        async def stall(_request):
            await asyncio.Event().wait()

        self.client.write_hook = stall
        with self.assertRaisesRegex(SessionError, 'control write timed out'):
            await asyncio.wait_for(self.session.read_serial(), 1)
        self.assertEqual(await self.next_write(), READ_SERIAL)
        self.assertTrue(self.client.writes.empty())

    async def test_start_timeout_does_not_write_or_register_again(self):
        self.session.NOTIFY_GUARD_SECONDS = 0.01
        self.client.notify_release.clear()
        for operation in (self.session.read_serial, self.session.navigation_status):
            with self.assertRaisesRegex(SessionError, 'starting control notifications timed out'):
                await asyncio.wait_for(operation(), 1)
        self.assertEqual(self.client.calls, [('start', CONTROL_NOTIFY)])
        await self.session.close()
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('stop', CONTROL_NOTIFY), ('disconnect',),
        ])

    async def test_query_queue_timeout_does_not_write(self):
        serial = asyncio.create_task(self.session.read_serial(reply_timeout=1))
        self.assertEqual(await self.next_write(), READ_SERIAL)
        self.session.QUERY_QUEUE_GUARD_SECONDS = 0.01
        with self.assertRaisesRegex(SessionError, 'waiting for the previous query timed out'):
            await asyncio.wait_for(self.session.navigation_status(), 1)
        self.assertTrue(self.client.writes.empty())
        self.client.emit(SERIAL_FRAME)
        self.assertEqual(await asyncio.wait_for(serial, 1), SERIAL)

    async def test_close_releases_pending_query_and_detaches_old_callback(self):
        received = []
        await self.session.start_battery_listener(received.append)
        old_callback = self.client.callback
        assert old_callback is not None
        serial = asyncio.create_task(self.session.read_serial())
        self.assertEqual(await self.next_write(), READ_SERIAL)
        nav = asyncio.create_task(self.session.navigation_status())
        await asyncio.sleep(0)
        await self.session.close()
        await self.session.close()
        results = await asyncio.wait_for(asyncio.gather(serial, nav, return_exceptions=True), 1)
        for result in results:
            self.assertIsInstance(result, SessionError)
            self.assertEqual(str(result), 'session closed')
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('ready', CONTROL_NOTIFY),
            ('write', CONTROL_WRITE, READ_SERIAL, False),
            ('stop', CONTROL_NOTIFY), ('disconnect',),
        ])
        self.bleak_client.return_value = MockBleakClient()
        await self.session.connect(ADDRESS, connect_attempts=1)
        new_received = []
        await self.session.start_battery_listener(new_received.append)
        old_callback(None, bytearray(BATTERY_FRAME))
        self.bleak_client.return_value.emit(BATTERY_FRAME)
        self.assertEqual(received, [])
        self.assertEqual(new_received, [75])

    async def test_cleanup_operations_are_bounded(self):
        self.session.CLEANUP_GUARD_SECONDS = 0.01
        await self.session.start_battery_listener(Mock())

        async def stall():
            await asyncio.Event().wait()

        self.client.stop_hook = self.client.disconnect_hook = stall
        await asyncio.wait_for(self.session.close(), 1)
        self.assertEqual(self.client.calls[-2:], [('stop', CONTROL_NOTIFY), ('disconnect',)])

    async def test_cancelled_startup_waiter_does_not_cancel_shared_subscription(self):
        self.client.notify_release.clear()
        listener = asyncio.create_task(self.session.start_battery_listener(Mock()))
        await asyncio.wait_for(self.client.notify_entered.wait(), 1)
        serial = asyncio.create_task(self.session.read_serial(reply_timeout=1))
        listener.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await listener
        self.client.notify_release.set()
        self.assertEqual(await self.next_write(), READ_SERIAL)
        self.client.emit(SERIAL_FRAME)
        self.assertEqual(await asyncio.wait_for(serial, 1), SERIAL)
        self.assertEqual(self.client.calls, [
            ('start', CONTROL_NOTIFY), ('ready', CONTROL_NOTIFY),
            ('write', CONTROL_WRITE, READ_SERIAL, False),
        ])
