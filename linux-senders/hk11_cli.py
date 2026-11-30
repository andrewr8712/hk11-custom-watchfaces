"""hk11ctl -- command-line control for the HK11 PRO-A watch (Linux sender).

Runs without bleak installed when HK11_SESSION_MODULE points at a fake
transport. The session interface is defined in CONTRACT.md.
"""
import argparse
import asyncio
import importlib
import math
import os
import sys

import hk11_protocol as protocol

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_DEVICE_NOT_FOUND = 2
EXIT_NO_CONTROL_CHARACTERISTIC = 3
EXIT_NO_REPLY = 4
EXIT_UNEXPECTED = 5

BATTERY_DEFAULT_TIMEOUT = 70.0
REPLY_DEFAULT_TIMEOUT = 8.0


def redact_serial(serial: str) -> str:
    """Ellipsis plus the last 4 characters; --raw is required for the full value."""
    if len(serial) <= 4:
        return '…' + serial
    return '…' + serial[-4:]


async def run(args, session_module: str) -> int:
    try:
        module = importlib.import_module(session_module)
    except ImportError as exc:
        print(f'error: cannot import session module {session_module!r}: {exc}',
              file=sys.stderr)
        return EXIT_UNEXPECTED
    session_cls = module.FakeHk11Session if session_module.endswith('fake_transport') \
        else module.Hk11Session

    session = session_cls()
    try:
        if args.command == 'scan':
            devices = await session.scan(timeout=args.timeout)
            for device in devices:
                print(device.address if device.name is None
                      else f'{device.name} {device.address}')
            return EXIT_OK

        try:
            await session.connect(args.address)
        except module.DeviceNotFound:
            print('error: device not found', file=sys.stderr)
            return EXIT_DEVICE_NOT_FOUND
        except module.NoControlCharacteristic:
            print('error: control characteristic not found', file=sys.stderr)
            return EXIT_NO_CONTROL_CHARACTERISTIC

        if args.command == 'battery':
            done = asyncio.Event()
            reading = {}

            def callback(percentage: int) -> None:
                reading['value'] = percentage
                done.set()

            await session.start_battery_listener(callback)
            try:
                await asyncio.wait_for(done.wait(), timeout=args.timeout)
            except asyncio.TimeoutError:
                print('error: no battery reading in time window', file=sys.stderr)
                return EXIT_NO_REPLY
            print(f"Battery: {reading['value']}%")
            return EXIT_OK

        if args.command == 'serial':
            try:
                serial = await session.read_serial(reply_timeout=args.timeout)
            except module.ReplyTimeout:
                print('error: no serial reply in time window', file=sys.stderr)
                return EXIT_NO_REPLY
            print(serial if args.raw else redact_serial(serial))
            return EXIT_OK

        if args.command == 'navigation-status':
            try:
                reply = await session.navigation_status(reply_timeout=args.timeout)
            except module.ReplyTimeout:
                print('error: no navigation status reply in time window',
                      file=sys.stderr)
                return EXIT_NO_REPLY
            print('Reply hex:', reply.raw.hex(' '))
            print('Fields are undecoded; this does not start or indicate route guidance.')
            return EXIT_OK

        if args.command == 'find':
            await session.find_device()
            print('submitted')
            return EXIT_OK

        if args.command == 'clock-format':
            await session.clock_format(args.choice == '12')
            print('submitted')
            print('Verify the clock format change on the watch face.')
            return EXIT_OK

        if args.command == 'notify':
            result = await session.send_notification(args.title, args.text,
                                                     slot=args.slot)
            note = f', truncated {result.truncated} characters' if result.truncated else ''
            plural = 's' if result.writes != 1 else ''
            print(f'submitted ({result.writes} write{plural}{note})')
            print('Verify the notification on the watch.')
            return EXIT_OK

        print(f'error: unhandled command {args.command!r}', file=sys.stderr)
        return EXIT_USAGE
    except module.SessionError as exc:
        print(f'error: {exc}', file=sys.stderr)
        return EXIT_UNEXPECTED
    finally:
        await session.close()


def positive_timeout(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError('timeout must be a positive finite number') from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError('timeout must be a positive finite number')
    return seconds


class CommandParser(argparse.ArgumentParser):
    def parse_args(self, args=None, namespace=None):
        parsed = super().parse_args(args, namespace)
        if not hasattr(parsed, 'timeout'):
            parsed.timeout = (BATTERY_DEFAULT_TIMEOUT if parsed.command == 'battery'
                              else REPLY_DEFAULT_TIMEOUT)
        return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = CommandParser(
        prog='hk11ctl', description='HK11 PRO-A control CLI')
    # Global options may be given before or after the subcommand: the parent
    # parser uses SUPPRESS defaults so subparser parsing never clobbers values
    # already set at the top level.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--address', default=argparse.SUPPRESS,
                        help='device MAC address (required except scan)')
    common.add_argument('--raw', action='store_true', default=argparse.SUPPRESS,
                        help='print the full serial instead of a redacted form')
    common.add_argument('--timeout', type=positive_timeout, default=argparse.SUPPRESS,
                        help='reply timeout in seconds (battery default 70)')
    parser.add_argument('--address', help=argparse.SUPPRESS)
    parser.add_argument('--raw', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--timeout', type=positive_timeout, default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('scan', parents=[common], help='scan for HK11 PRO advertising devices')
    sub.add_parser('battery', parents=[common],
                   help='listen for the unsolicited battery frame')
    p_serial = sub.add_parser('serial', parents=[common],
                              help='read the device serial number')
    p_nav = sub.add_parser('navigation-status', parents=[common],
                           help='query navigation status (undecoded)')
    sub.add_parser('find', parents=[common],
                   help='make the watch sound/vibrate (fire and forget)')
    p_clock = sub.add_parser('clock-format', parents=[common],
                             help='set 12- or 24-hour clock format')
    p_clock.add_argument('choice', choices=('12', '24'))
    p_notify = sub.add_parser('notify', parents=[common],
                              help='push one notification to the watch')
    p_notify.add_argument('text', help='body text; a colon splits title from body')
    p_notify.add_argument('--title', default='PC',
                          help='title shown above the body (default: PC)')
    p_notify.add_argument('--slot', type=lambda value: int(value, 0), default=0x21,
                          help='app slot: 0x03 SMS, 0x0A WhatsApp, 0x21 Other (default)')
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()

    def usage_error(message: str) -> int:
        parser.print_usage(sys.stderr)
        print(f'hk11ctl: error: {message}', file=sys.stderr)
        return EXIT_USAGE

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse signals usage errors with code 2; contract wants 1.
        return EXIT_OK if exc.code == 0 else EXIT_USAGE

    if args.command != 'scan' and not args.address:
        return usage_error('--address is required for this command')

    session_module = os.environ.get('HK11_SESSION_MODULE', 'hk11_transport')
    try:
        return asyncio.run(run(args, session_module))
    except KeyboardInterrupt:
        print('interrupted', file=sys.stderr)
        return EXIT_UNEXPECTED
    except Exception as exc:
        # Backend error messages can contain Bluetooth addresses.
        print(f'error: {args.command} failed ({type(exc).__name__})', file=sys.stderr)
        return EXIT_UNEXPECTED


if __name__ == '__main__':
    sys.exit(main())
