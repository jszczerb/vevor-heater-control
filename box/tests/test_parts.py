"""The heater's language, choosing an adapter, and the odd bits that don't need the whole program."""

import ipaddress
import json
import re
import socket
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dieselheater import bluez, bridge, protocol as p, web  # noqa: E402
from dieselheater.heater import Heater  # noqa: E402
from dieselheater.web import from_away, own_name  # noqa: E402

DONGLE = {"address": "D1", "usb": "2357:0604", "external": True, "product": "TP-Link UB500", "hci": "hci1", "path": "/1"}
CARD = {"address": "C1", "usb": "0bda:c821", "external": False, "product": "Realtek Bluetooth Radio", "hci": "hci0", "path": "/0"}


class Language(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(p.status(1234).hex(), "aa550c220100002f")
        self.assertEqual(p.power(True, 1234).hex(), "aa550c2203010032")
        self.assertEqual(p.power(False, 1234).hex(), "aa550c2203000031")
        self.assertEqual(p.level(99, 1234)[5], 10)
        self.assertEqual(p.level(9, 1234, 5)[5], 5)
        self.assertEqual(p.temperature(20, 0, fahrenheit=True)[5], 68)
        self.assertEqual(p.temperature(80, 0)[5], 36)

    def test_nothing_else_can_be_sent(self):
        for cmd in (0, *range(5, 256)):
            with self.assertRaises(ValueError):
                p.command(cmd, 0, 1234)
        with self.assertRaises(ValueError):
            p.mode(3, 1234)

    def test_broken_messages(self):
        for raw in (b"", b"\xaa", b"\xaa\x55\x00", bytes(48), b"\xab\xba" + bytes(20), b"\xff" * 48, b"\xff" * 20):
            self.assertIsNone(p.parse(raw))

    def test_faults_differ_by_format(self):
        self.assertIn("out of fuel", p.fault_text({"format": "AA55", "fault": 2}))
        self.assertIn("out of fuel", p.fault_text({"format": "AA66 scrambled", "fault": 8}))
        self.assertEqual(p.fault_text({"format": "AA66", "fault": 77}), "fault code 77")
        self.assertEqual(p.fault_text({"format": "AA55", "fault": 0}), "")

    def test_supply(self):
        for step, volts, level in ((0, 12.9, ""), (0, 12.0, "warn"), (2, 11.3, ""), (2, 10.0, "warn"), (2, 9.9, "bad"), (3, 11.9, ""), (3, 11.1, "warn"),
                                   (3, 10.5, "bad"), (4, 10.5, "bad"), (0, 24.1, "warn"), (3, 25.0, "")):
            self.assertEqual(p.supply({"volts": volts, "step": step, "on": step in (1, 2, 3)})[0], level, (step, volts))

    def test_names(self):
        self.assertTrue(p.looks_like_heater("BYD-A1B2C3", []))
        self.assertTrue(p.looks_like_heater("", [p.SERVICE]))
        self.assertFalse(p.looks_like_heater("Some speaker", ["0000febe-0000-1000-8000-00805f9b34fb"]))
        self.assertEqual(p.family(["0000a201-0000-1000-8000-00805f9b34fb"]), "Tuya")


class Choosing(unittest.TestCase):
    def pick(self, adapters, want=None):
        a, problem = bluez.choose(adapters, want or {})
        return a and a["address"], problem

    def test_first_time(self):
        self.assertEqual(self.pick([CARD, DONGLE])[0], "D1")
        self.assertEqual(self.pick([CARD])[0], "C1")
        self.assertIsNone(self.pick([])[0])

    def test_kept(self):
        auto = {"auto": True, "address": "D1", "usb": "2357:0604", "external": True, "name": "TP-Link UB500 (plugged in)"}
        self.assertEqual(self.pick([CARD, DONGLE], auto)[0], "D1")
        self.assertEqual(self.pick([CARD], auto), (None, "TP-Link UB500 (plugged in) isn't plugged in, or Ubuntu doesn't see it."))
        self.assertEqual(self.pick([CARD, {**DONGLE, "address": "D2"}], auto)[0], "D2", "the same model, replaced")
        mine = {"auto": False, "address": "C1", "usb": "0bda:c821", "external": False, "name": "x"}
        self.assertEqual(self.pick([CARD, DONGLE], mine)[0], "C1")
        self.assertIsNone(self.pick([DONGLE], mine)[0])
        was_built_in = {"auto": True, "address": "C1", "usb": "0bda:c821", "external": False, "name": "x"}
        self.assertEqual(self.pick([CARD, DONGLE], was_built_in)[0], "D1", "a dongle added later")

    def test_built_in_ones_that_call_themselves_removable(self):
        for ids, word, is_it in (("0bda:c821", "removable", False), ("0bda:8771", "unknown", True), ("8087:0a2a", "removable", False), ("2357:0604", "fixed", True),
                                 ("0e8d:7961", "removable", False), ("ffff:0001", "removable", True), ("ffff:0001", "fixed", False), ("ffff:0001", "unknown", None),
                                 ("0bda:a728", "removable", True)):
            self.assertIs(bluez.plugged_in(ids, word), is_it, (ids, word))

    def test_after_version_1_0_0_took_the_built_in_one_for_a_dongle(self):
        wrong = {"auto": True, "address": "C1", "usb": "0bda:c821", "external": True, "name": "Realtek Bluetooth Radio (plugged in)"}
        self.assertEqual(self.pick([CARD, DONGLE], wrong)[0], "D1")
        self.assertEqual(self.pick([DONGLE], wrong)[0], "D1")


class Signal(unittest.TestCase):
    def test_question_and_answer(self):
        q = bluez.SignalMeter.question(1, "01:02:03:04:05:06", "public")
        self.assertEqual(q.hex(), "310001000700" + "060504030201" + "01")
        head = struct.pack("<HHHHB", 1, 1, 13, 0x0031, 0)
        self.assertEqual(bluez.SignalMeter.answer(head + bytes(7) + struct.pack("bbb", -71, 4, 8)), -71)
        self.assertEqual(bluez.SignalMeter.answer(head + bytes(7) + struct.pack("bbb", 127, 4, 8)), 0)
        self.assertEqual(bluez.SignalMeter.answer(struct.pack("<HHHHB", 2, 1, 3, 0x0031, 2)), 0)
        self.assertIsNone(bluez.SignalMeter.answer(struct.pack("<HHHHB", 0x12, 1, 3, 0x0005, 2)))


class Away(unittest.TestCase):
    def test_who_may_be_somewhere_else(self):
        home = [ipaddress.IPv4Interface("192.168.1.5/24"), ipaddress.IPv4Interface("10.20.0.5/22")]
        with mock.patch.object(web, "networks", lambda: home):
            for ip, away in (("192.168.1.20", False), ("127.0.0.1", False), ("10.20.3.9", False), ("::1", False), ("::ffff:192.168.1.9", False),
                             ("192.168.2.20", True), ("10.1.2.3", True), ("172.17.0.2", True), ("169.254.3.4", True), ("fe80::1%eth0", True),      # private, but not a network this box is on
                             ("100.101.2.3", True), ("fd7a:115c:a1e0::5", True), ("8.8.8.8", True), ("nonsense", True)):
                self.assertEqual(from_away(ip, {}), away, ip)
            self.assertTrue(from_away("192.168.1.20", {"X-Forwarded-For": "192.168.1.20"}))
            self.assertTrue(from_away("127.0.0.1", {"Tailscale-User-Login": "x"}))
        with mock.patch.object(web, "networks", lambda: []):
            self.assertTrue(from_away("192.168.1.20", {}))
            self.assertFalse(from_away("127.0.0.1", {}))
        def broken():
            raise OSError(97, "Address family not supported by protocol")
        with mock.patch.object(web, "networks", broken), self.assertLogs("dieselheater.web"):
            self.assertTrue(from_away("192.168.1.20", {}), "not knowing the networks means asking for the PIN")

    def test_tailscale_in_the_same_range_as_a_home_network(self):
        with mock.patch.object(web, "networks", lambda: [ipaddress.IPv4Interface("100.64.0.5/10")]):
            self.assertTrue(from_away("100.64.0.9", {}))

    def test_the_service_may_do_what_the_program_needs(self):
        """The service has fewer rights than a program started by hand. installed.sh tries the real thing."""
        unit = (HERE.parent / "systemd/diesel-heater.service").read_text()
        may = re.search(r"^RestrictAddressFamilies=(.*)$", unit, re.M)[1].split()
        code = "".join(f.read_text() for f in (HERE.parent / "dieselheater").glob("*.py"))
        used = set(re.findall(r"socket\.(AF_[A-Z0-9]+)", code)) | {"AF_UNIX"}
        self.assertLessEqual(used, set(may))
        if "AF_NETLINK" not in may:
            self.assertNotRegex(code, r"(?<!not )socket\.if_name", "these ask the kernel over netlink")
        self.assertTrue(all(n.network.prefixlen <= 32 for n in bridge.networks()))

    def test_names_that_only_mean_something_at_home(self):
        me = socket.gethostname().split(".")[0]
        for host, own in (("192.168.1.5:8440", True), ("192.168.1.5", True), ("[fe80::1]:8440", True), ("box:8440", True), ("box.local:8440", True), ("Box.LAN", True),
                          ("box.home.arpa", True), (f"{me}.attlocal.net:8440", False), (f"{me}.evil.example:8440", False), (f"{me}:8440", True), ("evil.example.com:8440", False), ("local.evil.com", False), ("box.local.evil.com:8440", False), ("", False), (".", False)):
            self.assertEqual(own_name(host), own, host)


class Busy(unittest.TestCase):
    def test_a_silent_heater_does_not_hold_up_updates_for_ever(self):
        now, lock = [10000.0], type("L", (), {"locked": lambda s: False})()
        h = Heater.__new__(Heater)
        h.clock, h.acting, h.born, h.stage, h.set, h.adapter, h.bridge = lambda: now[0], lock, 0, "looking", {"heater": {"address": "x"}}, None, type("B", (), {"answers": False})()
        def at(silent, on=True, step=3, run=None):
            h.state, h.heard, h.run = {"on": on, "step": step}, now[0] - silent, run or {}
            return h.busy()
        self.assertIn("running", at(5))
        self.assertIn("running", at(800))
        self.assertEqual(at(1000), "")
        self.assertIn("cooling", at(5, False, 4))
        self.assertEqual(at(5, False, 0), "")
        self.assertIn("time limit", at(1000, run={"ends": time.time() + 600}))
        self.assertIn("time limit", at(1000, run={"ends": time.time() - 600}))
        self.assertEqual(at(1000, run={"ends": time.time() - 1000}), "")
        self.assertEqual(at(5, False, 0, {"ends": time.time() + 600}), "", "read just now, and it's off")
        h.state, h.run, h.born = None, {}, now[0] - 5
        self.assertIn("hasn't been read", h.busy())

    def test_the_card_names_what_going_back_must_leave_alone(self):
        card = json.loads((HERE.parent / "app-hub-card.json").read_text())
        self.assertEqual({Path(p).name for p in card["live"]}, {"run.json", "last-start.json", "settings.json", "bridge.json"})
        self.assertTrue(all(str(Path(p).parent) in card["paths"] for p in card["live"]))


if __name__ == "__main__":
    unittest.main()
