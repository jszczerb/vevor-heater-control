# Heater Control

A small web page that controls a Bluetooth diesel air heater (the common "AirHeaterBLE" controller board used in many VEVOR-style heaters) straight from your phone, without the maker's app.

There's also a [box version](box/README.md) that looks after the heater from a small Ubuntu computer in the house. For a heater that's out of its reach there's a [Bluetooth to Wi-Fi bridge](bridge/README.md) on a small board. This page stays the backup, and needs nothing but a phone.

## Use it

Open the page's GitHub Pages address on your phone:

- **Android:** Chrome
- **iPhone:** the free Bluefy browser (Safari doesn't support Web Bluetooth)

Stand near the heater, close the maker's app, tap **Connect to heater** and pick the heater from the list. The heater PIN is 1234 unless you changed it; you can set it under Settings.

## What it does

- Turns the heater on and off (asks first before turning on)
- Switches between heat level (1 to 10) and target room temperature (8 to 36 °C / 46 to 97 °F)
- Shows room temperature, chamber temperature, supply voltage and fault codes, and warns when the battery is low
- Remembers the heater's Bluetooth name and logs its replies, under Settings and details

## What it never does

It only sends four commands: read status, set mode, on/off, and set level or temperature. It doesn't touch fuel pump, altitude, calibration or timer settings, and the heater's own safety shutdowns stay in charge. Keep the exhaust outside and a CO alarm nearby.

## How it talks to the heater

BLE service `FFE0`, characteristic `FFE1`. Commands are 8 bytes: `AA 55`, PIN / 100, PIN % 100, command, argument (2 bytes, little-endian), checksum (sum of bytes 2 to 6). Status replies come as plain AA55/AA66 frames or 48-byte frames XOR-scrambled with the key "password"; `protocol.js` handles both. Tried on a real VEVOR 12 V 8 kW all-in-one on December 31, 2026: it sends the scrambled AA66 format, with the default PIN. Heaters using the Hcalory format (services `FFF0` or `BD39`) are recognised but not supported yet.

The byte layouts follow the open-source work in [diesel-heater-ble](https://github.com/Spettacolo83/diesel-heater-ble) and [vevor-heater-ble](https://pypi.org/project/vevor-heater-ble/). Not affiliated with VEVOR. Use at your own risk.
