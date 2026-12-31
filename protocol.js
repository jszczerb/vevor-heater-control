// Heater Bluetooth protocol for the common "AirHeaterBLE" controller board
// used in many VEVOR-style diesel heaters.
// Byte layouts follow the open-source projects diesel-heater-ble (MIT) and
// vevor-heater-ble. Only four commands are ever sent:
//   1 = read status, 2 = set mode, 3 = on/off, 4 = set level or temperature.
// Nothing here touches pump, fuel, altitude or calibration settings.

export const SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb";
export const CHAR_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb";
// Services of other heater families, used only to recognise them and say so.
export const OTHER_SERVICES = {
  "0000fff0-0000-1000-8000-00805f9b34fb": "Hcalory (older)",
  "0000bd39-0000-1000-8000-00805f9b34fb": "Hcalory (newer)",
};

export const CMD = { STATUS: 1, MODE: 2, POWER: 3, TARGET: 4 };
export const MODE = { LEVEL: 1, TEMPERATURE: 2 };
export const LIMITS = { minLevel: 1, maxLevel: 10, minTempC: 8, maxTempC: 36 };

const KEY = [112, 97, 115, 115, 119, 111, 114, 100]; // "password"

export const STEP_NAMES = {
  0: "Standby", 1: "Self-test", 2: "Igniting", 3: "Heating",
  4: "Cooling down", 6: "Fan only",
};
export const MODE_NAMES = { 0: "Manual", 1: "Level", 2: "Temperature", 3: "Fan only", 4: "Max heat" };
// The two status formats number their faults differently.
export const ERROR_NAMES = {
  AA55: { 1: "E1 Startup failure", 2: "E2 Lack of fuel", 3: "E3 Supply voltage out of range", 4: "E4 Outlet sensor fault",
    5: "E5 Inlet sensor fault", 6: "E6 Fuel pump fault", 7: "E7 Fan fault", 8: "E8 Ignition unit fault", 9: "E9 Overheating",
    10: "E10 Overheat sensor fault", 11: "E11 CO warning", 50: "Low battery" },
  AA66: { 1: "E1 Supply voltage out of range", 2: "E2 Low battery", 3: "E3 Ignition unit fault", 4: "E4 Fuel pump fault",
    5: "E5 Overheating", 6: "E6 Fan fault", 7: "E7 Air inlet sensor fault", 8: "E8 Lack of fuel or flame out",
    9: "E9 Overheat sensor fault", 10: "E10 Startup failed twice", 11: "E11 CO warning" },
};
export const errorName = (format, code) => ERROR_NAMES[format.slice(0, 4)][code] || "Error code " + code;

// Supply voltage: null when fine, else { level, text, note }. Lighting pulls 10 A or more, so it has its own limits.
// Same limits as the box version (24 V heaters: doubled).
export function supplyWarning(s) {
  const v = s.voltage > 17 ? s.voltage / 2 : s.voltage, now = s.voltage.toFixed(1) + " V", lighting = [1, 2].includes(s.step);
  if (s.on || [1, 2, 3, 4].includes(s.step)) {
    const [low, veryLow] = lighting ? [10.5, 10.0] : [11.5, 10.8];
    if (v < veryLow) return { level: "bad", text: "Battery down to " + now, note: "The heater can cut out, and if the power goes while it's hot, its fan can't cool it. Turn it off soon and leave the battery connected until the fan stops." };
    if (v < low) return { level: "warn", text: "Battery low: " + now, note: lighting ? "It dips while the heater lights. It should come back up once it burns." : "Charge the battery fully before the next start." };
  } else if (v < 12.2) return { level: "warn", text: "Battery low: " + now, note: "A start pulls it down further. Charge it first, or use a stronger supply." };
  return null;
}

export function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, Math.round(v))); }

// 8-byte command: AA 55 | pin/100 | pin%100 | cmd | arg lo | arg hi | checksum
export function buildCommand(command, argument, pin) {
  if (![1, 2, 3, 4].includes(command)) throw new Error("Command not allowed");
  pin = Number(pin);
  if (!Number.isInteger(pin) || pin < 0 || pin > 9999) throw new Error("PIN must be 0 to 9999");
  const p = new Uint8Array(8);
  p[0] = 0xaa; p[1] = 0x55;
  p[2] = Math.floor(pin / 100); p[3] = pin % 100;
  p[4] = command & 0xff;
  p[5] = argument & 0xff; p[6] = (argument >> 8) & 0xff;
  p[7] = (p[2] + p[3] + p[4] + p[5] + p[6]) & 0xff;
  return p;
}

export const commands = {
  status: (pin) => buildCommand(CMD.STATUS, 0, pin),
  on: (pin) => buildCommand(CMD.POWER, 1, pin),
  off: (pin) => buildCommand(CMD.POWER, 0, pin),
  mode: (mode, pin) => {
    if (mode !== MODE.LEVEL && mode !== MODE.TEMPERATURE) throw new Error("Mode not allowed");
    return buildCommand(CMD.MODE, mode, pin);
  },
  level: (lvl, pin, max = LIMITS.maxLevel) => buildCommand(CMD.TARGET, clamp(lvl, LIMITS.minLevel, max), pin),
  // tempUnit 1 means the heater itself works in Fahrenheit.
  tempC: (c, pin, tempUnit = 0) => {
    const tc = clamp(c, LIMITS.minTempC, LIMITS.maxTempC);
    return buildCommand(CMD.TARGET, tempUnit === 1 ? Math.round(tc * 9 / 5 + 32) : tc, pin);
  },
};

function xor(data) {
  const d = Uint8Array.from(data);
  for (let i = 0; i < d.length && i < 48; i++) d[i] ^= KEY[i % 8];
  return d;
}
const s16 = (v) => (v > 32767 ? v - 65536 : v);
const fToC = (f) => Math.round((f - 32) * 5 / 9);

// Returns { format, state } or null when the packet isn't recognised.
export function parseStatus(raw) {
  let d = Uint8Array.from(raw);
  let encrypted = false;
  if (d.length >= 48 && !(d[0] === 0xaa && (d[1] === 0x55 || d[1] === 0x66))) {
    d = xor(d); encrypted = true;
  }
  if (d[0] !== 0xaa || (d[1] !== 0x55 && d[1] !== 0x66)) return null;
  const v66 = d[1] === 0x66;
  const s = {};
  s.on = d[3] === 1;
  s.step = d[5];
  s.mode = d[8];
  if (!encrypted) {
    if (d.length < (v66 ? 18 : 17)) return null;
    s.error = v66 ? d[17] : d[4];
    if (s.mode === MODE.LEVEL) s.level = d[9];
    else if (s.mode === MODE.TEMPERATURE) { s.setTempC = d[9]; s.level = d[10] + 1; }
    else if (s.mode === 0) s.level = d[10] + 1;
    s.voltage = (d[12] * 256 + d[11]) / 10;
    s.caseTempC = s16(d[14] * 256 + d[13]);
    s.roomTempC = s16(d[16] * 256 + d[15]);
    s.tempUnit = 0;
  } else {
    s.error = v66 ? d[35] : d[4];
    s.tempUnit = (d[27] & 0x0f) === 1 ? 1 : 0;
    s.level = d[10];
    s.setTempC = s.tempUnit === 1 ? fToC(d[9]) : d[9];
    s.voltage = (d[11] * 256 + d[12]) / 10;
    s.caseTempC = s16(d[13] * 256 + d[14]);
    s.roomTempC = s16(d[32] * 256 + d[33]) / 10;
    if (d[44] === 6) s.maxLevel = 5;
    else if (d[17] === 0xf0) s.maxLevel = 4;
    if (d[37] === 1) s.coPpm = (d[38] << 8) | d[39];
  }
  if (s.level !== undefined) s.level = clamp(s.level, LIMITS.minLevel, s.maxLevel || LIMITS.maxLevel);
  if (s.setTempC !== undefined) s.setTempC = clamp(s.setTempC, LIMITS.minTempC, LIMITS.maxTempC);
  const format = (v66 ? "AA66" : "AA55") + (encrypted ? " encrypted" : "");
  return { format, state: s };
}

export const toHex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join(" ");
