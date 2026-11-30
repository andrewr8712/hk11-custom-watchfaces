"""Offline regression tests for face editing and Android packetization."""
import importlib.util
from pathlib import Path
from struct import unpack_from
import unittest

from packetize import build_transfer, file_header

PIL_AVAILABLE = importlib.util.find_spec('PIL') is not None
if PIL_AVAILABLE:
    from hk11_face_studio import FaceDocument, PreviewSample

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


@unittest.skipUnless(PIL_AVAILABLE, 'Pillow is an optional desktop dependency')
class FaceStudioTest(unittest.TestCase):
    def test_templates_preserve_original_bytes_and_render(self):
        templates = [EXAMPLES / 'ember.bin', *sorted((EXAMPLES / 'watchfaces').rglob('*.bin'))]
        self.assertEqual(len(templates), 43)
        for path in templates:
            with self.subTest(path=path.name):
                face = FaceDocument(path)
                self.assertEqual(face.data(), path.read_bytes())
                self.assertEqual(face.preview(PreviewSample()).size, (320, 385))

    def test_collection_uses_the_expected_clock_assets(self):
        collection = EXAMPLES / 'watchfaces' / 'collection'
        for name in ('graphite-field', 'silver-studio', 'deep-current', 'open-quarter'):
            face = FaceDocument(collection / f'{name}.bin')
            self.assertEqual([c.kind for c in face.components], [2, 1, 1, 1])
            self.assertEqual([unpack_from('<H', face.assets[c.asset], 8)[0]
                              for c in face.components[1:]], [0x021e, 0x021e, 0x011e])
        for name in ('pocket-lcd', 'tideline', 'dune-hour'):
            face = FaceDocument(collection / f'{name}.bin')
            self.assertEqual([c.kind for c in face.components], [2, 4, 4])
            self.assertEqual(face.image(face.components[1].asset).size, (41, 550))

    def test_replacement_preserves_tiled_codec_and_pixels(self):
        face = FaceDocument(EXAMPLES / 'watchfaces' / 'analog-control.bin')
        for component in face.components[1:]:
            key = component.asset
            with self.subTest(component=component.name):
                original = face.image(key)
                codec = unpack_from('<H', face.assets[key], 8)[0]
                self.assertIn(codec, (0x011e, 0x021e))
                face.replace_artwork(key, original)
                self.assertEqual(unpack_from('<H', face.assets[key], 8)[0], codec)
                self.assertEqual(face.image(key).tobytes(), original.tobytes())

    def test_overlay_keeps_weather_group_and_reuses_background(self):
        face = FaceDocument(EXAMPLES / 'ember.bin')
        added = face.add_overlays(FaceDocument(EXAMPLES / 'watchfaces' / 'weather-fields.bin'))
        self.assertEqual(added, 5)
        self.assertEqual(face.components[-1].asset, face.components[0].asset)
        face.remove_component(0)
        self.assertTrue(face.data().startswith(b'WF'))


class AndroidTransferTest(unittest.TestCase):
    def test_export_reassembles_original_face(self):
        filename = 'ember.bin'
        face = (EXAMPLES / filename).read_bytes()
        transfer = build_transfer(filename, face)
        header_length, = unpack_from('>H', transfer)
        self.assertEqual(transfer[2:2 + header_length], file_header(filename, face))
        offset = 2 + header_length

        def read_count():
            nonlocal offset
            count, = unpack_from('>H', transfer, offset)
            offset += 2
            return count

        reassembled = bytearray()
        for block in range(read_count()):
            for index in range(read_count()):
                size = read_count()
                self.assertEqual(unpack_from('>BHH', transfer, offset), (0xa1, block, index))
                reassembled.extend(transfer[offset + (9 if index == 0 else 5):offset + size])
                offset += size
        self.assertEqual(offset, len(transfer))
        self.assertEqual(reassembled, face)
