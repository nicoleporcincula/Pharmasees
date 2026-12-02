import asyncio
from bleak import BleakScanner, BleakClient

TARGET_NAME = "PharmaSees_ESP32"
CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"

def notification_handler(sender, data):
    print(f"[ESP32 Notification] {data.decode('utf-8')}")

async def test_two_way():
    print(f"Scanning for {TARGET_NAME}...")
    device = await BleakScanner.find_device_by_name(TARGET_NAME, timeout=10.0)

    if not device:
        print("Device not found.")
        return

    async with BleakClient(device) as client:
        print(f"Connected to {TARGET_NAME}!\n")

        # 1. Subscribe to live notifications from ESP32
        await client.start_notify(CHARACTERISTIC_UUID, notification_handler)
        print("Subscribed to notifications. Listening for 12 seconds...\n")

        # 2. Send a command to the ESP32
        await asyncio.sleep(2)
        command = "DISPENSE_TEST"
        print(f"[Sending to ESP32] {command}")
        await client.write_gatt_char(CHARACTERISTIC_UUID, command.encode("utf-8"))

        # Keep listening for live updates
        await asyncio.sleep(10)

        await client.stop_notify(CHARACTERISTIC_UUID)
        print("\nTest complete. Disconnected cleanly.")

asyncio.run(test_two_way())
