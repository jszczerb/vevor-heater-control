# Diesel Heater, the box version

Looks after a Bluetooth diesel heater (the common "AirHeaterBLE" board in many VEVOR-style heaters) from a small Ubuntu computer in the same house. Phones and computers on the home network open its page. The [phone page](../README.md) in the folder above this one works by Bluetooth without a computer. Open it once from this app's settings, and it goes over Wi-Fi through this box first.

## Install

    tar xzf diesel-heater-1.3.1.tar.gz
    sudo bash diesel-heater-1.3.1/install.sh

Ubuntu 22.04 or newer. It uses Ubuntu's own Bluetooth and Python packages, so on a normal desktop install nothing is downloaded. The page is on port 8440 (`/etc/default/diesel-heater`).

Disconnect every phone from the heater first, because it hides while something is connected to it. Then open the page, press **Look for the heater** and pick yours. The app never picks one by itself, because a neighbor may have the same heater with the same PIN.

`diesel-heater check` prints how the adapter, the connection and the last message are, with no addresses or PINs.

## Which Bluetooth adapter

- Adapters are told apart by their own address and by the USB maker and model behind them. Linux's `hci0` and `hci1` can swap at a restart, so they're never used to choose.
- With no choice made, an adapter that's plugged in goes before one that's built in. The Bluetooth inside a computer is usually on USB too, and may even call itself removable, so the maker and model decide. One plugged in later takes over.
- Once a plugged-in adapter has been used, the built-in one never quietly takes its place. If it's missing, the page says so and offers the others.
- In a timed run it's different, because switching off matters more: if the chosen adapter goes missing, another one steps in until the heater is off, and the page says so.
- The page shows the adapter in use, the heater's signal and how many questions the heater answered in the last 10 minutes. Two adapters measure signal differently, so the answers say more.
- It only connects to the heater, only listens while it looks for it, and never resets an adapter. Another program can use the same adapter or a different one.

## The bridge and touch panel

For a heater that's too far away for the box's Bluetooth: a small board near the heater, on a USB charger, inside the 2.4 GHz Wi-Fi. The app uses it like another adapter. One program runs on both kinds of board and finds out where it is:

- **With a touch screen:** the 2.8 inch ESP32-S3 board sold as AITRIP and others (PanelLan ZX2D80CE02S-V10). It's a panel for the heater too.
- **Without:** Seeed Studio XIAO ESP32S3 with its antenna.

Plug the board into the box with a USB cable that carries data, and run:

    sudo diesel-heater bridge

It asks which Wi-Fi to join, loads the program, and waits until the bridge answers. Then move the board to its charger. Run it again to change the Wi-Fi. It adds Ubuntu's `esptool` the first time, so that once it needs the internet.

- The app finds the bridge by itself on the home network. No address is typed in, and it works with no internet.
- Only this box can give it orders over the network: each message is signed with a key that's made during setup.
- The bridge keeps the time limit too. If the box or the Wi-Fi is gone, it still switches the heater off, the normal way, with the fan cooling it down.
- It never starts the heater by itself. After a power cut in a timed run it carries on with the time that was left, and if the box doesn't answer within 10 minutes, it switches the heater off.
- When the bridge is silent for about 45 seconds, the box tries its own Bluetooth and the page says so. It goes back when the bridge answers steadily again. Only the box moves, so the two never fight over the heater. Switching over never sends a start, and the time limit goes on. If the bridge still has power, it keeps the heater to itself, and its time limit with it.
- Later versions reach the bridge over Wi-Fi, with a button on the page while the heater is off. If a new program doesn't hear from the box within 5 minutes, the old one comes back.

### The panel

The home screen shows the weather outside, how the heater is, and the time left. The heater's state and **OFF** are on every screen.

- **Off** is one tap, with no PIN.
- **Start** means picking a time (30 minutes to 12 hours) and holding the button for two seconds, with no PIN. There's no start without a time limit.
- Level, temperature and more time are one tap away. In temperature mode it shows the heater's own reading as "At the heater".
- It works with the box and the Wi-Fi down. When the box is back, it takes over what was done on the panel.
- The weather comes from the App Hub on the box. Without it the panel shows the rest.
- The screen dims after a minute. The first touch only wakes it, except on OFF.
- Anyone who can touch the panel can start the heater, so hang it where only the right people reach it.

### A phone at the bridge

The bridge also answers phones by Bluetooth, for when the Wi-Fi is down: open the [phone page](../README.md), tap **Connect by Bluetooth** and pick **Bridge to heater**. A start there takes the heater's own PIN and always has a time limit. Anyone within Bluetooth range who knows that PIN (1234 from the factory) can use it, just as they can with the heater itself, so change it at the heater if that matters.

### The light on the board without a screen

Quick blinks, not set up; slow blinks, no Wi-Fi; a short flash every two seconds, no heater; steady, connected to the heater.

How it works inside is in [../bridge](../bridge/README.md).

## What it does

- On, off, level (1 to 10) or target temperature, room and heater temperature, battery voltage, faults.
- Switching off by itself after a chosen time. The time is written to disk before the start is sent, survives a restart of the box or the program, and Off is repeated until the heater itself says it's off.
- Off pressed while the connection is gone is remembered and sent as soon as it's back.
- Warns when the battery is low: at rest, while lighting and while running, each with its own limits. A start from away is refused below 12.2 V.
- "Let go" frees the heater for a phone for 10 minutes. The heater takes one connection at a time.

## What it never does

It can only build four commands: read status, set mode, on/off, and set level or temperature. Fuel pump, altitude, calibration and timer settings are never touched, and the heater's own safety shutdowns stay in charge. Heaters of other families are recognised and left alone: some of them switch on and off with the same command, so guessing would be dangerous.

**Its limit:** if the box loses power or Bluetooth, the heater keeps running until someone stops it. With a bridge, that's only so when the bridge has no power as well, or when no time was set. Keep the exhaust outside and a carbon monoxide alarm working.

## Buttons, and other houses

Looking needs nothing. Switching the heater off needs no PIN either on the network of the house where the heater is, and it works when the hub is down or locked after wrong PINs. At home means: from this box itself, or from an address in a network the box is on, and with the page open under a plain address, a name without dots, or one ending in .local, .lan, .home, .home.arpa, .internal or .localdomain. From another house, over Tailscale, through a proxy, from any other private address, or under another name, Off needs the PIN. That includes the box's own name in front of a router's or a website's ending, because anyone can make a name like that. Anyone on the home Wi-Fi can switch the heat off, so keep that in mind where it keeps pipes from freezing.

Every other button needs the PIN of the App Hub on the box where the heater is, and without a hub those stay off. A start asks for the PIN every time, and asks about the exhaust and the alarm.

The hub starts no update of this app while the heater runs or cools down (hub 0.3.0 and newer). If a new version doesn't work out and the hub goes back to the old one, a running time limit, the chosen heater and the bridge's key stay as they are.

With an App Hub that knows more houses, the page has a house picker. The box you opened asks the same app in the other house. From another house, or over Tailscale, a start also needs a reading from that moment, no fault, a battery of 12.2 V or more, no carbon monoxide reading of 30 ppm or more, and a time to run, at most 12 hours. The box where the heater is checks all of this itself. Everyone sees where the start came from.

## For programs

- `GET /health`: version, `level` (ok, warn, bad) and one sentence.
- `GET /api/status`, `GET /api/status?house=ID`: everything on the page.
- `POST /api/do` with `X-Diesel-Heater: 1` and JSON: `do` is `on`, `off`, `target`, `limit`, `look`, `take`, `forget`, `adapter`, `lend`, `heater_pin` or `bridge_update`.
- Of all websites, only the phone page's own address (`PHONE_PAGE` in `dieselheater/__init__.py`) may read the status and send orders. The rules for the PIN are the same there. Without the PIN it can read the page's status, start a search for a heater when none is chosen, and switch the heater off from the home network. Everything else needs the PIN.

## Parts

| File | What |
|---|---|
| `dieselheater/protocol.py` | The heater's messages and the four commands |
| `dieselheater/bluez.py` | Ubuntu's Bluetooth over D-Bus, choosing the adapter, signal strength |
| `dieselheater/heater.py` | The connection, the rules for starting and stopping, the time limit |
| `dieselheater/bridge.py`, `bridge_setup.py`, `board/` | The Wi-Fi bridge: its messages, its set-up over USB, and the program that goes on it |
| `dieselheater/panel.py` | The weather for a touch panel |
| `dieselheater/houses.py` | The other houses, the PIN and the weather, through the App Hub |
| `dieselheater/web.py`, `static/index.html` | The page and its API |
| `tests/` | `bash tests/run.sh` runs the whole program against a pretend BlueZ, adapters, heater and hub. `tests/installed.sh` installs it on a throwaway computer and checks that the service itself finds a bridge |

Settings, the running time and recent events are in `/var/lib/diesel-heater`. Not affiliated with VEVOR. Use at your own risk.
