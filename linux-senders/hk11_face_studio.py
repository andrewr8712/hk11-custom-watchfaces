"""Offline editing and sample rendering for HK11 WF documents."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from struct import unpack_from

from PIL import Image, ImageDraw

from hk11_dial import CANVAS, decode_asset, encode_asset, pack_face, unpack_face

COMPONENTS = {
    (1, 5): 'Hour hand', (1, 6): 'Minute hand', (1, 7): 'Second hand',
    (2, 16): 'Static artwork', (2, 29): 'Battery gauge', (2, 102): 'Animation',
    (4, 2): 'Date field 2', (4, 3): 'Date field 3', (4, 5): 'Hour digits',
    (4, 6): 'Minute digits', (4, 7): 'Second digits', (4, 64): 'Calories (inferred)',
    (4, 65): 'Steps (inferred)', (4, 66): 'Heart rate (inferred)',
    (4, 82): 'Battery percentage', (4, 92): 'Distance field 92 (inferred)',
    (4, 93): 'Distance field 93 (inferred)', (5, 0): 'App shortcut',
    (6, 4): 'Weekday strip', (6, 80): 'Distance unit strip', (8, 105): 'Weather',
}
WEATHER = {0x33: 'icon strip', 0x34: 'mark', 0x35: 'temperature',
           0x36: 'unit', 0x37: 'metadata'}


@dataclass(frozen=True)
class Component:
    asset: int
    kind: int
    binding: int
    frames: int
    x: int
    y: int
    first: int
    second: int

    @property
    def name(self):
        name = COMPONENTS.get((self.kind, self.binding), f'Kind {self.kind} / binding {self.binding}')
        if (self.kind, self.binding) == (8, 105):
            return f'{name} {WEATHER.get(self.second >> 24, "unknown selector")}'
        if (self.kind, self.binding, self.second) == (5, 0, 0x0c):
            return 'Stopwatch shortcut'
        return name


@dataclass(frozen=True)
class PreviewSample:
    hour: int = 10
    minute: int = 8
    second: int = 20
    battery: int = 70
    battery_frame: int = 7
    temperature: int = 18
    weather_icon: int = 1
    fahrenheit: bool = False
    animation_frame: int = 0


class FaceDocument:
    def __init__(self, source: Path):
        if source.stat().st_size >= 1_000_000:
            raise ValueError('Choose a WF file under 1 MB for the Android sender.')
        self.header, records, self.assets = unpack_face(source.read_bytes())
        if unpack_from('<HH', self.header, 42) != CANVAS:
            raise ValueError('Expected an HK11 320 × 385 face.')
        self.components = [Component(*record) for record in records]
        self.images = {}

    def image(self, key):
        if key not in self.images:
            self.images[key] = decode_asset(self.assets[key])
        return self.images[key]

    def replace_artwork(self, key, image):
        if image.size != self.image(key).size:
            width, height = self.image(key).size
            raise ValueError(f'Choose artwork sized {width} × {height}.')
        codec, = unpack_from('<H', self.assets[key], 8)
        encoded = encode_asset(image, codec)
        encoded = encoded[:12] + self.assets[key][12:16] + encoded[16:]
        self.images[key] = decode_asset(encoded)
        self.assets[key] = encoded

    def edit_component(self, index, x, y, first, second):
        self.components[index] = replace(self.components[index], x=x, y=y, first=first, second=second)

    def add_overlays(self, source):
        def background(document):
            return next((c.asset for c in document.components
                         if (c.kind, c.binding, c.x, c.y) == (2, 16, 160, 192)
                         and document.image(c.asset).size == CANVAS), None)

        their_background, our_background = background(source), background(self)
        existing_clock = {(c.kind, c.binding) for c in self.components if c.kind == 4}
        overlays = [c for c in source.components
                    if not ((c.kind, c.binding) == (2, 16) and c.asset == their_background)
                    and not (c.binding in (5, 6, 7) and (c.kind, c.binding) in existing_clock)]
        mapping = {}
        if their_background is not None and our_background is not None:
            mapping[their_background] = our_background
        next_key = max(self.assets) + 1
        for c in overlays:
            if c.asset not in mapping:
                mapping[c.asset] = next_key
                self.assets[next_key] = source.assets[c.asset]
                next_key += 1
            self.components.append(replace(c, asset=mapping[c.asset]))
        return len(overlays)

    def remove_component(self, index):
        if len(self.components) == 1:
            raise ValueError('A watch face must keep at least one component.')
        self.components.pop(index)

    def data(self):
        records = [(c.asset, c.kind, c.binding, c.frames, c.x, c.y, c.first, c.second)
                   for c in self.components]
        used = {c.asset for c in self.components}
        packed = pack_face(self.header, records, {key: value for key, value in self.assets.items() if key in used})
        if len(packed) >= 1_000_000:
            raise ValueError('The Android sender requires a WF file under 1 MB.')
        return packed

    def preview(self, sample):
        canvas = Image.new('RGBA', CANVAS, '#131c23')

        def center(image, x, y):
            canvas.alpha_composite(image, (x - image.width // 2, y - image.height // 2))

        def frame(image, count, index):
            if image.height % count:
                return image
            height = image.height // count
            start = min(count - 1, max(0, index)) * height
            return image.crop((0, start, image.width, start + height))

        for c in self.components:
            if not c.frames:
                continue
            image = self.image(c.asset)
            key = c.kind, c.binding
            selector = c.second >> 24
            if key == (2, 16):
                if image.size == CANVAS:
                    canvas.alpha_composite(image)
                else:
                    center(image, c.x, c.y)
            elif c.kind == 1 and c.binding in (5, 6, 7):
                angle = {5: (sample.hour % 12 + sample.minute / 60) * 30,
                         6: (sample.minute + sample.second / 60) * 6, 7: sample.second * 6}[c.binding]
                layer = Image.new('RGBA', CANVAS)
                layer.alpha_composite(image, (c.x - (c.first & 0xffff), c.y - (c.first >> 16)))
                canvas.alpha_composite(layer.rotate(90 - angle, center=(c.x, c.y), resample=Image.Resampling.BICUBIC))
            elif c.frames == 10 and (c.kind == 4 or (key == (8, 105) and selector == 0x35)):
                values = {5: f'{sample.hour:02}', 6: f'{sample.minute:02}', 7: f'{sample.second:02}',
                          82: str(sample.battery)}
                if c.kind == 4 and c.binding not in values:
                    continue
                digits = values.get(c.binding) if c.kind == 4 else str(sample.temperature)
                advance = (c.first >> 8) & 0xff or image.width
                for i, digit in enumerate(reversed(digits)):
                    glyph = frame(image, c.frames, int(digit))
                    canvas.alpha_composite(glyph, (c.x - i * advance, c.y - glyph.height // 2))
            elif key == (2, 29):
                center(frame(image, c.frames, sample.battery_frame), c.x, c.y)
            elif key == (2, 102):
                center(frame(image, c.frames, sample.animation_frame % c.frames), c.x, c.y)
            elif key == (8, 105) and selector in (0x33, 0x36):
                index = sample.weather_icon if selector == 0x33 else int(sample.fahrenheit)
                center(frame(image, c.frames, index), c.x, c.y)
        for c in self.components:
            if (c.kind, c.binding) == (5, 0):
                width, height = c.first & 0xffff, c.first >> 16
                ImageDraw.Draw(canvas).rectangle((c.x - width // 2, c.y - height // 2,
                                                   c.x + width // 2, c.y + height // 2),
                                                  outline='#75d6ec', width=1)
        return canvas
