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
from dataclasses import dataclass

from hk11_protocol import (
    CONTROL_NOTIFY,
    CONTROL_WRITE,
    FIND_DEVICE,
    READ_NAVIGATION_STATUS,
    READ_SERIAL,
    clock_format,
    navigation_status_payload,
    parse_battery,
)

logger = logging.getLogger(__name__)

DEVICE_NAME_MARK = 'HK11 PRO'      # local name must contain this
EXCLUDED_NAME_MARK = 'Call'        # and must not contain this (audio device)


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

    WRITE_GUARD_SECONDS = 5.0   # bounded guard around each write

    def __init__(self) -> None:
        self._client = None
        self._battery_handler = None
        self._settled = False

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

    async def start_battery_listener(self, callback) -> None:
        self._require_connected()
        if self._battery_handler is not None:
            return

        def receive(_sender, data: bytes) -> None:
            percentage = parse_battery(data)
            if percentage is not None:
                try:
                    callback(percentage)
                except Exception:
                    logger.debug('battery callback raised', exc_info=True)

        await self._client.start_notify(CONTROL_NOTIFY, receive)
        self._battery_handler = receive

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
        self._require_connected()
        await self._write(FIND_DEVICE)

    async def clock_format(self, twelve_hour: bool) -> None:
        self._require_connected()
        await self._write(clock_format(twelve_hour))

    # -- teardown -----------------------------------------------------------

    async def close(self) -> None:
        client, self._client = self._client, None
        self._battery_handler = None
        self._settled = False
        if client is None or not getattr(client, 'is_connected', False):
            return
        try:
            await client.disconnect()
        except Exception:
            logger.debug('disconnect raised during close', exc_info=True)

    # -- internals -----------------------------------------------------------

    def _require_connected(self) -> None:
        if self._client is None:
            raise SessionError('not connected')

    async def _write(self, data: bytes) -> None:
        """Submit one write without response. Never retried after submission."""
        try:
            await asyncio.wait_for(
                self._client.write_gatt_char(CONTROL_WRITE, data, response=False),
                self.WRITE_GUARD_SECONDS)
        except asyncio.TimeoutError:
            raise SessionError('control write timed out') from None

    async def _query(self, request: bytes, decode, reply_timeout: float):
        """Subscribe, submit the request once, wait for one matching reply.

        Returns (raw_frame, decoded_value). Raises ReplyTimeout when no
        matching reply arrives within reply_timeout; the write is never
        re-sent.
        """
        self._require_connected()
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()

        def receive(_sender, data: bytes) -> None:
            value = decode(data)
            if value is not None and not future.done():
                future.set_result(data)

        # Subscribe strictly before the query write.
        await self._client.start_notify(CONTROL_NOTIFY, receive)
        try:
            await self._write(request)
            raw = await asyncio.wait_for(future, reply_timeout)
        except asyncio.TimeoutError:
            raise ReplyTimeout('no matching reply within the timeout window') from None
        finally:
            if self._battery_handler is None:
                try:
                    await self._client.stop_notify(CONTROL_NOTIFY)
                except Exception:
                    logger.debug('stop_notify raised after query', exc_info=True)
        return raw, decode(raw)
