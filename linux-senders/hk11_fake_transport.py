"""In-memory FakeHk11Session implementing the same Hk11Session interface as
hk11_transport.Hk11Session, for tests and subprocess injection
(HK11_SESSION_MODULE=hk11_fake_transport). No Bluetooth, no bleak.

Scriptable behaviour:
- advertisements: list of (address, name) pairs fed through the same scan
  filter as the real transport (name contains 'HK11 PRO', excludes 'Call');
- notify_available / device_visible: exercise the settle path and
  DeviceNotFound;
- serial_reply / navigation_reply: canned notification frames delivered to
  subscribers after reply_delay seconds;
- battery_reports: percentages pushed to the battery listener callback;
- raise_on: {method_name: exception} to make any method raise a specific
  error class;
- settle_sleeper: replaces asyncio.sleep so tests don't wait 10 seconds.

Call order is recorded in `calls` as tuples, e.g. ('subscribe',),
('write', b'...'), ('settle', 10.0), so tests can assert subscribe-before-write
ordering and that a timed-out write was submitted exactly once.
"""
from __future__ import annotations

import asyncio

from hk11_protocol import (
    FIND_DEVICE,
    READ_NAVIGATION_STATUS,
    READ_SERIAL,
    clock_format as encode_clock_format,
    navigation_status_payload,
    notification_content as encode_notification_content,
    truncate_notification,
)
from hk11_transport import (
    DeviceInfo,
    DeviceNotFound,
    NavigationReply,
    NoControlCharacteristic,
    NotificationSend,
    ReplyTimeout,
    SessionError,
    DEVICE_NAME_MARK,
    EXCLUDED_NAME_MARK,
    serial_decoder,
)

CONTROLLER_UUID = 'fake-controller'
NOTIFY_UUID = 'fake-notify'

# Obviously fake canned data (see CONTRACT.md privacy rules).
FAKE_SERIAL = '26062300000000'


def _make_serial_reply(serial: str) -> bytes:
    payload = serial.encode('ascii')
    return bytes((0xAB,)) + (3 + len(payload)).to_bytes(2, 'big') \
        + bytes((0xFF, 0xAA, 0x80)) + payload


SERIAL_REPLY = _make_serial_reply(FAKE_SERIAL)
NAVIGATION_REPLY = bytes.fromhex('ea 00 08 00 09 01 00 01 40 01 81')


class FakeHk11Session:
    def __init__(self, *, advertisements=None, device_visible=True,
                 notify_available=True, settle_sleeper=None, serial_reply=None,
                 navigation_reply=None, battery_reports=None, reply_delay=None,
                 raise_on=None) -> None:
        self.advertisements = list(advertisements if advertisements is not None
                                   else [('00:11:22:33:44:55', 'HK11 PRO Watch')])
        self.device_visible = device_visible
        self.notify_available = notify_available
        self._sleep = settle_sleeper or asyncio.sleep
        self.serial_reply = SERIAL_REPLY if serial_reply is None else serial_reply
        self.navigation_reply = NAVIGATION_REPLY if navigation_reply is None \
            else navigation_reply
        self.battery_reports = [76] if battery_reports is None else list(battery_reports)
        self.reply_delay = 0.05 if reply_delay is None else reply_delay
        self.raise_on = dict(raise_on or {})
        self.calls: list[tuple] = []
        self.connected = False
        self.closed = False
        self.clock_submitted: bool | None = None
        self.notifications: list[list[bytes]] = []
        self._subscribers: list = []
        self._battery_listener_active = False
        self._tasks: list[asyncio.Task] = []

    # -- helpers -------------------------------------------------------------

    def _maybe_raise(self, method: str) -> None:
        error = self.raise_on.get(method)
        if error is not None:
            raise error

    def _require_connected(self) -> None:
        if not self.connected:
            raise SessionError('fake session is not connected')

    def writes(self) -> list[bytes]:
        return [call[1] for call in self.calls if call[0] == 'write']

    def settle_count(self) -> int:
        return sum(1 for call in self.calls if call[0] == 'settle')

    # -- interface -----------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self.connected

    async def send_barrage(self, data: bytes, text: str, progress) -> None:
        self._require_connected()
        self._maybe_raise('send_barrage')
        self.calls.append(('send_barrage', len(data)))
        block_count = (len(data) + 4095) // 4096
        for index in range(block_count):
            await self._sleep(self.reply_delay)
            progress(index + 1, block_count)

    async def scan(self, timeout: float = 8.0) -> list[DeviceInfo]:
        self._maybe_raise('scan')
        self.calls.append(('scan',))
        results: list[DeviceInfo] = []
        for address, name in self.advertisements:
            if not name or EXCLUDED_NAME_MARK in name:
                continue
            if DEVICE_NAME_MARK in name:
                results.append(DeviceInfo(address=address, name=name))
        return results

    async def connect(self, address: str, *, timeout: float = 12.0,
                      connect_attempts: int = 3,
                      settle_seconds: float = 10.0) -> None:
        self._maybe_raise('connect')
        if not self.device_visible or address not in {a for a, _ in self.advertisements}:
            self.calls.append(('connect', address, 'not-found'))
            raise DeviceNotFound('fake watch never advertised')
        settled = False
        for attempt in range(1, connect_attempts + 1):
            self.calls.append(('connect_attempt', attempt))
            if self.notify_available:
                self.calls.append(('connect', address, 'ok'))
                self.connected = True
                return
            if not settled:
                settled = True
                self.calls.append(('settle', settle_seconds))
                await self._sleep(settle_seconds)
                continue
            self.calls.append(('connect', address, 'no-control-characteristic'))
            raise NoControlCharacteristic('fake watch has no control notify')
        self.calls.append(('connect', address, 'not-found'))
        raise DeviceNotFound('fake watch was not found in any attempt')

    async def start_battery_listener(self, callback) -> None:
        self._maybe_raise('start_battery_listener')
        self._require_connected()
        if self._battery_listener_active:
            return
        self._battery_listener_active = True
        self.calls.append(('battery_listen',))
        await self._subscribe()
        if self.battery_reports:
            self._tasks.append(asyncio.create_task(self._deliver_battery(callback)))

    async def _deliver_battery(self, callback) -> None:
        for percentage in self.battery_reports:
            if self.reply_delay:
                await self._sleep(self.reply_delay)
            callback(percentage)

    async def read_serial(self, *, reply_timeout: float = 8.0) -> str:
        self._maybe_raise('read_serial')
        _raw, serial = await self._query(READ_SERIAL, serial_decoder, reply_timeout)
        return serial

    async def navigation_status(self, *, reply_timeout: float = 8.0) -> NavigationReply:
        self._maybe_raise('navigation_status')
        raw, fields = await self._query(
            READ_NAVIGATION_STATUS, navigation_status_payload, reply_timeout)
        return NavigationReply(raw=raw, fields=fields)

    async def find_device(self) -> None:
        self._maybe_raise('find_device')
        self._require_connected()
        self.calls.append(('write', FIND_DEVICE))

    async def clock_format(self, twelve_hour: bool) -> None:
        self._maybe_raise('clock_format')
        self._require_connected()
        self.clock_submitted = twelve_hour
        self.calls.append(('write', encode_clock_format(twelve_hour)))

    async def send_notification(self, title: str, text: str, *, slot: int = 0x21):
        self._maybe_raise('send_notification')
        self._require_connected()
        body, dropped = truncate_notification(text)
        frames = encode_notification_content(slot, f'{title}:{body}')
        for frame in frames:
            self.calls.append(('write', frame))
        self.notifications.append(frames)
        return NotificationSend(writes=len(frames), truncated=dropped)

    async def close(self) -> None:
        self._maybe_raise('close')
        self.calls.append(('close',))
        self.connected = False
        self.closed = True
        self._battery_listener_active = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        self._subscribers.clear()

    # -- fake internals --------------------------------------------------------

    async def _subscribe(self) -> None:
        self.calls.append(('subscribe',))

    def _deliver(self, data: bytes) -> None:
        for handler in list(self._subscribers):
            handler(None, data)

    def _reply_for(self, request: bytes) -> bytes | None:
        if request == READ_SERIAL:
            return self.serial_reply
        if request == READ_NAVIGATION_STATUS:
            return self.navigation_reply
        return None

    async def _query(self, request: bytes, decode, reply_timeout: float):
        self._require_connected()
        await self._subscribe()                      # subscribe before the write
        self.calls.append(('write', bytes(request)))
        self._maybe_raise('write')
        reply = self._reply_for(request)
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()

        def handler(_sender, data: bytes) -> None:
            if decode(data) is not None and not future.done():
                future.set_result(data)

        self._subscribers.append(handler)
        if reply is not None:
            self._tasks.append(asyncio.create_task(self._deliver_later(reply)))
        try:
            raw = await asyncio.wait_for(future, reply_timeout)
        except asyncio.TimeoutError:
            # The write was submitted exactly once; never re-sent.
            raise ReplyTimeout('fake session: no matching reply in window') from None
        return raw, decode(raw)

    async def _deliver_later(self, reply: bytes) -> None:
        if self.reply_delay:
            await asyncio.sleep(self.reply_delay)  # not the settle sleeper
        self._deliver(reply)
