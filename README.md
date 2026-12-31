# Heater Control

A small web page that controls a Bluetooth diesel air heater (the common "AirHeaterBLE" controller board used in many VEVOR-style heaters) without the maker's app. It needs nothing but a phone near the heater.

It can do more with a [box version](box/README.md) that looks after the heater from a small Ubuntu computer in the house. Then this page goes over Wi-Fi first and by Bluetooth when the Wi-Fi is down. For a heater that's out of the box's reach there's a [bridge](bridge/README.md) on a small board, which can be a touch panel at the heater too.

## Use it

Open the page's GitHub Pages address on your phone:

- **Android:** Chrome
- **iPhone:** the free Bluefy browser (Safari doesn't support Web Bluetooth)

Stand near the heater, close the maker's app, tap **Connect to heater** and pick the heater from the list. The heater PIN is 1234 unless you changed it; you can set it under Settings.

## Wi-Fi first, Bluetooth as the backup

Open the box version's page on the phone, go to its settings and tap **Open the phone page**. From then on this page knows the box. The address stays on the phone. Do it once per address you use, for instance once at home and once over Tailscale.

- Chrome asks once whether the page may reach devices on your local network. Allow it.
- The page always says which way is in use: over Wi-Fi through the box, by Bluetooth through the bridge, or by Bluetooth straight to the heater.
- When the box doesn't answer, or can't reach the heater, the page offers **Connect by Bluetooth**. A browser needs that tap and a pick from its list each time. With a bridge at the heater, pick **Bridge to heater**: the heater talks to one device at a time, and that's the bridge.
- Through the bridge a start always has a time limit, and the bridge keeps it when you walk away. When the Wi-Fi works again, the page goes back to it by itself. Straight on the heater it waits for your tap, because it has to let go first.
- A start is sent once and never again by itself. An Off that didn't get through goes out again, whichever way comes back, for 5 minutes.
- Over Wi-Fi the box's rules hold: a start needs the App Hub's PIN and the question about the exhaust. By Bluetooth it's the heater's own PIN, as in the maker's app.
- Add the page to the home screen and it opens without internet too.

If the box itself holds the heater with its own Bluetooth and only the Wi-Fi is down, a phone can't get in until the box lets go or loses power.

## What it does

- Turns the heater on and off (asks first before turning on)
- Switches between heat level (1 to 10) and target room temperature (8 to 36 °C / 46 to 97 °F)
- Shows room temperature, chamber temperature, supply voltage and fault codes, and warns when the battery is low
- Over Wi-Fi or through the bridge: a time to switch off by itself
- Remembers the heater's Bluetooth name and logs its replies, under Settings and details

## What it never does

It only sends four commands: read status, set mode, on/off, and set level or temperature. It doesn't touch fuel pump, altitude, calibration or timer settings, and the heater's own safety shutdowns stay in charge. Keep the exhaust outside and a CO alarm nearby.

## How it talks to the heater

BLE service `FFE0`, characteristic `FFE1`. Commands are 8 bytes: `AA 55`, PIN / 100, PIN % 100, command, argument (2 bytes, little-endian), checksum (sum of bytes 2 to 6). Status replies come as plain AA55/AA66 frames or 48-byte frames XOR-scrambled with the key "password"; `protocol.js` handles both. Tried on a real VEVOR 12 V 8 kW all-in-one on December 31, 2026: it sends the scrambled AA66 format, with the default PIN. Heaters using the Hcalory format (services `FFF0` or `BD39`) are recognised but not supported yet.

`ways.js` holds the other two ways: the box's small API, and the bridge's own Bluetooth service (described in [bridge](bridge/README.md)). `sw.js` keeps the page on the phone. After a change to the page, `node test_page.mjs` checks its logic and says which name `sw.js` needs, so phones fetch the new files.

The byte layouts follow the open-source work in [diesel-heater-ble](https://github.com/Spettacolo83/diesel-heater-ble) and [vevor-heater-ble](https://pypi.org/project/vevor-heater-ble/). Not affiliated with VEVOR. Use at your own risk.
