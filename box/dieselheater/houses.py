"""The other houses, through the App Hub on this box.

The hub says which houses there are and where each one's box is right now; nothing is typed in or kept in the code.
The page only talks to its own box, and this box asks the same app at the other house. Its last answer is kept on
disk with its time, so the page can show it when that house doesn't answer.

Buttons are passed on to the box in the house where the heater is. That box checks its own PIN and its own rules.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request

from . import APP_ID, panel, store

log = logging.getLogger(__name__)
HUB = os.environ.get("HEATER_HUB", "http://127.0.0.1:8400")
HOUSE_ID = re.compile(r"[0-9a-f]{32}")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LIVE, SOON = 20, 4


def ask(url: str, body: dict | None = None, timeout: float = 6, headers: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data, {"Content-Type": "application/json", **(headers or {})} if data else {})
    with OPENER.open(r, timeout=timeout) as a:
        got = json.loads(a.read(500_000))
    if not isinstance(got, dict):
        raise ValueError("not an answer")
    return got


class Houses:
    def __init__(self):
        self.rows: list[dict] = []
        self.here, self.hub_at = str(store.read("here.json", {}).get("house", "")), 0.0      # known without the hub, so Off finds its way
        self.kept: dict = {k: v for k, v in store.read("houses.json", {}).items() if HOUSE_ID.fullmatch(k) and isinstance(v, dict)}
        self.live: dict[str, float] = {}
        self.locks: dict[str, threading.Lock] = {}
        self.lock = threading.Lock()
        self.weather: dict | None = None         # here, from this box's hub

    @property
    def hub(self) -> bool:
        return time.monotonic() - self.hub_at < 120 and self.hub_at > 0

    def look(self) -> None:
        got = ask(f"{HUB}/api/houses", timeout=3)
        rows = [h for h in got.get("houses", []) if isinstance(h, dict) and HOUSE_ID.fullmatch(str(h.get("id", "")))]
        here, was = str(got.get("here", "")), self.here
        self.rows, self.here, self.hub_at = rows, here, time.monotonic()
        if here != was:
            store.write("here.json", {"house": here})

    def look_outside(self) -> None:
        """The hub already has this house's weather for its own page."""
        got = next((h for h in ask(f"{HUB}/api/state", timeout=5).get("houses", []) if isinstance(h, dict) and h.get("here")), {})
        self.weather = panel.tidy((got.get("state") or {}).get("weather"))

    def run(self) -> None:
        looked = -1e9
        while True:
            try:
                self.look()
                if time.monotonic() - looked > 240:
                    looked = time.monotonic()
                    self.look_outside()
                for r in self.rows:
                    if not r.get("here"):
                        self.status(r["id"], 25)
            except Exception as e:
                log.debug("no hub: %s", e)
            time.sleep(30)

    def row(self, house: str) -> dict:
        return next((r for r in self.rows if r["id"] == house), {})

    def base(self, house: str) -> str:
        r = self.row(house)
        port = (r.get("apps") or {}).get(APP_ID)
        ok = r.get("online") and isinstance(port, int) and 0 < port < 65536 and re.fullmatch(r"[0-9A-Za-z.:-]{2,80}", str(r.get("address") or ""))
        return f"http://{r['address']}:{port}" if ok else ""

    def name(self, house: str) -> str:
        return "".join(c for c in str(self.row(house).get("name", "")) if c.isprintable())[:40]

    def status(self, house: str, soon: float = SOON) -> dict | None:
        """The other house's page data: asked now, or the last one kept."""
        with self.lock:
            lock = self.locks.setdefault(house, threading.Lock())
        with lock:
            base = self.base(house)
            if base and time.monotonic() - self.live.get(house, -1e9) > soon:
                try:
                    got = ask(f"{base}/api/status", timeout=5)
                    if got.get("app") == APP_ID and isinstance(got.get("heater"), dict):
                        with self.lock:
                            old = self.kept.get(house, {})
                            self.kept[house] = {"time": time.time(), "saved": old.get("saved", 0), "status": got}
                            self.live[house] = time.monotonic()
                            if time.time() - old.get("saved", 0) > 300 or old.get("status", {}).get("heater", {}).get("run") != got["heater"].get("run"):
                                self.kept[house]["saved"] = time.time()
                                store.write("houses.json", self.kept)
                except Exception as e:
                    log.debug("a house didn't answer: %s", e)
        kept = self.kept.get(house)
        if not kept:
            return None
        return {**kept["status"], "house": house, "house_name": self.name(house), "here": False,
                "live": time.monotonic() - self.live.get(house, -1e9) < LIVE, "heard": kept["time"]}

    def list(self, mine: bool) -> list[dict]:
        out = []
        for r in self.rows:
            has = mine if r.get("here") else bool(self.kept.get(r["id"], {}).get("status", {}).get("heater", {}).get("has_heater"))
            out.append({"id": r["id"], "name": self.name(r["id"]), "here": bool(r.get("here")), "online": bool(r.get("here") or r.get("online")),
                        "app": bool(r.get("here") or (r.get("apps") or {}).get(APP_ID)), "heater": has})
        return out

    def check_pin(self, pin) -> str | None:
        """None when it's this box's hub PIN, else what to tell the person. It's never kept and never logged."""
        try:
            got = ask(f"{HUB}/api/pin", {"pin": pin if isinstance(pin, str) else ""}, 10, {"X-App-Hub": "1"})
        except Exception:
            return "The buttons need the App Hub on the box in that house, and it isn't answering."
        return None if got.get("ok") is True else str(got.get("text") or "That PIN isn't right.")[:200]

    def pass_on(self, house: str, order: dict) -> dict:
        base = self.base(house)
        if not base:
            return {"ok": False, "text": "That house isn't answering right now, so nothing was sent."}
        try:
            return ask(f"{base}/api/do", {**order, "from_house": self.name(self.here) or "another house"}, 60, {"X-Diesel-Heater": "1"})
        except Exception:
            return {"ok": False, "text": "That house stopped answering. The order may or may not have arrived, so check the readings before trying again."}
