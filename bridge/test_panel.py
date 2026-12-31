#!/usr/bin/env python3
"""Tests of the touch panel on this computer: python3 test_panel.py (needs gcc; pictures need Pillow).
The same drawing and touch code as on the board, with a pretend finger, heater and clock.
   python3 test_panel.py pictures FOLDER    saves what the screens look like"""
import ctypes as C
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "box")]
import test_core as tc  # noqa: E402
from dieselheater import protocol  # noqa: E402

SHIM = r"""
#include "panel.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int keeps;
static void keep(const prefs_t *p) { (void)p; keeps++; }
panel_t *h_new(core_t *c, int turned, int bright) { panel_t *p = malloc(sizeof *p); prefs_t k = {turned, bright}; c->screen = true; panel_init(p, c, &k, keep); return p; }
void h_touch(panel_t *p, int down, int x, int y, uint64_t now) { panel_touch(p, down, x, y, now); }
int h_info(panel_t *p, const uint8_t *d, int n, uint64_t now) { return panel_info(p, d, n, now); }
int h_draw(panel_t *p, int set_up, int wifi, int updating, uint16_t *px, uint32_t *marks, char *words, uint64_t now) {
    static picture_t o;
    facts_t f = {.set_up = set_up, .wifi = wifi, .wifi_rssi = -58, .updating = updating, .percent = 40, .version = "1.1.0"};
    panel_draw(p, &f, &o, now);
    *words = 0;
    for (int i = 0; i < o.n; i++) if (o.it[i].kind == WORDS) { strcat(words, o.it[i].text); strcat(words, "|"); }
    for (int b = 0; b < BANDS; b++) { if (px) gfx_paint(&o, b, RGB(10, 13, 20), px + b * BAND * SCREEN_W); marks[b] = gfx_mark(&o, b); }
    int wide = 0;                      // words that stick out of the picture
    for (int i = 0; i < o.n; i++) if (o.it[i].kind == WORDS && (o.it[i].x < 0 || o.it[i].x + o.it[i].w > SCREEN_W)) wide++;
    return o.n | wide << 8 | keeps << 16;
}
int h_light(panel_t *p, uint64_t now) { return panel_light(p, now); }
int h_at(panel_t *p, int what) { return what == 0 ? p->screen : what == 1 ? p->prefs.turned : p->prefs.bright; }
void h_link(core_t *c, int l) { core_link(c, l); }
int h_read(const uint8_t *d, int n, int32_t *v, char *step, char *fault) {
    reading_t r;
    if (!reading_from(&r, d, n)) return 0;
    int32_t all[] = {r.v66, r.scrambled, r.on, r.fahrenheit, r.step, r.mode, r.fault, r.max_level, r.level, r.target, r.volts10, r.case_c, r.room_c10, r.co, reading_supply(&r)};
    memcpy(v, all, sizeof all);
    strcpy(step, reading_step(&r));
    strcpy(fault, reading_fault(&r));
    return 1;
}
"""
T = Path(tempfile.mkdtemp())
(T / "shim.c").write_text(SHIM)
subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", "-Wno-format-truncation", "-fsanitize=undefined", "-fno-sanitize-recover", "-O1", "-shared", "-fPIC", f"-I{HERE}/main", "-o", T / "p.so", T / "shim.c",
                *(HERE / "main" / f for f in ("core.c", "reading.c", "gfx.c", "fonts.c", "panel.c")), "-lm"], check=True)
lib = C.CDLL(str(T / "p.so"))
for name in ("core_init", "core_frame", "core_order", "core_status", "core_tick", "core_heard", "core_wants_link", "core_may_restart"):      # the same core, with the panel in it
    f, was = getattr(lib, name), getattr(tc.lib, name)
    f.argtypes, f.restype = was.argtypes, was.restype
    setattr(tc.lib, name, f)
P, U64 = C.c_void_p, C.c_uint64
lib.h_new.argtypes, lib.h_new.restype = [P, C.c_int, C.c_int], P
lib.h_touch.argtypes = [P, C.c_int, C.c_int, C.c_int, U64]
lib.h_info.argtypes = [P, C.c_char_p, C.c_int, U64]
lib.h_draw.argtypes = [P, C.c_int, C.c_int, C.c_int, P, P, P, U64]
lib.h_light.argtypes, lib.h_at.argtypes = [P, U64], [P, C.c_int]
OFF, MORE, ABOUT, BACK, LESS, PLUS = (260, 206), (160, 140), (280, 12), (30, 12), (40, 140), (280, 140)
START, HOLD, EARLIER, LATER = OFF, (160, 138), (40, 52), (280, 52)


def frame(on=0, step=0, mode=1, level=3, target=68, f=1, volts=12.8, case=20, room=12.0, fault=0, co=None):
    d = bytearray(48)
    d[0], d[1], d[3], d[5], d[8], d[9], d[10] = 0xAA, 0x66, on, step, mode, target, level
    d[11:13] = round(volts * 10).to_bytes(2, "big")
    d[13:15] = (case & 0xFFFF).to_bytes(2, "big")
    d[27], d[35], d[44] = f, fault, 10
    d[32:34] = (round(room * 10) & 0xFFFF).to_bytes(2, "big")
    if co is not None:
        d[37] = 1
        d[38:40] = co.to_bytes(2, "big")
    return bytes(x ^ b"password"[i % 8] for i, x in enumerate(d))


def info(clock=13 * 3600 + 25 * 60, temp=18, feels=9, high=24, low=-3, code=73, chance=60, age=5, day=1, weather=1, indoor=None):
    return struct.pack("<BBIhhhhBBHhH", 1, weather | (indoor is not None) << 1 | day << 2, clock, temp, feels, high, low, code, chance, age, indoor or 0, 0)


class Panel(tc.Board):
    """The bridge with its panel, a heater that says more, and a finger."""

    def __init__(self, turned=0, bright=0, heater=True, **look):
        self.look = {"level": 3, "mode": 1, "volts": 12.8, "case": 20, **look}
        super().__init__()
        self.p = lib.h_new(self.mem, turned, bright)
        self.gone = False
        if heater:
            assert self.order(tc.HEATER, tc.ME) == tc.DONE
            self.reach(True)
            self.run(5)

    def order(self, op, data=b""):
        return lib.core_order(self.mem, op, data, len(data), self.now)

    def reach(self, yes):
        self.online = yes
        lib.h_link(self.mem, tc.CONNECTED if yes else tc.LOOKING)

    def write(self, cmd, urgent):
        cmd = bytes(cmd[:8])
        assert cmd[4] in (1, 2, 3, 4)
        self.sent.append((cmd[4], cmd[5]))
        h = self.heater
        if cmd[4] == 3 and cmd[5] and not h["on"]:
            h.update(on=1, step=1, at=self.now)
        if cmd[4] == 3 and not cmd[5] and h["on"] and not h["deaf"]:
            h.update(on=0, step=4, at=self.now)
        if cmd[4] == 2:
            self.look["mode"] = cmd[5]
        if cmd[4] == 4:
            self.look["target" if self.look["mode"] == 2 else "level"] = cmd[5]
        self.reply = True
        return True

    reply = False

    def run(self, s, finger=None, every=30):
        end = self.now + int(s * 1000)
        while self.now < end:
            self.now += every
            h = self.heater
            for a, b, t in ((1, 2, 20), (2, 3, 60), (4, 0, 180)):
                if h["step"] == a and self.now - h["at"] > t * 1000:
                    h.update(step=b, at=self.now)
            if self.online and self.reply:
                self.reply = False
                d = frame(h["on"], h["step"], **{**self.look, "case": 118 if h["step"] == 3 else self.look["case"]})
                lib.core_frame(self.mem, d, len(d), self.now)
            lib.core_tick(self.mem, self.now)
            lib.h_touch(self.p, finger is not None, *(finger or (0, 0)), self.now)

    def tap(self, at, s=0.09):
        self.run(s, at)
        self.run(0.15)

    def draw(self, px=None, set_up=1, wifi=1, updating=0):
        marks, words = (C.c_uint32 * 12)(), C.create_string_buffer(6000)
        n = lib.h_draw(self.p, set_up, wifi, updating, px, marks, words, self.now)
        assert n & 255 < 96 and not n >> 8 & 255, ("too much, or too wide", words.value)
        self.marks, self.keeps = list(marks), n >> 16
        return words.value.decode()

    def picture(self, **k):
        from PIL import Image
        px = (C.c_uint16 * (320 * 240))()
        self.draw(px, **k)
        return Image.frombytes("RGB", (320, 240), b"".join(bytes(((v >> 11) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31)) for v in px))

    def status(self):
        o = C.create_string_buffer(200)
        n = lib.core_status(self.mem, o, self.now)
        return o.raw[:n]

    @property
    def burning(self):
        return self.heater["on"]


class Reading(unittest.TestCase):
    def test_the_same_as_the_app(self):
        rnd, good = random.Random(5), 0
        for i in range(20000):
            n = rnd.choice((18, 20, 47, 48, 50, 64))
            d = bytearray(rnd.randbytes(n))
            d[0], d[1] = 0xAA, rnd.choice((0x55, 0x66))
            d[5], d[8] = rnd.randrange(8), rnd.randrange(4)
            if n > 27:
                d[27] = rnd.choice((0, 1, 2))
            for hi, lo in ((11, 12), (12, 11), (14, 13), (16, 15), (32, 33)):
                if hi < n and lo < n and rnd.random() < .8:
                    d[hi], d[lo] = rnd.choice((0, 0, 1, 255)), rnd.randrange(256)
            if n > 44:
                d[44], d[17], d[37] = rnd.choice((6, 10)), rnd.choice((0xF0, 1)), rnd.randrange(2)
            if n >= 48 and rnd.random() < .6:
                d = bytearray(x ^ b"password"[k % 8] if k < 48 else x for k, x in enumerate(d))
            v, a, b = (C.c_int32 * 15)(), C.create_string_buffer(60), C.create_string_buffer(60)
            want = protocol.parse(bytes(d))
            got = lib.h_read(bytes(d), n, v, a, b)
            self.assertEqual(bool(got), want is not None, d.hex())
            if not want:
                continue
            good += 1
            v66, scrambled, on, f, step, mode, fault, top, level, target, volts, case, room, co, supply = v
            self.assertEqual((("AA66" if v66 else "AA55") + (" scrambled" if scrambled else ""), on, f, step, mode, fault, top, level, volts / 10, case, room / 10),
                             (want["format"], *(want[k] for k in ("on", "fahrenheit", "step", "mode", "fault", "max_level", "level", "volts", "case_c", "room_c"))))
            if want["target_c"] is None:
                self.assertEqual(target, -1000)
            else:
                self.assertEqual(protocol.clamp(round((target - 32) * 5 / 9) if f else target, 8, 36), want["target_c"])
            self.assertEqual(None if co == -1 else co, want["co_ppm"])
            self.assertEqual(a.value.decode(), protocol.STEPS.get(step, "On" if on else "Off"))
            self.assertEqual(b.value.decode(), protocol.fault_text(want))
            self.assertEqual({0: "", 1: "warn", 2: "bad"}[supply], protocol.supply(want)[0], want)
        self.assertGreater(good, 2000)


class Touch(unittest.TestCase):
    def test_a_start_takes_two_steps_and_two_seconds(self):
        p = Panel()
        self.assertIn("|START|".lower(), p.draw().lower())
        p.tap(START)
        self.assertIn("Run for 2 hours", p.draw())
        self.assertNotIn("OFF", p.draw())
        p.run(1.8, HOLD), p.run(.2)                         # not long enough
        self.assertFalse(p.burning)
        self.assertIn("2 seconds", p.draw())
        p.run(1.5, HOLD), p.run(1, (160, 60)), p.run(.2)    # slid off
        p.run(1.5, HOLD), p.run(.2), p.run(1.5, HOLD), p.run(.2)     # twice doesn't add up
        self.assertFalse(p.burning)
        p.tap(LATER)
        p.run(2.1, HOLD)
        self.assertTrue(p.burning)
        self.assertIn("OFF", p.draw())
        p.run(7)
        self.assertIn("Off in 3 h", p.draw().replace("3 hours", "3 h"))
        self.assertEqual(sum(1 for c in p.sent if c == (3, 1)), 1)
        p.run(20, HOLD)                                     # the finger still there starts nothing more
        self.assertEqual(sum(1 for c in p.sent if c == (3, 1)), 1)
        p.run(3 * 3600, every=200)
        self.assertFalse(p.burning)

    def test_off_is_one_touch_on_every_screen(self):
        for where in ((), (MORE,), (ABOUT,)):
            for dark in (False, True):
                p = Panel()
                p.order(tc.ON, tc.u32(0))
                p.run(90)
                p.run(1)
                for w in where:
                    p.tap(w), p.tap(w) if dark else None    # the first one only lights the screen
                if dark:
                    p.run(200)
                self.assertIn("OFF", p.draw(), where)
                p.run(.03, OFF)                              # at the touch itself, before the finger is gone
                self.assertIn((3, 0), p.sent, (where, dark))
                p.run(4)
                self.assertFalse(p.burning)
                self.assertIn("Cooling down", p.draw())

    def test_a_dark_screen_only_wakes(self):
        p = Panel()
        p.run(70)
        self.assertLess(lib.h_light(p.p, p.now), 20)
        n = len([c for c in p.sent if c[0] != 1])
        p.tap(START), self.assertNotIn("Run for", p.draw())
        self.assertEqual(lib.h_light(p.p, p.now), 100)
        p.run(70), p.tap(PLUS), p.run(3)
        self.assertEqual(len([c for c in p.sent if c[0] != 1]), n)

    def test_off_without_a_connection_is_kept(self):
        p = Panel()
        p.order(tc.ON, tc.u32(3600))
        p.run(90)
        p.reach(False)
        p.run(20)
        self.assertIn("Not connected", p.draw())
        self.assertIn("OFF", p.draw())
        p.tap(OFF)
        self.assertIn("as soon as", p.draw())
        self.assertTrue(p.burning)
        p.reach(True), p.run(5)
        self.assertFalse(p.burning)

    def test_no_reading_means_no_start_button(self):
        p = Panel()
        p.reach(False), p.run(12)
        self.assertNotIn("|Start|", p.draw())
        p.tap(START), p.run(3, HOLD)
        self.assertNotIn((3, 1), p.sent)

    def test_level_and_temperature(self):
        p = Panel()
        p.tap(PLUS), p.tap(PLUS)
        self.assertIn("Level 5", p.draw())
        self.assertNotIn(4, [c for c, _ in p.sent], "waits for more taps")
        p.run(2)
        self.assertEqual([c for c in p.sent if c[0] == 4], [(4, 5)])
        p.run(4, PLUS), p.run(2)                            # held down: goes on to the end and no further
        self.assertEqual([c for c in p.sent if c[0] == 4], [(4, 5), (4, 10)])
        p.tap(MORE), p.tap((240, 50)), p.run(3)
        self.assertIn((2, 2), p.sent)
        self.assertIn("68°F", p.draw())
        self.assertIn("At the heater 54°F", p.draw())
        p.tap((40, 100)), p.run(2)
        self.assertEqual(p.sent[-1][0] and [c for c in p.sent if c[0] == 4][-1], (4, 67))
        p.run(62)
        self.assertIn("At the heater", p.draw())
        self.assertNotIn("‹ Back", p.draw(), "goes home by itself")

    def test_time(self):
        p = Panel()
        p.order(tc.ON, tc.u32(0)), p.run(100)
        p.tap(MORE), p.tap(MORE)
        self.assertIn("No time set", p.draw())
        p.tap((280, 146))
        self.assertIn("1 hour|until", p.draw())
        p.tap((280, 146))
        self.assertIn("1 h 30 min", p.draw())
        for _ in range(30):
            p.tap((280, 146))
        self.assertIn("12 hours", p.draw())
        for _ in range(30):
            p.tap((40, 146))
        self.assertIn("30 min|until", p.draw())
        self.assertIn("Use Off", p.draw())
        self.assertTrue(p.burning)

    def test_the_box_learns_what_was_done(self):
        p = Panel()
        n = p.status()[27]
        self.assertEqual(p.status()[28 + n:28 + n + 3], bytes([1, 0, 0]))
        p.tap(START), p.run(2.2, HOLD), p.run(1)
        self.assertEqual(p.status()[28 + n:28 + n + 3], bytes([1, 1, tc.ON]))
        self.assertAlmostEqual(int.from_bytes(p.status()[9:13], "little"), 7200, delta=5)
        p.order(tc.LIMIT, tc.u32(600))                       # from the box, so not the panel's
        self.assertEqual(p.status()[29 + n], 1)
        p.tap(OFF)
        self.assertEqual(p.status()[29 + n:31 + n], bytes([2, tc.OFF]))

    def test_settings(self):
        p = Panel()
        p.tap(ABOUT), p.tap((80, 146)), p.tap((240, 146))
        self.assertEqual((lib.h_at(p.p, 1), lib.h_at(p.p, 2)), (1, 1))
        self.assertIn("Medium", p.draw())
        self.assertGreaterEqual(p.keeps, 2)

    def test_random_fingers_never_start_it(self):
        """Hours of random taps and wipes, none of them two steady seconds long."""
        rnd = random.Random(8)
        p = Panel()
        for i in range(4000):
            if rnd.random() < .3:
                p.tap(START)
            x, y = rnd.randrange(320), rnd.randrange(240)
            for _ in range(rnd.randrange(1, 8)):
                p.run(rnd.random() * .25, (min(319, max(0, x)), min(239, max(0, y))))
                x, y = x + rnd.randrange(-30, 31), y + rnd.randrange(-30, 31)
            p.run(rnd.choice((.07, .2, 1)))
            if i % 20 == 0:
                p.draw()
        self.assertNotIn((3, 1), p.sent)

    def test_random_everything(self):
        """Whatever is pressed: a flame from the panel always has a time limit, and Off always works."""
        rnd = random.Random(9)
        for _ in range(12):
            p = Panel(mode=rnd.choice((1, 2)))
            p.run(1)
            for i in range(150):
                what = rnd.random()
                if what < .15:
                    p.tap(START), p.run(2.3, HOLD), p.run(.2)
                elif what < .25:
                    p.tap(OFF)
                elif what < .3:
                    p.reach(not p.online)
                elif what < .5:
                    p.run(rnd.choice((5, 60, 400)), every=100)
                else:
                    p.run(rnd.random(), (rnd.randrange(320), rnd.randrange(240))), p.run(.1)
                s = p.draw()
                if p.burning:
                    self.assertGreater(int.from_bytes(p.status()[9:13], "little") + (p.status()[6] & 1), 0, "it burns with no time limit")
                    if p.online:
                        p.run(.7)
                        self.assertIn("OFF", p.draw(), s)
            p.reach(True), p.run(1), p.tap(OFF), p.run(5)
            self.assertFalse(p.burning)


class Looks(unittest.TestCase):
    def test_words_fit_everywhere(self):
        """h_draw complains when something sticks out of the picture."""
        for code in (0, 1, 2, 3, 45, 51, 56, 61, 63, 65, 71, 73, 75, 80, 85, 95, 200):
            for temp in (-38, 5, 104):
                p = Panel()
                lib.h_info(p.p, info(temp=temp, feels=temp - 30, high=temp + 9, low=temp - 20, code=code), 22, p.now)
                p.draw()
        for look in ({"fault": n} for n in range(1, 13)):
            p = Panel(**look)
            self.assertIn("E" if look["fault"] < 12 else "fault", p.draw())

    def test_weather_and_clock(self):
        p = Panel()
        self.assertIn("Diesel heater", p.draw())
        self.assertTrue(lib.h_info(p.p, info(), 22, p.now))
        s = p.draw()
        for w in ("1:25 PM", "18°", "Snow", "Feels like 9°", "High 24° · Low -3°", "Snow 60%"):
            self.assertIn(w, s)
        self.assertNotIn("At the heater", s)
        p.run(3 * 3600, every=1000)
        self.assertIn("4:25 PM", p.draw())
        self.assertIn("From 3 h ago", p.draw())
        p.run(22 * 3600, every=1000)
        self.assertNotIn("18°", p.draw(), "a day old, so gone")
        lib.h_info(p.p, info(weather=0), 22, p.now)
        self.assertNotIn("18°", p.draw())
        self.assertFalse(lib.h_info(p.p, b"\x02" + info()[1:], 22, p.now))
        self.assertFalse(lib.h_info(p.p, info()[:9], 9, p.now))
        lib.h_info(p.p, info(indoor=68), 22, p.now)
        self.assertIn("68°|Inside", p.draw())

    def test_only_what_changed_is_sent(self):
        p = Panel()
        p.draw()
        was = p.marks
        p.run(1), p.draw()
        self.assertEqual(p.marks, was)
        p.tap(PLUS), p.draw()
        self.assertTrue(0 < sum(a != b for a, b in zip(p.marks, was)) <= 4)

    def test_other_faces(self):
        p = Panel(heater=False)
        self.assertIn("No heater chosen yet", p.draw())
        p.tap(ABOUT)
        self.assertIn("Box: not heard yet", p.draw(wifi=0))
        p.tap(BACK), self.assertIn("No heater chosen", p.draw())
        self.assertIn("sudo diesel-heater bridge", p.draw(set_up=0))
        p = Panel(co=80)
        self.assertIn("CO 80 ppm", p.draw())


def pictures(to):
    from PIL import Image
    to.mkdir(parents=True, exist_ok=True)
    out = {}

    def shot(name, p, **k):
        lib.core_heard(p.mem, p.now)
        lib.h_info(p.p, info(**p.sky), 22, p.now)
        out[name] = p.picture(**k)
    p = Panel(level=4)
    p.sky = {}
    shot("home-off", p)
    p.tap(START), shot("start", p)
    p.run(1.2, HOLD), shot("hold", p)
    p.run(1.1, HOLD), p.run(100), shot("home-on", p)
    p.tap((280, 100)), p.tap(MORE), shot("heat", p)
    p.tap((240, 50)), p.run(2), shot("temperature", p)
    p.tap(BACK), p.tap(ABOUT), shot("about", p)
    p.tap(BACK), p.tap(OFF), p.run(3), shot("cooling", p)
    p = Panel(volts=11.9)
    p.sky = {"code": 0, "temp": -6, "feels": -21, "low": -14, "high": 8, "chance": 0, "day": 0, "clock": 22 * 3600 + 300}
    shot("night-low-battery", p)
    p = Panel()
    p.sky = {"code": 2, "temp": 71, "feels": 70, "high": 78, "low": 55, "chance": 20, "indoor": 68}
    shot("later-with-indoor", p)
    for n, im in out.items():
        im.save(to / f"{n}.png")
    sheet = Image.new("RGB", (3 * 660, -(-len(out) // 3) * 500), (60, 60, 66))
    for i, im in enumerate(out.values()):
        sheet.paste(im.resize((640, 480), Image.LANCZOS), (10 + i % 3 * 660, 10 + i // 3 * 500))
    sheet.save(to / "all.png")


if __name__ == "__main__":
    if sys.argv[1:2] == ["pictures"]:
        pictures(Path(sys.argv[2]))
    else:
        unittest.main()
