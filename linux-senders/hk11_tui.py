"""hk11tui — Textual TUI for the HK11 PRO-A over the injected session interface.

The app imports only the pure codecs and Textual; bleak is never imported here.
The BLE session is injected via the constructor:

    Hk11Tui(session_factory=lambda: Hk11Transport(...))
    Hk11Tui(session_factory=lambda: FakeHk11Session(...), address='AA:BB:...')
"""
from __future__ import annotations

import asyncio
import importlib
import sys
import time
from datetime import datetime

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Footer, Header, Input, Label, Log, RadioButton, RadioSet, Static

SERIAL_REDACT = 'redact'
SERIAL_REVEAL = 'reveal'


class Hk11Tui(App):
    """HK11 control TUI. Session errors surface in the log pane, never crash."""

    CSS = """
    Screen { layout: vertical; }
    #connect-screen { padding: 0 1; height: auto; }
    #dashboard { height: auto; }
    .panel { border: round $accent; padding: 0 1; height: auto; }
    .panel-title { text-style: bold; }
    #button-row { height: 3; }
    #button-row Button { margin-right: 1; }
    #scan-results-slot, #scan-results { height: auto; }
    #log-pane { height: 1fr; min-height: 5; }
    """
    BINDINGS = [('q', 'quit_clean', 'Disconnect & quit')]
    TITLE = 'HK11 TUI'

    def __init__(self, session_factory, address: str = ''):
        super().__init__()
        self._session_factory = session_factory
        self._prefill_address = address or ''
        self.session = None
        self._battery_task = None
        self._serial_full = None
        self._scan_addresses: dict[RadioButton, str] = {}
        self._serial_mode = SERIAL_REDACT
        self._last_battery = None

    # ----- logging ---------------------------------------------------------
    def log_line(self, message: str) -> None:
        """Timestamped log pane entry. Never include MAC address or serial."""
        ts = datetime.now().strftime('%H:%M:%S')
        try:
            self.query_one('#log', Log).write_line(f'{ts}  {message}')
        except Exception:
            pass

    # ----- layout ----------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id='connect-screen'):
            yield Label('Device address (leave blank to scan):')
            yield Input(placeholder='AA:BB:CC:DD:EE:FF', id='address-input')
            with Horizontal(id='button-row'):
                yield Button('Scan', id='scan-btn')
                yield Button('Connect', id='connect-btn')
            with Vertical(id='scan-results-slot'):
                yield RadioSet(id='scan-results')
            yield Label('', id='connect-status')
        with Vertical(id='dashboard'):
            with Vertical(classes='panel', id='battery-panel'):
                yield Static('Battery', classes='panel-title')
                yield Label('listening…', id='battery-status')
            with Vertical(classes='panel', id='device-panel'):
                yield Static('Device info', classes='panel-title')
                yield Label('serial: (not read)', id='serial-label')
                yield Button('Reveal serial', id='serial-toggle')
            with Vertical(classes='panel', id='nav-panel'):
                yield Static('Navigation status', classes='panel-title')
                yield Button('Request navigation status', id='nav-btn')
                yield Label('', id='nav-reply')
                yield Label('Fields are undecoded; this does not start or '
                            'indicate route guidance.', id='nav-caveat')
            with Vertical(classes='panel', id='find-panel'):
                yield Static('Find device', classes='panel-title')
                yield Button('Find device', id='find-btn')
            with Vertical(classes='panel', id='notify-panel'):
                yield Static('Send notification', classes='panel-title')
                yield Input(placeholder='Body text', id='notify-text')
                yield Button('Send to watch', id='notify-btn')
                yield Label('', id='notify-status')
            with Vertical(classes='panel', id='clock-panel'):
                yield Static('Clock format', classes='panel-title')
                yield RadioSet(id='clock-format')
                yield Label('', id='clock-status')
        yield Log(id='log')
        yield Footer()

    def on_mount(self) -> None:
        self.query_one('#address-input', Input).value = self._prefill_address
        radios = self.query_one('#clock-format', RadioSet)
        for twelve, label in ((True, '12-hour'), (False, '24-hour')):
            radios.mount(RadioButton(label=label, value=False))
        self.query_one('#dashboard').display = False
        self.query_one('#serial-toggle', Button).label = 'Reveal serial'

    # ----- helpers ---------------------------------------------------------
    async def _guard(self, coro_fn, *args, label: str, done=None):
        """Run a session call, logging errors instead of crashing the app."""
        try:
            result = await coro_fn(*args)
        except Exception as exc:  # SessionError and anything else
            self.log_line(f'{label} failed: {type(exc).__name__}: {exc}')
            return
        if done is not None:
            done(result)
        return result

    # ----- connect screen --------------------------------------------------
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == 'scan-btn':
            await self._do_scan()
        elif button_id == 'connect-btn':
            await self._do_connect()
        elif button_id == 'find-btn':
            self.log_line('Sending find-device command…')
            await self._guard(self.session.find_device, label='find device',
                              done=lambda _r: self.log_line('Find-device command submitted.'))
        elif button_id == 'nav-btn':
            self.log_line('Requesting navigation status…')
            await self._guard(self.session.navigation_status, label='navigation status',
                              done=self._show_navigation)
        elif button_id == 'serial-toggle':
            self._toggle_serial()
        elif button_id == 'notify-btn':
            await self._do_notify()

    async def _do_scan(self) -> None:
        self._ensure_session()
        self.log_line('Scanning for HK11 PRO devices…')
        devices = await self._guard(self.session.scan, label='scan')
        if devices is not None:
            await self._show_scan(devices)

    async def _show_scan(self, devices) -> None:
        slot = self.query_one('#scan-results-slot', Vertical)
        # Removing only the buttons leaves RadioSet's selection pointing at
        # a detached widget. Replace the whole set for each completed scan.
        await slot.remove_children()
        self._scan_addresses = {
            RadioButton(label=f'{d.name or "HK11 PRO"} ({d.address})'): d.address
            for d in devices
        }
        await slot.mount(RadioSet(*self._scan_addresses, id='scan-results'))
        if not self._scan_addresses:
            self.log_line('Scan finished: no matching devices.')
            return
        self.log_line(f'Scan finished: {len(self._scan_addresses)} device(s) found.')

    async def _do_connect(self) -> None:
        self._ensure_session()
        address = self.query_one('#address-input', Input).value.strip()
        if not address:
            radio_set = self.query_one('#scan-results', RadioSet)
            picked = radio_set.pressed_button
            if picked is not None and picked.parent is radio_set:
                address = self._scan_addresses.get(picked, '')
        if not address:
            self.query_one('#connect-status', Label).update('Enter an address or scan and pick one.')
            return
        self.log_line('Connecting…')
        await self._guard(self.session.connect, address, label='connect',
                          done=self._connected)

    def _connected(self, _result) -> None:
        self.log_line('Connected.')
        self.query_one('#connect-screen').display = False
        self.query_one('#dashboard').display = True
        self._start_battery_listener()
        self._read_serial()

    def _ensure_session(self) -> None:
        if self.session is None:
            self.session = self._session_factory()

    # ----- battery listener (asyncio task) ---------------------------------
    def _start_battery_listener(self) -> None:
        async def _listen():
            def _cb(percentage: int) -> None:
                self._last_battery = percentage
                try:
                    ts = datetime.now().strftime('%H:%M:%S')
                    self.query_one('#battery-status', Label).update(
                        f'{percentage}%  (received {ts})')
                    self.log_line(f'Battery reading received: {percentage}%.')
                except Exception:
                    pass
            try:
                await self.session.start_battery_listener(_cb)
            except Exception as exc:
                self.log_line(f'Battery listener failed: {type(exc).__name__}: {exc}')
        self._battery_task = asyncio.create_task(_listen())

    # ----- serial ----------------------------------------------------------
    def _read_serial(self) -> None:
        async def _read():
            try:
                serial = await self.session.read_serial()
            except Exception as exc:
                self.log_line(f'Serial read failed: {type(exc).__name__}: {exc}')
                return
            self._serial_full = serial
            self._apply_serial_display()
        asyncio.create_task(_read())

    def _redact_serial(self, serial: str) -> str:
        return '…' + serial[-4:] if serial else '…'

    def _apply_serial_display(self) -> None:
        label = self.query_one('#serial-label', Label)
        toggle = self.query_one('#serial-toggle', Button)
        if self._serial_full is None:
            label.update('serial: (not read)')
            return
        if self._serial_mode == SERIAL_REVEAL:
            label.update(f'serial: {self._serial_full}')
            toggle.label = 'Hide serial'
        else:
            label.update(f'serial: {self._redact_serial(self._serial_full)}')
            toggle.label = 'Reveal serial'

    def _toggle_serial(self) -> None:
        self._serial_mode = (SERIAL_REVEAL if self._serial_mode == SERIAL_REDACT
                             else SERIAL_REDACT)
        self._apply_serial_display()

    # ----- navigation reply ------------------------------------------------
    def _show_navigation(self, reply) -> None:
        hex_str = reply.raw.hex(' ')
        self.query_one('#nav-reply', Label).update(f'Reply: {hex_str}')
        self.log_line('Navigation status reply received (undecoded fields).')

    # ----- notification ----------------------------------------------------
    async def _do_notify(self) -> None:
        body = self.query_one('#notify-text', Input).value.strip()
        if not body:
            self.query_one('#notify-status', Label).update('Enter text to send.')
            return
        self.log_line('Sending notification…')
        await self._guard(self.session.send_notification, 'PC', body,
                          label='notification', done=self._notified)
        self.query_one('#notify-text', Input).value = ''

    def _notified(self, result) -> None:
        note = f', truncated {result.truncated} characters' if result.truncated else ''
        label = f'Submitted ({result.writes} writes{note})'
        self.query_one('#notify-status', Label).update(label)
        self.log_line(f'{label} — verify on the watch.')

    # ----- clock format ----------------------------------------------------
    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id == 'clock-format':
            twelve_hour = event.index == 0
            chosen = '12-hour' if twelve_hour else '24-hour'
            self.log_line(f'Submitting {chosen} clock format…')
            async def _send():
                try:
                    await self.session.clock_format(twelve_hour)
                except Exception as exc:
                    self.log_line(f'Clock format failed: {type(exc).__name__}: {exc}')
                    return
                self.query_one('#clock-status', Label).update(
                    'Submitted — verify on the watch face')
                self.log_line('Clock format submitted — verify on the watch face.')
            asyncio.create_task(_send())

    # ----- quit ------------------------------------------------------------
    def action_quit_clean(self) -> None:
        async def _shutdown():
            if self._battery_task is not None:
                self._battery_task.cancel()
            if self.session is not None:
                try:
                    await self.session.close()
                except Exception as exc:
                    self.log_line(f'Close failed: {type(exc).__name__}: {exc}')
            self.exit()
        asyncio.create_task(_shutdown())


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    address = ''
    if '--address' in args:
        i = args.index('--address')
        if i + 1 < len(args):
            address = args[i + 1]
            del args[i:i + 2]
    import hk11_transport  # lazy: imports bleak only at run time
    Hk11Tui(session_factory=hk11_transport.Hk11Session, address=address).run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
