"""Pure HK11 PRO-A control-frame codecs. This module does not open Bluetooth.

Only clock, find, serial and battery have direct PC evidence. Notification
and reminder encoders mirror Wearfit traffic; they are not PC-verified.
"""
from enum import IntEnum, IntFlag

CONTROL_WRITE = '6e400002-b5a3-f393-e0a9-e50e24dcca9e'
CONTROL_NOTIFY = '6e400003-b5a3-f393-e0a9-e50e24dcca9e'


class NotificationApp(IntEnum):
    PHONE = 0x01
    SMS = 0x03
    WHATSAPP = 0x0A
    GMAIL = 0x0B
    FACEBOOK = 0x10
    INSTAGRAM = 0x12
    OTHER = 0x21
    WEARFIT = 0x22


class Reminder(IntFlag):
    SEDENTARY = 0x01
    DRINK_WATER = 0x02
    OVERLOOK = 0x08
    EXERCISE = 0x10
    MEDICINE = 0x20
    BOOK_READING = 0x40
    TRIP = 0x80


class TimedReminder(IntEnum):
    EXERCISE = 0
    MEDICINE = 1
    BOOK_READING = 2
    TRIP = 3


def _control(opcode: int, payload: bytes = b'') -> bytes:
    return b'\xab' + (3 + len(payload)).to_bytes(2, 'big') + bytes((0xff, opcode, 0x80)) + payload


def _flag(value: bool) -> int:
    if type(value) is not bool:
        raise TypeError('expected a bool')
    return int(value)


FIND_DEVICE = _control(0x71)
READ_SERIAL = _control(0xAA)
READ_NAVIGATION_STATUS = bytes.fromhex('ea 00 03 00 09 01')


def navigation_status_payload(data: bytes) -> bytes | None:
    """Return raw reply fields without assigning unverified meanings to them."""
    if (len(data) > 6 and data[0] == 0xEA and data[3:6] == b'\x00\x09\x01'
            and int.from_bytes(data[1:3], 'big') == len(data) - 3):
        return bytes(data[6:])
    return None


def clock_format(twelve_hour: bool) -> bytes:
    return _control(0x7C, bytes((_flag(twelve_hour),)))


def notification_switch(app: NotificationApp, enabled: bool) -> bytes:
    return _control(0x72, bytes((NotificationApp(app), _flag(enabled))))


NOTIFICATION_CONTENT = 0x02          # observed type byte for a message body
NOTIFICATION_HEADER = 8              # AB len16 FF 72 80 <slot> <type>
FIRST_CHUNK = 20 - NOTIFICATION_HEADER   # 12 payload bytes in write 1
BLOCK_CHUNK = 19                     # 19 payload bytes after a sequence byte
WRITE_SIZE = 20
# The watch clips the message text here and still accepts every write, so a
# sender cannot tell from the protocol that its tail was dropped. Measured on
# hardware: 204 characters in, the first 200 displayed and "ell!" was lost.
NOTIFICATION_TEXT_LIMIT = 200


def truncate_notification(text: str) -> tuple[str, int]:
    """Trim to the watch's text limit; returns (text, dropped_characters)."""
    if not isinstance(text, str):
        raise TypeError('expected str')
    if len(text) <= NOTIFICATION_TEXT_LIMIT:
        return text, 0
    return text[:NOTIFICATION_TEXT_LIMIT], len(text) - NOTIFICATION_TEXT_LIMIT


def notification_content(slot: int, body: str) -> list[bytes]:
    """Encode `setSmartWarnCarryContent` as the 20-byte writes the phone sends.

    Reconstructed from the decompiled builder, not yet observed on a PC capture:
    `AB len16 FF 72 80 <slot> 02 <utf8 body>` with len16 counting the five bytes
    after itself plus the body, then the first 12 body bytes in the header write
    and each later block prefixed by an ascending sequence byte. The app also
    passes the body through `BleUtil.subString`, whose limit is not decoded, so
    long text is the caller's responsibility.
    """
    if type(slot) is not int or not 0 <= slot <= 0xff:
        raise ValueError('notification slot must be a byte')
    if not isinstance(body, str):
        raise TypeError('expected str')
    payload = body.encode('utf-8')
    writes = [b'\xab' + (5 + len(payload)).to_bytes(2, 'big')
              + bytes((0xff, 0x72, 0x80, slot, NOTIFICATION_CONTENT))
              + payload[:FIRST_CHUNK]]
    rest = payload[FIRST_CHUNK:]
    for index, start in enumerate(range(0, len(rest), BLOCK_CHUNK)):
        writes.append(bytes((index,)) + rest[start:start + BLOCK_CHUNK])
    if any(len(write) > WRITE_SIZE for write in writes):
        raise AssertionError('fragmented write exceeds 20 bytes')
    return writes


def reminder_switches(complete_mask: int) -> bytes:
    """Encode complete known state. A caller must not infer state from stale UI."""
    known = sum(Reminder)
    if type(complete_mask) is bool or not isinstance(complete_mask, int) or complete_mask < 0 or complete_mask & ~known:
        raise ValueError('mask includes unverified bits or is not an integer mask')
    return _control(0xA0, bytes((complete_mask, 0x10)))


def timed_reminder(kind: TimedReminder, enabled: bool, hour: int, minute: int) -> bytes:
    """Encode an observed index-0, non-repeating detail packet, not a full toggle sequence."""
    if type(hour) is not int or type(minute) is not int or not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError('invalid reminder time')
    # 0x9E uses the type byte where most control frames have a fixed 0x80.
    payload = bytes((TimedReminder(kind), 0, _flag(enabled), hour, minute, 0x80))
    return bytes.fromhex('ab 00 08 ff 9e') + payload


def parse_battery(data: bytes) -> int | None:
    if len(data) == 8 and data[:7] == bytes.fromhex('ab 00 05 ff 91 80 00') and data[7] <= 100:
        return data[7]
    return None


def parse_serial(data: bytes) -> str | None:
    """Decode the 0xAA serial reply: AB header with opcode 0xAA and ASCII payload."""
    data = bytes(data)
    if (len(data) > 6 and data[0] == 0xAB and data[4] == 0xAA
            and int.from_bytes(data[1:3], 'big') == len(data) - 3):
        try:
            return data[6:].decode('ascii')
        except UnicodeDecodeError:
            return None
    return None
