# Rebuild prompt: Heater Control (diesel heater web page)

Version this rebuilds: commit a0c5f8b on main of github.com/jszczerb/vevor-heater-control (Dec 14, 2026).
Last updated: December 18, 2026.

Paste everything below this line into a new Claude session to rebuild the app from scratch.

---

Build a small, dependency-free web page that controls a Bluetooth diesel air heater from a phone, replacing the maker's app. The target heater is a VEVOR all-in-one 12V 8KW diesel heater (model ZCJRQWS12V8KW52EEV9), which uses the common "AirHeaterBLE" Bluetooth controller board found in many VEVOR-style heaters. The phone is Android, so the page must work in Chrome on Android via Web Bluetooth. On iPhone it would need the Bluefy browser (Safari has no Web Bluetooth).

## Stack and hosting

- Plain HTML, CSS and JavaScript ES modules. No build step, no frameworks, no external libraries.
- Exactly three app files at the repo root: `index.html` (layout, styles, UI logic), `protocol.js` (command building and status parsing), `README.md`. The repo also holds `rebuild_prompt.md`, a copy of this prompt.
- Hosted on GitHub Pages from the main branch, root folder, because Web Bluetooth only works on a secure (HTTPS) page. The repo is public (it holds nothing personal), so Pages is free. Address: https://jszczerb.github.io/vevor-heater-control/
- Pages is turned on by the repo owner in Settings > Pages > Deploy from a branch > main, / (root).

## Bluetooth protocol (protocol.js)

- Service UUID `0000ffe0-0000-1000-8000-00805f9b34fb`, characteristic `0000ffe1-0000-1000-8000-00805f9b34fb`. Commands are written to it, and status replies arrive as notifications on the same characteristic.
- Other heater families, recognised only so the page can say "not supported yet": `0000fff0-...` = Hcalory (older), `0000bd39-...` = Hcalory (newer).
- Command frame, 8 bytes: `AA 55 | PIN/100 | PIN%100 | command | arg low byte | arg high byte | checksum`, where checksum = (bytes 2+3+4+5+6) & 0xFF. PIN is 0 to 9999, default 1234.
- Only four commands are ever allowed (throw an error for anything else): 1 = read status (arg 0), 2 = set mode (arg 1 = level, 2 = temperature), 3 = power (arg 1 = on, 0 = off), 4 = set level or target temperature.
- Limits: level 1 to 10 (or the board's own max when it reports one), target temperature 8 to 36 °C. If the heater works in Fahrenheit (tempUnit 1), convert the target to °F before sending.
- Status parsing, `parseStatus(bytes)` returns `{ format, state }` or null:
  - If the packet is 48+ bytes and does not start AA 55 / AA 66, XOR the first 48 bytes with the key "password" (bytes 112 97 115 115 119 111 114 100, repeating) and mark it encrypted.
  - Must then start AA 55 or AA 66, else null. Common: on = byte3 == 1, step = byte5, mode = byte8.
  - Plain frames (AA55 needs 17+ bytes, AA66 18+): error = AA66 ? byte17 & 0x3F : byte4. Mode 1: level = byte9. Mode 2: setTemp = byte9, level = byte10 + 1. Mode 0: level = byte10 + 1. voltage = (byte12*256 + byte11)/10. caseTemp = signed16(byte14*256 + byte13). roomTemp = signed16(byte16*256 + byte15). tempUnit = 0.
  - Encrypted frames: error = AA66 ? byte35 & 0x3F : byte4. tempUnit = (AA66 and byte27 == 1) ? 1 : 0. level = byte10. setTemp = byte9 (convert from °F if tempUnit 1). voltage = (byte11*256 + byte12)/10. caseTemp = signed16(byte13*256 + byte14). roomTemp = signed16(byte32*256 + byte33)/10. maxLevel = 5 if byte44 == 6, 4 if byte17 == 0xF0. If byte37 == 1, CO ppm = byte38<<8 | byte39.
  - Clamp level and setTemp to the limits. format string is "AA55" or "AA66" plus " encrypted" when scrambled.
- Name tables: steps {0 Standby, 1 Self-test, 2 Igniting, 3 Heating, 4 Cooling down, 6 Fan only}; modes {0 Manual, 1 Level, 2 Temperature, 3 Fan only, 4 Max heat}; errors {0 No fault, 1 E1 Startup failure, 2 E2 Lack of fuel, 3 E3 Supply voltage out of range, 4 E4 Outlet sensor fault, 5 E5 Inlet sensor fault, 6 E6 Fuel pump fault, 7 E7 Fan fault, 8 E8 Ignition unit fault, 9 E9 Overheating, 10 E10 Overheat sensor fault, 11 CO warning, 50 Low battery}.
- Export a `toHex` helper for the log.
- Byte layouts follow the open-source projects diesel-heater-ble by Spettacolo83 (MIT) and vevor-heater-ble (PyPI). Check command bytes against their literals with a small Node test before shipping.

## Page (index.html)

- Dark, phone-first single column (max width 460px), rounded cards, orange "hot" accent, safe-area padding. theme-color #0f1115.
- Header "Heater Control" with a connection pill (Not connected / Searching / Connecting / Connected / No reply: check the PIN / Disconnected).
- If `navigator.bluetooth` is missing, show a card explaining: Chrome on Android, Bluefy on iPhone; disable Connect.
- Connect card: big "Connect to heater" button and a note to stand near the heater and close the maker's app (one phone at a time). Uses `requestDevice({acceptAllDevices: true, optionalServices: [FFE0 + the Hcalory services]})`. If FFE0 is missing, say which other family it is or that the device isn't a known heater.
- On connect: start notifications, send status, then poll status every 2.5 s; if no reply for 8 s, show "No reply: check the PIN".
- Writes go through a promise queue, 250 ms apart, using write-with-response when the characteristic supports it.
- Hero card: room temperature (big), state text (Off / step name / Cooling down / Waiting for the heater), and a round power button. Turning on asks a confirm ("Exhaust outside, fuel line connected, nothing blocking the vents, CO alarm nearby") unless that setting is off. Turning off sends immediately.
- Mode card: segmented control Heat level / Temperature, a −/+ stepper with the target value and a gradient bar. Changes are debounced 600 ms, then send mode (if different), the target, then status. In °F display, steps are 1 °F but the value is held in °C.
- Stats row: chamber temperature, battery voltage, running level.
- Error card (red) shows the fault name when error != 0, with a note that the heater's own safety shutdown is in charge.
- Settings and details (collapsible): heater PIN (4 digits, default 1234), °F/°C display (default °F), ask before turning on (default yes), detected command format, Disconnect button, and a Bluetooth log (newest first, hex of every frame, capped at 6000 characters).
- Settings are saved in localStorage under keys prefixed `heater.` (pin, unit, confirmOn, mode).
- Footer safety note: only on/off and level/temperature are changed; fuel pump, altitude and calibration are never touched; keep exhaust outside and a CO alarm nearby.

## README.md

Short: what it is, how to open it (Chrome on Android, Bluefy on iPhone), what it does, what it never does, the protocol summary, credits to the two open-source projects, "Not affiliated with VEVOR. Use at your own risk."

## Safety rules (must keep)

- Never send anything but commands 1 to 4. No pump, fuel, altitude, calibration or timer writes.
- Never override the heater's own shutdowns.

## Project rules

- Code and its history live in the public GitHub repo jszczerb/vevor-heater-control. No keys, passwords or personal data in it.
- A copy of the files and the documentation Doc "Diesel Heater App - Project Documentation" live in Google Drive, PROJECTS > Claude > Diesel Heater App. Update the Doc (status, next steps, change log) and this rebuild_prompt with every change, in Drive and in the repo.

## Current status and known gaps (Dec 18, 2026)

- Built and live Dec 14, 2026. Command bytes checked against the reference code. Not yet tried on the real heater; first test planned for late December 2026.
- Unknown until that test: which status format the heater sends, and whether its PIN is still 1234.
- Hcalory-format heaters are detected but not supported.
- Options not taken: ESP32 bridge with Home Assistant (remote control over Wi-Fi), native phone app.
