"""Read-only HK11 navigation-capability probe; never starts navigation."""
import argparse
import asyncio

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError
from hk11_protocol import (
    CONTROL_NOTIFY, CONTROL_WRITE, READ_NAVIGATION_STATUS, navigation_status_payload,
)


async def probe(address):
    for attempt in range(1, 4):
        device = await BleakScanner.find_device_by_address(address, timeout=8)
        sent = False
        if device is not None:
            try:
                async with BleakClient(device, pair=False, timeout=12) as client:
                    if client.services.get_characteristic(CONTROL_NOTIFY) and client.services.get_characteristic(CONTROL_WRITE):
                        reply = asyncio.get_running_loop().create_future()

                        def receive(_, data):
                            if navigation_status_payload(data) is not None and not reply.done():
                                reply.set_result(bytes(data))

                        await client.start_notify(CONTROL_NOTIFY, receive)
                        sent = True
                        await client.write_gatt_char(CONTROL_WRITE, READ_NAVIGATION_STATUS, response=False)
                        print('Read-only navigation query submitted.', flush=True)
                        try:
                            data = await asyncio.wait_for(reply, timeout=8)
                        except TimeoutError:
                            raise SystemExit('No matching lane-09/subtype-01 status reply within 8 seconds.') from None
                        print(f'Lane 09 notification: {data.hex(" ")}')
                        return
            except BleakError:
                if sent:
                    raise
        print(f'Control channel unavailable on attempt {attempt}/3.', flush=True)
        await asyncio.sleep(2)
    raise SystemExit('No control channel. No query sent.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('address')
    asyncio.run(probe(parser.parse_args().address))
