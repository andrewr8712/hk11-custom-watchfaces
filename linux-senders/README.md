# Linux BLE probes

Tested on Linux/BlueZ with an HK11 PRO-A (firmware 3.07, project 7678). Use Python 3.10 or later, [uv](https://docs.astral.sh/uv/), and a powered Bluetooth adapter. Find the watch's BLE address with `bluetoothctl scan le`, then stop scanning. Use the device advertising as **HK11 PRO-A**, not the audio entry with **Call** in its name.

Temporarily disconnect Wearfit Pro before connecting from Linux. Do not unpair the watch. On the tested unit, waiting about ten seconds before scanning helped when BlueZ connected but did not expose the control characteristic. Reconnect Wearfit after the probe exits.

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
