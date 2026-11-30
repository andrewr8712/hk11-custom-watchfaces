"""Notification probe: observe 0x72 traffic, read the switches, or push one message.

Default is read-only: subscribe to the control characteristic and print inbound
frames for a few seconds. `--toggle` writes a per-app switch; `--send-text`
writes a message body. Both change observable watch state, so state the intent
before running and restore the switch afterwards.

`--dry-run` prints the exact writes and never opens Bluetooth.
"""
import argparse
import asyncio

from hk11_protocol import (
    CONTROL_NOTIFY, CONTROL_WRITE, NotificationApp, notification_content,
    notification_switch,
)

SLOT_NAMES = {int(app): app.name for app in NotificationApp}


def plan(args) -> list[bytes]:
    writes = []
    if args.send_text is not None:
        writes.extend(notification_content(args.slot, args.send_text))
    if args.toggle is not None:
        writes.append(notification_switch(NotificationApp[args.toggle], args.toggle_on))
    return writes


def describe(writes: list[bytes]) -> str:
    lines = []
    for index, write in enumerate(writes):
        kind = 'header' if index == 0 else f'block {write[0]:02x}'
        lines.append(f'{index}: {kind:<8} {len(write):2d} bytes  {write.hex(" ")}')
    return '\n'.join(lines)


class ChannelNotReady(Exception):
    """Connected, but the control characteristics were not resolved this time."""


async def run(address: str, writes: list[bytes], listen: float) -> None:
    from bleak import BleakClient, BleakScanner
    from bleak.exc import BleakError

    for attempt in range(1, 4):
        device = await BleakScanner.find_device_by_address(address, timeout=8)
        submitted = False
        if device is not None:
            try:
                async with BleakClient(device, pair=False, timeout=12) as client:
                    if not (client.services.get_characteristic(CONTROL_NOTIFY)
                            and client.services.get_characteristic(CONTROL_WRITE)):
                        raise ChannelNotReady
                    inbound = []

                    def receive(_sender, data):
                        inbound.append(bytes(data))
                        print(f'watch -> {bytes(data).hex(" ")}', flush=True)

                    await client.start_notify(CONTROL_NOTIFY, receive)
                    for write in writes:
                        submitted = True
                        await client.write_gatt_char(CONTROL_WRITE, write, response=False)
                        await asyncio.sleep(0.05)
                    if writes:
                        print(f'Wrote {len(writes)} frame(s).', flush=True)
                    else:
                        print(f'Listening for {listen:g}s (read-only).', flush=True)
                    await asyncio.sleep(listen)
                    if not inbound:
                        print('No inbound frames during the window.', flush=True)
                    return
            except BleakError:
                if submitted:
                    raise
            except ChannelNotReady:
                if submitted:
                    raise
                print('Connected without the control service this time.', flush=True)
        print(f'Control channel unavailable on attempt {attempt}/3.', flush=True)
        await asyncio.sleep(2)
    raise SystemExit('No control channel. Nothing written.')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('address', nargs='?', help='watch BLE address; omit with --dry-run')
    parser.add_argument('--slot', type=lambda value: int(value, 0), default=0x21,
                        help=f'message slot, default 0x21 Other ({SLOT_NAMES})')
    parser.add_argument('--send-text', metavar='TEXT',
                        help='push one message body, usually "<title>:<text>"')
    parser.add_argument('--toggle', choices=sorted(NotificationApp.__members__),
                        help='write one per-app switch instead of a message')
    parser.add_argument('--on', dest='toggle_on', action='store_true', default=True,
                        help='toggle on (default)')
    parser.add_argument('--off', dest='toggle_on', action='store_false',
                        help='toggle off; restore with --on afterwards')
    parser.add_argument('--listen', type=float, default=8.0,
                        help='seconds to keep the notification subscription open')
    parser.add_argument('--dry-run', action='store_true', help='print the writes only')
    args = parser.parse_args()

    writes = plan(args)
    if writes:
        print(describe(writes), flush=True)
    if args.dry_run:
        return
    if args.address is None:
        raise SystemExit('An address is required unless --dry-run is used.')
    asyncio.run(run(args.address, writes, args.listen))


if __name__ == '__main__':
    main()
