"""The whole program against a pretend BlueZ, two pretend adapters, a pretend heater and a pretend App Hub.

    Needs python3-dbus, python3-gi and dbus-daemon. It starts a bus of its own and never touches the computer's Bluetooth.
    Run:  bash tests/run.sh
"""

import hashlib
import hmac
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

HERE = Path(__file__).resolve().parent
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>system</type><listen>unix:path=%s</listen><policy context="default"><allow send_destination="*" eavesdrop="true"/>
<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""
A, B, PIN = "a" * 32, "b" * 32, "4321"


def fetch(url, body=None, headers=None):
    r = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None,
                               {"Content-Type": "application/json", "X-Diesel-Heater": "1", **(headers or {})})
    with OPENER.open(r, timeout=70) as a:
        return json.loads(a.read())


class Hub:
    """An App Hub's /api/houses and /api/pin."""

    def __init__(self, port, me, rows):
        outer = self
        self.rows, self.me, self.tries, self.locked = rows, me, 0, False

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def out(self, body):
                b = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                self.out({"here": outer.me, "houses": [{**r, "here": r["id"] == outer.me, "seen": 0} for r in outer.rows]})

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.tries += 1
                if outer.locked:
                    return self.out({"ok": False, "text": "Too many wrong tries. Wait 5 minutes."})
                good = self.headers.get("X-App-Hub") == "1" and q.get("pin") == PIN
                self.out({"ok": True} if good else {"ok": False, "text": "That PIN isn't right."})
        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        Thread(target=self.server.serve_forever, daemon=True).start()


class FakeBridge:
    """A Wi-Fi bridge as far as the app sees it. holds: is it connected to the heater?"""
    KEY = bytes(range(32))

    def __init__(self, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.on, self.holds, self.left, self.off, self.ops, self.address = True, True, 0, False, [], bytes(6)
        self.start, self.heater = os.urandom(8), {"on": 0, "step": 0}
        Thread(target=self.run, daemon=True).start()

    def frame(self):
        d = bytearray(48)
        d[0:2], d[3], d[5], d[8], d[10], d[12], d[33], d[44] = b"\xaa\x66", self.heater["on"], self.heater["step"], 1, 3, 128, 120, 10
        return bytes(b ^ b"password"[i % 8] for i, b in enumerate(d))

    def run(self):
        seq = 0
        while True:
            d, at = self.sock.recvfrom(2000)
            if not self.on or hmac.new(self.KEY, d[:-16], hashlib.sha256).digest()[:16] != d[-16:]:
                continue
            op, me, data, code = d[4], d[5:13], d[31:-16], 0
            if d[13:21] != self.start:
                code = 1
            elif op != 1:
                self.ops.append((op, data))
                if op == 7:
                    self.address = data[:6]
                if op == 2:
                    self.heater, self.left = {"on": 1, "step": 3}, int.from_bytes(data, "little")
                if op == 3:
                    self.heater, self.left = {"on": 0, "step": 0}, 0
                if op == 6:
                    self.left = int.from_bytes(data, "little")
            seq += 1
            f = self.frame() if self.holds else b""
            s = struct.pack("<4b4x", 1, 1, 0, -50) + struct.pack("<IBbBBBI", 60, 3 if self.holds else 1, -50, (self.left > 0) << 1, 0, 0, self.left) + self.address
            s += struct.pack("<IIB", seq, 5, len(f)) + f + bytes(7)
            a = b"DHR1" + bytes([op]) + me + self.start + bytes([code]) + struct.pack("<H", 0 if code else len(s)) + (b"" if code else s)
            self.sock.sendto(a + hmac.new(self.KEY, a, hashlib.sha256).digest()[:16], at)


class World:
    """One box (or two, for the second house), its Bluetooth and its hub."""
    n = 0

    def __init__(self, houses=1, bridge=False, **fake):
        World.n += 1
        self.dir = Path(tempfile.mkdtemp())
        self.sys = self.dir / "sys"
        for hci, v, p, maker, product, removable in (("hci0", "0bda", "c821", "Realtek", "Bluetooth Radio", "removable"),   # what a real mini PC says about its built-in one
                                                     ("hci1", "2357", "0604", "", "TP-Link UB500 Adapter", "removable")):
            self.usb(hci, v, p, maker, product, removable)
        sock = self.dir / "bus"
        (self.dir / "bus.conf").write_text(CONF % sock)
        self.env = {**os.environ, "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={sock}", "HEATER_SYS": str(self.sys), "PYTHONDONTWRITEBYTECODE": "1"}
        self.procs = [subprocess.Popen(["dbus-daemon", f"--config-file={self.dir}/bus.conf", "--nofork"], stderr=subprocess.DEVNULL)]
        while not sock.exists():
            time.sleep(0.05)
        self.bluez = None
        self.fake_env = {f"FAKE_{k.upper()}": str(v) for k, v in {"name": "BYD-1A2B3C", **fake}.items()}
        self.start_bluez()
        self.bridge = None
        p = int(os.environ.get("TEST_PORTS", 21000)) + World.n * 10
        self.port, self.port2, self.state = p, p + 1, self.dir / "state"
        rows = [{"id": A, "name": "Hill", "online": True, "address": "127.0.0.1", "apps": {"diesel-heater": p}}]
        if houses == 2:
            rows.append({"id": B, "name": "Lake", "online": True, "address": "127.0.0.1", "apps": {"diesel-heater": p + 1}})
        self.hub = Hub(p + 2, A, rows)
        if bridge:
            self.bridge = FakeBridge(p + 4)
            self.state.mkdir()
            (self.state / "bridge.json").write_text(json.dumps({"id": "LAB1", "key": FakeBridge.KEY.hex(), "new": True}))
            (self.state / "settings.json").write_text(json.dumps({"heater": {"address": "02:AA:00:00:00:01", "name": "BYD-1A2B3C", "known": True}}))
            self.env.update(HEATER_BRIDGE_AT=f"127.0.0.1:{p + 4}", HEATER_GONE="3")
        self.app = None
        self.start_app()
        if houses == 2:
            self.hub2 = Hub(p + 3, B, rows)
            # the second box has no Bluetooth at all
            env = {**self.env, "DBUS_SYSTEM_BUS_ADDRESS": self.second_bus(), "STATE_DIRECTORY": str(self.dir / "state2"), "HEATER_PORT": str(p + 1), "HEATER_HUB": f"http://127.0.0.1:{p + 3}"}
            self.procs.append(subprocess.Popen([sys.executable, str(HERE.parent / "run.py"), "run"], env=env, stderr=open(self.dir / "app2.log", "w")))
            self.until(lambda: self.get(p + 1)["house_name"] == "Lake")

    def second_bus(self):
        (self.dir / "bus2.conf").write_text(CONF % (self.dir / "bus2"))
        self.procs.append(subprocess.Popen(["dbus-daemon", f"--config-file={self.dir}/bus2.conf", "--nofork"], stderr=subprocess.DEVNULL))
        while not (self.dir / "bus2").exists():
            time.sleep(0.05)
        return f"unix:path={self.dir}/bus2"

    def usb(self, hci, v, p, maker, product, removable):
        d = self.dir / "usb" / hci
        (d / "if").mkdir(parents=True, exist_ok=True)
        for name, text in (("idVendor", v), ("idProduct", p), ("manufacturer", maker), ("product", product), ("removable", removable)):
            (d / name).write_text(text + "\n")
        (self.sys / hci).mkdir(parents=True, exist_ok=True)
        link = self.sys / hci / "device"
        if link.is_symlink():
            link.unlink()
        link.symlink_to(d / "if")

    def start_bluez(self):
        self.bluez = subprocess.Popen([sys.executable, str(HERE / "fake_bluez.py")], env={**self.env, **self.fake_env}, stdout=subprocess.PIPE, text=True)
        assert self.bluez.stdout.readline().strip() == "ready"

    def start_app(self):
        env = {**self.env, "STATE_DIRECTORY": str(self.state), "HEATER_PORT": str(self.port), "HEATER_HUB": f"http://127.0.0.1:{self.port + 2}"}
        self.app = subprocess.Popen([sys.executable, str(HERE.parent / "run.py"), "run"], env=env, stderr=open(self.dir / "app.log", "a"))
        self.until(lambda: self.get()["hub"])

    def fake(self, **order):
        import dbus
        if not hasattr(self, "bus"):
            self.bus = dbus.bus.BusConnection(self.env["DBUS_SYSTEM_BUS_ADDRESS"])
        return json.loads(dbus.Interface(self.bus.get_object("org.bluez", "/fake"), "org.test.Fake").Do(json.dumps(order)))

    def get(self, port=0, path="/api/status", **headers):
        return fetch(f"http://127.0.0.1:{port or self.port}{path}", headers=headers)

    def h(self):
        return self.get()["heater"]

    def do(self, what, port=0, pin=PIN, headers=None, **more):
        return fetch(f"http://127.0.0.1:{port or self.port}/api/do", {"do": what, "pin": pin, **more}, headers)

    def until(self, test, timeout=25, why=""):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if test():
                    return
            except (OSError, KeyError, TypeError):
                pass
            time.sleep(0.15)
        raise AssertionError(f"never happened: {why}\n{(self.dir / 'app.log').read_text()[-3000:]}")

    def set_up(self):
        self.do("look")
        self.until(lambda: any(x["likely"] for x in self.h()["nearby"]), why="heater found")
        assert self.do("take", id=next(x for x in self.h()["nearby"] if x["likely"])["id"])["ok"]
        self.until(lambda: self.h()["fresh"], why="first reading")
        return self

    def close(self):
        for p in [self.app, self.bluez, *self.procs]:
            if p and p.poll() is None:
                p.kill()
                p.wait()


class Case(unittest.TestCase):
    def world(self, **k):
        w = World(**k)
        self.addCleanup(w.close)
        return w


class Adapters(Case):
    def test_the_plugged_in_adapter_is_used_and_nothing_is_touched_before_a_heater_is_chosen(self):
        w = self.world()
        w.until(lambda: "TP-Link UB500" in w.h()["bluetooth"]["adapter"])
        time.sleep(1)
        self.assertEqual(w.fake()["scanning"], [])
        self.assertEqual(w.fake()["log"], [])
        w.do("look")
        w.until(lambda: w.h()["nearby"])
        self.assertEqual(w.fake()["scanning"], ["/org/bluez/hci1"])
        first = w.h()["nearby"][0]
        self.assertEqual((first["name"], first["likely"], first["signal"]), ("BYD-1A2B3C", True, -61))
        self.assertEqual(w.fake()["log"], [], "listening sends nothing")
        w.set_up()
        self.assertEqual(w.fake()["links"], {"/org/bluez/hci0": [], "/org/bluez/hci1": ["BYD-1A2B3C"]})
        self.assertEqual({c for c, _ in w.fake()["log"]}, {1}, "only reads so far")
        self.assertEqual(w.fake()["scanning"], [], "no listening once connected")

    def test_numbers_swapped_at_a_restart(self):
        w = self.world()
        w.set_up()
        w.app.terminate(), w.app.wait(10), w.bluez.kill(), w.bluez.wait()
        self.assertEqual(w.app.returncode, 0)
        # hci0 is now the dongle and hci1 the built-in one; the pretend BlueZ gives each its own address back
        w.usb("hci0", "2357", "0604", "", "TP-Link UB500 Adapter", "removable")
        w.usb("hci1", "0bda", "c821", "Realtek", "Bluetooth Radio", "fixed")
        w.fake_env["FAKE_SWAP"] = "1"
        w.start_bluez()
        w.start_app()
        w.until(lambda: w.h()["fresh"])
        self.assertIn("TP-Link", w.h()["bluetooth"]["adapter"])
        self.assertEqual(w.fake()["links"]["/org/bluez/hci0"], ["BYD-1A2B3C"])

    def test_pulled_out_says_so_and_does_not_fall_back(self):
        w = self.world().set_up()
        w.fake(do="unplug", hci="hci1")
        w.until(lambda: w.h()["stage"] == "no_adapter")
        self.assertIn("TP-Link UB500 (plugged in) isn't plugged in", w.h()["bluetooth"]["problem"])
        time.sleep(3)
        self.assertEqual(w.fake()["links"], {"/org/bluez/hci0": []})
        self.assertEqual(w.get(path="/health")["level"], "warn")
        # the person can pick the built-in one
        built_in = w.h()["bluetooth"]["choices"][0]
        self.assertFalse(w.do("adapter", id=built_in["id"], pin="0000")["ok"])
        self.assertTrue(w.do("adapter", id=built_in["id"])["ok"])
        w.until(lambda: w.h()["fresh"] and w.h()["connected"])
        self.assertIn("built in", w.h()["bluetooth"]["adapter"])
        # and stays on it when the dongle comes back, because that was their choice
        w.fake(do="plug", hci="hci1", address="02:00:00:00:00:21")
        time.sleep(3)
        self.assertIn("built in", w.h()["bluetooth"]["adapter"])
        self.assertTrue(w.do("adapter", id="")["ok"])
        w.until(lambda: "TP-Link" in w.h()["bluetooth"]["adapter"] and w.h()["connected"])

    def test_a_dongle_added_later_takes_over(self):
        w = self.world(no_dongle=1).set_up()
        self.assertIn("built in", w.h()["bluetooth"]["adapter"])
        w.fake(do="plug", hci="hci1", address="02:00:00:00:00:21")
        w.until(lambda: "TP-Link" in w.h()["bluetooth"]["adapter"] and w.h()["connected"])
        self.assertEqual(w.fake()["links"]["/org/bluez/hci0"], [])

    def test_bluetooth_service_restarted(self):
        w = self.world().set_up()
        w.bluez.kill(), w.bluez.wait()
        w.until(lambda: w.h()["stage"] == "no_bluetooth")
        w.__dict__.pop("bus", None)
        w.start_bluez()
        w.until(lambda: w.h()["connected"] and w.h()["fresh"])


class GoneInATimedRun(Case):
    def test_another_adapter_steps_in_until_the_heater_is_off(self):
        w = self.world().set_up()
        self.assertTrue(w.do("on", checked=True, minutes=60)["ok"])
        w.fake(do="unplug", hci="hci1")
        w.until(lambda: "built in" in w.h()["bluetooth"]["adapter"] and w.h()["fresh"] and w.h()["connected"], 60)
        self.assertIn("isn't plugged in", w.h()["bluetooth"]["problem"])
        self.assertTrue(any("gone during a timed run" in e["text"] for e in w.h()["events"]))
        self.assertEqual(w.fake()["log"].count([3, 1]), 1, "changing over never starts it")
        self.assertTrue(w.do("off")["ok"])
        self.assertEqual(w.fake()["on"], 0)
        w.until(lambda: not w.h()["run"] and w.h()["stage"] == "no_adapter", 40)      # then it's back to: say so, and don't fall back

    def test_time_runs_out_with_the_adapter_gone(self):
        w = self.world().set_up()
        self.assertTrue(w.do("on", checked=True, minutes=60)["ok"])
        w.app.kill()
        w.app.wait()
        run = json.loads((w.state / "run.json").read_text())
        (w.state / "run.json").write_text(json.dumps({**run, "ends": time.time() + 8}))
        w.fake(do="unplug", hci="hci1")
        w.start_app()
        w.until(lambda: w.fake()["on"] == 0, 70)

    def test_the_person_can_pick_another_one_when_nothing_answers(self):
        w = self.world(bridge=True)
        w.until(lambda: w.h()["fresh"])
        self.assertTrue(w.do("on", checked=True, minutes=60)["ok"])
        built_in = next(c for c in w.h()["bluetooth"]["choices"] if "built in" in c["name"])
        self.assertFalse(w.do("adapter", id=built_in["id"])["ok"], "not while it's connected and timed")
        w.fake(do="heater", on=1, step=3)
        w.fake(do="unreachable", yes=True)
        w.bridge.on = False
        w.until(lambda: not w.h()["connected"], 30)
        self.assertTrue(w.do("adapter", id=built_in["id"])["ok"])
        w.fake(do="unreachable", yes=False)
        w.until(lambda: "built in" in w.h()["bluetooth"]["adapter"] and w.h()["connected"], 40)
        self.assertTrue(w.do("off")["ok"])
        self.assertEqual(w.fake()["on"], 0)


class Driving(Case):
    def test_every_format(self):
        for style in ("AA55", "AA66", "AA55 encrypted", "AA66 encrypted"):
            with self.subTest(style):
                w = self.world(style=style).set_up()
                self.assertEqual(w.do("target", kind="level", value=8)["ok"], True)
                self.assertEqual((w.fake()["mode"], w.fake()["level"]), (1, 8))
                self.assertTrue(w.do("target", kind="temperature", value=21.1)["ok"])
                self.assertEqual((w.fake()["mode"], w.fake()["set_c"]), (2, 21))
                got = w.do("on", checked=True)
                self.assertTrue(got["ok"], got)
                w.until(lambda: w.h()["reading"]["step"] == 3)
                got = w.do("off")
                self.assertTrue(got["ok"], got)
                self.assertEqual(w.fake()["on"], 0)
                self.assertLessEqual({c for c, _ in w.fake()["log"]}, {1, 2, 3, 4})

    def test_start_needs_pin_question_and_a_live_reading(self):
        w = self.world().set_up()
        self.assertIn("PIN", w.do("on", pin="1111", checked=True)["text"])
        self.assertIn("question", w.do("on")["text"])
        w.fake(do="mute", yes=True)
        self.assertIn("nothing was sent", w.do("on", checked=True)["text"])
        w.fake(do="unreachable", yes=True)
        w.until(lambda: not w.h()["connected"])
        self.assertIn("isn't connected", w.do("on", checked=True)["text"])
        self.assertNotIn([3, 1], w.fake()["log"])
        r = urllib.request.Request(f"http://127.0.0.1:{w.port}/api/do", b'{"do":"off"}', {"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError):
            OPENER.open(r)

    def test_from_away(self):
        w = self.world().set_up()
        far = {"X-Forwarded-For": "100.99.1.2"}
        self.assertTrue(w.get(**far)["away"])
        self.assertIn("time to run", w.do("on", checked=True, headers=far)["text"])
        self.assertIn("one of the times", w.do("on", checked=True, minutes=5000, headers=far)["text"])
        w.fake(do="heater", error=9)
        w.until(lambda: w.h()["reading"]["fault"] == 9)
        self.assertIn("overheated", w.do("on", checked=True, minutes=60, headers=far)["text"])
        self.assertEqual(w.get(path="/health")["level"], "bad")
        w.fake(do="heater", error=0, volts=11.8)
        w.until(lambda: w.h()["reading"]["fault"] == 0)
        self.assertIn("too low to start", w.do("on", checked=True, minutes=60, headers=far)["text"])
        self.assertIn("battery is low", w.get(path="/health")["text"])
        w.fake(do="heater", volts=12.9)
        w.until(lambda: w.h()["reading"]["volts"] == 12.9)
        self.assertNotIn([3, 1], w.fake()["log"])
        self.assertTrue(w.do("on", checked=True, minutes=60, headers=far)["ok"])
        h = w.h()
        self.assertTrue(h["last_start"]["away"])
        self.assertAlmostEqual(h["run"]["ends"] - time.time(), 3600, delta=15)
        self.assertIn("keeps a time limit", w.do("limit", minutes=0)["text"])
        self.assertTrue(w.do("limit", minutes=30)["ok"])
        self.assertIn("time limit", w.do("lend", yes=True)["text"])
        self.assertTrue(w.do("off", headers=far)["ok"])
        self.assertIsNone(w.h()["run"])

    def test_off_at_home_needs_no_pin_and_no_hub(self):
        w = self.world().set_up()
        off = lambda **k: fetch(f"http://127.0.0.1:{w.port}/api/do", {"do": "off", **k.pop("more", {})}, k)

        def start():
            w.fake(do="heater", step=0)                                    # skips the cooling down
            w.until(lambda: w.h()["reading"]["step"] == 0)
            self.assertTrue(w.do("on", checked=True)["ok"])
            self.assertEqual(w.fake()["on"], 1)
        start()
        self.assertFalse(w.get()["off_needs_pin"])
        self.assertTrue(off()["ok"])                                       # no PIN at all
        self.assertEqual(w.fake()["on"], 0)
        start()
        tries, w.hub.locked = w.hub.tries, True                            # locked out after wrong tries
        self.assertIn("Too many", w.do("target", kind="level", value=3)["text"])
        away = [{"X-Forwarded-For": "100.99.1.2"}, {"Tailscale-User-Login": "x"}, {"Host": "evil.example.com"}]
        for h in away:                                                     # from away, and from a website's own name
            self.assertTrue(w.get(**h)["off_needs_pin"], h)
            self.assertTrue(off(**h)["pin"], h)
        self.assertTrue(off(more={"from_house": "Lake"})["pin"], "passed on by another house's box")
        self.assertEqual(w.fake()["on"], 1)
        self.assertTrue(off(more={"pin": "0000"})["ok"])
        w.hub.locked = False
        for h in away:
            start()
            self.assertTrue(w.do("off", headers=h)["ok"], h)               # and with the PIN it works from there
        start()
        w.hub.server.shutdown(), w.hub.server.server_close()               # no hub, and the app has started again since
        w.app.kill(), w.app.wait()
        env = {**w.env, "STATE_DIRECTORY": str(w.state), "HEATER_PORT": str(w.port), "HEATER_HUB": f"http://127.0.0.1:{w.port + 2}"}
        w.app = subprocess.Popen([sys.executable, str(HERE.parent / "run.py"), "run"], env=env, stderr=open(w.dir / "app.log", "a"))
        w.until(lambda: w.h()["fresh"], 60)
        self.assertFalse(w.get()["hub"])
        for what in ("on", "limit", "target"):
            self.assertIn("isn't answering", w.do(what, checked=True, minutes=30, value=3, kind="level")["text"])
        self.assertIn("isn't answering", w.do("off", headers=away[0])["text"])
        self.assertEqual(w.fake()["on"], 1)
        self.assertTrue(off(more={"house": A})["ok"], "the box still knows its own house")
        self.assertEqual(w.fake()["on"], 0)

    def test_busy_for_the_hub(self):
        """The App Hub leaves the app alone while it says why it's a bad moment."""
        w = self.world()
        busy = lambda: w.get(path="/health").get("busy", "")
        w.until(lambda: "TP-Link" in w.h()["bluetooth"]["adapter"])
        self.assertEqual(busy(), "", "no heater chosen, nothing to wait for")
        w.set_up()
        self.assertNotIn("busy", w.get(path="/health"))
        self.assertTrue(w.do("on", checked=True, minutes=60)["ok"])
        self.assertIn("is running", busy())
        w.app.kill(), w.app.wait()
        w.start_app()                            # also right after a restart, before and after the first reading
        self.assertTrue(busy())
        w.until(lambda: "is running" in busy())
        w.fake(do="unreachable", yes=True)
        w.until(lambda: not w.h()["connected"])
        self.assertIn("is running", busy())
        w.fake(do="unreachable", yes=False)
        w.until(lambda: w.h()["fresh"] and w.h()["connected"], 60)
        self.assertTrue(w.do("off")["ok"])
        w.fake(do="heater", step=4)
        w.until(lambda: "cooling down" in busy())
        w.fake(do="heater", step=0)
        w.until(lambda: not busy())

    def test_off_when_time_is_up(self):
        w = self.world().set_up()
        self.assertTrue(w.do("on", checked=True, minutes=30)["ok"])
        w.app.kill(), w.app.wait()               # the program dies, and starts again after the time was up
        run = json.loads((w.state / "run.json").read_text())
        run["ends"] = time.time() + 1
        (w.state / "run.json").write_text(json.dumps(run))
        w.fake(do="heater", ignore_off=4)        # and the first orders get lost
        w.start_app()
        w.until(lambda: any("doesn't confirm" in e["text"] for e in w.h()["events"]), 60)
        self.assertEqual(w.get(path="/health")["level"], "bad")
        w.until(lambda: w.fake()["on"] == 0, 60)
        w.until(lambda: w.h()["run"] is None)
        self.assertIn("Time was up", w.h()["events"][0]["text"])

    def test_off_pressed_while_disconnected_is_remembered(self):
        w = self.world().set_up()
        self.assertTrue(w.do("on", checked=True)["ok"])
        w.fake(do="unreachable", yes=True)
        w.until(lambda: not w.h()["connected"])
        got = w.do("off")
        self.assertFalse(got["ok"])
        self.assertIn("as soon as it can reach it", got["text"])
        self.assertTrue(w.h()["run"]["stop"])
        w.fake(do="unreachable", yes=False)
        w.until(lambda: w.fake()["on"] == 0, 60)
        w.until(lambda: w.h()["run"] is None)

    def test_switched_off_by_hand_clears_the_time(self):
        w = self.world().set_up()
        self.assertTrue(w.do("on", checked=True, minutes=30)["ok"])
        w.app.terminate(), w.app.wait(10)
        run = json.loads((w.state / "run.json").read_text())
        run["at"] -= 60
        (w.state / "run.json").write_text(json.dumps(run))
        w.start_app()
        w.until(lambda: w.h()["connected"])
        self.assertIsNotNone(w.h()["run"])
        w.fake(do="heater", on=0)
        w.until(lambda: w.h()["run"] is None, 40)

    def test_the_battery_sags_while_it_lights(self):
        w = self.world(style="AA66 encrypted").set_up()
        self.assertTrue(w.do("on", checked=True)["ok"])
        w.until(lambda: w.h()["reading"]["step"] == 3)
        w.fake(do="heater", volts=11.1)
        w.until(lambda: w.h()["reading"]["supply"][0] == "warn")
        w.fake(do="heater", volts=10.4)
        w.until(lambda: w.h()["reading"]["supply"][0] == "bad")
        time.sleep(5)
        self.assertEqual(sum("down to 10.4 V" in e["text"] for e in w.h()["events"]), 1, "said once")
        self.assertEqual(w.fake()["on"], 1, "only a person or a time limit switches it off")

    def test_wrong_heater_pin(self):
        w = self.world(pin=5555)
        w.do("look")
        w.until(lambda: w.h()["nearby"])
        w.do("take", id=w.h()["nearby"][0]["id"])
        w.until(lambda: "PIN right" in w.h()["note"], 40)
        self.assertFalse(w.do("on", checked=True)["ok"])
        self.assertFalse(w.do("heater_pin", value="55")["ok"])
        self.assertTrue(w.do("heater_pin", value="5555")["ok"])
        w.until(lambda: w.h()["fresh"])

    def test_lend_to_a_phone(self):
        w = self.world().set_up()
        self.assertTrue(w.do("lend", yes=True)["ok"])
        w.until(lambda: w.h()["stage"] == "lent" and w.fake()["links"]["/org/bluez/hci1"] == [])
        self.assertTrue(w.do("lend", yes=False)["ok"])
        w.until(lambda: w.h()["connected"])

    def test_two_heaters_are_both_offered(self):
        w = self.world(two=1)
        w.do("look")
        w.until(lambda: sum(x["likely"] for x in w.h()["nearby"]) == 2)
        self.assertFalse(w.h()["has_heater"], "never picks by itself")


class WithBridge(Case):
    def test_own_bluetooth_when_the_bridge_is_gone(self):
        w = self.world(bridge=True)
        b = w.bridge
        w.until(lambda: "Wi-Fi bridge" in w.h()["bluetooth"]["adapter"])
        w.until(lambda: b.address.hex() == "02aa00000001")
        w.fake(do="unreachable", yes=True)                    # it's connected to the bridge, so nobody else sees it
        w.until(lambda: w.h()["fresh"])
        self.assertEqual((w.h()["way"], w.h()["spare"]), ("bridge", False))
        self.assertTrue(w.do("on", checked=True, minutes=60)["ok"])
        self.assertEqual(b.left, 3600)
        # its power goes: the heater burns on, and is free for this box
        w.fake(do="heater", on=1, step=3)
        w.fake(do="unreachable", yes=False)
        b.on = False
        w.until(lambda: w.h()["way"] == "bluetooth" and w.h()["connected"], 60)
        h = w.h()
        self.assertTrue(h["spare"] and "TP-Link" in h["bluetooth"]["adapter"])
        self.assertAlmostEqual(h["run"]["ends"] - time.time(), 3600, delta=60)
        self.assertNotIn([3, 1], w.fake()["log"], "a start is never sent again on the other way")
        self.assertTrue(w.do("limit", minutes=30)["ok"])
        # it's back, looking for the heater while this box still has it
        b.holds, b.on, b.heater = False, True, {"on": 1, "step": 3}
        w.until(lambda: w.h()["way"] == "bridge", 60)
        w.until(lambda: not any(w.fake()["links"].values()), 15)
        b.holds = True
        w.fake(do="unreachable", yes=True)
        w.until(lambda: w.h()["fresh"] and w.h()["connected"], 40)
        self.assertFalse(w.h()["spare"])
        w.until(lambda: abs(b.left - 1800) < 60, 20)
        self.assertEqual([op for op, _ in b.ops].count(2), 1)
        self.assertTrue(w.do("off")["ok"])
        self.assertEqual(b.heater["on"], 0)

    def test_the_phone_page_may_ask_and_other_websites_may_not(self):
        w = self.world()
        def ask(method, path, origin, body=None):
            r = urllib.request.Request(f"http://127.0.0.1:{w.port}{path}", body, {"Origin": origin, "X-Diesel-Heater": "1", "Content-Type": "application/json"}, method=method)
            try:
                a = OPENER.open(r, timeout=60)
            except urllib.error.HTTPError as e:
                a = e
            return a.status, a.headers.get("Access-Control-Allow-Origin"), a.read()
        page = "https://jszczerb.github.io"
        self.assertEqual(ask("OPTIONS", "/api/do", page)[:2], (204, page))
        for bad in ("https://example.org", "null", "http://jszczerb.github.io", page + ".example.org"):
            self.assertEqual(ask("OPTIONS", "/api/do", bad)[:2], (403, None))
            self.assertIsNone(ask("GET", "/api/status", bad)[1])
        code, to, got = ask("GET", "/api/status", page)
        self.assertEqual((code, to), (200, page))
        self.assertEqual(json.loads(got)["phone_page"], page + "/vevor-heater-control/")
        self.assertIsNone(ask("GET", "/", page)[1])
        for order in ("on", "target", "limit", "take", "forget", "adapter", "lend", "heater_pin", "bridge_update"):
            got = json.loads(ask("POST", "/api/do", page, json.dumps({"do": order, "checked": True, "minutes": 60, "kind": "level", "value": 3}).encode())[2])
            self.assertTrue(got.get("pin"), f"{order} from the phone page needs the PIN too")
        self.assertNotIn("pin", json.loads(ask("POST", "/api/do", page, b'{"do":"off"}')[2]), "Off is the exception, at home only")
        for far in ({"Host": "evil.example.com"}, {"Host": socket.gethostname().split(".")[0] + ".evil.example"}, {"X-Forwarded-For": "100.99.1.2"}):
            r = urllib.request.Request(f"http://127.0.0.1:{w.port}/api/do", b'{"do":"off"}', {"Origin": page, "X-Diesel-Heater": "1", "Content-Type": "application/json", **far})
            self.assertTrue(json.loads(OPENER.open(r, timeout=60).read()).get("pin"), far)

    def test_off_reaches_it_the_other_way(self):
        w = self.world(bridge=True)
        w.until(lambda: w.h()["fresh"])
        self.assertTrue(w.do("on", checked=True)["ok"])
        w.fake(do="heater", on=1, step=3)
        w.bridge.on = False
        self.assertFalse(w.do("off")["ok"])
        self.assertEqual(w.fake()["on"], 1)
        w.until(lambda: w.fake()["on"] == 0, 60)
        w.until(lambda: w.h()["run"] is None, 20)


class TwoHouses(Case):
    def test_look_start_and_stop_from_the_other_house(self):
        w = self.world(houses=2).set_up()
        far = w.port2
        w.until(lambda: w.get(far, f"/api/status?house={A}")["heater"]["connected"], 45)
        got = w.get(far, f"/api/status?house={A}")
        self.assertEqual((got["house_name"], got["away"], got["heater"]["connected"]), ("Hill", True, True))
        self.assertFalse(w.get(far)["heater"]["has_heater"])
        self.assertIn("PIN", w.do("on", far, pin="9999", house=A, checked=True, minutes=60)["text"])
        self.assertEqual(w.hub2.tries, 0, "the PIN is checked where the heater is")
        self.assertIn("time to run", w.do("on", far, house=A, checked=True)["text"])
        self.assertTrue(w.do("on", far, house=A, checked=True, minutes=60)["ok"])
        self.assertEqual(w.h()["last_start"]["from"], "Lake")
        w.fake(do="unreachable", yes=True)
        self.assertTrue(w.get(far, f"/api/status?house={A}")["off_needs_pin"])
        self.assertTrue(w.do("off", far, house=A, pin="")["pin"], "Off from another house keeps the PIN")
        self.assertFalse(w.do("off", far, house=A)["ok"])
        w.fake(do="unreachable", yes=False)
        w.until(lambda: w.fake()["on"] == 0, 60)
        w.app.kill()
        w.until(lambda: not w.get(far, f"/api/status?house={A}")["live"], 40)
        self.assertIsNotNone(w.get(far, f"/api/status?house={A}")["heater"]["reading"])
        self.assertFalse(w.do("on", far, house=A, checked=True, minutes=60)["ok"])


if __name__ == "__main__":
    unittest.main()
