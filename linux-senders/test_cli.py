import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from hk11_cli import EXIT_OK, EXIT_UNEXPECTED, EXIT_USAGE, build_parser, main, redact_serial
from hk11_protocol import READ_SERIAL, parse_serial


def make_serial_reply(serial: str) -> bytes:
    payload = serial.encode('ascii')
    return bytes((0xAB,)) + (3 + len(payload)).to_bytes(2, 'big') + \
        bytes((0xFF, 0xAA, 0x80)) + payload


class ParseSerialTest(unittest.TestCase):
    def test_decodes_serial_reply(self):
        self.assertEqual(parse_serial(make_serial_reply('26062300000000')),
                         '26062300000000')
        self.assertEqual(parse_serial(bytearray(make_serial_reply('AB12'))), 'AB12')

    def test_rejects_non_serial_frames(self):
        good = make_serial_reply('26062300000000')
        for bad in (good[4:] + good[:4],  # wrong header
                    good[:-1],            # length mismatch
                    good[:4] + bytes((0xEE, 0xAA, 0x80)) + good[6:],
                    good[:4] + bytes((0xFF, 0x91, 0x80)) + good[6:],
                    b'',
                    good[:5] + b'\x80' + b'\xff\xff' + good[6:]):  # non-ASCII payload
            self.assertIsNone(parse_serial(bad))


class RedactionTest(unittest.TestCase):
    def test_redacts_to_ellipsis_plus_last_four(self):
        self.assertEqual(redact_serial('26062300000000'), '…0000')
        self.assertEqual(redact_serial('26062300000000'), '…0000')

    def test_raw_kept_in_cli_only(self):
        # redact_serial is only used when --raw is absent; full value never redacted here
        self.assertEqual(redact_serial('AB12'), '…AB12')

    def test_no_mac_or_serial_in_usage_output(self):
        import io
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = main(['--address', 'AA:BB:CC:DD:EE:FF', 'bogus-subcommand'])
        self.assertEqual(code, EXIT_USAGE)
        self.assertNotIn('AA:BB:CC', err.getvalue())
        self.assertNotIn('serial number', err.getvalue().lower())


class ArgumentParsingTest(unittest.TestCase):
    def test_battery_default_timeout_is_70(self):
        parser = __import__('hk11_cli').build_parser()
        args = parser.parse_args(['--address', 'X', 'battery'])
        self.assertEqual(args.timeout, 70.0)

    def test_battery_accepts_explicit_timeout_on_either_side(self):
        parser = build_parser()
        self.assertEqual(parser.parse_args(['--timeout', '1.5', 'battery']).timeout, 1.5)
        self.assertEqual(parser.parse_args(['battery', '--timeout', '1.5']).timeout, 1.5)
        args = parser.parse_args(['--timeout', '2', 'battery', '--timeout', '3'])
        self.assertEqual(args.timeout, 3.0)

    def test_invalid_timeouts_fail_before_opening_transport(self):
        for value in ('0', '-1', 'nan', 'inf'):
            with self.subTest(value=value), redirect_stderr(StringIO()):
                self.assertEqual(main(['scan', '--timeout', value]), EXIT_USAGE)

    def test_address_required_for_addressed_commands(self):
        self.assertEqual(main(['serial']), EXIT_USAGE)

    def test_clock_format_choices(self):
        parser = __import__('hk11_cli').build_parser()
        self.assertEqual(parser.parse_args(['--address', 'X', 'clock-format', '12']).choice, '12')
        with self.assertRaises(SystemExit):
            parser.parse_args(['--address', 'X', 'clock-format', '13'])


HERE = Path(__file__).resolve().parent
CLI_PATH = HERE / 'hk11_cli.py'


def fake_transport_available() -> bool:
    import importlib.util
    return importlib.util.find_spec('hk11_fake_transport') is not None


@unittest.skipUnless(fake_transport_available(),
                     'hk11_fake_transport not present (parallel agent writes it)')
class CliSubprocessTest(unittest.TestCase):
    def run_cli(self, *argv):
        env = dict(os.environ, HK11_SESSION_MODULE='hk11_fake_transport')
        proc = subprocess.run(
            [sys.executable, str(CLI_PATH), *argv],
            capture_output=True, text=True, env=env, cwd=str(HERE))
        return proc

    def test_scan_exit_zero(self):
        proc = self.run_cli('scan')
        self.assertEqual(proc.returncode, EXIT_OK)
        self.assertNotIn('MAC', proc.stdout)

    def test_serial_redacted_by_default_and_raw_flag(self):
        proc = self.run_cli('--address', '00:11:22:33:44:55', 'serial')
        self.assertEqual(proc.returncode, EXIT_OK)
        self.assertIn('…', proc.stdout)
        self.assertNotEqual(proc.stdout.strip(), '26062300000000')
        raw = self.run_cli('--address', '00:11:22:33:44:55', 'serial', '--raw')
        self.assertEqual(raw.returncode, EXIT_OK)

    def test_battery_exit_zero(self):
        proc = self.run_cli('--address', '00:11:22:33:44:55', 'battery', '--timeout', '2')
        self.assertEqual(proc.returncode, EXIT_OK)
        self.assertRegex(proc.stdout, r'Battery: \d+')

    def test_find_and_clock_format_print_submitted(self):
        find = self.run_cli('--address', '00:11:22:33:44:55', 'find')
        self.assertEqual(find.returncode, EXIT_OK)
        self.assertEqual(find.stdout.strip(), 'submitted')
        clock = self.run_cli('--address', '00:11:22:33:44:55', 'clock-format', '24')
        self.assertEqual(clock.returncode, EXIT_OK)
        self.assertEqual(clock.stdout.splitlines()[0], 'submitted')
        self.assertIn('watch face', clock.stdout)

    def test_navigation_status_prints_hex_and_caveat(self):
        proc = self.run_cli('--address', '00:11:22:33:44:55', 'navigation-status')
        self.assertEqual(proc.returncode, EXIT_OK)
        self.assertIn('ea', proc.stdout.lower())
        self.assertIn('undecoded', proc.stdout)
        self.assertIn('does not start or indicate route guidance', proc.stdout)

    def test_notify_reports_write_count(self):
        short = self.run_cli('--address', '00:11:22:33:44:55', 'notify', 'hello there')
        self.assertEqual(short.returncode, EXIT_OK)
        self.assertEqual(short.stdout.splitlines()[0], 'submitted (2 writes)')
        self.assertIn('watch', short.stdout)
        long = self.run_cli('--address', '00:11:22:33:44:55', 'notify',
                            'x' * 60, '--title', 'Build', '--slot', '0x03')
        self.assertEqual(long.returncode, EXIT_OK)
        self.assertRegex(long.stdout, r'submitted \(\d+ writes\)')
        missing = self.run_cli('--address', '00:11:22:33:44:55', 'notify')
        self.assertEqual(missing.returncode, EXIT_USAGE)

    def test_notify_reports_truncation(self):
        proc = self.run_cli('--address', '00:11:22:33:44:55', 'notify', 'z' * 210)
        self.assertEqual(proc.returncode, EXIT_OK)
        self.assertIn('truncated 10 characters', proc.stdout)

    def test_unknown_device_exit_code_2(self):
        proc = self.run_cli('--address', 'nonexistent-device', 'serial')
        self.assertEqual(proc.returncode, 2)


class CliErrorPathsTest(unittest.TestCase):
    """Exit code mapping without a transport: bad session module -> 5."""

    def test_discovery_errors_are_reported_without_backend_details(self):
        address = '00:11:22:33:44:55'
        failure = RuntimeError(f'discovery failed for {address}')
        scanner = SimpleNamespace(
            discover=AsyncMock(side_effect=failure),
            find_device_by_address=AsyncMock(side_effect=failure),
        )
        backend = SimpleNamespace(BleakScanner=scanner)
        for argv in (['scan'], ['serial', '--address', address]):
            with self.subTest(command=argv[0]), redirect_stderr(StringIO()) as err:
                with patch.dict(os.environ, HK11_SESSION_MODULE='hk11_transport'):
                    with patch('hk11_transport._load_bleak', return_value=backend):
                        self.assertEqual(main(argv), EXIT_UNEXPECTED)
                self.assertIn(f'{argv[0]} failed', err.getvalue())
                self.assertNotIn(address, err.getvalue())

    def test_missing_session_module_is_unexpected(self):
        import contextlib, io
        env_key = 'HK11_SESSION_MODULE'
        old = os.environ.get(env_key)
        os.environ[env_key] = 'hk11_module_that_does_not_exist'
        try:
            out = io.StringIO()
            with contextlib.redirect_stderr(out):
                code = main(['--address', 'X', 'serial'])
        finally:
            if old is None:
                os.environ.pop(env_key, None)
            else:
                os.environ[env_key] = old
        self.assertEqual(code, EXIT_UNEXPECTED)


if __name__ == '__main__':
    unittest.main()
