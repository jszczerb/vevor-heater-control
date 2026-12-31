#!/usr/bin/env python3
"""A pretend BlueZ with two adapters and a pretend diesel heater, for testing without hardware.

It serves org.bluez on whatever system bus DBUS_SYSTEM_BUS_ADDRESS points at, with the parts of
BlueZ the app uses, and a heater that answers the four commands the way the common board does.
A test changes this world through org.test.Fake (see Remote).
"""

import json
import os
import sys
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

DBusGMainLoop(set_as_default=True)
PROPS = "org.freedesktop.DBus.Properties"
KEY = b"password"
UUID = "0000{}-0000-1000-8000-00805f9b34fb"


class Failed(dbus.DBusException):
    _dbus_error_name = "org.bluez.Error.Failed"


class Heater:
    """Enough of a heater: it lights in steps, warms the room and cools down after switching off."""

    def __init__(self, style="AA55 encrypted", pin=1234):
        self.style, self.pin = style, pin
        self.on, self.step, self.mode, self.level, self.set_c = 0, 0, 1, 5, 20
        self.error, self.room, self.case, self.volts = 0, 12.0, 14, 12.9
        self.at = time.time()
        self.ignore_off = 0          # pretend this many OFF commands get lost
        self.log = []                # every command that arrived, as (command, argument)

    def tick(self):
        since = time.time() - self.at
        if self.on:
            self.step = 1 if since < 1 else 2 if since < 2 else 3
            self.case = 20 if self.step < 3 else 120
        elif self.step not in (0, 4):
            self.step = 4
        elif self.step == 4 and since > 2:
            self.step, self.case = 0, 30

    def command(self, data):
        d = bytes(data)
        if len(d) != 8 or d[:2] != b"\xaa\x55" or sum(d[2:7]) & 0xFF != d[7]:
            return None
        if d[2] * 100 + d[3] != self.pin:
            return None                      # the real board just stays silent
        cmd, arg = d[4], d[5] | d[6] << 8
        self.log.append((cmd, arg))
        if cmd == 3 and arg == 1 and not self.on:
            self.on, self.at = 1, time.time()
        elif cmd == 3 and arg == 0:
            if self.ignore_off > 0:
                self.ignore_off -= 1
            elif self.on:
                self.on, self.step, self.at = 0, 4, time.time()
        elif cmd == 2:
            self.mode = arg
        elif cmd == 4 and self.mode == 1:
            self.level = arg
        elif cmd == 4:
            self.set_c = arg
        return self.frame()

    def frame(self):
        self.tick()
        v = int(round(self.volts * 10))
        room = int(round(self.room * 10)) & 0xFFFF
        if "encrypted" in self.style:
            f = bytearray(48)
            f[0], f[1] = 0xAA, 0x66 if "AA66" in self.style else 0x55
            f[3], f[5], f[8], f[9], f[10] = self.on, self.step, self.mode, self.set_c, self.level
            f[35 if f[1] == 0x66 else 4] = self.error
            f[11], f[12] = v >> 8, v & 255
            f[13], f[14] = self.case >> 8, self.case & 255
            f[32], f[33] = room >> 8, room & 255
            return bytes(b ^ KEY[i % 8] for i, b in enumerate(f))
        f = bytearray(20)
        f[0], f[1] = 0xAA, 0x66 if "AA66" in self.style else 0x55
        f[3], f[4], f[5], f[8] = self.on, self.error, self.step, self.mode
        f[9] = self.level if self.mode == 1 else self.set_c
        f[10] = self.level - 1
        f[11], f[12] = v & 255, v >> 8
        f[13], f[14] = self.case & 255, self.case >> 8
        f[15] = int(round(self.room)) & 255
        return bytes(f)


class Thing(dbus.service.Object):
    """A D-Bus object with properties."""

    def __init__(self, bus, path, iface, props):
        super().__init__(bus, path)
        self.path, self.iface, self.props, self.bus = path, iface, props, bus

    @dbus.service.method(PROPS, in_signature="ss", out_signature="v")
    def Get(self, iface, name):
        if name not in self.props:
            raise dbus.DBusException("No such property", name="org.freedesktop.DBus.Error.InvalidArgs")
        return self.props[name]

    @dbus.service.method(PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        return dbus.Dictionary(self.props, signature="sv")

    @dbus.service.method(PROPS, in_signature="ssv")
    def Set(self, iface, name, value):
        self.change(**{name: value})

    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, gone):
        pass

    def change(self, **changed):
        self.props.update(changed)
        self.PropertiesChanged(self.iface, dbus.Dictionary(changed, signature="sv"), dbus.Array([], signature="s"))


class Char(Thing):
    def __init__(self, dev, path):
        super().__init__(dev.bus, path, "org.bluez.GattCharacteristic1", {
            "UUID": UUID.format("ffe1"), "Notifying": False,
            "Flags": dbus.Array(["read", "write-without-response", "write", "notify"], signature="s")})
        self.dev = dev

    @dbus.service.method("org.bluez.GattCharacteristic1")
    def StartNotify(self):
        self.change(Notifying=True)

    @dbus.service.method("org.bluez.GattCharacteristic1")
    def StopNotify(self):
        self.change(Notifying=False)

    @dbus.service.method("org.bluez.GattCharacteristic1", in_signature="aya{sv}")
    def WriteValue(self, value, options):
        if not self.dev.props["Connected"]:
            raise Failed("Not connected")
        reply = self.dev.heater.command(bytes(value)) if self.dev.heater and not self.dev.mute else None
        if reply and self.props["Notifying"]:
            GLib.timeout_add(30, lambda: self.PropertiesChanged(
                self.iface, {"Value": dbus.ByteArray(reply)}, dbus.Array([], signature="s")) and False)


class Device(Thing):
    def __init__(self, world, adapter, address, name, uuids, rssi, heater=None):
        super().__init__(world.bus, f"{adapter.path}/dev_{address.replace(':', '_')}", "org.bluez.Device1", {
            "Address": address, "Name": name, "Alias": name, "Adapter": dbus.ObjectPath(adapter.path),
            "UUIDs": dbus.Array(uuids, signature="s"), "Connected": False, "ServicesResolved": False})
        self.world, self.heater, self.rssi, self.char, self.mute = world, heater, rssi, None, False

    @dbus.service.method("org.bluez.Device1")
    def Connect(self):
        if self.world.unreachable or self.world.connected_elsewhere(self):
            raise Failed("le-connection-abort-by-local")
        self.change(Connected=True)
        if self.heater:
            self.world.export(Thing(self.bus, self.path + "/service0010", "org.bluez.GattService1", {"UUID": UUID.format("ffe0")}))
            self.char = Char(self, self.path + "/service0010/char0011")
            self.world.export(self.char)
        GLib.timeout_add(100, lambda: self.change(ServicesResolved=True) and False)

    @dbus.service.method("org.bluez.Device1")
    def Disconnect(self):
        self.drop()

    def drop(self):
        if self.props["Connected"]:
            self.change(Connected=False, ServicesResolved=False)
            for p in [p for p in self.world.things if p.startswith(self.path + "/")]:
                self.world.unexport(p)


class Adapter(Thing):
    def __init__(self, world, hci, address, **props):
        super().__init__(world.bus, f"/org/bluez/{hci}", "org.bluez.Adapter1", {
            "Address": address, "Alias": hci, "Powered": True, "Discovering": False, **props})
        self.world = world

    @dbus.service.method("org.bluez.Adapter1", in_signature="a{sv}")
    def SetDiscoveryFilter(self, f):
        pass

    @dbus.service.method("org.bluez.Adapter1")
    def StartDiscovery(self):
        if self.props["Discovering"]:
            raise dbus.DBusException("busy", name="org.bluez.Error.InProgress")
        self.change(Discovering=True)
        GLib.timeout_add(150, self.hear)

    @dbus.service.method("org.bluez.Adapter1")
    def StopDiscovery(self):
        self.change(Discovering=False)

    def hear(self):
        if not self.props["Discovering"]:
            return False
        for d in self.world.around.get(self.path, []):
            if d.path not in self.world.things:
                self.world.export(d)
            if not d.props["Connected"] and not (d.heater and (self.world.unreachable or self.world.connected_elsewhere(d))):
                d.change(RSSI=dbus.Int16(d.rssi))
        return True


class World(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(bus, "/")
        self.bus, self.things, self.around, self.unreachable = bus, {}, {}, False
        self.heater = Heater(os.environ.get("FAKE_STYLE", "AA55 encrypted"), int(os.environ.get("FAKE_PIN", "1234")))
        self.adapters = {}
        # Same order as on a box with a built-in chip and a dongle: the built-in one is hci0.
        one, two = ("hci1", "hci0") if os.environ.get("FAKE_SWAP") else ("hci0", "hci1")
        self.add_adapter(one, "02:00:00:00:00:10", -88)
        if not os.environ.get("FAKE_NO_DONGLE"):
            self.add_adapter(two, "02:00:00:00:00:21", -61)

    def add_adapter(self, hci, address, rssi):
        a = self.adapters[hci] = Adapter(self, hci, address)
        self.export(a)
        self.around[a.path] = [
            Device(self, a, "02:AA:00:00:00:01", os.environ.get("FAKE_NAME", "AirHeaterBLE"), [UUID.format("ffe0")], rssi, self.heater),
            Device(self, a, "02:AA:00:00:00:02", "Some speaker", [UUID.format("110b")], -70)]
        if os.environ.get("FAKE_TWO"):
            self.around[a.path].append(Device(self, a, "02:AA:00:00:00:03", "AirHeaterBLE", [UUID.format("ffe0")], -92, Heater()))

    def remove_adapter(self, hci):
        a = self.adapters.pop(hci)
        for d in self.around.pop(a.path, []):
            d.drop()
            if d.path in self.things:
                self.unexport(d.path)
            else:
                d.remove_from_connection()
        self.unexport(a.path)

    def connected_elsewhere(self, dev):
        return dev.heater is not None and any(
            d is not dev and d.heater is dev.heater and d.props["Connected"] for ds in self.around.values() for d in ds)

    def export(self, thing):
        self.things[thing.path] = thing
        self.InterfacesAdded(dbus.ObjectPath(thing.path), {thing.iface: dbus.Dictionary(thing.props, signature="sv")})

    def unexport(self, path):
        t = self.things.pop(path)
        self.InterfacesRemoved(dbus.ObjectPath(path), dbus.Array([t.iface], signature="s"))
        t.remove_from_connection()

    @dbus.service.method("org.freedesktop.DBus.ObjectManager", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        return dbus.Dictionary({dbus.ObjectPath(p): dbus.Dictionary({t.iface: dbus.Dictionary(t.props, signature="sv")}, signature="sa{sv}")
                                for p, t in self.things.items()}, signature="oa{sa{sv}}")

    @dbus.service.signal("org.freedesktop.DBus.ObjectManager", signature="oa{sa{sv}}")
    def InterfacesAdded(self, path, what):
        pass

    @dbus.service.signal("org.freedesktop.DBus.ObjectManager", signature="oas")
    def InterfacesRemoved(self, path, what):
        pass

    # --- what a test can do to this world ------------------------------------------------------
    def do(self, order):
        what = order.pop("do")
        if what == "heater":
            for k, v in order.items():
                setattr(self.heater, k, v)
        elif what == "unreachable":
            self.unreachable = order["yes"]
            if self.unreachable:
                for ds in self.around.values():
                    for d in ds:
                        d.drop()
        elif what == "mute":
            for ds in self.around.values():
                for d in ds:
                    d.mute = order["yes"]
        elif what == "unplug":
            self.remove_adapter(order["hci"])
        elif what == "plug":
            self.add_adapter(order["hci"], order["address"], order.get("rssi", -61))

    def state(self):
        h = self.heater
        h.tick()
        links = {p: [str(d.props["Name"]) for d in ds if d.props["Connected"]] for p, ds in self.around.items()}
        return {"on": h.on, "step": h.step, "mode": h.mode, "level": h.level, "set_c": h.set_c, "log": h.log, "links": links,
                "scanning": [a.path for a in self.adapters.values() if a.props["Discovering"]]}


class Remote(dbus.service.Object):
    """The test's handle: org.test.Fake /fake Do(json) -> json."""

    def __init__(self, bus, world):
        super().__init__(bus, "/fake")
        self.world = world

    @dbus.service.method("org.test.Fake", in_signature="s", out_signature="s")
    def Do(self, order):
        order = json.loads(order)
        if order.get("do"):
            self.world.do(order)
        return json.dumps(self.world.state())


if __name__ == "__main__":
    system = dbus.SystemBus()
    name = dbus.service.BusName("org.bluez", system)
    world = World(system)
    Remote(system, world)
    print("ready", flush=True)
    try:
        GLib.MainLoop().run()
    except KeyboardInterrupt:
        sys.exit(0)
