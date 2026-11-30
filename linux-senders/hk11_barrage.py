"""Scrolling text codec and acknowledged transfer for HK11 PRO-A 3.07."""
import asyncio
import struct

from PIL import Image, ImageDraw, ImageFont

from hk11_dial import encode_asset
from hk11_protocol import CONTROL_WRITE
from packetize import BLOCK_SIZE, block_packets, crc16

DEFAULT_FONT = '/usr/share/fonts/noto/NotoSans-Regular.ttf'
FILE_WRITE = '6e400012-b5a3-f393-e0a9-e50e24dcca9e'
FILE_NOTIFY = '6e400013-b5a3-f393-e0a9-e50e24dcca9e'
FINAL_ACK = bytes.fromhex('b1 ff ff 03')


def render(text, font=DEFAULT_FONT):
    if not text.strip() or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError('Enter a non-empty single line of text.')
    face = ImageFont.truetype(font, 100)
    _, top, _, bottom = face.getbbox(text)
    width = max(1, int(face.getlength(text)) + 40)
    if width > 3500:
        raise ValueError('Text exceeds the 3,500-pixel bitmap limit.')
    image = Image.new('RGBA', (width, 180), (0, 0, 0, 255))
    ImageDraw.Draw(image).text((20, (180 - (bottom - top)) // 2 - top),
                              text, font=face, fill='white')
    return image


def encode_tiled(image):
    image = image.transpose(Image.Transpose.ROTATE_270)
    width, height = image.size
    stream = bytearray()
    offsets = [0]
    for y in range(0, height, 30):
        for x in range(0, width, 30):
            tile = image.crop((x, y, x + 31, y + 31))
            row = Image.frombytes('RGBA', (961, 1), tile.tobytes())
            stream.extend(encode_asset(row)[20:])
            offsets.append(len(stream))
    step = round(len(stream) / (len(offsets) - 1))
    deltas = [offset - index * step for index, offset in enumerate(offsets)]
    if step > 65535 or any(not -32768 <= delta <= 32767 for delta in deltas):
        raise ValueError('Encoded bitmap exceeds PA tile limits.')
    header = struct.pack('<2sHHHHH4s', b'PA', 0x100, width, height, 0x21e, step, bytes(4))
    return header + struct.pack(f'<{len(deltas)}h', *deltas) + stream


def file_header(data):
    payload = b'\x00\x0abullet.bin\x0dbullet_screen' + struct.pack('>IH', len(data), crc16(data))
    return struct.pack('>BHHHH', 0xa0, 0, 0, len(payload), crc16(payload)) + payload


def text_packets(text):
    payload = bytes.fromhex('00 21 01 00 00 00 00 ff ff ff 00 00 00 01 00 00 00') + text.encode('utf-8')
    message = b'\xea' + struct.pack('>H', len(payload)) + payload
    yield message[:20]
    for index, start in enumerate(range(20, len(message), 19)):
        yield bytes([index]) + message[start:start + 19]


async def transfer(client, data, text, progress):
    """Use the verified packet order and pacing on an existing BLE connection."""
    if any(client.services.get_characteristic(uuid) is None for uuid in (FILE_WRITE, FILE_NOTIFY)):
        raise RuntimeError('Watch file service is unavailable.')
    acknowledgements = asyncio.Queue()
    speed_requested = False

    async def write(uuid, packet, delay=0):
        await asyncio.wait_for(client.write_gatt_char(uuid, packet, response=False), 5)
        await asyncio.sleep(delay)

    async def control(hex_packet):
        await write(CONTROL_WRITE, bytes.fromhex(hex_packet), 0.11)

    async def acknowledgement():
        return await asyncio.wait_for(acknowledgements.get(), 12)

    try:
        await asyncio.wait_for(client.start_notify(
            FILE_NOTIFY, lambda _, value: acknowledgements.put_nowait(bytes(value))), 5)
        await control('ea 00 05 00 02 03 04 0e')
        speed_requested = True
        await control('ab 00 04 ff 87 80 01')
        await control('ea 00 05 00 21 02 00 00')
        await write(FILE_WRITE, file_header(data))
        if await acknowledgement() != bytes.fromhex('b0 00 00 00'):
            raise RuntimeError('Watch rejected the scrolling-text header.')
        count = (len(data) + BLOCK_SIZE - 1) // BLOCK_SIZE
        for index in range(count):
            start = index * BLOCK_SIZE
            for packet in block_packets(index, data[start:start + BLOCK_SIZE]):
                await write(FILE_WRITE, packet, 0.017)
            ack = await acknowledgement()
            last = index + 1 == count
            if not (last and ack == FINAL_ACK):
                if ack != struct.pack('>BHB', 0xb1, index, 0):
                    raise RuntimeError(f'Watch rejected block {index + 1}.')
                if last and await acknowledgement() != FINAL_ACK:
                    raise RuntimeError('Watch did not confirm the complete file.')
            progress(index + 1, count)
        await control('ea 00 05 00 21 02 01 00')
        for packet in text_packets(text):
            await write(CONTROL_WRITE, packet, 0.065)
    finally:
        if client.is_connected:
            try:
                if speed_requested:
                    await control('ab 00 04 ff 87 80 00')
            finally:
                if client.is_connected:
                    await asyncio.wait_for(client.stop_notify(FILE_NOTIFY), 5)
