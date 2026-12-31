"""The heater's Bluetooth language: the common "AirHeaterBLE" board in many VEVOR-style heaters.

Byte layouts follow the open-source projects diesel-heater-ble and homeassistant-diesel-heater (MIT).
Only four commands can be built here: read status, set mode, on/off, and set level or temperature.
Pump, fuel, altitude, calibration and timer commands exist on the board and are never sent.
"""

from __future__ import annotations

SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
# Other heater families, only recognised so the page can say so. Some of them switch on and off with
# one and the same command, so guessing would be dangerous.
OTHER = {"fff0": "HeaterCC, Sunster or older Hcalory", "bd39": "Hcalory", "a201": "Tuya", "fd50": "Tuya"}
NAME_STARTS = ("byd-", "bac-", "hc-", "hcalory", "boygu", "airheater", "air heater", "heater", "vevor")

STATUS, MODE, POWER, TARGET = 1, 2, 3, 4
LEVEL, TEMPERATURE = 1, 2
MIN_LEVEL, MAX_LEVEL, MIN_C, MAX_C = 1, 10, 8, 36
KEY = b"password"

STEPS = {0: "Off", 1: "Checking itself", 2: "Lighting", 3: "Heating", 4: "Cooling down", 5: "Off", 6: "Fan only"}
# The two status formats number their faults differently.
FAULTS = {
    "AA55": {1: "E1: it didn't light", 2: "E2: out of fuel", 3: "E3: supply voltage too high or too low", 4: "E4: outlet sensor",
             5: "E5: inlet sensor", 6: "E6: fuel pump", 7: "E7: fan", 8: "E8: glow plug", 9: "E9: overheated",
             10: "E10: overheat sensor", 11: "E11: carbon monoxide warning", 50: "low battery"},
    "AA66": {1: "E1: supply voltage too high or too low", 2: "E2: low battery", 3: "E3: glow plug", 4: "E4: fuel pump", 5: "E5: overheated",
             6: "E6: fan", 7: "E7: air inlet sensor", 8: "E8: out of fuel, or the flame went out", 9: "E9: overheat sensor",
             10: "E10: it didn't light twice", 11: "E11: carbon monoxide warning"}}


def clamp(v, low, high) -> int:
    return max(low, min(high, int(round(v))))


def command(cmd: int, arg: int, pin: int) -> bytes:
    """AA 55 | PIN/100 | PIN%100 | command | argument low, high | checksum"""
    if cmd not in (STATUS, MODE, POWER, TARGET):
        raise ValueError("That command is never sent.")
    if not 0 <= pin <= 9999:
        raise ValueError("The heater's PIN has four digits.")
    body = bytes([pin // 100, pin % 100, cmd, arg & 0xFF, arg >> 8 & 0xFF])
    return b"\xaa\x55" + body + bytes([sum(body) & 0xFF])


def status(pin: int) -> bytes:
    return command(STATUS, 0, pin)


def power(on: bool, pin: int) -> bytes:
    return command(POWER, 1 if on else 0, pin)


def mode(m: int, pin: int) -> bytes:
    if m not in (LEVEL, TEMPERATURE):
        raise ValueError("Only level or temperature.")
    return command(MODE, m, pin)


def level(n, pin: int, top: int = MAX_LEVEL) -> bytes:
    return command(TARGET, clamp(n, MIN_LEVEL, top), pin)


def temperature(c, pin: int, fahrenheit: bool = False) -> bytes:
    """The target in °C, sent in the unit the heater itself is set to."""
    c = clamp(c, MIN_C, MAX_C)
    return command(TARGET, clamp(c * 9 / 5 + 32, 0, 255) if fahrenheit else c, pin)


def _signed(v: int) -> int:
    return v - 65536 if v > 32767 else v


def parse(raw: bytes) -> dict | None:
    """One status message as plain values (temperatures in °C), or None when it isn't one."""
    d, scrambled = bytes(raw), False
    if len(d) >= 48 and d[:2] not in (b"\xaa\x55", b"\xaa\x66"):
        d, scrambled = bytes(b ^ KEY[i % 8] if i < 48 else b for i, b in enumerate(d)), True
    if d[:2] not in (b"\xaa\x55", b"\xaa\x66") or len(d) < 18:
        return None
    v66 = d[1] == 0x66
    s = {"format": ("AA66" if v66 else "AA55") + (" scrambled" if scrambled else ""), "on": d[3] != 0, "step": d[5], "mode": d[8],
         "level": None, "target_c": None, "fahrenheit": False, "max_level": MAX_LEVEL, "co_ppm": None}
    if scrambled:
        s["fault"] = d[35] if v66 else d[4]
        s["fahrenheit"] = d[27] & 0x0F == 1
        s["level"] = d[10]
        s["target_c"] = round((d[9] - 32) * 5 / 9) if s["fahrenheit"] else d[9]
        s["volts"] = (d[11] << 8 | d[12]) / 10
        s["case_c"] = _signed(d[13] << 8 | d[14])
        s["room_c"] = _signed(d[32] << 8 | d[33]) / 10
        if d[44] == 6:
            s["max_level"] = 5
        elif d[17] == 0xF0:
            s["max_level"] = 4
        if d[37] == 1:
            s["co_ppm"] = d[38] << 8 | d[39]
    else:
        s["fault"] = d[17] if v66 else d[4]
        if s["mode"] == LEVEL:
            s["level"] = d[9]
        else:
            s["level"] = d[10] + 1
            if s["mode"] == TEMPERATURE:
                s["target_c"] = d[9]
        s["volts"] = (d[12] << 8 | d[11]) / 10
        s["case_c"] = _signed(d[14] << 8 | d[13])
        s["room_c"] = _signed(d[16] << 8 | d[15])
    if s["volts"] > 60 or not -60 <= s["room_c"] <= 120:
        return None                              # nonsense: not the message we think it is
    s["level"] = clamp(s["level"], MIN_LEVEL, s["max_level"])
    if s["target_c"] is not None:
        s["target_c"] = clamp(s["target_c"], MIN_C, MAX_C)
    return s


def burning(s: dict) -> bool:
    """Is there, or could there be, a flame?"""
    return bool(s["on"]) or s["step"] in (1, 2, 3)


def fault_text(s: dict) -> str:
    code = s["fault"]
    return "" if not code else FAULTS[s["format"][:4]].get(code, f"fault code {code}")


# A 12 V supply at rest, while the glow plug pulls 10 A or more, and while the heater just runs: (low, very low).
# VEVOR's manuals for this family ask for at least 10 V. Seen on a real heater with a tired battery: 10.0 V while it
# lit, and it did light, then 11.1 V four minutes into running. 24 V heaters: the same, doubled.
REST_LOW, LIGHTING, RUNNING = 12.2, (10.5, 10.0), (11.5, 10.8)


def supply(s: dict) -> tuple[str, str]:
    """(level, words) for the supply voltage: "" when it's fine."""
    v, now = s["volts"] / 2 if s["volts"] > 17 else s["volts"], f"{s['volts']:.1f} V"
    lighting = s["step"] in (1, 2)
    if s["on"] or s["step"] in (1, 2, 3, 4):
        low, very_low = LIGHTING if lighting else RUNNING
        if v < very_low:
            return "bad", (f"The battery is down to {now}. The heater can cut out, and if the power goes while it's hot, its fan can't cool it. "
                           "Switch it off soon and leave the battery connected until the fan stops.")
        if v < low:
            return "warn", (f"The battery dips to {now} while the heater lights. It should come back up once it burns." if lighting else
                            f"The battery is low: {now} while the heater runs. Charge it fully before the next start.")
    elif v < REST_LOW:
        return "warn", f"The battery is low: {now} before a start, and a start pulls it down further."
    return "", ""


def looks_like_heater(name: str, uuids) -> bool:
    return name.lower().startswith(NAME_STARTS) or SERVICE in uuids


def family(uuids) -> str:
    """What another kind of heater this may be, by the services it names."""
    return next((OTHER[u[4:8]] for u in uuids if u[4:8] in OTHER and u.endswith("-0000-1000-8000-00805f9b34fb")), "")
