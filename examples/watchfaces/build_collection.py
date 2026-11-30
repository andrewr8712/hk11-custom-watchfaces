"""Build the original HK11 designs from the licensed artwork in art/."""
from __future__ import annotations

import math
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'linux-senders')]

from hk11_face_studio import FaceDocument
from hk11_dial import CANVAS

ART = HERE / 'art'
COLLECTION = HERE / 'collection'
FONT_DIR = Path('/usr/share/fonts/noto')
SCALE = 3
CENTER = (160, 192)


def font(name, size):
    path = ART / name if name.startswith('DSEG') else FONT_DIR / f'{name}.ttf'
    return ImageFont.truetype(str(path), size)


def photo(name, colors, centering=(0.5, 0.5)):
    with Image.open(ART / name) as source:
        crop = ImageOps.fit(ImageOps.grayscale(source), CANVAS, Image.Resampling.LANCZOS, centering=centering)
    low, high = colors
    return ImageOps.colorize(crop, low, high).convert('RGBA')


def radial(base, center, darken):
    shade = Image.new('RGBA', CANVAS)
    shade.putdata([(0, 0, 0, int(darken * min(1, math.hypot(x-center[0], y-center[1]) / 205) ** 2))
                   for y in range(CANVAS[1]) for x in range(CANVAS[0])])
    return Image.alpha_composite(base, shade)


class DialArt:
    def __init__(self, background):
        self.image = background.resize(tuple(n*SCALE for n in CANVAS), Image.Resampling.BICUBIC)
        self.draw = ImageDraw.Draw(self.image)

    def text(self, xy, value, size, fill, family='NotoSans-Regular'):
        self.draw.text(tuple(n*SCALE for n in xy), value, font=font(family, size*SCALE),
                       fill=fill, anchor='mm')

    def line(self, a, b, fill, width=1):
        self.draw.line(tuple(n*SCALE for n in (*a, *b)), fill=fill, width=max(1, round(width*SCALE)))

    def ellipse(self, center, radius, fill=None, outline=None, width=1):
        x, y = center
        self.draw.ellipse(tuple(n*SCALE for n in (x-radius, y-radius, x+radius, y+radius)),
                          fill=fill, outline=outline, width=max(1, round(width*SCALE)))

    def rect(self, xy, fill, outline=None, radius=0):
        self.draw.rounded_rectangle(tuple(n*SCALE for n in xy), radius=radius*SCALE,
                                    fill=fill, outline=outline, width=SCALE)

    def finish(self):
        return self.image.resize(CANVAS, Image.Resampling.LANCZOS)


def dial_point(minute, radius):
    angle = minute * math.tau / 60
    return CENTER[0] + math.sin(angle)*radius, CENTER[1] - math.cos(angle)*radius


def minute_track(dial, outside, fine, bold, excluded=()):
    for tick in range(60):
        if tick in excluded:
            continue
        major = tick % 5 == 0
        dial.line(dial_point(tick, outside - (10 if major else 4)),
                  dial_point(tick, outside), bold if major else fine, 2 if major else 0.8)


def graphite():
    art = DialArt(radial(photo('metal010.jpg', ('#0c1114', '#343b3c')), CENTER, 105))
    art.ellipse(CENTER, 143, outline='#607776')
    art.ellipse(CENTER, 137, outline='#353f3e')
    minute_track(art, 133, '#879394', '#c4cfc8', (15, 30, 45))
    for tick, value in ((15, '3'), (30, '6'), (45, '9')):
        art.text(dial_point(tick, 111), value, 31, '#eae5d1', 'NotoSans-Bold')
    for tick in (5, 10, 20, 25, 35, 40, 50, 55):
        art.line(dial_point(tick, 114), dial_point(tick, 127), '#eae5d1', 4)
    art.line(dial_point(0, 113), dial_point(0, 128), '#dba15c', 5)
    art.text((160, 138), 'G R A P H I T E', 13, '#e5ded0', 'NotoSans-Bold')
    art.text((160, 250), 'F I E L D', 10, '#92a8a2')
    return art.finish()


def silver():
    art = DialArt(photo('metal010.jpg', ('#c5c0b4', '#f5f1e6')))
    art.ellipse(CENTER, 147, outline='#aa9f8d')
    art.ellipse(CENTER, 141, outline='#ebe5d7', width=2)
    minute_track(art, 132, '#565a58', '#303b3a')
    for hour in range(1, 13):
        art.text(dial_point(hour*5, 109), f'{hour}', 18, '#24302e', 'NotoSerif-Regular')
    art.text((160, 147), 'S I L V E R   S T U D I O', 11, '#343d38')
    art.text((160, 242), '0 1', 10, '#685449')
    return art.finish()


def diver():
    art = DialArt(radial(photo('ocean.jpg', ('#030d13', '#254c53')), CENTER, 90))
    art.ellipse(CENTER, 152, outline='#527a7f', width=2)
    art.ellipse(CENTER, 125, outline='#477172', width=2)
    minute_track(art, 145, '#53817c', '#a9d8ca')
    for tick in (10, 20, 30, 40, 50):
        art.text(dial_point(tick, 135), f'{tick}', 10, '#c7e8d9', 'NotoSans-Bold')
    for tick in range(5, 60, 5):
        point = dial_point(tick, 107)
        if tick in (15, 30, 45):
            art.line(dial_point(tick, 100), dial_point(tick, 113), '#e2f0d3', 6)
        else:
            art.ellipse(point, 5, '#e2f0d3', outline='#7cbab3')
    art.ellipse(dial_point(0, 107), 7, '#f4ba79', outline='#e2f0d3')
    art.text((160, 140), 'D E E P   C U R R E N T', 11, '#d1eddf', 'NotoSans-Bold')
    art.text((160, 246), 'B L U E   W A T E R', 10, '#8fb9b8')
    return art.finish()


def lcd():
    art = DialArt(Image.new('RGBA', CANVAS, '#141b21'))
    art.rect((22, 49, 298, 329), '#1d2b31', '#3f555f', 25)
    art.rect((32, 61, 288, 314), '#212d32', '#435d62', 18)
    art.rect((40, 116, 280, 241), '#889579', '#b2c3a2', 12)
    art.rect((44, 122, 276, 232), '#a0ae88', '#5f6e55', 8)
    art.line((55, 132), (265, 132), '#b2bd99')
    art.line((55, 216), (265, 216), '#7c886c')
    art.text((160, 89), 'P O C K E T   L C D', 16, '#d2e0d8', 'NotoSans-Bold')
    for y in (167, 181):
        art.rect((155, y-3, 161, y+3), '#263c33', radius=1)
    art.line((55, 267), (265, 267), '#6ca6ae', 2)
    art.text((160, 286), 'Q U A R T Z   D I S P L A Y', 11, '#9eb4b6')
    return art.finish()


def photographic(name, title, accent, colors, centering):
    art = DialArt(radial(photo(name, colors, centering), (160, 290), 115))
    art.line((38, 84), (91, 84), accent, 2)
    art.text((160, 261), title, 13, accent, 'NotoSans-Bold')
    for y in (167, 182):
        art.ellipse((158, y), 2.5, accent)
    return art.finish()


def quarter():
    art = DialArt(Image.new('RGBA', CANVAS, '#242a37'))
    art.ellipse(CENTER, 145, '#e9ddc2', '#a79179', 3)
    art.ellipse(CENTER, 139, outline='#b8a98a')
    output = art.finish()
    renderer = QSvgRenderer(str(ART / 'quarter-dial.svg'))
    if not renderer.isValid():
        raise ValueError('Cannot read the source dial SVG')
    layer = QImage(260, 260, QImage.Format.Format_RGBA8888)
    layer.fill(0)
    painter = QPainter(layer)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, 260, 260))
    painter.end()
    output.alpha_composite(Image.frombytes('RGBA', (260, 260), bytes(layer.bits())), (30, 62))
    return output


def digits(family, color, size):
    glyphs = Image.new('RGBA', (41*SCALE, 550*SCALE))
    draw = ImageDraw.Draw(glyphs)
    face = font(family, size*SCALE)
    for digit in range(10):
        glyph = str(digit)
        left, top, right, bottom = face.getbbox(glyph)
        draw.text(((41*SCALE - (right-left)) // 2 - left,
                   (digit*55+27)*SCALE - (bottom-top)//2 - top), glyph, fill=color, font=face)
    return glyphs.resize((41, 550), Image.Resampling.LANCZOS)


def hand_bitmap(component, size, colors, profile):
    width, height = size
    x, y = component.first & 0xffff, component.first >> 16
    image = Image.new('RGBA', (width*SCALE, height*SCALE))
    draw = ImageDraw.Draw(image)
    number = component.binding - 5
    length = (0.69, 0.83, 0.9)[number]
    tip = int((width-x-1)*length) + x
    half = (profile, max(2, profile-2), 1)[number]
    color = colors[number]
    vertices = [(max(2, x-12), y), (x-2, y-half), (tip-9, y-half),
                (tip, y), (tip-9, y+half), (x-2, y+half)]
    draw.polygon([(px*SCALE, py*SCALE) for px, py in vertices], fill=color)
    if half >= 4:
        draw.line((int((x + 5)*SCALE), y*SCALE, int((tip-13)*SCALE), y*SCALE),
                  fill='#f6ead4', width=2*SCALE)
    radius = min(y, height-y-1, 4)
    draw.ellipse(tuple(n*SCALE for n in (x-radius, y-radius, x+radius, y+radius)),
                 fill=color, outline='#29363b', width=SCALE)
    resample = Image.Resampling.NEAREST if number == 2 else Image.Resampling.LANCZOS
    return image.resize(size, resample)


def write_face(name, background, *, glyphs=None, hands=None):
    source = HERE / 'analog-control.bin' if hands else ROOT / 'examples' / 'ember.bin'
    face = FaceDocument(source)
    face.replace_artwork(face.components[0].asset, background)
    if glyphs:
        face.replace_artwork(face.components[1].asset, glyphs)
    if hands:
        colors, profile = hands
        for component in face.components[1:]:
            face.replace_artwork(component.asset, hand_bitmap(component, face.image(component.asset).size,
                                                              colors, profile))
    (COLLECTION / f'{name}.bin').write_bytes(face.data())


def main():
    COLLECTION.mkdir(exist_ok=True)
    write_face('graphite-field', graphite(), hands=(('#d7e1d7', '#eff1dd', '#e58f58'), 6))
    write_face('silver-studio', silver(), hands=(('#253a41', '#213235', '#964d3c'), 4))
    write_face('deep-current', diver(), hands=(('#b9e8d0', '#e6f4ce', '#f7b278'), 9))
    write_face('pocket-lcd', lcd(), glyphs=digits('DSEG7Classic-Bold.ttf', '#263c33', 54))
    write_face('tideline', photographic('ocean.jpg', 'T I D E L I N E', '#d3e9df', ('#091e29', '#496e70'), (0.50, 0.53)),
               glyphs=digits('NotoSans-Bold', '#f0f0db', 55))
    write_face('dune-hour', photographic('dunes.jpg', 'D U N E   H O U R', '#f2c890', ('#251811', '#805e3c'), (0.43, 0.5)),
               glyphs=digits('NotoSans-Bold', '#fae6c1', 55))
    write_face('open-quarter', quarter(), hands=(('#2b3b46', '#253440', '#a44b3e'), 5))


if __name__ == '__main__':
    main()
