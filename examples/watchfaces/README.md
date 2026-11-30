# HK11 PRO-A watch faces

The [design collection and its source credits](art/README.md) cover seven
finished analog and digital templates. The fixtures below are for diagnostics.

The [imported watch-face pack](imported-pack/) adds 12 digital templates from
the supplied ZIP. Each folder contains the original WF binary, background,
digit strip and preview PNG. The studio lists these as **imported digital**.
All 12 match the Ember clock layout and passed offline preview and Android
packetization checks. Live activation for these specific files is pending.

The [imported art pack](imported-art-pack/) adds another 12 supplied digital
faces, each with its original WF and three PNGs. The studio labels them
**art pack**. All 12 use the same Ember clock layout and passed offline
preview and Android packetization checks. Live activation remains pending.

These original assets come from the local watch-face experiments for firmware
3.07, project 7678. They are selectable templates in the desktop Watch Faces
studio. Use Ember as the standard digital face.

| Files | Hardware observation |
| --- | --- |
| digits-control, digits-spacing | The hour digit gap widened with the spacing variant and returned with the control. |
| analog-control, analog-pivot | Both use tiled hand assets. The control looked correct; the variant loaded. Its exact pivot effect and seconds cadence are open. |
| battery-level | The numeric percent updated; frame 7 persisted across 70% and 68%. The frame threshold is open. |
| motion-param10, motion-param12 | The 10-frame strips looped in approximately 1.1 and 1.3 seconds. |
| weather-fields | Icon frame 1, temperature 18 and the Celsius glyph appeared alongside a sunny 18°C built-in reading. Other mappings are open. |
| alarm-tap-control, alarm-tap-variant | The variant's clock artwork opened Stopwatch at the marked center. The control opened nothing. |
| stopwatch-tap-boundaries | The marked face activated. Exact touch boundaries remain unverified. |
