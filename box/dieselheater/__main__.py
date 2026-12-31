"""diesel-heater run | check | bridge"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import sys
import threading
import urllib.request

from . import NAME, __version__

log = logging.getLogger("dieselheater")


def port() -> int:
    if os.environ.get("HEATER_PORT", "").isdigit():
        return int(os.environ["HEATER_PORT"])
    try:
        for line in open("/etc/default/diesel-heater"):
            k, _, v = line.partition("=")
            if k.strip() == "HEATER_PORT" and v.strip().isdigit():
                return int(v)
    except OSError:
        pass
    return 8440


def tell_systemd(word: str) -> None:
    where = os.environ.get("NOTIFY_SOCKET")
    if where:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(word.encode(), "\0" + where[1:] if where[0] == "@" else where)


async def run() -> None:
    from .bluez import Bluez
    from .heater import Heater
    from .houses import Houses
    from .web import make_server
    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(s, stop.set)
    heater, houses = Heater(Bluez(loop), port=port()), Houses()
    heater.weather = lambda: houses.weather
    server = make_server(port(), heater, houses, loop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=houses.run, daemon=True).start()
    log.info("%s %s on port %s", NAME, __version__, port())
    tell_systemd("READY=1")
    jobs = [asyncio.create_task(heater.keep_link()), asyncio.create_task(heater.keep_time())]
    while not stop.is_set():
        tell_systemd("WATCHDOG=1")               # systemd starts the program again if it ever hangs
        if any(j.done() for j in jobs):
            log.error("a part of the program stopped, starting again")
            raise SystemExit(1)
        try:
            await asyncio.wait_for(stop.wait(), 10)
        except asyncio.TimeoutError:
            pass
    for j in jobs:
        j.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    await heater.close()


def check() -> int:
    """What to paste when something doesn't work. No addresses, names of houses or PINs in it."""
    print(f"{NAME} {__version__}")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port()}/api/check", timeout=10) as a:
            d = json.loads(a.read())
    except Exception as e:
        print(f"  The program isn't answering ({type(e).__name__}). Paste this too:  sudo journalctl -u diesel-heater -n 40 --no-pager")
        return 1
    h = d["heater"]
    b, r = h["bluetooth"], h["reading"]
    print(f"  Bluetooth service:  {'running' if d['bluetooth_up'] else 'NOT running'}")
    for c in b["choices"]:
        print(f"  Adapter:            {c['name']}{'   <- in use' if c['in_use'] else ''}{'   connections: ' + str(c['links']) if c['links'] else ''}")
    if b["problem"]:
        print(f"  Adapter problem:    {b['problem']}")
    if b["bridge"]:
        w = b["bridge"]
        print(f"  Wi-Fi bridge:       {'answers, version ' + w['version'] if w['answers'] else 'NOT answering'}{', Wi-Fi ' + str(w['wifi']) + ' dBm' if w['wifi'] else ''}{', update ' + w['update'] if w['update'] else ''}")
    print(f"  Home networks:      {d['networks'] if d['networks'] is not None else 'CANNOT BE READ, so a bridge is not found and Off always asks for the PIN'}")
    print(f"  App Hub:            {'found' if d['hub'] else 'not found, so buttons are off'}")
    print(f"  Heater:             {'set up' if h['has_heater'] else 'none chosen yet'}, {h['stage']}{'. ' + h['note'] if h['note'] else ''}")
    if b["signal"]:
        print(f"  Signal:             {b['signal']} dBm {'(connection)' if b['signal_live'] else '(when last heard)'}")
    if b["answered"] is not None:
        print(f"  Answers:            {b['answered']}% of {b['asked']} questions in the last 10 minutes")
    if r:
        print("  Reading:            " + ", ".join(f"{k} {r[k]}" for k in ("format", "on", "step", "mode", "level", "target_c", "room_c", "case_c", "volts", "fault")))
    if d["frame"]:
        print(f"  Last message:       {d['frame']}")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    what = sys.argv[1] if len(sys.argv) > 1 else "check"
    if what == "run":
        asyncio.run(run())
        return 0
    if what == "check":
        return check()
    if what == "bridge":
        from .bridge_setup import main as setup
        return setup(port())
    print("diesel-heater check          says how the box, the adapter and the heater are doing")
    print("sudo diesel-heater bridge    sets up a Bluetooth to Wi-Fi bridge that's plugged in over USB")
    return 0 if what in ("help", "--help", "-h") else 2


if __name__ == "__main__":
    sys.exit(main())
