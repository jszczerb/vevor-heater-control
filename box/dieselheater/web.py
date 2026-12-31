"""The page and its small API. Looking is open on the home network; every button needs the App Hub's PIN,
except Off on the network of the house where the heater is: stopping a flame has to work without a PIN and without a hub."""

from __future__ import annotations

import asyncio
import concurrent.futures
import ipaddress
import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import APP_ID, NAME, PHONE_PAGE, __version__
from .bluez import BtError
from .bridge import PROGRAM, networks
from .heater import No

log = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static")
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
PHONE_SITE = "{0.scheme}://{0.netloc}".format(urlsplit(PHONE_PAGE))
PASSED_ON = ("X-Forwarded-For", "Forwarded", "Tailscale-User-Login")


def from_away(ip: str, headers) -> bool:
    """Could this person be somewhere else? On this box itself or a home network it's on: no. Anything else: yes, also a
    private address of another network, Tailscale, something passed on, or when the box can't tell which networks it's on."""
    if any(headers.get(h) for h in PASSED_ON):
        return True
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return True
    a = getattr(a, "ipv4_mapped", None) or a
    if a.is_loopback:
        return False
    if any(a in n for n in TAILNET if a.version == n.version):
        return True
    try:
        return not any(a in n.network for n in networks())
    except OSError:
        log.exception("can't tell which networks this box is on")
        return True


# Endings that nobody can register on the internet. The box's own name in front of any other one proves nothing: anyone can make such a name.
HOME_ENDINGS = ("local", "lan", "home", "home.arpa", "internal", "localdomain")


def own_name(host: str) -> bool:
    """Is this page open under a name that only means something at home? A website can point its own name at a box in
    somebody's house and then use that person's browser. The PIN stops that, so an Off without one needs this check."""
    host = host.strip().lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    try:
        ipaddress.ip_address(host.split("%")[0])
        return True
    except ValueError:
        pass
    host = host.rstrip(".")
    first, _, rest = host.partition(".")
    return bool(first) and (not rest or rest in HOME_ENDINGS)


def make_server(port: int, heater, houses, loop, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    def in_loop(co, timeout=55):
        return asyncio.run_coroutine_threadsafe(co, loop).result(timeout)

    async def now(what):
        return what()

    def mine(away: bool, own: bool = False) -> dict:
        return {"app": APP_ID, "version": __version__, "time": time.time(), "heater": in_loop(now(heater.status), 10), "here": True, "live": True,
                "house": houses.here, "house_name": houses.name(houses.here), "hub": houses.hub, "away": away,
                "off_needs_pin": away or not own}

    def do(order: dict, away: bool, own: bool) -> dict:
        house = str(order.pop("house", "") or "")
        if house and house != houses.here:
            return houses.pass_on(house, order)
        who = str(order.get("from_house") or "")[:40]
        away = away or bool(who)
        what = order.get("do")
        if what not in ("on", "off", "target", "limit", "look", "take", "forget", "adapter", "lend", "heater_pin", "bridge_update"):
            return {"ok": False, "text": "Not a button this app has."}
        if what != "look" and not (what == "off" and not away and own):
            wrong = houses.check_pin(order.get("pin"))
            if wrong:
                return {"ok": False, "text": wrong, "pin": True}
        if what == "on" and order.get("checked") is not True:
            return {"ok": False, "text": "Answer the question about the exhaust and the alarm first."}
        minutes = order.get("minutes", 0)
        if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 0:
            return {"ok": False, "text": "Pick one of the times."}
        value = order.get("value")
        if what == "target" and (isinstance(value, bool) or not isinstance(value, (int, float)) or not -100 < value < 300):
            return {"ok": False, "text": "That isn't a level or a temperature."}
        go = {"on": lambda: heater.on(away, minutes, who), "off": lambda: heater.off(away, who),
              "target": lambda: heater.target(str(order.get("kind")), value), "limit": lambda: heater.limit(minutes, away, who),
              "look": heater.look, "take": lambda: heater.take(str(order.get("id"))), "forget": heater.forget,
              "adapter": lambda: heater.use_adapter(str(order.get("id") or "")), "lend": lambda: heater.lend(10 if order.get("yes") is True else 0),
              "heater_pin": lambda: heater.heater_pin(str(order.get("value") or "")),
              "bridge_update": heater.bridge_update}[what]
        try:
            return {"ok": True, "text": in_loop(go()) or "Done."}
        except No as e:
            return {"ok": False, "text": str(e)}
        except (BtError, TimeoutError, asyncio.TimeoutError, concurrent.futures.TimeoutError) as e:
            log.info("%s failed: %s", what, e)
            return {"ok": False, "text": "Bluetooth didn't get through. Check the readings before trying again."}
        except Exception:
            log.exception("%s failed", what)
            return {"ok": False, "text": "Something went wrong. Check the readings before trying again."}

    def seen() -> int | None:
        try:
            return len(networks())
        except OSError:
            return None

    class Handler(BaseHTTPRequestHandler):
        protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "DieselHeater", "", 65

        def log_message(self, *_):
            pass

        def send(self, code: int, body, kind: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                         ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'")):
                self.send_header(k, v)
            if self.path.startswith("/api/"):
                self.send_header("Vary", "Origin")
                if self.headers.get("Origin") == PHONE_SITE:
                    self.send_header("Access-Control-Allow-Origin", PHONE_SITE)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_GET(self):
            url = urlsplit(self.path)
            away = from_away(self.client_address[0], self.headers)
            try:
                if url.path == "/":
                    return self.send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                if url.path == "/icon.svg":
                    return self.send(200, (STATIC / "icon.svg").read_bytes(), "image/svg+xml")
                if url.path == "/bridge.bin":    # the bridge's program, for the bridge itself; there's nothing secret in it
                    return self.send(200, (PROGRAM / "bridge.bin").read_bytes(), "application/octet-stream")
                if url.path == "/health":
                    (level, text), busy = in_loop(now(lambda: (heater.health(), heater.busy())), 5)
                    return self.send(200, {"app": APP_ID, "name": NAME, "version": __version__, "ok": True, "level": level, "text": text,
                                           **({"busy": busy} if busy else {})})
                if url.path == "/api/status":
                    house = parse_qs(url.query).get("house", [""])[0]
                    me = mine(away, own_name(self.headers.get("Host") or ""))
                    st = me if not house or house == houses.here else houses.status(house)
                    if st is None:
                        st = {"app": APP_ID, "house": house, "house_name": houses.name(house), "here": False, "live": False, "heard": None, "heater": None}
                    elif st is not me:
                        st["away"] = st["off_needs_pin"] = True
                    return self.send(200, {**st, "houses": houses.list(me["heater"]["has_heater"]), "hub": houses.hub, "phone_page": PHONE_PAGE})
                if url.path == "/api/check" and self.client_address[0] in ("127.0.0.1", "::1"):
                    return self.send(200, {**mine(False), "frame": heater.frame.hex(" "), "bluetooth_up": heater.bt.up, "networks": seen()})
            except Exception:
                log.exception("a page failed")
                return self.send(500, {"ok": False, "text": "Something went wrong."})
            self.send(404, {"ok": False, "text": "Not found"})

        do_HEAD = do_GET

        def do_OPTIONS(self):
            """A browser asks before a website sends an order here. Only the phone page gets a yes, and its orders meet the same PIN rules."""
            yes = self.headers.get("Origin") == PHONE_SITE and urlsplit(self.path).path.startswith("/api/")
            self.send_response(204 if yes else 403)
            for k, v in ((("Access-Control-Allow-Origin", PHONE_SITE), ("Access-Control-Allow-Methods", "GET, POST"), ("Access-Control-Allow-Headers", "content-type, x-diesel-heater"),
                          ("Access-Control-Allow-Private-Network", "true"), ("Access-Control-Max-Age", "600")) if yes else ()) + (("Vary", "Origin"), ("Content-Length", "0")):
                self.send_header(k, v)
            self.end_headers()

        def do_POST(self):
            self.close_connection = True
            # Another website open in the same browser can't send this header here without asking first, and only the phone page gets a yes.
            if self.headers.get("X-Diesel-Heater") != "1" or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self.send(403, {"ok": False, "text": "Use the app's own page."})
            try:
                order = json.loads(self.rfile.read(max(0, min(4000, int(self.headers.get("Content-Length") or 0)))))
                if not isinstance(order, dict):
                    raise ValueError
            except ValueError:
                return self.send(400, {"ok": False, "text": "That wasn't understood."})
            if urlsplit(self.path).path != "/api/do":
                return self.send(404, {"ok": False, "text": "Not found"})
            self.send(200, do(order, from_away(self.client_address[0], self.headers), own_name(self.headers.get("Host") or "")))

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            log.debug("a viewer dropped off", exc_info=True)

    return Server((host, port), Handler)
