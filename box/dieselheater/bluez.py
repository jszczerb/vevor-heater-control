"""Bluetooth through Ubuntu's own BlueZ, over D-Bus, with nothing extra installed.

All D-Bus work happens in one GLib thread; the rest of the program is asyncio and awaits it.
`Bluez.objects` mirrors what BlueZ knows: adapters, devices and their parts.

Which adapter: adapters are told apart by their own address and by the USB maker and model behind
them, never by hci0 or hci1, because those numbers can swap at a restart.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import socket
import struct
import threading
from pathlib import Path

log = logging.getLogger(__name__)
SYS = Path(os.environ.get("HEATER_SYS", "/sys/class/bluetooth"))
BLUEZ, PROPS, MANAGER = "org.bluez", "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"
ADAPTER, DEVICE, CHAR = "org.bluez.Adapter1", "org.bluez.Device1", "org.bluez.GattCharacteristic1"
KNOWN = {"2357:0604": "TP-Link UB500"}
# The Bluetooth inside a computer is nearly always on USB too, and the kernel's "removable" can't settle it: a real
# mini PC says "removable" about its built-in Realtek. So the maker and model count first, and that word only for a
# maker that's in neither list.
INSIDE = {"8087", "0bda", "0e8d", "0489", "13d3", "04ca", "0cf3", "0a5c", "10ab", "105b", "0930", "044e", "413c", "05ac", "03f0", "04c5"}
#         Intel, Realtek, MediaTek, Foxconn, IMC, Lite-On, Qualcomm, Broadcom, USI, Foxconn, Toshiba, Alps, Dell, Apple, HP, Fujitsu
DONGLES = {"2357", "0a12", "0b05", "050d", "2b89", "33fa", "2550", "7392", "6655"}
#          TP-Link, CSR, ASUS, Belkin, Ugreen, Barrot, then sellers of small Realtek dongles
DONGLE_MODELS = {"0bda:8771", "0bda:8761", "0a5c:21e8"}               # chips made for dongles, sold under the chip maker's own number
EITHER_MODELS = {"0bda:a725", "0bda:a728", "0bda:a729"}               # seen both ways, or not known well enough


class BtError(Exception):
    def __init__(self, name: str, text: str):
        super().__init__(text or name)
        self.name = name


def plain(v):
    """D-Bus values as ordinary Python ones."""
    import dbus
    if isinstance(v, dbus.Boolean):
        return bool(v)
    if isinstance(v, (dbus.ByteArray, bytes)):
        return bytes(v)
    if isinstance(v, dbus.Array):
        return bytes(v) if v.signature == "y" else [plain(x) for x in v]
    if isinstance(v, dict):
        return {plain(k): plain(x) for k, x in v.items()}
    if isinstance(v, str):
        return str(v)
    if isinstance(v, float):
        return float(v)
    return int(v) if isinstance(v, int) else v


def plugged_in(ids: str, removable: str = "") -> bool | None:
    """True: a dongle. False: part of the computer. None: can't tell."""
    if ids in DONGLE_MODELS or ids[:4] in DONGLES:
        return True
    if ids[:4] in INSIDE and ids not in EITHER_MODELS:
        return False
    return {"removable": True, "fixed": False}.get(removable)


def usb(hci: str) -> dict:
    """What the adapter is, from the kernel: USB ids, maker and model, and whether it's plugged in or built in."""
    out = {"usb": "", "product": "", "external": None}
    try:
        here = (SYS / hci / "device").resolve(strict=True)
    except OSError:
        return out
    for d in (here, *here.parents):
        if (d / "idVendor").exists():
            def read(name, d=d):
                try:
                    return (d / name).read_text(errors="replace").strip()
                except OSError:
                    return ""
            maker, words = read("idVendor"), [w for w in (read("manufacturer"), read("product")) if w]
            out["usb"] = f"{maker}:{read('idProduct')}"
            out["product"] = KNOWN.get(out["usb"]) or " ".join(words)
            out["external"] = plugged_in(out["usb"], read("removable"))
            return out
        if d == SYS or len(d.parts) <= 2:
            break
    out["external"] = False                      # not on USB at all: part of the computer
    return out


class Bluez:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        import dbus
        import dbus.mainloop.glib
        from gi.repository import GLib
        self.loop, self.dbus, self.glib = loop, dbus, GLib
        dbus.mainloop.glib.threads_init()
        self.objects: dict[str, dict[str, dict]] = {}
        self.up = False                          # up: BlueZ runs and its list has been read
        self.listeners: dict[str, object] = {}   # characteristic path -> function(bytes)
        self.seen: dict[str, float] = {}         # device path -> loop time of its last signal reading
        self.changed = asyncio.Event()
        self.bus = dbus.SystemBus(mainloop=dbus.mainloop.glib.DBusGMainLoop())
        self.bus.set_exit_on_disconnect(False)
        for fn, name, iface in ((self._added, "InterfacesAdded", MANAGER), (self._removed, "InterfacesRemoved", MANAGER),
                                (self._props, "PropertiesChanged", PROPS)):
            self.bus.add_signal_receiver(fn, name, iface, BLUEZ, path_keyword="at")
        self.bus.watch_name_owner(BLUEZ, self._owner)
        threading.Thread(target=GLib.MainLoop().run, daemon=True, name="bluez").start()

    # --- BlueZ's words, handed from the GLib thread to asyncio ----------------------------------
    def _later(self, fn, *args):
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:                     # the program is closing
            pass

    def _owner(self, owner):
        self._later(self._came_or_went, bool(str(owner)))

    def _came_or_went(self, up: bool):
        self.up = False
        self.objects.clear()
        self.poke()
        if up:
            self.loop.create_task(self._read_all())

    async def _read_all(self):
        try:
            got = await self.call("/", MANAGER, "GetManagedObjects")
        except BtError as e:
            log.warning("Bluetooth didn't answer: %s", e)
            return
        self.objects.update(got)
        self.up = True
        self.poke()

    def _added(self, path, ifaces, **_):
        self._later(self._on_added, str(path), plain(ifaces))

    def _on_added(self, path, ifaces):
        self.objects.setdefault(path, {}).update(ifaces)
        if "RSSI" in ifaces.get(DEVICE, {}):
            self.seen[path] = self.loop.time()
        self.poke()

    def _removed(self, path, ifaces, **_):
        self._later(self._on_removed, str(path), plain(ifaces))

    def _on_removed(self, path, ifaces):
        for i in ifaces:
            self.objects.get(path, {}).pop(i, None)
        if not self.objects.get(path):
            self.objects.pop(path, None)
            self.seen.pop(path, None)
        self.poke()

    def _props(self, iface, changed, gone, at=None, **_):
        self._later(self._on_props, str(at), str(iface), plain(changed), plain(gone))

    def _on_props(self, path, iface, changed, gone):
        if iface == CHAR and "Value" in changed and path in self.listeners:
            self.listeners[path](changed["Value"])
            return
        props = self.objects.setdefault(path, {}).setdefault(iface, {})
        props.update(changed)
        for g in gone:
            props.pop(g, None)
        if iface == DEVICE and "RSSI" in changed:
            self.seen[path] = self.loop.time()
        if set(changed) - {"RSSI", "ManufacturerData", "ServiceData", "AdvertisingFlags", "TxPower"}:
            self.poke()

    def poke(self):
        self.changed.set()
        self.changed = asyncio.Event()

    async def until(self, test, timeout: float) -> bool:
        end = self.loop.time() + timeout
        while not test():
            left = end - self.loop.time()
            if left <= 0:
                return False
            try:
                await asyncio.wait_for(self.changed.wait(), min(left, 1))
            except asyncio.TimeoutError:
                pass
        return True

    async def call(self, path: str, iface: str, method: str, *args, timeout: float = 20):
        fut = self.loop.create_future()

        def done(value, error=None):
            if not fut.done():
                fut.set_exception(error) if error else fut.set_result(value)

        def good(*got):
            self._later(done, plain(got[0]) if got else None)

        def bad(e):
            self._later(done, None, BtError(e.get_dbus_name() or "", e.get_dbus_message() or ""))

        def go():
            try:
                obj = self.bus.get_object(BLUEZ, path, introspect=False)
                obj.get_dbus_method(method, iface)(*args, reply_handler=good, error_handler=bad, timeout=timeout)
            except self.dbus.DBusException as e:
                bad(e)
            except Exception as e:               # never leave the caller waiting
                self._later(done, None, BtError("", str(e)))
            return False
        self.glib.idle_add(go)
        try:
            return await asyncio.wait_for(fut, timeout + 5)
        except asyncio.TimeoutError:
            raise BtError("org.freedesktop.DBus.Error.NoReply", "Bluetooth took too long") from None

    # --- adapters ---------------------------------------------------------------------------------
    def adapters(self) -> list[dict]:
        out = []
        for path, i in sorted(self.objects.items()):
            a = i.get(ADAPTER)
            if a:
                hci = path.rsplit("/", 1)[1]
                linked = sum(1 for p, d in self.objects.items() if p.startswith(path + "/") and d.get(DEVICE, {}).get("Connected"))
                out.append({"path": path, "hci": hci, "address": a.get("Address", "").upper(), "powered": bool(a.get("Powered")),
                            "links": linked, **usb(hci)})
        return out

    def devices(self, adapter: str) -> dict[str, dict]:
        return {p: i[DEVICE] for p, i in self.objects.items() if DEVICE in i and p.startswith(adapter + "/")}

    async def power_on(self, adapter: str) -> None:
        await self.call(adapter, PROPS, "Set", ADAPTER, "Powered", self.dbus.Boolean(True, variant_level=1))

    async def listen(self, adapter: str) -> None:
        """Start hearing what's around. BlueZ lets several programs listen on one adapter at once."""
        await self.call(adapter, ADAPTER, "SetDiscoveryFilter", self.dbus.Dictionary({"Transport": "le"}, signature="sv"))
        try:
            await self.call(adapter, ADAPTER, "StartDiscovery")
        except BtError as e:
            if not e.name.endswith("InProgress"):
                raise

    async def stop_listening(self, adapter: str) -> None:
        try:
            await self.call(adapter, ADAPTER, "StopDiscovery", timeout=5)
        except BtError:
            pass

    async def write(self, char: str, data: bytes) -> None:
        flags = self.objects.get(char, {}).get(CHAR, {}).get("Flags", [])
        kind = "request" if "write" in flags else "command"
        await self.call(char, CHAR, "WriteValue", self.dbus.ByteArray(data), self.dbus.Dictionary({"type": kind}, signature="sv"), timeout=8)


def choose(adapters: list[dict], want: dict) -> tuple[dict | None, str]:
    """(adapter, problem). want is what's kept in the settings: {} (nothing yet), {"auto": true, ...} for one
    this program picked, or {"auto": false, ...} for one the person picked, with its address, usb and name.

    An external adapter that was once in use is never swapped quietly for the built-in one: the page says
    it's missing, and the person decides."""
    if want.get("address"):
        same = next((a for a in adapters if a["address"] == want["address"]), None)
        if same is None and want.get("usb"):     # the same model, replaced by a new one
            twins = [a for a in adapters if a["usb"] == want["usb"]]
            same = twins[0] if len(twins) == 1 else None
        if same:
            better = [a for a in adapters if a["external"]] if want.get("auto") and not same["external"] else []
            return (better[0] if better else same), ""
        # Version 1.0.0 could note a built-in one as plugged in, so what's known about the model goes first.
        if not want.get("auto") or (want.get("external") and plugged_in(want.get("usb", "")) is not False):
            return None, f"{want.get('name') or 'The chosen adapter'} isn't plugged in, or Ubuntu doesn't see it."
    if not adapters:
        return None, "This box has no Bluetooth adapter that Ubuntu can see."
    rank = {True: 0, None: 1, False: 2}
    return min(adapters, key=lambda a: (rank[a["external"]], a["hci"])), ""


def label(a: dict) -> str:
    if a.get("bridge"):
        return a["product"]
    where = {True: "plugged in", False: "built in", None: ""}[a["external"]]
    return (a["product"] or "Bluetooth adapter") + (f" ({where})" if where else "")


# --- signal strength while connected --------------------------------------------------------------
class SignalMeter:
    """A connected heater stops announcing itself, so its strength has to come from the link. BlueZ doesn't pass
    that on; the kernel does, on its management channel ("get connection information"), which only reads."""

    def __init__(self):
        self.works = True

    def read(self, hci: str, address: str, kind: str) -> int | None:
        if not self.works:
            return None
        try:
            with socket.socket(31, socket.SOCK_RAW | socket.SOCK_CLOEXEC, 1) as s:       # AF_BLUETOOTH, BTPROTO_HCI
                s.settimeout(2)
                where = struct.pack("<HHH", 31, 0xFFFF, 3)                               # no one adapter, control channel
                libc = ctypes.CDLL(None, use_errno=True)
                if libc.bind(s.fileno(), where, len(where)) != 0:
                    raise OSError(ctypes.get_errno(), "bind")
                s.send(self.question(int(hci[3:]), address, kind))
                for _ in range(30):
                    got = self.answer(s.recv(1024))
                    if got is not None:
                        return got or None
        except (OSError, ValueError) as e:
            log.info("The signal strength of the connection can't be read here (%s)", e)
            self.works = False
        return None

    @staticmethod
    def question(index: int, address: str, kind: str) -> bytes:
        body = bytes.fromhex(address.replace(":", ""))[::-1] + bytes([2 if kind == "random" else 1])
        return struct.pack("<HHH", 0x0031, index, len(body)) + body

    @staticmethod
    def answer(msg: bytes) -> int | None:
        """dBm, 0 when the adapter couldn't say, None when this message is about something else."""
        if len(msg) < 9 or struct.unpack_from("<H", msg, 6)[0] != 0x0031:
            return None
        event, status = struct.unpack_from("<H", msg)[0], msg[8]
        if event not in (1, 2):
            return None
        rssi = struct.unpack_from("b", msg, 16)[0] if event == 1 and status == 0 and len(msg) > 16 else 127
        return 0 if rssi == 127 else rssi
