"""Listen for the HK11 PRO-A's unsolicited battery notification; no command writes."""
import argparse
import asyncio

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

from hk11_protocol import CONTROL_NOTIFY, parse_battery


async def read_battery(address):
    for attempt in range(1, 4):
        if attempt > 1:
            await asyncio.sleep(2)
        device = await BleakScanner.find_device_by_address(address, timeout=8)
        if device is None:
            print(f'Watch not discovered on attempt {attempt}/3.', flush=True)
            continue
        try:
            async with BleakClient(device, pair=False, timeout=12) as client:
                if client.services.get_characteristic(CONTROL_NOTIFY) is None:
                    print(f'Control notifications unavailable on attempt {attempt}/3.', flush=True)
                    continue
                future = asyncio.get_running_loop().create_future()

                def receive(_, data):
                    percentage = parse_battery(data)
                    if percentage is not None and not future.done():
                        future.set_result(percentage)

                await client.start_notify(CONTROL_NOTIFY, receive)
                try:
                    print('Listening for an unsolicited 0x91 notification…', flush=True)
                    return await asyncio.wait_for(future, timeout=70)
                except TimeoutError:
                    raise SystemExit('No 0x91 battery notification arrived in 70 seconds.') from None
        except BleakError as error:
            print(f'BLE attempt {attempt}/3: {error}', flush=True)
    raise SystemExit('Could not subscribe to the watch control characteristic.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('address', help='Bluetooth address of your HK11 PRO-A')
    args = parser.parse_args()
    print(f'Battery: {asyncio.run(read_battery(args.address))}%')
