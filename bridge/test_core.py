#!/usr/bin/env python3
"""Tests of core.c, the part of the bridge that decides, on this computer: python3 test_core.py (needs gcc).
The clock is pretend, so hours pass in no time."""
import ctypes as C
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SO = Path(tempfile.mkdtemp()) / "core.so"
subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", "-O1", "-shared", "-fPIC", "-o", SO, HERE / "main/core.c", HERE / "main/phone.c"], check=True)
lib = C.CDLL(str(SO))
STATUS, ON, OFF, MODE, TARGET, LIMIT, HEATER, SCAN, FOUND, LEND, UPDATE = range(1, 12)
DONE, AGAIN, STALE, NOT_CONNECTED, NO_READING, ALREADY_ON, COOLING, BAD, TIMED, NOT_SENT, RUNNING, NO_HEATER = range(12)
LOOKING, CONNECTED = 1, 3
WRITE = C.CFUNCTYPE(C.c_bool, C.POINTER(C.c_uint8), C.c_bool)
SAVE = C.CFUNCTYPE(None, C.c_void_p)


class Calls(C.Structure):
    _fields_ = [("write", WRITE), ("save", SAVE)]


lib.core_init.argtypes = [C.c_void_p, C.c_void_p, Calls, C.c_uint64]
lib.core_frame.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.c_uint64]
lib.core_order.argtypes = [C.c_void_p, C.c_uint8, C.c_char_p, C.c_int, C.c_uint64]
lib.core_order.restype = C.c_uint8
lib.phone_order.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.c_bool, C.c_char_p, C.c_uint64]
lib.phone_piece.argtypes = [C.c_char_p, C.c_int, C.c_int, C.c_char_p]
lib.core_status.argtypes = [C.c_void_p, C.c_char_p, C.c_uint64]
for f in ("tick", "heard"):
    getattr(lib, "core_" + f).argtypes = [C.c_void_p, C.c_uint64]
for f in ("wants_link", "may_restart"):
    getattr(lib, "core_" + f).argtypes, getattr(lib, "core_" + f).restype = [C.c_void_p, C.c_uint64], C.c_bool
u32 = lambda v: v.to_bytes(4, "little")  # noqa: E731
ME = bytes([2, 0xAA, 0, 0, 0, 1, 0]) + (1234).to_bytes(2, "little")


class Board:
    """One bridge with a pretend heater on it, on a pretend clock (milliseconds)."""

    def __init__(self, kept=None, heater=None, now=1):
        self.now, self.kept, self.sent, self.refuse = now, kept, [], False
        self.heater = heater or {"on": 0, "step": 0, "at": now, "deaf": False}
        self.calls = Calls(WRITE(self.write), SAVE(self.save))
        self.mem = C.create_string_buffer(1024)
        lib.core_init(self.mem, kept, self.calls, now)
        self.online = False

    def write(self, cmd, urgent):
        cmd = bytes(cmd[:8])
        assert cmd[:2] == b"\xaa\x55" and cmd[4] in (1, 2, 3, 4) and sum(cmd[2:7]) & 255 == cmd[7], cmd.hex()
        if self.refuse:
            return False
        self.sent.append((cmd[4], cmd[5]))
        h = self.heater
        if cmd[4] == 3 and cmd[5] and not h["on"]:
            h.update(on=1, step=1, at=self.now)
        if cmd[4] == 3 and not cmd[5] and h["on"] and not h["deaf"]:
            h.update(on=0, step=4, at=self.now)
        self.answer = True
        return True

    def save(self, s):
        self.kept = C.string_at(s, 24)

    def link(self, up):
        self.online = up
        lib.core_link(self.mem, CONNECTED if up else LOOKING)

    def run(self, seconds, box=False):
        for _ in range(int(seconds * 5)):
            self.now += 200
            h = self.heater
            if h["step"] in (1, 2) and self.now - h["at"] > 60000:
                h.update(step=3)
            if h["step"] == 4 and self.now - h["at"] > 120000:
                h.update(step=0)
            if box and self.now % 4000 < 200:
                lib.core_heard(self.mem, self.now)
            self.answer = False
            lib.core_tick(self.mem, self.now)
            if self.answer and self.online:
                self.frame()
        return self

    def frame(self):
        d = bytearray(48)
        d[0:2], d[3], d[5], d[8] = b"\xaa\x66", self.heater["on"], self.heater["step"], 1
        lib.core_frame(self.mem, bytes(b ^ b"password"[i % 8] for i, b in enumerate(d)), 48, self.now)

    def order(self, op, data=b""):
        lib.core_heard(self.mem, self.now)
        return lib.core_order(self.mem, op, data, len(data), self.now)

    def phone(self, op, data=b"", pin=1234, updating=False):
        """What a phone gets back, put together from the pieces: (result, status)."""
        out, d, i = C.create_string_buffer(128), b"", 0
        n = lib.phone_order(self.mem, bytes([op]) + pin.to_bytes(2, "little") + data, 3 + len(data), updating, out, self.now)
        while True:
            p = C.create_string_buffer(20)
            k = lib.phone_piece(out, n, i, p)
            if not k:
                break
            assert p.raw[0] & 127 == i and k <= 20
            d, i = d + p.raw[1:k], i + 1
            if p.raw[0] & 128:
                break
        assert d == out.raw[:n]
        return (d[2], d[3:]) if d else None

    def view(self):
        b = C.create_string_buffer(128)
        lib.core_status(self.mem, b, self.now)
        return {"off_wanted": b.raw[6] & 1, "timed": b.raw[6] >> 1 & 1, "alone": b.raw[6] >> 2 & 1, "why": b.raw[7], "left": int.from_bytes(b.raw[9:13], "little")}

    def restart(self, off_for=0):
        """Power gone and back. The heater has its own battery and carries on."""
        return Board(self.kept, self.heater, self.now + int(off_for * 1000))


def ready(**k):
    b = Board(**k)
    assert b.order(HEATER, ME) == DONE
    b.link(True)
    return b.run(10, box=True)


class Core(unittest.TestCase):
    def starts(self, b):
        return b.sent.count((3, 1))

    def test_time_limit_without_the_box(self):
        b = ready()
        self.assertEqual(b.order(ON, u32(1800)), DONE)
        b.run(1790)
        self.assertEqual(b.heater["on"], 1)
        b.run(15)
        self.assertEqual((b.heater["on"], b.heater["step"], self.starts(b), b.view()["why"]), (0, 4, 1, 2))
        b.run(200)
        self.assertEqual((b.view()["off_wanted"], b.view()["timed"]), (0, 0))

    def test_no_limit_keeps_running(self):
        b = ready()
        self.assertEqual(b.order(ON, u32(0)), DONE)
        b.run(13 * 3600)
        self.assertEqual(b.heater["on"], 1)

    def test_restart_with_the_box_there(self):
        b = ready()
        b.order(ON, u32(3600))
        b.run(1000, box=True)
        b = b.restart(30)
        self.assertEqual(b.view()["timed"], 1)
        self.assertLessEqual(b.view()["left"], 3600 - 1000 + 61)
        b.run(20, box=True).link(True)
        b.run(1500, box=True)
        self.assertEqual((b.heater["on"], self.starts(b)), (1, 0))
        b.run(1200, box=True)
        self.assertEqual(b.heater["on"], 0)

    def test_restart_alone_switches_off_after_ten_minutes(self):
        b = ready()
        b.order(ON, u32(12 * 3600))
        b = b.run(300).restart(5)
        b.link(True)
        b.run(590)
        self.assertEqual(b.heater["on"], 1)
        b.run(20)
        self.assertEqual((b.heater["on"], b.view()["why"], self.starts(b)), (0, 3, 0))

    def test_off_is_kept_over_lost_connection_and_restart(self):
        b = ready()
        b.order(ON, u32(0))
        b.run(100)
        b.link(False)
        self.assertEqual(b.order(OFF), NOT_CONNECTED)
        b = b.run(100).restart(50)
        self.assertEqual(b.view()["off_wanted"], 1)
        b.run(50).link(True)
        b.run(5)
        self.assertEqual(b.heater["on"], 0)
        self.assertEqual(b.run(10).view()["off_wanted"], 0)

    def test_off_is_repeated(self):
        b = ready()
        b.order(ON, u32(0))
        b.run(100)
        b.heater["deaf"] = True
        b.order(OFF)
        b.run(60)
        self.assertGreaterEqual(b.sent.count((3, 0)), 10)
        self.assertEqual(b.view()["off_wanted"], 1)
        b.heater["deaf"] = False
        b.run(10)
        self.assertEqual((b.heater["on"], b.view()["off_wanted"]), (0, 0))

    def test_starts_are_refused(self):
        b = Board()
        self.assertEqual(b.order(OFF), NO_HEATER)
        b.order(HEATER, ME)
        self.assertEqual(b.order(ON, u32(60)), NOT_CONNECTED)
        b.link(True)
        self.assertEqual(b.order(ON, u32(60)), NO_READING)
        b.run(5)
        for bad in (b"", b"\1", u32(43201), b"\0" * 5):
            self.assertEqual(b.order(ON, bad), BAD)
        b.refuse = True
        self.assertEqual(b.order(ON, u32(60)), NOT_SENT)
        self.assertEqual(b.view()["timed"], 0)
        b.refuse = False
        self.assertEqual(self.starts(b), 0)
        self.assertEqual(b.order(ON, u32(600)), DONE)
        b.run(5)
        self.assertEqual(b.order(ON, u32(600)), ALREADY_ON)
        b.order(OFF)
        b.run(5)
        self.assertEqual(b.order(ON, u32(600)), COOLING)

    def test_values(self):
        b = ready()
        for v, r in ((0, BAD), (1, DONE), (10, DONE), (11, BAD), (40, BAD), (98, BAD)):
            self.assertEqual(b.order(TARGET, bytes([v])), r, v)
        for v, r in ((0, BAD), (1, DONE), (2, DONE), (3, BAD)):
            self.assertEqual(b.order(MODE, bytes([v])), r, v)

    def test_switched_off_by_hand_ends_the_time_limit(self):
        b = ready()
        b.order(ON, u32(3600))
        b.run(60)
        b.heater.update(on=0, step=4, at=b.now)
        b.run(20)
        self.assertEqual(b.view()["timed"], 0)
        b.heater.update(on=1, step=3)            # and on again by hand later: that's not ours to end
        b.run(4000)
        self.assertEqual(b.heater["on"], 1)

    def test_not_given_away_during_a_timed_run(self):
        b = ready()
        b.order(ON, u32(600))
        other = bytes([9]) + ME[1:]
        for op, data in ((HEATER, other), (HEATER, bytes(9)), (LEND, b"\x3c\0")):
            self.assertEqual(b.order(op, data), TIMED)
        self.assertEqual(b.order(UPDATE), RUNNING)
        self.assertFalse(lib.core_may_restart(b.mem, b.now))

    def test_a_phone(self):
        b = ready()
        r, s = b.phone(STATUS)
        self.assertEqual((r, s[4], s[27]), (DONE, CONNECTED, 48))
        self.assertEqual(b.phone(ON, u32(3600), pin=1), (32, b""))
        self.assertEqual([b.phone(ON, d)[0] for d in (b"", u32(0), u32(99999999))], [BAD] * 3)
        self.assertEqual(b.phone(ON, u32(3600), updating=True)[0], RUNNING)
        self.assertEqual([b.phone(op, ME)[0] for op in (HEATER, UPDATE, LEND, SCAN)], [BAD] * 4)
        self.assertEqual(self.starts(b), 0)
        r, s = b.phone(ON, u32(600))
        self.assertEqual((r, self.starts(b), s[-7:-4]), (DONE, 1, bytes([0, 1, ON | 64])))
        b.run(20)
        self.assertEqual(b.phone(ON, u32(600))[0], ALREADY_ON)
        self.assertEqual(b.phone(LIMIT, u32(300))[0], DONE)
        b.run(400)                                       # the phone is long gone
        self.assertEqual(b.heater["on"], 0)
        b = ready()
        b.order(ON, u32(0))
        b.run(20)
        self.assertEqual(b.phone(OFF, pin=9)[0], DONE, "Off needs no PIN")
        b.run(20)
        self.assertEqual(b.heater["on"], 0)
        self.assertIsNone(b.phone(STATUS, bytes(20)))

    def test_anything_at_all(self):
        """Random orders, broken messages, lost connections and restarts. It only starts when told to, and a wanted off always comes."""
        rnd = random.Random(5)
        for _ in range(150):
            b = ready()
            allowed = 0
            for _ in range(60):
                what = rnd.random()
                if what < .5:
                    op, before = rnd.randrange(0, 14), len([x for x in b.sent if x == (3, 1)])
                    data = rnd.choice([bytes(rnd.randrange(256) for _ in range(rnd.randrange(10))), u32(rnd.choice([0, 5, 60, 900])), bytes([rnd.randrange(12)]), ME, b""])
                    b.order(op, data)
                    now = len([x for x in b.sent if x == (3, 1)])
                    allowed += now - before
                    assert now == before or op == ON
                elif what < .6:
                    b.link(rnd.random() < .6)
                elif what < .65:
                    b = b.restart(rnd.random() * 100)
                    allowed = 0
                    b.link(rnd.random() < .6)
                elif what < .7:
                    lib.core_frame(b.mem, bytes(rnd.randrange(256) for _ in range(64)), rnd.randrange(65), b.now)
                else:
                    b.run(rnd.choice([1, 10, 100]))
                self.assertEqual(self.starts(b), allowed, "a start nobody asked for")
            if b.view()["off_wanted"] or b.view()["timed"]:
                b.link(True)
                b.run(1000)
                self.assertEqual((b.heater["on"], b.view()["off_wanted"], b.view()["timed"]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
