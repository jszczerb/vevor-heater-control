"""What the box takes over from the touch panel, and what it tells it: no board needed."""

import asyncio
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["STATE_DIRECTORY"] = tempfile.mkdtemp()
from dieselheater import bridge as br, houses, panel, store  # noqa: E402
from dieselheater.bridge import Bridge  # noqa: E402
from dieselheater.heater import Heater  # noqa: E402

HUB = {"at": time.time() - 600, "zone": "America/Chicago", "now": {"temp": 18, "feels": 9, "code": 73, "wind": 5, "day": True}, "days": [{"high": 24, "low": -3, "chance": 60}]}


def state(acts=0, act=0, age=0, left=0, off=0, screen=1, frame=b""):
    d = bytes([1, 1, 0]) + struct.pack("b", -58) + bytes(4) + struct.pack("<IBbBBBI", 100, 3, -52, off | (left > 0) << 1, 0, 0, left) + bytes(6) + struct.pack("<IIB", 1, 10, len(frame)) + frame
    return Bridge.read(d + bytes([screen, acts, act]) + struct.pack("<I", age))


class Weather(unittest.TestCase):
    def test_from_the_hub(self):
        w = panel.tidy(HUB)
        self.assertEqual([w[k] for k in ("temp", "feels", "high", "low", "code", "chance", "day")], [18, 9, 24, -3, 73, 60, True])
        now = 1798743900                         # 1:05 PM in Chicago
        m = struct.unpack("<BBIhhhhBBHhH", panel.message({**w, "at": now - 600}, now=now))
        self.assertEqual((m[0], m[1], m[2] % 86400 // 60, *m[3:10]), (1, 5, 13 * 60 + 5, 18, 9, 24, -3, 73, 60, 10))
        self.assertEqual(struct.unpack("<BBIhhhhBBHhH", panel.message(None, now=now))[1], 0)
        self.assertEqual(len(panel.message(w)), 22)

    def test_rubbish(self):
        for w in (None, {}, [], "x", {"place": None}, {"now": {}, "days": []}, {**HUB, "at": "x"}, {**HUB, "now": {"temp": float("nan"), "code": 1}}, {**HUB, "now": {"temp": True, "code": 1}}, {**HUB, "days": [5]}):
            self.assertIsNone(panel.tidy(w), w)
        w = panel.tidy({**HUB, "zone": "../../etc/passwd", "days": [{}]})
        self.assertEqual((w["high"], w["low"], w["chance"]), (18, 18, None))
        self.assertEqual(len(panel.message(w)), 22)
        self.assertEqual(len(panel.message({**w, "at": 0, "temp": 150})), 22)

    def test_only_this_house(self):
        h, real = houses.Houses(), houses.ask
        houses.ask = lambda *a, **k: {"houses": [{"id": "b", "state": {"weather": {**HUB, "now": {"temp": 70, "code": 0}}}}, {"id": "a", "here": True, "state": {"weather": HUB}}]}
        try:
            h.look_outside()
        finally:
            houses.ask = real
        self.assertEqual(h.weather["temp"], 18)


class Acts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for f in Path(os.environ["STATE_DIRECTORY"]).glob("*.json"):
            f.unlink()
        store.write("bridge.json", {"id": "X", "key": "11" * 32})
        self.h = Heater(type("Bt", (), {"objects": {}, "up": True})(), Bridge())
        self.h.set = {"heater": {"address": "02:AA:00:00:00:01", "known": True}}
        self.h.bridge.start = b"startno1"
        self.orders = []

        async def order(op, data=b"", **k):
            self.orders.append((op, data))
            return 0, b""
        self.h.bridge.order = order

    def look(self, **k):
        self.h.bridge.state = state(**k)
        self.h.from_bridge()

    async def test_on_with_a_time(self):
        self.look(acts=0)
        self.assertEqual((self.h.run, self.h.events), ({}, []))
        self.look(acts=1, act=br.ON, age=2, left=7198)
        self.assertAlmostEqual(self.h.run["ends"], time.time() + 7198, delta=2)
        self.assertEqual((self.h.run["minutes"], self.h.last_start["away"]), (120, False))
        self.assertEqual(self.h.events[-1]["text"], "Switched on at the panel for 2 hours")
        self.look(acts=1, act=br.ON, age=6, left=7194)
        self.assertEqual(len(self.h.events), 1, "said once")
        await self.h.same_limit()
        self.assertEqual(self.orders, [], "both agree, so nothing is sent")

    async def test_the_panels_time_beats_the_box(self):
        self.h.set_run({"ends": time.time() + 3600, "minutes": 60, "at": time.time(), "from": "Lake", "away": True})
        self.look(acts=1, act=br.LIMIT, left=9000)
        self.assertAlmostEqual(self.h.run["ends"], time.time() + 9000, delta=2)
        self.assertEqual(self.h.run["from"], "Lake")
        await self.h.same_limit()
        self.assertEqual(self.orders, [])

    async def test_off(self):
        self.h.set_run({"ends": time.time() + 3600, "minutes": 60, "at": time.time(), "from": "", "away": False})
        self.look(acts=1, act=br.OFF, off=1)
        self.assertTrue(self.h.run["stop"], "the box keeps trying too")
        self.look(acts=2, act=br.ON, left=1800)
        self.assertFalse(self.h.run.get("stop"), "somebody started it again since")

    async def test_an_old_press_never_takes_a_time_limit_away(self):
        """Off at the panel, then a start from the box before it had looked."""
        self.h.set_run({"ends": time.time() + 3600, "minutes": 60, "at": time.time(), "from": "", "away": True})
        self.look(acts=3, act=br.OFF, age=90, left=3600)
        self.assertAlmostEqual(self.h.run["ends"], time.time() + 3600, delta=2)
        await self.h.same_limit()
        self.assertEqual(self.orders, [])

    async def test_the_app_restarts(self):
        self.look(acts=4, act=br.ON, left=1000)
        n = len(self.h.events)
        again = Heater(self.h.bt, self.h.bridge)
        self.assertEqual(again.set["panel"], [b"startno1".hex(), 4])
        again.from_bridge()
        self.assertEqual(len(again.events), n)

    async def test_old_bridges_and_ones_without_a_screen(self):
        self.look(acts=0, screen=0)
        self.assertNotIn("panel", self.h.set)
        s = bytes([1, 0, 0]) + bytes(33)
        self.assertFalse(Bridge.read(s)["screen"])


if __name__ == "__main__":
    unittest.main()
