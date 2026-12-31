"""The heater itself: keeps the connection, holds the last reading, and is the only place that sends commands.

The rules it keeps:
- It starts a flame only on a fresh reading, once per press, and never tries a start twice by itself.
- A start from away needs a time limit, a clean reading and nothing on alarm. The limit is written to disk
  before the start is sent, and this box switches the heater off when it's up, whatever else is going on.
- Off is repeated until the heater itself says it's off.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

from . import bluez, bridge as br, panel, protocol as p, store
from .bridge import Bridge

log = logging.getLogger(__name__)
FRESH = 60                    # a reading older than this is no basis for a start
POLL = 4
RUN_TIMES = (30, 60, 120, 180, 240, 360, 480, 720)
CO_LIMIT = 30                 # ppm: no start from away above this
LEND_MINUTES = 10
GONE = float(os.environ.get("HEATER_GONE", 45))      # seconds without a word from the Wi-Fi bridge before this box tries its own Bluetooth
SILENT = 15 * 60               # a heater that said nothing for this long no longer holds up an update of the app


class No(Exception):
    """Something that isn't possible now, in words for the person."""


class Heater:
    def __init__(self, bt, bridge: Bridge | None = None, port: int = 8440):
        self.bt, self.bridge, self.port = bt, bridge or Bridge(), port
        self.limit_gone = False                           # the time limit was taken off here, and the bridge doesn't know yet
        self.told: tuple = ()                             # which bridge, since which start, knows about which heater
        self.bridge_seq = self.bridge_offs = self.bridge_version = None
        self.weather = lambda: None                       # the weather outside, for a touch panel
        self.panel_told: tuple = (b"", None, -1e9)        # what the panel was told last, and when
        self.spare = False                                # the bridge is silent, so this box uses its own Bluetooth for now
        self.spare_at, self.steady = -1e9, 4              # since when, and how many answers in a row bring it back
        self.standin = ""                                 # the adapter that takes over in a timed run when the chosen one is gone
        self.panel_at = -1e9                              # when it was last used
        self.bridge_free = False                          # it was told to leave the heater alone
        self.set = store.read("settings.json", {})        # adapter, heater (address, name), heater_pin
        self.run = store.read("run.json", {})             # the time limit in force: ends, minutes, at, from
        self.last_start = store.read("last-start.json", {})
        self.events = store.read("events.json", [])
        self.state: dict | None = None                    # the last reading
        self.at = 0.0                                     # and when (wall clock)
        self.heard = -1e9                                 # the same, on the clock that never jumps
        self.frame = b""
        self.stage, self.note = "starting", ""            # starting, no_bluetooth, no_adapter, no_heater, looking, connecting, connected, lent
        self.adapter: dict | None = None
        self.adapter_problem = ""
        self.signal, self.signal_live = None, False
        self.asked: list[tuple[float, bool]] = []         # recent questions: (when, answered)
        self.char = self.device = ""
        self.lent_until = 0.0
        self.search_until = 0.0
        self.nearby: dict[str, dict] = {}
        self.unknown = 0
        self.off_failed = 0
        self.last_off = -1e9
        self.off_seen = 0
        self.low_told = False
        self.run_mono = None
        self.answer = asyncio.Event()
        self.kick = asyncio.Event()
        self.sending = asyncio.Lock()
        self.acting = asyncio.Lock()
        self.meter = bluez.SignalMeter()
        if self.bridge.there and self.bridge.conf.pop("new", False):       # just set up over USB, and that was the choice to use it
            store.write("bridge.json", self.bridge.conf)
            self.set["adapter"] = self.chosen(self.bridge.as_adapter())
            self.save()
            self.event("The Wi-Fi bridge was set up")
        self.clock = asyncio.get_running_loop().time
        self.born = self.clock()

    # --- small things ---------------------------------------------------------------------------
    def save(self):
        store.write("settings.json", self.set)

    def event(self, text: str, level: str = "ok"):
        log.info("%s", text)
        self.events = [*self.events[-59:], {"at": time.time(), "text": text, "level": level}]
        try:
            store.write("events.json", self.events)
        except OSError as e:
            log.warning("The events couldn't be saved: %s", e)

    @property
    def pin(self) -> int:
        return int(self.set.get("heater_pin", 1234))

    @property
    def connected(self) -> bool:
        return self.stage == "connected"

    def fresh(self, within: float = FRESH) -> bool:
        return self.state is not None and self.clock() - self.heard < within

    # --- the link -------------------------------------------------------------------------------
    async def keep_link(self):
        wait = 2
        while True:
            self.kick.clear()
            started = self.clock()
            try:
                await self.one_link()
            except asyncio.CancelledError:
                raise
            except bluez.BtError as e:
                self.note = self.words(e)
                log.info("Bluetooth: %s %s", e.name, e)
            except Exception:
                log.exception("the connection failed")
                self.note = "Something went wrong with the connection. Trying again."
            wait = 2 if self.clock() - started > 60 else min(20, wait * 1.5)
            try:
                await asyncio.wait_for(self.kick.wait(), wait)
                wait = 2
            except asyncio.TimeoutError:
                pass

    @staticmethod
    def words(e) -> str:
        if e.name.endswith("NotReady"):
            return "The Bluetooth adapter is switched off."
        if "NoReply" in e.name or "timeout" in str(e).lower():
            return "The heater didn't answer in time. Trying again."
        return "The connection didn't work this time. Trying again."

    @staticmethod
    def chosen(a: dict, auto: bool = False) -> dict:
        return {"auto": auto, "address": a["address"], "usb": a["usb"], "external": bool(a["external"]), "name": bluez.label(a)}

    def adapters(self) -> list[dict]:
        return self.bt.adapters() + ([self.bridge.as_adapter()] if self.bridge.there else [])

    @property
    def on_bridge(self) -> bool:
        return bool(self.adapter and self.adapter.get("bridge"))

    async def pick_adapter(self) -> bool:
        if not self.bt.up and not (self.bridge.there and self.set.get("adapter", {}).get("address") == self.bridge.as_adapter()["address"]):
            if not await self.bt.until(lambda: self.bt.up, 5):
                self.adapter, self.stage = None, "no_bluetooth"
                self.adapter_problem = "Ubuntu's Bluetooth service isn't running."
                return False
        want = self.set.get("adapter", {})
        self.adapter, self.adapter_problem = bluez.choose(self.adapters(), want)
        if not self.adapter:
            own = self.own() if self.run else None        # a time limit is on: switching it off matters more than which adapter does it
            if not own:
                self.stage, self.standin = "no_adapter", ""
                return False
            if self.standin != own["address"]:
                self.standin = own["address"]
                self.event(f"The chosen Bluetooth adapter is gone during a timed run, so the box uses {bluez.label(own)} until the heater is off", "warn")
            self.adapter = own
            self.adapter_problem += f" Until the heater is off, the box uses {bluez.label(own)}."
            return True
        self.standin = ""
        if self.spare and self.on_bridge:                 # only for now, so it isn't saved
            own = self.own()
            if own:
                self.adapter = own
                return True
            self.spare = False
        a = self.adapter
        kept = self.chosen(a, want.get("auto", True))
        if kept != want:
            if want.get("address") != a["address"]:
                self.event(f"Using the Bluetooth adapter {bluez.label(a)}")
            self.set["adapter"] = kept
            self.save()
        return True

    def own(self) -> dict | None:
        """This box's own Bluetooth, the plugged-in adapter first."""
        return bluez.choose(self.bt.adapters(), {})[0] if self.bt.up else None

    async def watch_bridge(self):
        """While this box uses its own Bluetooth instead: is the bridge back? The heater takes one connection, and only this side
        ever moves, so the two don't fight over it. The bridge waits until this box has let the heater go."""
        b, good = self.bridge, 0
        while self.spare:
            await asyncio.sleep(GONE / 3)
            try:
                await b.order(br.STATUS, b"\0")
                good += 1
            except bluez.BtError:
                good = 0
                continue
            has_it = b.state.get("link") == "connected"
            if (has_it or good >= (self.steady if self.char else 2)) and not self.acting.locked():
                self.spare = False
                self.event("The Wi-Fi bridge answers again, so the heater goes through it")
                self.kick.set()

    async def one_link(self):
        """Find the heater, connect, and stay until the link ends or something about it changes."""
        self.char = self.device = ""
        if self.clock() < self.lent_until:
            self.stage, self.note = "lent", ""
            await self.nap(self.lent_until - self.clock())
            return
        if not await self.pick_adapter():
            return
        path, me = self.adapter["path"], self.set.get("heater") or {}
        if self.on_bridge:
            return await self.bridge_link(me)
        watch = asyncio.ensure_future(self.watch_bridge()) if self.spare else None
        try:
            await self.own_link(path, me)
        finally:
            if watch:
                watch.cancel()

    async def own_link(self, path: str, me: dict):
        if self.bridge.there and not self.bridge_free and not self.spare:
            try:                                          # the heater hides while the bridge is connected to it
                self.bridge_free = await self.bridge.let_go() == br.OK
            except bluez.BtError:
                pass
        if not self.adapter["powered"]:
            await self.bt.power_on(path)
        if not me:
            self.stage, self.note = "no_heater", ""
            if self.clock() < self.search_until:
                await self.search(path)
            else:
                await self.nap(30)
            return
        self.stage = "looking"
        # The heater takes one connection. If it's still held by another adapter of this box, let that go first.
        tail = "/dev_" + me["address"].replace(":", "_")
        for other in list(self.bt.objects):
            if other.endswith(tail) and not other.startswith(path + "/") and self.bt.objects[other].get(bluez.DEVICE, {}).get("Connected"):
                await self.bt.call(other, bluez.DEVICE, "Disconnect")
        dev = path + tail
        props = lambda: self.bt.objects.get(dev, {}).get(bluez.DEVICE, {})  # noqa: E731
        if not props().get("Connected"):
            since = self.clock()
            await self.bt.listen(path)
            try:
                while not self.bt.seen.get(dev, -1e9) >= since:
                    if self.kick.is_set() or not self.still(path):
                        return
                    if self.clock() - since > 40 and not self.note:
                        self.note = "The heater isn't answering. It may be connected to a phone (close the heater page or tap Disconnect there), out of range, or without power."
                    await self.bt.until(lambda: self.bt.seen.get(dev, -1e9) >= since or self.kick.is_set(), 2)
                self.signal, self.signal_live = props().get("RSSI", self.signal), False
            finally:
                await self.bt.stop_listening(path)
        self.stage, self.device = "connecting", dev
        try:
            await self.bt.call(dev, bluez.DEVICE, "Connect", timeout=40)
            if not await self.bt.until(lambda: props().get("ServicesResolved"), 25):
                raise bluez.BtError("NoReply", "timeout")
            char = next((o for o, i in self.bt.objects.items() if o.startswith(dev + "/") and i.get(bluez.CHAR, {}).get("UUID") == p.CHAR), "")
            if not char:
                other = p.family(self.services(dev))
                self.note = (f"It connects, but it speaks another heater language ({other}), which this app doesn't know yet." if other
                             else "It connects, but it doesn't have the heater's control channel, so it's probably something else.")
                self.stage = "wrong"
                await self.bt.call(dev, bluez.DEVICE, "Disconnect")
                await self.nap(120)
                return
            self.bt.listeners[char] = self.got
            await self.bt.call(char, bluez.CHAR, "StartNotify")
            self.char, self.stage, self.note, self.unknown = char, "connected", "", 0
            await self.stay(path, props)
        finally:
            self.bt.listeners.pop(self.char, None)
            self.char = ""
            if self.stage in ("connected", "connecting"):
                self.stage = "looking"
            if props().get("Connected"):
                try:
                    await self.bt.call(dev, bluez.DEVICE, "Disconnect", timeout=8)
                except bluez.BtError:
                    pass

    def still(self, path: str) -> bool:
        """Is this adapter still the one to use? A better one may have been plugged in, or this one pulled out."""
        if self.spare and path != "bridge":
            return (self.own() or {}).get("path") == path
        now, _ = bluez.choose(self.adapters(), self.set.get("adapter", {}))
        if not now and self.run and path != "bridge":     # the stand-in of a timed run
            now = self.own()
        return bool((self.bt.up or path == "bridge") and now and now["path"] == path)

    def services(self, dev: str) -> list[str]:
        out = list(self.bt.objects.get(dev, {}).get(bluez.DEVICE, {}).get("UUIDs", []))
        return out + [i["org.bluez.GattService1"].get("UUID", "") for o, i in self.bt.objects.items()
                      if o.startswith(dev + "/") and "org.bluez.GattService1" in i]

    async def stay(self, path, props):
        silent_since, meter_at = self.clock(), 0.0
        while props().get("Connected") and self.char and not self.kick.is_set():
            if not self.run and not self.still(path):
                return
            if await self.ask():
                silent_since, self.note = self.clock(), ""
            elif self.clock() - silent_since > 12:
                self.note = ("It's connected, but its answers aren't in a language this app knows." if self.unknown else
                             "It's connected, but doesn't answer. Is the heater's PIN right?")
                if self.clock() - silent_since > 90:
                    return
            if self.clock() - meter_at > 15:
                meter_at = self.clock()
                got = await asyncio.get_running_loop().run_in_executor(
                    None, self.meter.read, self.adapter["hci"], self.set["heater"]["address"], props().get("AddressType", "public"))
                if got:
                    self.signal, self.signal_live = got, True
            await self.nap(POLL)
        if not self.kick.is_set():
            self.note = "The connection dropped. Trying again."

    # --- through the Wi-Fi bridge -------------------------------------------------------------------
    async def bridge_link(self, me: dict):
        """The bridge holds the connection to the heater; this keeps it told what to do, and reads what it hears."""
        b, silent, heard = self.bridge, 0, self.clock()
        self.bridge_free, self.told = False, ()
        try:
            while not self.kick.is_set() and self.still("bridge"):
                try:
                    await self.bridge_turn(me)
                    silent, heard = 0, self.clock()
                except br.Gone:
                    self.char, silent = "", silent + 1
                    if silent > 1 or self.stage != "connected":
                        self.stage = "looking"
                        self.note = ("The Wi-Fi bridge isn't answering. Check that it has power and that the Wi-Fi reaches it."
                                     + (" If it still has power, it switches the heater off itself when the time is up." if self.run and not self.run.get("stop") else ""))
                    if me and self.clock() - heard > GONE and self.own() and not self.acting.locked():
                        # If the bridge still has power, it keeps the heater to itself and its time limit too. Then nothing is found here, and that's fine.
                        self.steady = min(32, self.steady * 2) if self.clock() - self.spare_at < 900 else 4
                        self.spare, self.spare_at = True, self.clock()
                        self.event("The Wi-Fi bridge doesn't answer, so this box tries its own Bluetooth", "warn")
                        return
                await self.nap(POLL if silent < 5 else 12)
        finally:
            self.char = ""
            if self.stage in ("connected", "connecting"):
                self.stage = "looking"
            if self.lent_until > self.clock() and b.answers:
                try:
                    await b.order(br.LEND, int(self.lent_until - self.clock()).to_bytes(2, "little"))
                except bluez.BtError:
                    pass

    async def bridge_turn(self, me: dict):
        b = self.bridge
        if not me:
            await b.let_go()
            self.stage, self.note = "no_heater", ""
            if self.clock() < self.search_until:
                self.stage = "searching"
                await b.order(br.SCAN, bytes([max(1, min(60, int(self.search_until - self.clock())))]))
                while self.clock() < self.search_until + 1 and not self.kick.is_set():
                    for d in await b.found():
                        self.nearby[d["address"]] = {"id": d["address"], "name": d["name"][:40] or self.nearby.get(d["address"], {}).get("name", ""), "signal": d["signal"],
                                                     "likely": p.looks_like_heater(d["name"], d["ids"]), "family": p.family(d["ids"])}
                    await self.nap(2)
                self.stage = "no_heater"
            return
        if self.told != (b.start, me["address"], self.pin):
            if await b.heater(me["address"], self.pin) == br.TIMED:
                self.note = "The bridge is still switching off another heater."
                return
            self.told = (b.start, me["address"], self.pin)
        if b.state.get("link") == "lent":
            await b.order(br.LEND, bytes(2))
        if not self.acting.locked():
            await self.same_limit()
        if b.state.get("screen"):
            w, now = self.weather(), self.clock()
            if self.panel_told[:2] != (b.start, w) or now - self.panel_told[2] > 60:
                await b.order(br.INFO, panel.message(w))
                self.panel_told = (b.start, w, now)
        if self.char:
            if await self.ask():
                self.note = ""
            elif b.at is None:
                raise br.Gone
            elif self.clock() - self.heard > 12 and self.char:
                self.note = ("It's connected, but its answers aren't in a language this app knows." if self.unknown else
                             "It's connected, but doesn't answer. Is the heater's PIN right?")
        else:
            await b.order(br.STATUS, b"\0")
            self.from_bridge()
        link = b.state["link"]
        if link == "connected" and not self.char:
            self.char, self.note, self.unknown = "bridge", "", 0
        elif link != "connected":
            self.char = ""
            if link == "wrong":
                self.note = "It connects, but it doesn't have the heater's control channel, so it's probably something else."
            elif self.clock() - max(self.heard, self.born) > 40:
                self.note = "The bridge can't find the heater. It may be connected to a phone (close the heater page or tap Disconnect there), out of range, or without power."
        self.stage = {"none": "looking", "lent": "looking"}.get(link, link)

    async def same_limit(self):
        """The box and the bridge keep the same time limit, so either can switch the heater off without the other."""
        b, s = self.bridge, self.bridge.state
        if s.get("screen") and self.run and not self.run.get("stop") and abs(s["left"] - self.time_left()) > 20:
            await b.order(br.STATUS, b"\0")       # the time may just have been changed at the panel, and then that one counts
            self.from_bridge()
            s = b.state
        if self.run.get("stop") or self.overdue():
            if not s["off_wanted"] and self.off_seen < 3:
                await b.order(br.OFF)
        elif self.run:
            left = self.time_left()
            if not s["off_wanted"] and self.off_seen < 3 and (not s["timed"] or abs(s["left"] - left) > 20):
                await b.order(br.LIMIT, left.to_bytes(4, "little"))
        elif s["timed"] and self.limit_gone:
            await b.order(br.LIMIT, bytes(4))
        elif s["timed"]:                          # the bridge knows about a time limit that this box has lost: the safe one counts
            now = time.time()
            self.set_run({"ends": now + s["left"], "minutes": max(1, round(s["left"] / 60)), "at": now, "from": "", "away": False})
        self.limit_gone = False

    def time_left(self) -> int:
        return max(1, min(43200, round(self.run["ends"] - time.time()))) if self.run else 0

    async def bridge_send(self, data: bytes):
        """One of the four commands, as an order for the bridge. It builds the command itself, and can't build another."""
        cmd, arg = data[4], data[5]
        if cmd == p.POWER and arg:
            code, _ = await self.bridge.order(br.ON, self.time_left().to_bytes(4, "little"))
        elif cmd == p.POWER:
            code, _ = await self.bridge.order(br.OFF)
        elif cmd == p.STATUS:
            code, _ = await self.bridge.order(br.STATUS, b"\1", wait=2.6, tries=3)
        else:
            code, _ = await self.bridge.order({p.MODE: br.MODE, p.TARGET: br.TARGET}[cmd], bytes([arg]))
        self.from_bridge()
        if code == br.NOT_CONNECTED:
            self.char = ""
            raise bluez.BtError("NotConnected", "the bridge lost the heater")
        if code != br.OK:
            raise No(br.WORDS.get(code, "The bridge didn't accept that."))

    def from_bridge(self):
        s = self.bridge.state
        if not s:
            return
        if (s["screen"] or s["acts"]) and [self.bridge.start.hex(), s["acts"]] != self.set.get("panel"):
            self.from_panel(s)
        self.signal, self.signal_live = (s["signal"] or None, True) if s["link"] == "connected" else (self.signal, False)
        if s["seq"] != self.bridge_seq and s["frame"] and s["age"] < FRESH and s["address"] == (self.set.get("heater") or {}).get("address", "").upper():
            self.got(s["frame"])
            self.at -= s["age"]
            self.heard -= s["age"]
        self.bridge_seq = s["seq"]
        if self.bridge_offs is not None and s["offs"] != self.bridge_offs and s["why"] in (2, 3):
            self.event("The bridge switched the heater off: " + ("time was up" if s["why"] == 2 else "it had restarted, and this box didn't answer"))
        self.bridge_offs = s["offs"]
        if self.bridge_version and s["version"] != self.bridge_version:
            self.event(f"The bridge now runs version {s['version']}")
        self.bridge_version = s["version"]

    def from_panel(self, s: dict):
        """Somebody used the touch panel at the heater, or a phone that reached the bridge by Bluetooth. The bridge has done it already, so this box takes over how things are now."""
        self.set["panel"] = [self.bridge.start.hex(), s["acts"]]
        self.save()
        if not s["acts"]:
            return                                # it started again, and nobody has touched it since
        now, act = time.time(), s["act"] & ~br.BY_PHONE
        at_the = "by a phone at the bridge" if s["act"] & br.BY_PHONE else "at the panel"
        at = now - s["act_age"]
        if s["off_wanted"]:
            self.set_run({"ends": at, "minutes": 0, "at": at, "from": "", "away": False, "stop": True})
        elif s["timed"]:
            old = self.run if act != br.ON and not self.run.get("stop") else {}
            self.set_run({"ends": now + s["left"], "minutes": max(1, round((s["left"] + s["act_age"]) / 60)), "at": old.get("at", at), "from": old.get("from", ""), "away": old.get("away", False)})
        else:
            self.set_run({})
        self.limit_gone = False                   # it comes from there, so there's nothing to tell the bridge
        if act in (br.ON, br.OFF):
            self.panel_at = self.clock()
        if act == br.ON:
            self.last_start = {"at": at, "from": "", "away": False}
            store.write("last-start.json", self.last_start)
        minutes = self.run.get("minutes")
        long = f" for {self.span(minutes)}" if minutes else ""
        self.event({br.ON: f"Switched on {at_the}{long}", br.OFF: f"Switched off {at_the}", br.LIMIT: f"The time was changed {at_the}: it runs{long} from now",
                    }.get(act, f"The heat was changed {at_the}"))

    async def bridge_update(self):
        new, s = br.newest(), self.bridge.state
        if not (self.bridge.answers and s):
            raise No("The bridge isn't answering right now.")
        if not self.newer(new, s):
            raise No("The bridge already has the newest program.")
        code = await self.bridge.update(self.port)
        if code != br.OK:
            raise No(br.WORDS.get(code, "The bridge didn't accept that."))
        self.event(f"The bridge is getting its new program, {new['version']}")
        return "The bridge is getting its new program. It takes a minute or two, and it starts again by itself."

    @staticmethod
    def newer(new: dict, s: dict) -> bool:
        return bool(new and s) and [int(x) for x in new["version"].split(".")] > [int(x) for x in s["version"].split(".")]

    def bridge_view(self) -> dict | None:
        if not self.bridge.there:
            return None
        s, new = self.bridge.state, br.newest()
        return {"answers": self.bridge.answers, "version": s.get("version", ""), "newer": new["version"] if self.newer(new, s) else "",
                "wifi": s.get("wifi") or None, "screen": bool(s.get("screen")), "update": {1: "loading", 2: "failed", 3: "starting"}.get(s.get("update"), ""), "percent": s.get("percent", 0)}

    async def nap(self, s: float):
        try:
            await asyncio.wait_for(self.kick.wait(), max(0.1, s))
        except asyncio.TimeoutError:
            pass

    def got(self, raw: bytes):
        s = p.parse(raw)
        self.frame = raw
        if s is None:
            self.unknown += 1
            return
        if not self.set["heater"].get("known"):
            self.set["heater"]["known"] = True
            self.save()
            self.event("The heater answers")
        before, self.state = self.state, s
        self.at, self.heard = time.time(), self.clock()
        self.answer.set()
        if before and s["fault"] and before["fault"] != s["fault"]:
            self.event(f"The heater reports {p.fault_text(s)}", "bad")
        quiet = self.acting.locked() or self.clock() - self.panel_at < 60        # it is in the list already
        if before and before["on"] and not s["on"] and not quiet:
            self.event("The heater switched off", "ok")
        if before and not before["on"] and s["on"] and not quiet:
            self.event("The heater was switched on at the heater or its remote")
        self.off_seen = 0 if p.burning(s) else self.off_seen + 1
        low, words = p.supply(s)
        if low == "bad" and not self.low_told:
            self.event(words, "bad")
        if low == "bad" or not p.burning(s):
            self.low_told = low == "bad"

    async def send(self, data: bytes):
        async with self.sending:
            if not self.char:
                raise No("The heater isn't connected right now.")
            if self.on_bridge:
                return await self.bridge_send(data)
            await self.bt.write(self.char, data)
            await asyncio.sleep(0.25)             # the board drops commands that come too close together

    async def ask(self, timeout: float = 3) -> bool:
        """Read the heater once. True when it answered."""
        self.answer.clear()
        try:
            await self.send(p.status(self.pin))
            await asyncio.wait_for(self.answer.wait(), timeout)
            ok = True
        except (asyncio.TimeoutError, bluez.BtError, No):
            ok = False
        now = self.clock()
        self.asked = [x for x in self.asked if now - x[0] < 600] + [(now, ok)]
        return ok

    async def see(self, test, timeout: float) -> bool:
        """Ask until the heater itself says it's so."""
        end = self.clock() + timeout
        while self.clock() < end:
            if await self.ask(2) and test(self.state):
                return True
            await asyncio.sleep(0.4)
        return False

    # --- finding a heater -------------------------------------------------------------------------
    async def search(self, path: str):
        self.stage = "searching"
        since = self.clock()
        await self.bt.listen(path)
        try:
            while self.clock() < self.search_until and not self.kick.is_set():
                for dev, d in self.bt.devices(path).items():
                    if self.bt.seen.get(dev, -1e9) >= since:
                        ids = d.get("UUIDs", [])
                        self.nearby[d["Address"]] = {
                            "id": d["Address"], "name": d.get("Name", "")[:40], "signal": d.get("RSSI"), "likely": p.looks_like_heater(d.get("Name", ""), ids),
                            "family": p.family(ids)}
                await self.nap(1)
        finally:
            await self.bt.stop_listening(path)

    # --- what the page may ask for ----------------------------------------------------------------
    async def look(self):
        """Listen for a minute for what's nearby. Connects to nothing."""
        if self.set.get("heater"):
            raise No("A heater is already set up. Forget it first to look for another one.")
        self.nearby, self.search_until = {}, self.clock() + 60
        self.kick.set()

    async def take(self, address: str):
        found = self.nearby.get(address)
        if not found:
            raise No("That one isn't in the list any more. Look again.")
        self.set["heater"] = {"address": address, "name": found["name"], "known": False}
        self.save()
        self.state, self.search_until = None, 0
        self.event("A heater was chosen")
        self.kick.set()

    async def forget(self):
        self.not_while_timed()
        self.set.pop("heater", None)
        self.save()
        self.state, self.frame, self.signal, self.asked = None, b"", None, []
        self.event("The heater was forgotten")
        self.kick.set()

    def not_while_timed(self):
        if self.run:
            raise No("The heater is running on a time limit, and this box has to stay connected to switch it off. Switch it off first.")

    async def use_adapter(self, address: str):
        if self.connected and self.fresh():               # with no connection, another adapter may be the only way to switch it off
            self.not_while_timed()
        a = next((a for a in self.adapters() if a["address"] == address), None)
        if address and not a:
            raise No("That adapter isn't there any more.")
        self.set["adapter"] = self.chosen(a) if a else {}
        self.save()
        self.spare = False
        self.event(f"The Bluetooth adapter was changed to {bluez.label(a)}" if a else "The Bluetooth adapter is picked automatically again")
        self.signal, self.asked = None, []
        self.kick.set()

    async def lend(self, minutes: int = LEND_MINUTES):
        """Let go of the heater for a while, so a phone can connect to it."""
        self.not_while_timed()
        self.lent_until = self.clock() + minutes * 60 if minutes else 0.0
        if minutes:
            self.event(f"The box let go of the heater for {minutes} minutes, for a phone")
        self.kick.set()

    async def heater_pin(self, pin: str):
        if not (pin.isdigit() and len(pin) == 4):
            raise No("The heater's PIN has four digits.")
        self.set["heater_pin"] = int(pin)
        self.save()
        self.event("The heater's own PIN was changed here")

    def ready_to_act(self):
        if not self.connected:
            raise No("The heater isn't connected right now, so nothing was sent.")
        if not self.fresh():
            raise No("There's no reading from the heater from the last minute, so nothing was sent.")

    async def on(self, away: bool, minutes: int, who: str):
        async with self.acting:
            self.ready_to_act()
            if minutes and minutes not in RUN_TIMES:
                raise No("Pick one of the times.")
            if away and not minutes:
                raise No("From away, the heater needs a time to run. Nothing was sent.")
            if not await self.ask():
                raise No("The heater didn't answer just now, so nothing was sent.")
            s = self.state
            if s["on"]:
                raise No("The heater is already on.")
            if s["step"] == 4:
                raise No("The heater is still cooling down. Try again in a few minutes.")
            if away and s["fault"]:
                raise No(f"The heater reports {p.fault_text(s)}. Someone has to look at it before it's started from away.")
            if away and (s["co_ppm"] or 0) >= CO_LIMIT:
                raise No(f"The heater measures {s['co_ppm']} ppm carbon monoxide. It can't be started from away.")
            if away and p.supply(s)[0]:
                raise No(f"The battery is at {s['volts']:.1f} V, too low to start the heater with nobody there. If the power goes while it's hot, its fan can't cool it.")
            now = time.time()
            if minutes:
                # On disk before the flame: if this box stops one moment later, it still knows when to switch off.
                self.set_run({"ends": now + minutes * 60, "minutes": minutes, "at": now, "from": who, "away": away})
            else:
                self.set_run({})
            sent = False
            try:
                await self.send(p.power(True, self.pin))
                sent = True
                if await self.see(lambda s: s["on"], 12):
                    self.last_start = {"at": now, "from": who, "away": away}
                    store.write("last-start.json", self.last_start)
                    self.event("Switched on" + self.by(away, who) + (f" for {self.span(minutes)}" if minutes else ""))
                    return "The heater is starting."
            except bluez.BtError as e:
                log.info("the start failed: %s", e)
            if self.fresh(4) and not self.state["on"]:
                self.set_run({})
                raise No("The heater got the message but didn't start. " + (f"It reports {p.fault_text(self.state)}." if self.state["fault"] else "Look at its screen."))
            self.event("A start was sent, but the heater didn't confirm it", "warn")
            raise No(("The start was sent, but the heater hasn't confirmed it." if sent else "The start may not have reached the heater.")
                     + (" If it's running, this box switches it off when the time is up." if self.run else " Look here again in a minute."))

    async def off(self, away: bool = False, who: str = ""):
        """Off is remembered until the heater itself says it's off, also when the connection is gone right now."""
        async with self.acting:
            self.set_run({"ends": time.time(), "minutes": 0, "at": time.time(), "from": who, "away": away, "stop": True})
            self.last_off = self.clock()
            if not self.connected:
                self.event("Off was pressed" + self.by(away, who) + ", but the heater isn't connected", "warn")
                if self.on_bridge:
                    try:                              # the bridge may still be able to reach it, or will before this box can
                        await self.bridge.order(br.OFF)
                        raise No("The bridge isn't connected to the heater right now. It switches it off as soon as it can reach it. To stop it sooner, use the heater's own buttons or remote.")
                    except bluez.BtError:
                        pass
                raise No("The heater isn't connected right now. This box switches it off as soon as it can reach it. To stop it sooner, use its own buttons or remote.")
            if await self.off_now():
                self.set_run({})
                self.event("Switched off" + self.by(away, who))
                return "The heater is off and cooling down." if self.state["step"] == 4 else "The heater is off."
            if self.state and self.state["step"] == 4:
                return "The heater is cooling down. This box keeps checking until it's off."
            self.event("Off was sent, but the heater hasn't confirmed it. Trying again every few seconds.", "bad")
            raise No("The heater hasn't confirmed that it's off. This box keeps trying. If it keeps running, use its own buttons.")

    async def off_now(self) -> bool:
        for _ in range(3):
            try:
                await self.send(p.power(False, self.pin))
            except (bluez.BtError, No):
                continue
            if await self.see(lambda s: not s["on"], 5):
                return True
        return False

    async def target(self, kind: str, value: float):
        async with self.acting:
            self.ready_to_act()
            s = self.state
            want = {"level": p.LEVEL, "temperature": p.TEMPERATURE}.get(kind)
            if not want:
                raise No("Only a level or a temperature.")
            if s["mode"] != want:
                await self.send(p.mode(want, self.pin))
                await self.see(lambda s: s["mode"] == want, 5)
            if want == p.LEVEL:
                n = p.clamp(value, p.MIN_LEVEL, s["max_level"])
                await self.send(p.level(n, self.pin, s["max_level"]))
                ok = await self.see(lambda s: s["mode"] == want and s["level"] == n, 6)
                self.event(f"Level set to {n}" if ok else f"Level {n} was sent, but the heater didn't confirm it", "ok" if ok else "warn")
            else:
                c = p.clamp(value, p.MIN_C, p.MAX_C)
                await self.send(p.temperature(c, self.pin, s["fahrenheit"]))
                ok = await self.see(lambda s: s["mode"] == want and s["target_c"] is not None and abs(s["target_c"] - c) <= 1, 6)
                f = round(c * 9 / 5 + 32)
                self.event(f"Temperature set to {f}°F" if ok else f"{f}°F was sent, but the heater didn't confirm it", "ok" if ok else "warn")
            if not ok:
                raise No("The heater hasn't confirmed the change. Check what it shows in a moment.")
            return "Done."

    async def limit(self, minutes: int, away: bool, who: str):
        """A new time limit for a heater that's running."""
        async with self.acting:
            self.ready_to_act()
            if not self.state["on"]:
                raise No("The heater isn't on.")
            if minutes and minutes not in RUN_TIMES:
                raise No("Pick one of the times.")
            if not minutes and (away or self.last_start.get("away")):
                raise No("A heater that was started from away keeps a time limit.")
            now = time.time()
            self.set_run({"ends": now + minutes * 60, "minutes": minutes, "at": now, "from": who, "away": away} if minutes else {})
            self.event(f"Switches off in {self.span(minutes)}" if minutes else "The time limit was taken off")
            if self.on_bridge:
                try:
                    await self.same_limit()           # at once, so the panel shows it and nobody there changes the old time
                except bluez.BtError:                 # it's kept here, and the bridge gets it when it answers again
                    pass
            return f"The heater switches off in {self.span(minutes)}." if minutes else "The heater stays on until someone switches it off."

    @staticmethod
    def span(minutes: int) -> str:
        return f"{minutes} minutes" if minutes < 60 else "1 hour" if minutes == 60 else f"{minutes / 60:g} hours"

    @staticmethod
    def by(away: bool, who: str) -> str:
        return f" from {who}" if away and who else " from away" if away else ""

    # --- the time limit -----------------------------------------------------------------------------
    def set_run(self, run: dict):
        store.write("run.json", run)
        self.run, self.off_failed, self.last_off = run, 0, -1e9
        self.limit_gone = not run
        self.off_seen = 0
        self.run_mono = self.clock() + run["ends"] - time.time() if run else None

    def overdue(self) -> bool:
        """Time's up on either clock: the wall clock may jump, the other one starts again with the program."""
        if not self.run:
            return False
        if self.run_mono is None:
            self.run_mono = self.clock() + min(self.run["minutes"] * 60, max(0, self.run["ends"] - time.time()))
        return time.time() >= self.run["ends"] or self.clock() >= self.run_mono

    async def keep_time(self):
        while True:
            await asyncio.sleep(1)
            try:
                await self.watch_time()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("the time limit check failed")

    async def watch_time(self):
        if not self.run or self.acting.locked():
            return
        if self.off_seen >= 3 and self.fresh(15) and time.time() - self.run["at"] > (5 if self.run.get("stop") else 30):
            self.set_run({})                      # it's already off: switched off by hand, or by its own protection
            return
        if not self.overdue() or not self.connected or self.clock() - self.last_off < 10:
            return
        async with self.acting:
            self.last_off = self.clock()
            if await self.off_now():
                stop = self.run.get("stop")
                self.set_run({})
                self.event("Switched off, as asked before" if stop else "Time was up, so the box switched the heater off")
            else:
                self.off_failed += 1
                if self.off_failed == 1 and not self.run.get("stop"):
                    self.event("Time is up, but the heater doesn't confirm that it's off. Trying again every few seconds.", "bad")

    # --- for the page and the hub --------------------------------------------------------------------
    def status(self) -> dict:
        s, now = self.state, self.clock()
        a = self.adapter
        answered = [ok for at, ok in self.asked if now - at < 600]
        me = self.set.get("heater") or {}
        return {
            "stage": self.stage, "note": self.note, "has_heater": bool(me), "heater_name": me.get("name", ""),
            "reading": {**s, "step_text": p.STEPS.get(s["step"], "On" if s["on"] else "Off"), "fault_text": p.fault_text(s),
                        "burning": p.burning(s), "supply": p.supply(s)} if s else None,
            "frame": self.frame.hex() if s else "", "at": self.at or None, "fresh": self.fresh(), "connected": self.connected,
            "run": {**self.run, "overdue": self.overdue()} if self.run else None,
            "off_failed": self.off_failed > 0, "way": "bridge" if self.on_bridge else "bluetooth", "spare": self.spare,
            "last_start": self.last_start if s and s["on"] and self.last_start else None,
            "lent_for": max(0, round(self.lent_until - now)) if self.lent_until > now else 0,
            "bluetooth": {
                "adapter": bluez.label(self.bridge.as_adapter() if a.get("bridge") else a) if a else "", "problem": self.adapter_problem, "auto": bool(self.set.get("adapter", {}).get("auto", True)),
                "signal": self.signal, "signal_live": self.signal_live,
                "answered": round(100 * sum(answered) / len(answered)) if answered else None, "asked": len(answered),
                "choices": [{"id": x["address"], "name": bluez.label(x), "in_use": bool(a and x["path"] == a["path"]), "links": x["links"]}
                            for x in self.adapters()],
                "bridge": self.bridge_view()},
            "searching": max(0, round(self.search_until - now)) if self.search_until > now else 0,
            "looked": 0 < self.search_until <= now,
            "nearby": sorted(self.nearby.values(), key=lambda d: (not d["likely"], not d["name"], -(d["signal"] or -999))) if not me else [],
            "events": self.events[::-1][:30], "run_times": RUN_TIMES}

    def health(self) -> tuple[str, str]:
        """(level, one short sentence) for the front page. No names of places, no addresses."""
        s = self.state
        if self.run and self.overdue() and not (self.fresh() and not s["on"]):
            return "bad", "It should be off, but the heater hasn't confirmed that"
        if self.adapter_problem and (self.set.get("heater") or self.set.get("adapter")):
            return "warn", "The Bluetooth adapter is missing"
        if not self.set.get("heater"):
            return "ok", "No heater set up here"
        if (self.on_bridge or self.spare and not self.fresh()) and not self.bridge.answers and self.clock() - self.born > 60:
            return "warn", "The Wi-Fi bridge isn't answering"
        if self.stage == "lent":
            return "ok", "Let go for a phone, back in a few minutes"
        if not self.fresh():
            return "bad" if self.run else "warn", "The heater isn't answering"
        if s["fault"]:
            return "bad", f"The heater reports {p.fault_text(s)}"
        if p.supply(s)[0]:
            return p.supply(s)[0], f"The heater's battery is low: {s['volts']:.1f} V"
        text = f"{p.STEPS.get(s['step'], 'On') if s['on'] or s['step'] == 4 else 'Off'}, {round(s['room_c'] * 9 / 5 + 32)}°F at the heater"
        if self.run and s["on"]:
            text += f", off in {max(1, round((self.run['ends'] - time.time()) / 60))} min"
        return "ok", text

    def busy(self) -> str:
        """Why this is a bad moment to replace this program, for the App Hub, or nothing. A heater that stopped answering
        doesn't hold up updates for ever: the time limit is on disk, and a newer version may be what it needs."""
        s, silent = self.state, self.clock() - self.heard
        if self.acting.locked():
            return "The heater is getting an order right now. Try again in a minute."
        if s and s["on"] and silent < SILENT:
            return "The heater is running. Switch it off first."
        if s and s["step"] == 4 and silent < SILENT:
            return "The heater is cooling down. Wait until its fan stops."
        if self.set.get("heater") and s is None and self.stage != "lent" and self.clock() - self.born < 60:
            return "The heater hasn't been read yet. Try again in a minute."
        if self.run and time.time() < self.run["ends"] + SILENT and not (self.fresh() and not s["on"]):
            return "The heater has a time limit running and isn't answering. Check that it's off first."
        if self.on_bridge and self.bridge.answers and self.bridge.state.get("update") in (1, 3):
            return "The Wi-Fi bridge is getting its new program. Try again in a few minutes."
        return ""

    async def close(self):
        """Leave the heater free for a phone when the program stops. The heater itself keeps doing what it does."""
        if self.device and self.bt.objects.get(self.device, {}).get(bluez.DEVICE, {}).get("Connected"):
            try:
                await self.bt.call(self.device, bluez.DEVICE, "Disconnect", timeout=5)
            except bluez.BtError:
                pass
