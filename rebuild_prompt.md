# Rebuild prompt: Heater Control (diesel heater: phone page, box version, and the bridge with its touch panel)

Version this rebuilds: the phone page and box version 1.3.1 with bridge program 1.1.0, main of github.com/jszczerb/vevor-heater-control (Dec 31, 2026).
Last updated: December 31, 2026.

Paste everything below this line into a new Claude session to rebuild the app from scratch.

---

There are three parts that share one heater protocol: a phone page (needs only a phone; goes over Wi-Fi first when there's a box, and by Bluetooth when the Wi-Fi is down) and a box version that runs on a small Ubuntu computer in the house. A third part is optional: a small board near the heater that joins its Bluetooth to the home Wi-Fi, and can be a touch panel for the heater. Build the phone page first, then the box version and the bridge described further down.

# Part 1: the phone page

Build a small, dependency-free web page that controls a Bluetooth diesel air heater from a phone, replacing the maker's app. The target heater is a VEVOR all-in-one 12V 8KW diesel heater (model ZCJRQWS12V8KW52EEV9), which uses the common "AirHeaterBLE" Bluetooth controller board found in many VEVOR-style heaters. The phone is Android, so the page must work in Chrome on Android via Web Bluetooth. On iPhone it would need the Bluefy browser (Safari has no Web Bluetooth).

## Stack and hosting

- Plain HTML, CSS and JavaScript ES modules. No build step, no frameworks, no external libraries.
- App files at the repo root: `index.html` (layout, styles, UI logic), `protocol.js` (command building and status parsing), `ways.js` (the ways over the box and the bridge), `sw.js` and `manifest.webmanifest` and `icon.svg` (so it opens from the home screen without internet), `README.md`, `test_page.mjs`. The repo also holds `rebuild_prompt.md`, a copy of this prompt, and `box/`, the box version.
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
  - Plain frames (AA55 needs 17+ bytes, AA66 18+): error = AA66 ? byte17 : byte4 (the raw byte, no mask). Mode 1: level = byte9. Mode 2: setTemp = byte9, level = byte10 + 1. Mode 0: level = byte10 + 1. voltage = (byte12*256 + byte11)/10. caseTemp = signed16(byte14*256 + byte13). roomTemp = signed16(byte16*256 + byte15). tempUnit = 0.
  - Encrypted frames: error = AA66 ? byte35 : byte4 (the raw byte, no mask). tempUnit = 1 when the low four bits of byte27 are 1, for both encrypted formats. level = byte10. setTemp = byte9 (convert from °F if tempUnit 1). voltage = (byte11*256 + byte12)/10. caseTemp = signed16(byte13*256 + byte14). roomTemp = signed16(byte32*256 + byte33)/10. maxLevel = 5 if byte44 == 6, 4 if byte17 == 0xF0. If byte37 == 1, CO ppm = byte38<<8 | byte39.
  - Clamp level and setTemp to the limits. format string is "AA55" or "AA66" plus " encrypted" when scrambled.
- Name tables: steps {0 Standby, 1 Self-test, 2 Igniting, 3 Heating, 4 Cooling down, 6 Fan only}; modes {0 Manual, 1 Level, 2 Temperature, 3 Fan only, 4 Max heat}; errors {0 No fault, 1 E1 Startup failure, 2 E2 Lack of fuel, 3 E3 Supply voltage out of range, 4 E4 Outlet sensor fault, 5 E5 Inlet sensor fault, 6 E6 Fuel pump fault, 7 E7 Fan fault, 8 E8 Ignition unit fault, 9 E9 Overheating, 10 E10 Overheat sensor fault, 11 CO warning, 50 Low battery}. That error list is for AA55. AA66 heaters number their faults differently, so keep a separate list for them (see ERROR_NAMES in protocol.js) and pick by format with `errorName(format, code)`.
- `supplyWarning(state)` returns null or a level and words for a low 12 V supply (double the limits when the reading shows a 24 V system). At rest: warn below 12.2 V. Lighting (steps 1 and 2): warn below 10.5, serious below 10.0. Running: warn below 11.5, serious below 10.8. The words explain why it matters: if the power goes while the heater is hot, its fan can't cool it. Never advise charging while it runs; VEVOR's manual for similar heaters says not to.
- Export a `toHex` helper for the log.
- Byte layouts follow the open-source projects diesel-heater-ble by Spettacolo83 (MIT) and vevor-heater-ble (PyPI). Check command bytes against their literals with a small Node test before shipping.

## Page (index.html)

- Dark, phone-first single column (max width 460px), rounded cards, orange "hot" accent, safe-area padding. theme-color #0f1115.
- Header "Heater Control" with a connection pill (Not connected / Searching / Connecting / Connected / No reply: check the PIN / Disconnected).
- If `navigator.bluetooth` is missing, show a card explaining: Chrome on Android, Bluefy on iPhone; disable Connect.
- Connect card: big "Connect to heater" button and a note to stand near the heater and close the maker's app (one phone at a time). Uses `requestDevice({acceptAllDevices: true, optionalServices: [FFE0, the bridge's service, the Hcalory services]})`. If FFE0 is missing, say which other family it is or that the device isn't a known heater.
- On connect: start notifications, send status, then poll status every 2.5 s; if no reply for 8 s, show "No reply: check the PIN".
- Writes go through a promise queue, 250 ms apart, using write-with-response when the characteristic supports it.
- Hero card: room temperature (big), state text (Off / step name / Cooling down / Waiting for the heater), and a round power button. Turning on asks a confirm ("Exhaust outside, fuel line connected, nothing blocking the vents, CO alarm nearby", plus the battery voltage) unless that setting is off. Turning off sends immediately.
- Mode card: segmented control Heat level / Temperature, a −/+ stepper with the target value and a gradient bar. Changes are debounced 600 ms, then send mode (if different), the target, then status. In °F display, steps are 1 °F but the value is held in °C.
- Stats row: chamber temperature, battery voltage, running level.
- Error card (red) shows the fault name when error != 0, with a note that the heater's own safety shutdown is in charge.
- Supply card (yellow, or red when serious) from `supplyWarning`.
- The connect card says that the heater talks to one device at a time, and to press "Let go" in the box app first when a home box looks after it.
- Settings and details (collapsible): the heater's Bluetooth name (kept after connecting), heater PIN (4 digits, default 1234), °F/°C display (default °F), ask before turning on (default yes), detected command format, Disconnect button, and a Bluetooth log (newest first, hex of every command sent and every reply received, capped at 14000 characters).
- Settings are saved in localStorage under keys prefixed `heater.` (pin, unit, confirmOn, mode, name, boxes).
- Footer safety note: only on/off and level/temperature are changed; fuel pump, altitude and calibration are never touched; keep exhaust outside and a CO alarm nearby.

### Wi-Fi first, Bluetooth when it's down

What a browser allows (checked Dec 31, 2026): Web Bluetooth needs an https page, a tap and a pick from the list each time. Since Chrome's Local Network Access rules, an https page may fetch `http://` addresses at home when the person allows it once, with `targetAddressSpace: "local"` in the fetch and CORS answers from the box. So one https page does both on Chrome for Android. Pass the wrong address space and Chrome refuses, so after a failed try leave the hint out the next time. An iPhone in Bluefy may only do the Bluetooth part.

- Three ways, and the page always shows which one is in use: "wifi" through the box, "bridge" by Bluetooth through the bridge, "bt" by Bluetooth straight to the heater. "bt" works exactly as described above.
- The box's own page links here with its address in the part after # (`#box=http://...`). The page keeps it in localStorage (`heater.boxes`, up to 8) and takes it out of the address bar. It can also be typed under Settings. No address is ever in the repo.
- With a box known it starts on Wi-Fi: `GET /api/status` every 2.5 s, the last good address first, then all at once. The heater's last message comes along as hex (`heater.frame`), so the same `parseStatus` draws it. If the box's house has no heater, look at the house in its list that has one (`?house=`).
- After two misses, or when the box can't reach the heater, show "Connect by Bluetooth" and keep trying Wi-Fi. If the permission is denied, say how to allow it.
- Bluetooth: look for FFE0 first, then the bridge's service `b8d30001-6c1f-4f0a-9d6e-7a1c5e2f4a10`, then the other families.
- When Wi-Fi works again: from the bridge go back by itself after two good answers with a fresh reading. Straight on the heater, offer "Go back to Wi-Fi", because it has to let go of the heater first.
- Over Wi-Fi and through the bridge a start asks, on one sheet, for a tick about the exhaust and the alarm and for a time to run. Over Wi-Fi also the App Hub's PIN, every time, never kept; "until someone switches it off" only at home. Through the bridge there's always a time. If the way changes while the sheet is open, nothing is sent.
- A start or a change is sent once. With no answer, say that it isn't clear whether it arrived and to check the readings. Never send it again on another way.
- Off may be repeated: keep it for 5 minutes and send it on whichever way comes back, with a clear card meanwhile. A new start forgets it.
- Level and temperature over Wi-Fi get a Set button, because they need the PIN.
- `sw.js` keeps the page's own files and answers from that copy; its cache name holds a hash of the files, and `test_page.mjs` checks it. It never touches the box or anything else.
- On a wide screen the cards go side by side.

## README.md

Short: what it is, how to open it (Chrome on Android, Bluefy on iPhone), what it does, what it never does, the protocol summary, credits to the two open-source projects, "Not affiliated with VEVOR. Use at your own risk."

# Part 2: the box version (box/)

A program for a small Ubuntu computer that stays near the heater, so phones and computers on the home network can see and control it, also when nobody is standing next to it. It works with no internet.

## Stack

- Python 3.10 or newer from Ubuntu itself (22.04 and newer). Only Ubuntu's own packages: `python3-dbus`, `python3-gi`, `bluez`. No pip, no web framework: the standard library's ThreadingHTTPServer, one HTML page, one SVG icon.
- BlueZ over the system D-Bus (GLib loop in its own thread, bridged to asyncio).
- A systemd service (Type=notify with a 60 s watchdog, its own system user `dieselheater`, tight sandbox; the one capability is CAP_NET_ADMIN, only to read the live connection's signal from the kernel). RestrictAddressFamilies has no AF_NETLINK, so list the network cards from /sys/class/net and never with socket.if_nameindex(). Started by hand such a mistake doesn't show, so try the bridge with the installed service too (`tests/installed.sh`). DynamicUser doesn't work here: D-Bus drops the connection.
- Program in /opt/diesel-heater, data in /var/lib/diesel-heater, port 8440 from /etc/default/diesel-heater. `install.sh`, `uninstall.sh`, `pack.sh` (makes diesel-heater-VERSION.tar.gz and prints its sha256). The same package goes on every box. No house names, hostnames, addresses or PINs in the code.
- `diesel-heater check` prints adapter, connection and last message with no addresses or PINs.

## Choosing the Bluetooth adapter

- Identify an adapter by its own address and by the USB maker and product behind it in /sys. Never by hci number, because hci0 and hci1 can swap at a restart.
- Built in or plugged in: the USB maker and model decide. Makers of chips inside computers (Intel, Realtek, MediaTek and others) count as built in, except their few dongle models (0bda:8771, for example); dongle makers (TP-Link, ASUS and others) count as plugged in. The kernel's `removable` word only settles makers in neither list, because a real mini PC says `removable` about its built-in Realtek. Keep a test for that.
- Automatic choice: a plugged-in adapter goes before a built-in one, and one plugged in later takes over (not during a timed run).
- Once a plugged-in adapter has been used, or the person chose one, never quietly fall back to another. Say plainly that it's missing and offer the others. The one exception is a timed run: there the best other adapter steps in until the heater is off, and the page and the events say so. The person can also change the adapter in a timed run once the heater isn't connected.
- Show the adapter in use, the heater's signal, and the share of questions the heater answered in the last 10 minutes. Two adapters measure signal differently, so the answered share is the fair comparison.
- Never reset or power-cycle an adapter. Other programs may share it.

## The heater

- Same four commands and same status parsing as Part 1, and nothing else. A family other than FFE0 is recognised and never driven, because some toggle on and off with one command.
- The person picks the heater from a list ("Look for the heater", one minute; unknown devices under "Everything else nearby"; when none looks like a heater, say that a phone may still be connected, because the heater hides then). Never pick one automatically: a neighbor's heater may use the same PIN 1234.
- Read every few seconds, reconnect by itself, 0.25 s between commands.
- Each change counts only when the heater's own status confirms it.
- Off: remembered on disk and repeated until the heater says it's off, also when the connection is gone when it's pressed.
- Time limit (30 minutes to 12 hours): written to disk before the start is sent, survives a restart, checked against two clocks.
- Low-battery warnings with the same limits as the phone page.
- "Let go" frees the heater for 10 minutes so a phone can connect. The heater takes one connection at a time. Not during a timed run.
- Its limit, said on the page and in the README: if the box loses power or Bluetooth, the heater keeps running until someone stops it.

## Houses, PIN and starting from away

- Works with the App Hub on the same box (http://127.0.0.1:8400): `/api/houses` lists the houses and where each box is now, `/api/pin` (POST with header `X-App-Hub: 1`) checks the hub's PIN. The hub's card is /etc/app-hub/apps.d/diesel-heater.json.
- For hub 0.3.0: `/health` has a `busy` sentence while the heater runs, cools down or gets an order, or a time limit is on and it doesn't answer, so the hub starts no update then. A heater that's been silent for 15 minutes (15 minutes past its time limit, if it has one) no longer holds updates up. The card's `live` list names run.json, last-start.json, settings.json and bridge.json. Going back to an old version leaves those alone: a time limit is no use if the box forgot which heater it's for, and the bridge's key has to match the board.
- Looking needs nothing. Every button needs the PIN of the hub in the house where the heater is, and without a hub it's off, with one exception: Off on the heater's own home network needs no PIN and no hub (the owner's choice, Dec 31, 2026), so a lockout can never keep the heater burning. "At home" is strict: loopback, or an address inside a network this box is on (Tailscale, VPNs and containers don't count, and when the networks can't be read, nobody is at home), and a Host header that is an address, a name without dots, or ends in local, lan, home, home.arpa, internal or localdomain. Never accept the box's own hostname in front of another ending: anyone can register that and point it at the box. Off that comes over Tailscale, through a proxy, passed on by another house's box, from another private network or under another name still needs the PIN. The box remembers its own house id on disk, so Off finds its way with the hub gone. With no reading yet, the big button is Off. A start asks for the PIN every time, plus "exhaust clear and CO alarm working".
- A house picker shows the other houses. The box that was opened asks the same app in the other house and passes buttons on; the box where the heater is checks everything itself.
- Away means everything that isn't at home by that rule. A start from away also needs: a reading from that moment, no fault, battery 12.2 V or more, carbon monoxide under 30 ppm, and a time limit.
- POSTs need the header `X-Diesel-Heater: 1` and a JSON body, so another website can't press buttons. One website may: the phone page. `PHONE_PAGE` holds its address, and only that origin gets CORS answers and a yes to OPTIONS, for `/api/` only. The PIN rules are the same for it. The settings have a button "Open the phone page" that passes on the address this page was opened under.
- API: `/health` (version, level, one sentence), `/api/status[?house=ID]`, `/api/do`.

## Page

- Same dark look as Part 1. On a computer it uses the full width with cards side by side; on a phone, one column. Buttons at least 42 px high.
- Cards: room temperature and power button, level or temperature, time limit, battery, Bluetooth (adapter, signal, answered share, choose another), recent events, settings.

## Tests

`bash box/tests/run.sh` runs the parts and then the whole program against a pretend BlueZ on a private D-Bus, with pretend adapters, heater and hub. Cover: the plugged-in adapter wins, hci numbers swapped, adapter pulled out, off pressed while disconnected, time limit over a restart, wrong PIN, start from away refused for each reason, unknown heater families never written to, Off at home with the hub down and during a PIN lockout, Off from away still asking, busy.

# Part 3: the bridge and touch panel (bridge/ and box/dieselheater/bridge*.py, panel.py)

For a heater that's too far from the box. On a USB charger near the heater. One program for two boards, both ESP32-S3 with 8 MB flash:

- PanelLan ZX2D80CE02S-V10 (sold by AITRIP and others), 2.8 inch touch screen, 320 x 240. ST7789 on an 8-bit 8080 bus: D0 to D7 = 16, 40, 15, 7, 41, 42, 2, 1; write 17, data/command 18, reset 3 (shared with the touch chip), light 47 (on when high). Touch FT5x06 or FT6336U on I2C, address 0x38, SDA 8, SCL 9. No RGB LED or buzzer is used.
- Seeed Studio XIAO ESP32S3 with its outside antenna: a light on GPIO 21 only.

At its start the program resets and looks for the touch chip: there means a panel, absent means the plain board. Remember once found, so a slow touch chip doesn't turn the panel off.

## The board's program (C, ESP-IDF 5.4)

- NimBLE is central (to the heater) and peripheral (for phones).
- Split it: `core.c` holds every decision and no hardware, so it can be tested on any computer with a pretend clock; `ble.c` the heater's connection; `network.c` the Wi-Fi; `main.c` messages, updates and settings; `pretend.c` a pretend heater for Espressif's QEMU emulator (built with its Ethernet in place of Wi-Fi and software SHA).
- It builds the four commands itself from an operation and a checked value. Raw commands are never passed on.
- It scans for the heater's address, connects, asks for a larger MTU, subscribes to FFE1, and reads the status every 3 s. Commands go 250 ms apart, and Off goes before anything that waits.
- A start is one signed order, needs a connection and a reading under 10 s old, is sent once and never kept.
- The time limit (up to 12 hours) is saved on the board before the start is sent, and every minute after. At the end it sends Off until the heater reports no flame three times in a row. Off that was asked for is kept over a lost connection and a restart.
- After a restart in a timed run it goes on with at most the saved time, and switches off if the box doesn't answer within 10 minutes.
- Messages over UDP port 8441, signed with HMAC-SHA256 (first 16 bytes) and a 32-byte key; a random number per start of the bridge; a count that must go up; the same message id gets the same answer and is done once; no answer at all without the right signature.
- Two program slots with rollback. An update is ordered by a signed message with size and SHA-256, fetched from the box over HTTP, only while nothing burns and no time runs, and kept only after the box has been heard; otherwise the old one returns after 5 minutes.
- Wi-Fi name, password and key live in a small flash part of their own, written over USB. They are never in the repo or the package.

## The panel

- `panel.c` (screens and touches), `reading.c` (the heater's numbers), `gfx.c` and `fonts.c` (drawing; letters from Inter) have no hardware in them, so `test_panel.py` can tap them on any computer and save pictures. `screen.c` is the hardware.
- Every screen has a strip at the bottom with the heater's state and OFF (or Start). Off is one tap, no PIN, also as the first touch on a dimmed screen. Any other first touch only wakes it. Dim after 60 s.
- Start: pick a time (30 minutes to 12 hours, 2 hours to begin with), then hold the button 2 s; sliding off cancels. No PIN (the owner's choice). Never a start without a time limit. The same checks as any start: connected, a fresh reading, not cooling down.
- Home: the outside weather (now, feels like, high, low, chance of rain or snow) and the heater (state, time left, battery warning, fault, carbon monoxide). The heater's room reading is not on the home screen; a spot and a field in the message are free for an indoor temperature from another sensor later. In temperature mode the heater screen shows it as "At the heater".
- Heater: level or temperature, mode, more time. About: versions, Wi-Fi, turn the picture over, brightness. Temperatures are in °F.
- The weather comes from the App Hub's `/api/state` (houses[here].state.weather) through the box, by a signed message (operation 12) once a minute. Old weather says how old it is. Without it the panel shows the heater alone.
- What's done on the panel is counted in the status, with what it was and how long ago. The box takes it over: time limit, last start, event list. If the box was gone meanwhile, it catches up.

## Phones at the bridge

- The heater takes one connection, and the bridge keeps it. So for when the Wi-Fi is down the bridge offers phones a BLE service of its own (name "Bridge to heater", service `b8d30001-...`, one characteristic `b8d30002-...` with write and notify). It must not look like a heater to the box's search.
- `phone.c` checks and answers: operation, the heater's PIN, data; only status, on, off, mode, target, limit; on and limit always with a time; Off with any PIN. Same decisions in `core.c`, so the time limit holds when the phone leaves. Counted like a touch on the panel (+64).
- Answers in pieces of 20 bytes, so no larger MTU is needed. Two phones at most, let go after a silent minute.

## The box side

- When the bridge is silent for 45 s, use this box's own best adapter for now (not saved as the choice), say so on the page, and ask the bridge every 15 s. Go back when it holds the heater already, or after 2 good answers without a connection of our own, 4 with one, doubling up to 32 when it keeps changing. Only the box ever moves. Never send a start on switching; send the time limit and a waiting Off.

- The bridge is one more adapter in the list. Setting it up picks it. It works on a box with no Bluetooth of its own.
- Finding it with no fixed address: ask where it was last, then broadcast on each home network, then ask each address in it slowly (a firewall may drop answers to a broadcast; and too many unanswered addresses at once block the way out, so use several sockets and a pause).
- The box and the bridge keep the same time limit. If the box has lost its own, it takes over the bridge's.
- The app's finished board files are in `box/dieselheater/board/` with `program.json` (version, sizes, SHA-256), and served at `/bridge.bin`.
- `sudo diesel-heater bridge`: waits for a board on USB (maker 303a; other USB-serial chips only after asking), offers the Wi-Fi this box is on (from NetworkManager) or asks, makes a new key, loads everything with Ubuntu's `esptool` and `--no-stub` (Ubuntu's package lacks the helper for this chip), restarts the app, and waits until the bridge answers.

## Tests

`python3 bridge/test_core.py` for the decisions, with random orders, lost connections and restarts, and what a phone may ask. `python3 bridge/test_panel.py` for the panel. `node test_page.mjs` for the phone page's logic; then the page in a real headless Chrome with a pretend `navigator.bluetooth`, the real box app, the box going away and coming back, and the local network permission allowed and denied. In the emulator with the whole box app: set-up into an empty board, start, level, stop, time limit with the box gone, crash and power cut in a timed run, forged and repeated messages, updates (wrong checksum, good one, one that never hears the box), finding it over DHCP and behind a firewall. The emulator keeps old code after a soft restart, so start it afresh after an update.

# Both the box and the phone page


## Safety rules (must keep)

- Never send anything but commands 1 to 4. No pump, fuel, altitude, calibration or timer writes.
- Never override the heater's own shutdowns.
- Never fall back to another adapter, another way or another heater without saying so.
- Never repeat a start by itself, on any way.

## Project rules

- Code and its history live in the public GitHub repo jszczerb/vevor-heater-control. No keys, passwords or personal data in it, and nothing about which computer or house runs what.
- A copy of the files and the documentation Doc "Diesel Heater App - Project Documentation" live in Google Drive, PROJECTS > Claude > Diesel Heater App. Update the Doc (status, next steps, change log) and this rebuild_prompt with every change, in Drive and in the repo.

## Current status and known gaps (Dec 31, 2026)

- Phone page: live since Dec 14, 2026. First tried on the real heater Dec 31, 2026: connected the first time, encrypted AA66 format, the default PIN, highest level 10. It started from the page and lit on a weak battery (10.0 V while lighting, 11.1 V once running). The low-battery warning, Bluetooth name and logged replies were added afterwards and tried only with a pretend heater.
- Box version 1.0.0 ran on a real box on Dec 31, 2026, but took the built-in Bluetooth for a plugged-in one, and hadn't found the heater. 1.1.0 fixes the choice and adds the bridge. 1.2.0 adds Off without the PIN at home, and tells the hub when not to update. 1.3.0 adds the touch panel, the box's own Bluetooth as the bridge's backup, and the phone page's Wi-Fi way. 1.3.1 replaces it: in 1.1.0 to 1.3.0 the installed service couldn't find a bridge, and "at home" was too generous. These were tested only with pretend equipment. Still to try with a box: the real heater, and reading the live signal.
- Phone page over Wi-Fi: tested in Chrome 158 on a computer, with its local network rules on. Still to try: Chrome on the real phone, with the box at home and over Tailscale.
- Bridge program 1.1.0: compiled for the real boards and tested only in the emulator with a pretend heater, screen and phone. Still to try: the real screen, touch and light and which way up it is, real Bluetooth to the heater and to a phone together with Wi-Fi on one antenna, range, and loading over real USB (the touch screen board seems to have no BOOT button).
- The heater's Bluetooth name isn't known yet.
- Hcalory-format heaters are detected but not supported.
- Options not taken: Home Assistant, native phone app.
