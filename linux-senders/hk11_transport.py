"""Real Bleak BLE transport for the HK11 PRO-A, implementing the Hk11Session
contract from CONTRACT.md.

Bleak is imported lazily inside functions, so this module can be imported on
machines where bleak is not installed (import only fails when a session
method actually needs it).

Rules carried over from the hardware playbook:
- subscribe before every query write;
- never re-send a write that was already submitted (no retry after submit);
- bounded timeouts everywhere;
- no MAC address or serial number is ever printed or logged by this module.

Serial reply decoding: the CLI layer owns `parse_serial` in hk11_protocol.py.
`read_serial` prefers that function when present and falls back to the local
minimal `serial_decoder` hook (which callers may replace) until it lands.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from hk11_protocol import (
    CONTROL_NOTIFY,
    CONTROL_WRITE,
    FIND_DEVICE,
    READ_NAVIGATION_STATUS,
    READ_SERIAL,
    clock_format,
    navigation_status_payload,
    notification_content,
    parse_battery,
    truncate_notification,
)

logger = logging.getLogger(__name__)

DEVICE_NAME_MARK = 'HK11 PRO'      # local name must contain this
EXCLUDED_NAME_MARK = 'Call'        # and must not contain this (audio device)
_Decoded = TypeVar('_Decoded', str, bytes)
_PendingReply = tuple[Callable[[bytes], Any], asyncio.Future[tuple[bytes, Any] | None]]


class SessionError(Exception):
    """Base class for HK11 session failures."""


class DeviceNotFound(SessionError):
    """The device was never found by scan/connect."""


class NoControlCharacteristic(SessionError):
    """Connected, but the control notification characteristic is absent."""


class ReplyTimeout(SessionError):
    """Subscribed, wrote the query once, and no matching reply arrived."""


@dataclass
class DeviceInfo:
    address: str
    name: str | None = None


@dataclass
class NavigationReply:
    raw: bytes        # full EA reply frame
    fields: bytes     # payload fields after the 6-byte header (undecoded)


@dataclass(frozen=True)
class NotificationSend:
    """Outcome of one notification push: writes submitted, characters trimmed."""
    writes: int
    truncated: int = 0


def serial_decoder(data: bytes) -> str | None:
    """Minimal fallback decode of an 0xAA serial reply frame.

    Returns the ASCII payload, or None when the frame is not a well-formed
    0xAA reply. Replaced automatically by hk11_protocol.parse_serial once the
    CLI layer provides it (see read_serial).
    """
    if (len(data) > 6 and data[0] == 0xAB and data[3] == 0xFF and data[4] == 0xAA
            and data[5] == 0x80
            and int.from_bytes(data[1:3], 'big') == len(data) - 3):
        try:
            return data[6:].decode('ascii')
        except UnicodeDecodeError:
            return None
    return None


def _load_bleak():
    try:
        import bleak  # imported lazily: module import must work without bleak
    except ImportError as error:
        raise SessionError('bleak is not installed; the real transport is unavailable') from error
    return bleak


def _serial_decoder():
    """Prefer the CLI layer's parse_serial when it exists."""
    import hk11_protocol
    preferred = getattr(hk11_protocol, 'parse_serial', None)
    if preferred is not None:
        return preferred
    return serial_decoder


class Hk11Session:
    """Bleak-backed implementation of the Hk11Session interface."""

    WRITE_GUARD_SECONDS = 5.0
    NOTIFY_GUARD_SECONDS = 5.0
    QUERY_QUEUE_GUARD_SECONDS = 30.0
    CLEANUP_GUARD_SECONDS = 5.0
    FRAGMENT_GAP_SECONDS = 0.06      # between fragmented notification writes

    def __init__(self) -> None:
        self._client = None
        self._battery_handler: Callable[[int], None] | None = None
        self._notify_task: asyncio.Task[None] | None = None
        self._query_lock = asyncio.Lock()
        self._pending_reply: _PendingReply | None = None
        self._settled = False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    # -- discovery ---------------------------------------------------------

    async def scan(self, timeout: float = 8.0) -> list[DeviceInfo]:
        bleak = _load_bleak()
        devices = await asyncio.wait_for(
            bleak.BleakScanner.discover(timeout=timeout), timeout + 2.0)
        results: list[DeviceInfo] = []
        for device in devices:
            name = device.name
            if not name or EXCLUDED_NAME_MARK in name:
                continue
            if DEVICE_NAME_MARK in name:
                results.append(DeviceInfo(address=device.address, name=name))
        return results

    async def connect(self, address: str, *, timeout: float = 12.0,
                      connect_attempts: int = 3,
                      settle_seconds: float = 10.0) -> None:
        bleak = _load_bleak()
        for attempt in range(1, connect_attempts + 1):
            device = await asyncio.wait_for(
                bleak.BleakScanner.find_device_by_address(address, timeout=timeout),
                timeout + 2.0)
            if device is None:
                logger.debug('connect attempt %d: watch not discovered', attempt)
                continue
            try:
                client = bleak.BleakClient(device, pair=False, timeout=timeout)
                await client.connect()
            except Exception:
                logger.debug('connect attempt %d failed', attempt)
                continue
            if client.services.get_characteristic(CONTROL_NOTIFY) is None:
                await client.disconnect()
                if not self._settled:
                    self._settled = True
                    logger.debug('control notify missing; settling once before retry')
                    await asyncio.sleep(settle_seconds)
                    continue
                raise NoControlCharacteristic(
                    'connected but control notification characteristic is missing')
            self._client = client
            return
        raise DeviceNotFound('watch was not found in any connect attempt')

    # -- long-lived listener -----------------------------------------------

    async def start_battery_listener(self, callback: Callable[[int], None]) -> None:
        client = self._require_connected()
        if self._battery_handler is None:
            # Register before subscribing: the backend may deliver a frame
            # before start_notify returns. The first listener owns the slot.
            self._battery_handler = callback
        await self._ensure_notifications(client)

    # -- queries (subscribe first, write once, never re-send) --------------

    async def read_serial(self, *, reply_timeout: float = 8.0) -> str:
        _raw, serial = await self._query(READ_SERIAL, _serial_decoder(), reply_timeout)
        return serial

    async def navigation_status(self, *, reply_timeout: float = 8.0) -> NavigationReply:
        raw, fields = await self._query(
            READ_NAVIGATION_STATUS, navigation_status_payload, reply_timeout)
        return NavigationReply(raw=raw, fields=fields)

    # -- fire-and-forget writes (no reply expected, no subscribe needed) ----

    async def find_device(self) -> None:
        await self._write(self._require_connected(), FIND_DEVICE)

    async def clock_format(self, twelve_hour: bool) -> None:
        await self._write(self._require_connected(), clock_format(twelve_hour))

    async def send_notification(self, title: str, text: str, *, slot: int = 0x21) -> NotificationSend:
        """Push one notification body; reports writes sent and characters dropped.

        The watch splits on the first colon it is given, so the body is sent as
        `title:text` the way Wearfit does. Text beyond the watch's 200-character
        display limit is trimmed here, because the watch accepts it and clips it
        silently. Frames are written in order with a short gap and never re-sent.
        """
        client = self._require_connected()
        body, dropped = truncate_notification(text)
        frames = notification_content(slot, f'{title}:{body}')
        for frame in frames:
            await self._write(client, frame)
            await asyncio.sleep(self.FRAGMENT_GAP_SECONDS)
        return NotificationSend(writes=len(frames), truncated=dropped)

    async def send_barrage(self, data: bytes, text: str, progress) -> None:
        from hk11_barrage import transfer

        client = self._require_connected()
        await self._ensure_notifications(client)
        await transfer(client, data, text, progress)

    # -- teardown -----------------------------------------------------------

    async def close(self) -> None:
        client, self._client = self._client, None
        notify_task, self._notify_task = self._notify_task, None
        pending, self._pending_reply = self._pending_reply, None
        if pending is not None and not pending[1].done():
            pending[1].set_result(None)
        self._battery_handler = None
        self._settled = False
        if client is None:
            return
        try:
            if notify_task is not None:
                try:
                    # Let bounded startup settle before stopping. Even a
                    # failed start may have installed the callback in Bleak.
                    await asyncio.shield(notify_task)
                except Exception:
                    pass
                if client.is_connected:
                    try:
                        await asyncio.wait_for(client.stop_notify(CONTROL_NOTIFY),
                                               self.CLEANUP_GUARD_SECONDS)
                    except Exception:
                        logger.debug('stop_notify failed during close')
        finally:
            if client.is_connected:
                try:
                    await asyncio.wait_for(client.disconnect(), self.CLEANUP_GUARD_SECONDS)
                except Exception:
                    logger.debug('disconnect failed during close')

    # -- internals -----------------------------------------------------------

    def _require_connected(self):
        if self._client is None:
            raise SessionError('not connected')
        return self._client

    async def _ensure_notifications(self, client) -> None:
        if client is not self._client:
            raise SessionError('session closed')
        if self._notify_task is None:
            # Publish the shared task before yielding. Cancelling one waiter
            # must not cancel startup for the other. Keep a failed task too:
            # after partial registration, only close may touch the subscription.
            self._notify_task = asyncio.create_task(self._start_notifications(client))
            self._notify_task.add_done_callback(self._observe_notify_failure)
        await asyncio.shield(self._notify_task)
        if client is not self._client:
            raise SessionError('session closed')

    @staticmethod
    def _observe_notify_failure(task: asyncio.Task[None]) -> None:
        # The task may outlive all its waiters. Reading the exception does
        # not prevent a later await (including close) from seeing it.
        if not task.cancelled():
            task.exception()

    async def _start_notifications(self, client) -> None:
        def receive(_sender, data: bytearray) -> None:
            if client is self._client:
                self._dispatch_notification(bytes(data))

        try:
            await asyncio.wait_for(client.start_notify(CONTROL_NOTIFY, receive),
                                   self.NOTIFY_GUARD_SECONDS)
        except asyncio.TimeoutError:
            raise SessionError('starting control notifications timed out') from None

    def _dispatch_notification(self, data: bytes) -> None:
        callback = self._battery_handler
        if callback is not None:
            percentage = parse_battery(data)
            if percentage is not None:
                try:
                    callback(percentage)
                except Exception:
                    logger.debug('battery callback raised')
                return
        if self._pending_reply is not None:
            decode, future = self._pending_reply
            if not future.done():
                value = decode(data)
                if value is not None:
                    future.set_result((data, value))

    async def _write(self, client, data: bytes, *, pending_reply: _PendingReply | None = None) -> None:
        """Submit one write without response. Never retried after submission."""
        async def submit() -> None:
            if client is not self._client:
                raise SessionError('session closed')
            if pending_reply is not None:
                # Arm immediately before submission, including for replies
                # that arrive before the write coroutine returns.
                self._pending_reply = pending_reply
            await client.write_gatt_char(CONTROL_WRITE, data, response=False)

        try:
            await asyncio.wait_for(submit(), self.WRITE_GUARD_SECONDS)
        except asyncio.TimeoutError:
            raise SessionError('control write timed out') from None

    async def _query(self, request: bytes, decode: Callable[[bytes], _Decoded | None],
                     reply_timeout: float) -> tuple[bytes, _Decoded]:
        """Subscribe, submit the request once, wait for one matching reply.

        Returns (raw_frame, decoded_value). Raises ReplyTimeout when no
        matching reply arrives within reply_timeout; the write is never
        re-sent.
        """
        client = self._require_connected()
        try:
            await asyncio.wait_for(self._query_lock.acquire(), self.QUERY_QUEUE_GUARD_SECONDS)
        except asyncio.TimeoutError:
            raise SessionError('waiting for the previous query timed out') from None
        try:
            await self._ensure_notifications(client)
            future: asyncio.Future[tuple[bytes, _Decoded] | None] = (
                asyncio.get_running_loop().create_future())
            try:
                await self._write(client, request, pending_reply=(decode, future))
                try:
                    reply = await asyncio.wait_for(future, reply_timeout)
                except asyncio.TimeoutError:
                    raise ReplyTimeout('no matching reply within the timeout window') from None
                if reply is None:
                    raise SessionError('session closed')
                return reply
            finally:
                self._pending_reply = None
                future.cancel()
        finally:
            self._query_lock.release()
