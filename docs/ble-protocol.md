# HK11 PRO-A BLE control protocol

Tested on firmware **3.07**, project **7678**. For the watch face file format and verified Android installation sequence, see the [watch face specification](../SPECIFICATION.md).

## Verified directly from a PC

Use the data interface, not the separate Call/audio device. Write short commands without response to `6e400002-b5a3-f393-e0a9-e50e24dcca9e` and subscribe to `6e400003-b5a3-f393-e0a9-e50e24dcca9e` for notifications.

| Feature | Request or notification | Observed result |
|---|---|---|
| Find Device | `AB 00 03 FF 71 80` | Watch sounded and vibrated |
| Serial number | `AB 00 03 FF AA 80` | `0xAA` reply matched the serial displayed by Wearfit |
| Battery | Unsolicited `AB 00 05 FF 91 80 00 <percent>` | Percentage matched the app; a request opcode was not verified |
| Clock format | `AB 00 04 FF 7C 80 01` for 12-hour, `… 00` for 24-hour | Visible change and restoration confirmed on the watch face |
| Navigation status | `EA 00 03 00 09 01` | Two sessions returned `EA 00 08 00 09 01 00 01 40 01 81`. Reply fields are not decoded; no route was started |
| Scrolling text | Tiled PA bitmap to the `bullet_screen` file target, followed by the `EA/21` display commands | Short ASCII and accented examples visibly scrolled using the standalone Linux sender. A short message sent from the desktop GUI also visibly scrolled |
| Notification push | `AB <len16> FF 72 80 <slot> 02 "<title>:<text>"`, then 19-byte blocks each behind an ascending sequence byte | Cards displayed from the GUI and from `probe_notification.py` with the title on one line and the body beneath it; a 102-byte body scrolled in full on tap. **The watch’s observed body limit is 200 UTF-8 bytes**. The Unicode probe stopped at 199 bytes because the next glyph would end at 201. GUI and CLI trim at a code-point boundary. Slot `0x0A` displayed a WhatsApp icon, while `0x03` and `0x21` displayed SMS icons |

A successful BLE write is not proof that a setting took effect. The Linux watch face transfer previously received a file acknowledgement, but visible activation was not verified; use the documented Android sender for installation.

## Weather

The two daily frames were replayed separately on firmware 3.07. Each is
20 bytes and contains seven pairs in day order, starting with today.

| Frame | Pair layout | Verified on-watch effect |
| --- | --- | --- |
| `AB 00 11 FF 7E 80 …` | Condition/sign byte, temperature magnitude. The tested sunny/positive byte was `10`. | Changed the large current temperature to 14°C and advanced the update time. The daily highs and lows stayed at their previous values. |
| `AB 00 11 FF 88 80 …` | High, then low for each day. | Changed today's high/low to 23/7°C and Tuesday to 24/8°C. The large current temperature stayed at 14°C. |

Wearfit restored real values after reconnecting. Icon changes, negative
temperatures, and the visible effects of `EA/7E/01` (city), `EA/7E/02` (hourly),
`AB/8A` (pressure/UV), and `AB/E4` (altitude/pressure) remain open.
The °F/°C setting writes the full profile with `AB/74`. This frame was excluded
from the replay. The controller does not yet expose a Weather sender.

## Notification forwarding and settings

Real SMS forwarded through Wearfit and appeared on the watch. Source inspection shows that SMS bypasses the per-app switch and package-map checks after passing the phone's connection and master checks. The master is a phone-local setting with cloud synchronization. No master BLE write was observed. Other apps depend on the per-device package map or the separate fallback list. Direct PC pushes bypass all phone-side forwarding checks.

## Other commands and verification limits

- **Notification switches:** `AB 00 05 FF 72 80 <app> <enabled>` with `00` off and `01` on. Phone `01`, SMS `03`, WhatsApp `0A`, Gmail `0B`, Facebook `10`, Instagram `12`, Other `21`, Wearfit Pro `22`. A direct push displayed after an Other-off write. The switch has no readback, so its state and independent effect remain unconfirmed.
- **Reminders:** `AB 00 05 FF A0 80 <mask> 10` sets the complete mask. Known bits: sedentary `01`, water `02`, overlook `08`, exercise `10`, medicine `20`, reading `40`, trip `80`. Medicine on → reading on → medicine off → reading off sent `20 → 60 → 40 → 00`. Do not send a one-bit delta or assume a cached mask is current. A later PC test reported a timed alert with the complete mask and timed detail. The timed detail frame `AB 00 08 FF 9E <type> 00 <enabled> <hour> <minute> 80` was observed for the non-repeating case. Types: exercise `00`, medicine `01`, reading `02`, trip `03`. Other observed settings include hourly measurement `0x78`, sedentary `0x75`, water `0x53`, and overlook interval `0x9F` type `02`.
- **Camera:** entering phone camera mode sent `0x87` then `0x79` with `01`; leaving sent `0x79` then `0x87` with `00`. An inbound `0x79 … 01` was also observed as a watch shutter event. Direction matters. PC-triggered camera operation is unverified.
- **Wallet and navigation guidance:** opening either screen alone produced no attributable BLE write. No payment QR was bound, and no start/stop or route-guidance command was verified.

The [Linux tools](../linux-senders/README.md) include offline byte-level tests. Fixtures are sanitized; the repository does not include phone captures, notifications, account data, personal identifiers, or decompiled app code.
