"""sudo diesel-heater bridge: puts the program, the home's Wi-Fi and a new key on a bridge board over USB.

The Wi-Fi password and the key go straight onto the board and are kept nowhere else, apart from the key in this
app's own data folder. Nothing is sent over the internet; only a missing esptool is added from Ubuntu.
"""

from __future__ import annotations

import getpass
import json
import os
import pwd
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from . import store
from .bridge import PROGRAM, SETUP_AT, newest, setup_block

DATA = Path("/var/lib/diesel-heater")


class Stop(Exception):
    pass


def tool() -> list[str]:
    """Ubuntu's esptool, the board maker's own loading program."""
    def have():
        return next(([shutil.which(n)] for n in ("esptool", "esptool.py") if shutil.which(n)), None)
    if not have():
        print("Adding esptool from Ubuntu...")
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_SUSPEND": "1"}
        for cmd in (["apt-get", "install", "-y", "-q", "esptool"], ["apt-get", "update", "-q"], ["apt-get", "install", "-y", "-q", "esptool"]):
            subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if have():
                break
        else:
            raise Stop("Couldn't add esptool. Run this again with the internet on.")
    return have()


OWN_USB, ADAPTER = ("303a",), ("1a86", "10c4")           # the chip's own USB, and the usual USB-to-serial chips some boards have instead


def boards(makers=OWN_USB) -> list[str]:
    out = []
    for tty in sorted(Path("/sys/class/tty").glob("tty[AU][CS][MB]*")):
        d = (tty / "device").resolve()
        for up in (d, *d.parents):
            if (up / "idVendor").exists():
                if (up / "idVendor").read_text().strip() in makers:
                    out.append(f"/dev/{tty.name}")
                break
    return out


def find_board() -> str:
    if os.environ.get("HEATER_BOARD_PORT"):              # for tests
        return os.environ["HEATER_BOARD_PORT"]
    for n in range(60):
        got = boards()
        if len(got) > 1:
            raise Stop("More than one board is plugged in. Leave only the new one in and run this again.")
        if got:
            return got[0]
        if n == 0:
            print("Plug the board into this computer with a USB cable that carries data. Waiting for it...")
        if n == 8:                                       # it may be something else, such as a radio's cable, so it's left alone without a yes
            for port in boards(ADAPTER):
                if input(f"Is the board the one at {port}? Anything else there would be disturbed. [y/N] ").strip().lower() in ("y", "yes"):
                    return port
        time.sleep(1)
    raise Stop("No board showed up. Try another cable: many only charge. If that doesn't help and the board has a BOOT button, hold it while you plug it in, then run this again.")


def nm(*what: str) -> str:
    try:
        return subprocess.run(["nmcli", *what], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def this_wifi() -> tuple[str, str]:
    """The Wi-Fi this box is on now, and its password, so nobody has to type them."""
    for line in nm("-t", "-f", "TYPE,UUID", "connection", "show", "--active").splitlines():
        kind, _, uuid = line.partition(":")
        if kind == "802-11-wireless":
            name = nm("-g", "802-11-wireless.ssid", "connection", "show", uuid).replace("\\:", ":").replace("\\\\", "\\")
            word = nm("-s", "-g", "802-11-wireless-security.psk", "connection", "show", uuid).replace("\\:", ":").replace("\\\\", "\\")
            return name, word
    return "", ""


def ask_wifi() -> tuple[str, str]:
    print("\nWhich Wi-Fi should the bridge join? It has to be the home network this box is on, and 2.4 GHz.")
    name, word = this_wifi()
    if name and word and input(f"Use \"{name}\", the one this box is on? [Y/n] ").strip().lower() in ("", "y", "yes"):
        return name, word
    while True:
        name = input("Wi-Fi name: ").strip("\n")
        word = getpass.getpass("Wi-Fi password (it doesn't show while you type; empty if there's none): ")
        try:
            setup_block(name, word, bytes(32))
            return name, word
        except ValueError as e:
            print(e)


def load(port: str, name: str, word: str, key: bytes) -> str:
    """Writes everything and has the chip check it. Returns the board's own number."""
    new = newest()
    if not new:
        raise Stop("The bridge's program is missing from this app.")
    esptool = tool()
    reset = ["--before", "no_reset", "--after", "no_reset"] if "://" in port else ["--before", "default_reset", "--after", "hard_reset"]
    with tempfile.TemporaryDirectory() as t:             # readable only by root
        setup, blank = Path(t) / "setup.bin", Path(t) / "blank.bin"
        setup.write_bytes(setup_block(name, word, key))
        blank.write_bytes(b"\xff" * 0x6000)              # nothing left from an earlier life
        parts = [("0x9000", blank), *((hex(f["at"]), PROGRAM / n) for n, f in new["files"].items()), (hex(SETUP_AT), setup)]
        print("Loading the program. This takes about a minute...")
        for wait in (5, 0):                              # another program may be looking at the new port just then, so there's a second try
            # Ubuntu's esptool comes without the helper program for this chip, so the chip's own loader does the work (--no-stub).
            p = subprocess.run([*esptool, "--chip", new["chip"], "--port", port, *reset, "--no-stub", "write_flash", "--flash_mode", "dio", "--flash_freq", "80m",
                                "--flash_size", "8MB", *(str(x) for part in parts for x in part)], capture_output=True, text=True, timeout=900)
            if not p.returncode or "://" in port:
                break
            time.sleep(wait)
    said = p.stdout + p.stderr
    if p.returncode or said.lower().count("hash of data verified") < len(parts):
        if re.search(r"This chip is|not ESP32-S3|Wrong --chip", said):
            raise Stop("This isn't an ESP32-S3 board, so the program doesn't fit it.")
        raise Stop("Loading didn't work. Unplug the board and plug it in again, with its BOOT button held if it has one, then run this again. What it said:\n" + "\n".join(said.strip().splitlines()[-6:]))
    mac = re.search(r"MAC:\s+([0-9a-f:]{17})", said)
    return mac.group(1).replace(":", "")[-6:].upper() if mac else secrets.token_hex(3).upper()


def keep(number: str, key: bytes) -> None:
    os.environ.setdefault("STATE_DIRECTORY", str(DATA))
    store.write("bridge.json", {"id": number, "key": key.hex(), "new": True})
    try:
        who = pwd.getpwnam("dieselheater")
        os.chown(store.data_dir() / "bridge.json", who.pw_uid, who.pw_gid)
    except (KeyError, PermissionError):
        pass


def answers(port: int, seconds: int) -> dict | None:
    end = time.time() + seconds
    while time.time() < end:
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/check", timeout=5) as a:
                b = json.loads(a.read())["heater"]["bluetooth"]["bridge"]
                if b and b["answers"]:
                    return b
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(2)
    return None


def main(port: int) -> int:
    if os.geteuid() != 0:
        print("Run it as: sudo diesel-heater bridge")
        return 1
    try:
        board = find_board()
        print("Found the board.")
        name, word = ask_wifi()
        key = secrets.token_bytes(32)
        number = load(board, name, word, key)
        keep(number, key)
        subprocess.run(["systemctl", "restart", "diesel-heater"], check=False)
        print("Loaded. Waiting for the bridge to join the Wi-Fi...")
        got = answers(port, 75)
        if not got:
            raise Stop(f"The program is on the board, but the bridge hasn't shown up on the network yet. Unplug it, plug it in again and look at the app in a minute.\n"
                       f"If it still doesn't show: \"{name}\" has to be a 2.4 GHz network, not a guest network, with the right password. Run this again to change it.")
        if got.get("screen"):
            print("It's the board with the touch screen, so it's a panel for the heater too. If its picture is upside down: tap the top right corner, then \"Turn picture around\".")
        print(f"The bridge works (version {got['version']}{', Wi-Fi signal ' + str(got['wifi']) + ' dBm' if got['wifi'] else ''}).\n"
              "Unplug it, and plug it into a USB charger near the heater. The app uses it from now on.")
        return 0
    except Stop as e:
        print(f"\n{e}")
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing more was changed.")
        return 1
