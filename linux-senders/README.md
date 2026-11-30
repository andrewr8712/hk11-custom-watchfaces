# Linux BLE probes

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
```

The serial is redacted unless `--raw`; `navigation-status` shows raw,
undecoded reply fields and never starts guidance; `clock-format` reports
"submitted" only — verify the result on the watch face. Exit codes 0–5 are
listed in `CONTRACT.md`. These tools are pending the authorized hardware
smoke test; the older probes below remain the verified baseline.

From the repository root, replace `WATCH_ADDRESS` with your watch's address:

```sh
uv run --no-project --with bleak python linux-senders/read_battery.py WATCH_ADDRESS
uv run --no-project --with bleak python linux-senders/probe_navigation.py WATCH_ADDRESS
```

The battery reader waits up to 70 seconds for the watch's periodic notification; it does not send a battery request. The navigation probe sends a status query, prints the raw reply, and does not start a route. Neither tool changes watch settings.

`hk11_protocol.py` encodes documented frames without opening Bluetooth. Reminder and notification encoders are based on Wearfit captures; they are not verified PC setting controls. Run the offline fixtures without Bluetooth or third-party dependencies:

```sh
python3 -m unittest discover -s linux-senders -v
```

See [BLE protocol and coverage](../docs/ble-protocol.md) for what's verified and what's still unknown.
