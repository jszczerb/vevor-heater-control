# Heater bridge

The program for a small ESP32-S3 board that talks Bluetooth to a diesel heater and Wi-Fi to the [box app](../box/README.md). Setting one up needs none of this: `sudo diesel-heater bridge` loads the finished program.

Board: Seeed Studio XIAO ESP32S3 (8 MB flash). Boards without Bluetooth LE and Wi-Fi together don't work: ESP32-S2, ESP8266, ESP32-H2.

## Parts

| File | What |
|---|---|
| `main/core.c` | Everything it decides: the four commands, the time limit, keeping "off" until the heater confirms it. No hardware in it |
| `main/ble.c` | Finds the heater by its address and holds the connection (NimBLE, service FFE0, characteristic FFE1) |
| `main/network.c` | Joins the Wi-Fi and keeps trying |
| `main/main.c` | Signed messages from the box (UDP port 8441), updates, settings, the light |
| `main/pretend.c` | A pretend heater, for the emulator only |
| `test_core.py` | Tests of `core.c` with a pretend clock: `python3 test_core.py`, needs gcc |
| `build.sh` | Builds with ESP-IDF 5.4 and puts the result into the box app |

## Messages

Order: `DHB1`, operation (1), message id (8), the bridge's start number (8), count (8), length (2), data, signature (16). Answer: `DHR1`, operation, message id, start number, result (1), length, data, signature. Numbers are little-endian. The signature is the first 16 bytes of HMAC-SHA256 over everything before it.

The bridge takes a new random start number each time it starts, and the count has to go up, so a recorded message is worth nothing later. The same message sent twice gets the same answer and is done once. Anything without the right signature gets no answer at all. The messages are signed, not hidden: someone on the home network could read the temperature, but not give an order.

Operations: 1 status, 2 on (with the time limit in seconds, 0 for none), 3 off, 4 mode, 5 level or temperature, 6 time limit, 7 which heater, 8 listen around, 9 what was heard, 10 let go for a while, 11 new program (size, port, SHA-256; the bridge fetches it from the box that ordered it).

## On the board

`partitions.csv` has two places for the program, so a new one that doesn't work gives way to the old one. The Wi-Fi's name and password and the shared key are in the `setup` part, written over USB and never sent anywhere. Someone who holds the board can read them out over USB.

Not affiliated with VEVOR, Seeed or Espressif. Use at your own risk.
