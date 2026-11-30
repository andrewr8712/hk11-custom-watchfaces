# HK11 Linux controller implementation contract

The Linux front ends live in `linux-senders/`. The desktop GUI reuses the
watch-face codec and packetizer in the repository root.
Existing `hk11_protocol.py`, `read_battery.py`, `probe_navigation.py`,
`test_hk11_protocol.py`, `README.md` must remain unchanged except where a task
explicitly says to extend them.

## Module layout

| Module | Imports bleak? | Purpose |
|---|---|---|
| `hk11_protocol.py` | no | codecs (existing, untouched) |
| `hk11_transport.py` | yes | real Bleak session implementing `Hk11Session` |
| `hk11_fake_transport.py` | no | in-memory stub implementing the same interface |
| `hk11_cli.py` | no | argparse CLI (`hk11ctl`); imports session interface + codecs |
| `hk11_tui.py` | no (Textual only) | Textual app (`hk11tui`); imports session interface + codecs |
| `hk11_gui.py` | no (Qt and qasync) | Desktop app, local watch-face preview/export, scrolling-text UI |
| `hk11_face_editor.py`, `hk11_face_studio.py` | no | Qt template editor and offline WF model |
| `hk11_barrage.py` | no | Scrolling-text codec and file transfer on an existing Bleak client |

Bleak is imported lazily inside `hk11_transport.py` functions so the module can
be imported without bleak installed.

## Session interface (the contract)

```python
class SessionError(Exception): ...
class DeviceNotFound(SessionError): ...        # scan/connect never found it
class NoControlCharacteristic(SessionError): ...# connected, control service absent
class ReplyTimeout(SessionError): ...           # subscribed, no matching reply in window

@dataclass
class DeviceInfo:
    address: str
    name: str | None = None

@dataclass
class NavigationReply:
    raw: bytes            # full EA reply frame
    fields: bytes         # payload fields after the 6-byte header (undecoded)

@dataclass(frozen=True)
class NotificationSend:
    writes: int           # 20-byte writes submitted
    truncated: int = 0    # characters trimmed to fit the 200-byte body limit

class Hk11Session:        # abstract; both hk11_transport.Hk11Session (Bleak) and
                          # hk11_fake_transport.FakeHk11Session implement this
    async def scan(timeout: float = 8.0) -> list[DeviceInfo]  # advertising devices
        # whose local name contains 'HK11 PRO'; excludes names containing 'Call'
    async def connect(address: str, *, timeout: float = 12.0,
                      connect_attempts: int = 3, settle_seconds: float = 10.0) -> None
        # pair=False; fresh bounded scan per attempt; if the control notify
        # characteristic is missing, wait settle_seconds (once) and retry;
        # raises DeviceNotFound / NoControlCharacteristic
    async def start_battery_listener(callback) -> None
        # callback(percentage: int) invoked on each matching AB/91 frame;
        # runs for the life of the session; no request write is ever sent
    async def read_serial(*, reply_timeout: float = 8.0) -> str
        # subscribes first, writes AB/AA without response, returns the serial
        # decoded from the 0xAA reply; raises ReplyTimeout
    async def navigation_status(*, reply_timeout: float = 8.0) -> NavigationReply
        # subscribes first, writes EA 00 03 00 09 01 without response
    async def find_device(self) -> None
        # writes AB 00 03 FF 71 80 without response; fire-and-forget
    async def clock_format(twelve_hour: bool) -> None
        # writes AB 00 04 FF 7C 80 <01|00> without response; submitted only,
        # there is no readback -- callers must not claim the setting took effect
    async def send_notification(title: str, text: str, *, slot: int = 0x21) -> NotificationSend
        # writes AB <len16> FF 72 80 <slot> 02 "<title>:<text>" as 20-byte
        # writes (8-byte header + 12 bytes, then 19-byte blocks each behind an
        # ascending sequence byte), 60 ms apart, never re-sent;
        # body is trimmed to 200 UTF-8 bytes without splitting a code point
    async def close(self) -> None
        # idempotent; stops notifications, disconnects
```

Rules inherited from the hardware playbook:
- Always subscribe before writing a query.
- Never re-send a write that was already submitted (no retry-after-submit).
- Bounded timeouts everywhere; no unbounded waits.
- No MAC address or serial number may appear in log lines the modules print.

## CLI (`hk11ctl`)

```
hk11ctl scan
hk11ctl --address ADDR battery [--timeout N]
hk11ctl --address ADDR serial [--raw] [--timeout N]
hk11ctl --address ADDR navigation-status [--timeout N]
hk11ctl --address ADDR find
hk11ctl --address ADDR clock-format {12,24}
hk11ctl --address ADDR notify TEXT [--title PC] [--slot 0x21]
```

- `notify` pushes one notification and prints `submitted (N writes)`, plus
  `, truncated M characters` when the text exceeded the observed 200-byte UTF-8 body limit. The sender joins `--title` and `TEXT` with a colon. The watch splits at the first colon. `--slot` sets the wire slot (`0x03` SMS, `0x0A` WhatsApp, `0x21` Other).

- `battery` listens up to `--timeout` (default 70s) for an unsolicited AB/91;
  prints `Battery: N%`.
- `serial` default redacts to `…<last 4>`; `--raw` prints the full serial.
- `navigation-status` prints raw reply hex, plus a line stating the fields are
  undecoded and that this does not start or indicate route guidance.
- Exit codes: 0 ok · 1 usage error · 2 device not found · 3 no control
  characteristic · 4 no reply in timeout · 5 unexpected/error.
- The session class is selected via env var `HK11_SESSION_MODULE` (default
  `hk11_transport`) so subprocess tests can inject `hk11_fake_transport`.
- Invoke as `python linux-senders/hk11_cli.py …`.
- `--timeout` accepts a positive finite number before or after the command. Unexpected backend failures return 5 with a diagnostic that omits backend exception text.

## TUI (`hk11tui`)

- Textual app. Connect screen: address TextInput (first-class) + Scan button
  listing scan results to pick; `--address ADDR` argument pre-fills the input.
- Dashboard after connect, panels: Battery (always-on listener status, last
  reading + timestamp), Device info (redacted serial, toggle to reveal),
  Navigation status (action button, raw hex + undecoded/guidance caveat),
  Find device (button), Clock format (radio 12/24, "submitted — verify on the
  watch face" message). Bottom log pane, timestamped, no MAC/SN.
- `q` disconnects cleanly and quits; session injected via constructor
  (`Hk11Tui(session_factory=...)`) for tests.

## Desktop GUI

- Run `python linux-senders/hk11_gui.py` with the optional GUI dependencies.
  `--demo` uses the fake transport.
- The dashboard sends a manual notification titled PC through the shared session.
- The GUI serializes actions, monitors connection loss, and closes the shared
  session on disconnect or window close.
- `send_barrage(data, text, progress)` uses the existing session and matches
  file acknowledgements. It attempts to restore normal speed and stop file
  notifications on success or failure. Visible scrolling is checked on the watch.
- The watch-face studio supports local digital and analog templates, component
  editing, asset replacement, and WF or Android resource export. Installation
  uses the Android sender.

## Tests

- Extend `test_hk11_protocol.py` only for new pure-codec parsing
  (serial reply parse lives in `hk11_protocol.py` as `parse_serial(data)`).
- `test_fake_transport.py`: session behaviour against the fake transport
  (scan filter, settle path, subscribe-before-write ordering, timeout errors,
  no-retry-after-submit).
- `test_cli.py`: subprocess tests running `hk11_cli.py` with
  `HK11_SESSION_MODULE=hk11_fake_transport`; assert exit codes, redaction, JSON-free output.
- `test_tui.py`: Textual `App.run_test` with `FakeHk11Session`; click actions,
  assert session calls and widget updates.
- `python3 -m unittest discover -s linux-senders -v` must stay green and must
  not require bleak or textual to be installed (skip Textual tests with
  `unittest.skipUnless(importlib.util.find_spec('textual'), ...)`; same for
  bleak-dependent import tests).

## Privacy

No captures, MACs, serial numbers, or identifiers in the repo. Serial fixtures
use obviously fake values such as `26062300000000`.
