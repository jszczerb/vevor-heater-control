# Heater bridge

The program for a small ESP32-S3 board that talks Bluetooth to a diesel heater and Wi-Fi to the [box app](../box/README.md). On a board with a touch screen it's a panel for the heater too. Setting one up needs none of this: `sudo diesel-heater bridge` loads the finished program.

Boards, both with 8 MB flash and one program for both:

- PanelLan ZX2D80CE02S-V10, sold by AITRIP and others: 2.8 inch, 320 x 240, ST7789 screen on an 8-bit bus, FT5x06 or FT6336U touch. At its start the program looks for the touch chip and shows the panel when it finds one. If the picture is upside down, tap the top right corner, then **Turn picture around**.
- Seeed Studio XIAO ESP32S3: no screen, just the light.

Boards without Bluetooth LE and Wi-Fi together don't work: ESP32-S2, ESP8266, ESP32-H2.

## Parts

| File | What |
|---|---|
| `main/core.c` | Everything it decides: the four commands, the time limit, keeping "off" until the heater confirms it. No hardware in it |
| `main/ble.c` | Finds the heater by its address and holds the connection (NimBLE, service FFE0, characteristic FFE1) |
| `main/phone.c` | What a phone may ask over Bluetooth, and the answers in pieces. No hardware in it |
| `main/panel.c`, `reading.c` | The panel: screens, touches, holding to start, dimming. No hardware in it |
| `main/gfx.c`, `fonts.c` | Drawing, and the letters (made by `tools/fonts.py` from Inter) |
| `main/screen.c` | The screen, the touch chip and the light behind it |
| `main/network.c` | Joins the Wi-Fi and keeps trying |
| `main/main.c` | Signed messages from the box (UDP port 8441), updates, settings, the light |
| `main/pretend.c` | A pretend heater, for the emulator only |
| `test_core.py` | Tests of `core.c` with a pretend clock: `python3 test_core.py`, needs gcc |
| `test_panel.py` | Taps the pretend panel and looks at the result. `python3 test_panel.py pictures FOLDER` saves what it shows |
| `build.sh` | Builds with ESP-IDF 5.4 and puts the result into the box app |

## Messages

Order: `DHB1`, operation (1), message id (8), the bridge's start number (8), count (8), length (2), data, signature (16). Answer: `DHR1`, operation, message id, start number, result (1), length, data, signature. Numbers are little-endian. The signature is the first 16 bytes of HMAC-SHA256 over everything before it.

The bridge takes a new random start number each time it starts, and the count has to go up, so a recorded message is worth nothing later. The same message sent twice gets the same answer and is done once. Anything without the right signature gets no answer at all. The messages are signed, not hidden: someone on the home network could read the temperature, but not give an order.

Operations: 1 status, 2 on (with the time limit in seconds, 0 for none), 3 off, 4 mode, 5 level or temperature, 6 time limit, 7 which heater, 8 listen around, 9 what was heard, 10 let go for a while, 11 new program (size, port, SHA-256; the bridge fetches it from the box that ordered it), 12 what the panel shows from outside (the weather).

A status ends with four things about the panel: whether there is one, how often something was done there, what it was last (+64 when a phone did it over Bluetooth), and how long ago.

## Phones, by Bluetooth

The heater takes one connection, and the bridge has it. So the bridge announces itself as "Bridge to heater" with a service of its own, `b8d30001-6c1f-4f0a-9d6e-7a1c5e2f4a10`, and does what a phone asks by its own rules. It has one characteristic, `b8d30002-...`, for writing and notifying:

- Order: operation (1), the heater's PIN (2), data. Only 1 status, 2 on, 3 off, 4 mode, 5 level or temperature and 6 time limit. On and time limit need a time. Off works with any PIN.
- Answer: version 1, operation, result (32 is a wrong PIN), then the same status the box gets. It comes in pieces of at most 20 bytes, each starting with its number, +128 on the last one.

Two phones can be connected at once. One that says nothing for a minute is let go.

## On the board

`partitions.csv` has two places for the program, so a new one that doesn't work gives way to the old one. The Wi-Fi's name and password and the shared key are in the `setup` part, written over USB and never sent anywhere. Someone who holds the board can read them out over USB.

Not affiliated with VEVOR, Seeed or Espressif. Use at your own risk.
