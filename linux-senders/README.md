# Linux controller and BLE probes

Tested on Linux/BlueZ with an HK11 PRO-A (firmware 3.07, project 7678). Use Python 3.10 or later, [uv](https://docs.astral.sh/uv/), and a powered Bluetooth adapter. Find the watch's BLE address with `bluetoothctl scan le`, then stop scanning. Use the device advertising as **HK11 PRO-A**, not the audio entry with **Call** in its name.

Temporarily disconnect Wearfit Pro before connecting from Linux. Do not unpair the watch. On the tested unit, waiting about ten seconds before scanning helped when BlueZ connected but did not expose the control characteristic. Reconnect Wearfit after the probe exits.

## Unified CLI and TUI (candidate)

- **TUI:** A hardware smoke test on one HK11 PRO-A confirmed serial, recurring battery updates, a navigation-status reply, Find Device (sound and vibration), visible 12/24-hour format changes, and Wearfit reconnection after quitting. Navigation reply fields are still undecoded.
- **CLI:** An unsolicited battery read succeeded on hardware, but later serial attempts failed at the GATT write or during control characteristic discovery. Separate CLI connections are not yet reliable; the remaining commands have not passed a live CLI smoke test. Stop on a connection failure rather than retrying a write.

`hk11_cli.py` and `hk11_tui.py` share `hk11_transport.py`. From the repository
root, after disconnecting Wearfit Pro:

```sh
uv sync                                    # installs bleak + textual into .venv
uv run python linux-senders/hk11_tui.py            # interactive TUI
uv run python linux-senders/hk11_cli.py --address WATCH_ADDRESS serial
uv run python linux-senders/hk11_cli.py --address WATCH_ADDRESS battery
uv run python linux-senders/hk11_cli.py --address WATCH_ADDRESS notify --title Build 'linux OK'
```

The serial is redacted unless `--raw`; `navigation-status` shows raw,
undecoded reply fields and never starts guidance; `clock-format` reports
"submitted" only — verify the result on the watch face. Exit codes 0–5 are
listed in `CONTRACT.md`.

## Desktop GUI (candidate)

The GUI shares the CLI/TUI Bluetooth session on Linux. It supports scanning
and manual connection, passive battery reports, serial read and reveal,
navigation-status queries, Find Device, explicit 12/24-hour clock changes,
and session logs. The dashboard artwork illustrates the example Ember face.
The **Watch Faces** page includes a [face studio](#watch-face-studio) and quick
digital builder. **Scrolling Text** previews a
single-line message and sends it to the connected watch, with block progress.
Scrolling text requires Noto Sans at
`/usr/share/fonts/noto/NotoSans-Regular.ttf`. Start with a short message.

```sh
uv run --extra gui --python 3.12 python linux-senders/hk11_gui.py --demo
uv run --extra gui --python 3.12 python linux-senders/hk11_gui.py
```

Use Python 3.12 or 3.13 for the GUI. The first command uses an offline fake
watch. For a live session, temporarily disconnect Wearfit, then scan or
supply the watch's BLE address with `--address WATCH_ADDRESS`. Close the
GUI or click Disconnect before reconnecting Wearfit. The user confirmed a
live GUI connection on the tested watch. A short scrolling message was confirmed on the physical display. The dashboard also lets you send a manual notification titled **PC**. Both GUI and CLI senders trim bodies to the observed 200-byte UTF-8 limit, keeping complete characters and reporting the count trimmed.

## Watch-face studio

Open a local WF file or select an [included template](../examples/watchfaces/README.md)
from the dropdown to load it immediately.
The [design collection](../examples/watchfaces/art/README.md) includes four
retail homages and three original faces.
The [imported pack](../examples/watchfaces/imported-pack/) and
[art pack](../examples/watchfaces/imported-art-pack/) each add 12 digital
templates with their source PNGs and previews.
Preview with sample time, battery percentage and gauge frame, weather icon and
temperature, or animation frame. Sample values model the layout and are
separate from watch telemetry. Shortcut rectangles and analog pivots are
illustrative. The meaning of unknown fields remains unassigned.

Choose a component to view its artwork, record fields, and PA codec. Edit
coordinates or parameter values, choose a source with **Add overlays from template…**, remove a
component, or replace an asset with a same-size PNG. Replacement preserves
the codec and applies to every component that shares that asset. Save a PNG
to extract an asset. Save a face as `.bin`, or export `transfer.dat` for
the [Android build](../README.md#building-the-android-sender). Desktop BLE
face activation still needs hardware verification.

## Standalone probes

From the repository root, replace `WATCH_ADDRESS` with your watch's address:

```sh
uv run --no-project --with bleak python linux-senders/read_battery.py WATCH_ADDRESS
uv run --no-project --with bleak python linux-senders/probe_navigation.py WATCH_ADDRESS
python3 linux-senders/probe_notification.py --dry-run --send-text 'Title:body'
```

The battery reader waits up to 70 seconds for the watch's periodic notification; it does not send a battery request. The navigation probe sends a status query, prints the raw reply, and does not start a route. `probe_notification.py` is read-only until told otherwise: with no flags it only prints inbound frames, `--toggle` writes one per-app switch (restore it), and `--send-text` writes one message body. See the [BLE protocol notes](../docs/ble-protocol.md) for notification delivery and verification details.

`hk11_protocol.py` encodes documented frames without opening Bluetooth. The notification content encoder has been verified by on-watch display. The separate slot-switch frames have no known state readback. Run the offline fixtures without Bluetooth or third-party dependencies:

```sh
python3 -m unittest discover -s linux-senders -v
```

See [BLE protocol and coverage](../docs/ble-protocol.md) for what's verified and what's still unknown.
