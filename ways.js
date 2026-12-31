// The ways this page reaches the heater, besides Bluetooth straight to it:
//  - over Wi-Fi, through the Diesel Heater app on a box at home (which may have a Wi-Fi bridge at the heater)
//  - by Bluetooth through that bridge, when the Wi-Fi is down. The heater takes one connection, and the bridge has it.
// A start is sent once and never again by itself. Only Off may be repeated.

export const BRIDGE_SERVICE = "b8d30001-6c1f-4f0a-9d6e-7a1c5e2f4a10";
export const BRIDGE_CHAR = "b8d30002-6c1f-4f0a-9d6e-7a1c5e2f4a10";
export const OP = { STATUS: 1, ON: 2, OFF: 3, MODE: 4, TARGET: 5, LIMIT: 6 };
const WRONG_PIN = 32;
export const ANSWERS = {
  0: "Done.", 3: "The bridge isn't connected to the heater right now.", 4: "There's no fresh reading from the heater yet. Wait a moment.",
  5: "It's on already.", 6: "It's still cooling down. Wait until it's off.", 7: "The bridge didn't take that.", 8: "It's being switched off.",
  9: "The heater's connection is busy. Try again in a moment.", 10: "The bridge is loading a new program. Wait a minute.", 11: "The bridge has no heater yet. Set it up in the box's app first.",
  32: "The bridge doesn't know that heater PIN. It's under Settings and details.",
};

const u32 = (n) => [n & 255, (n >> 8) & 255, (n >> 16) & 255, (n >>> 24) & 255];
const get32 = (d, i) => (d[i] | (d[i + 1] << 8) | (d[i + 2] << 16) | (d[i + 3] << 24)) >>> 0;

export function bridgeOrder(op, pin, data = []) {
  if (!Object.values(OP).includes(op)) throw new Error("Command not allowed");
  pin = Number(pin);
  if (!Number.isInteger(pin) || pin < 0 || pin > 9999) throw new Error("PIN must be 0 to 9999");
  if (op === OP.ON && !(data > 0)) throw new Error("A start through the bridge needs a time");
  return Uint8Array.from([op, pin & 255, pin >> 8, ...(op === OP.ON || op === OP.LIMIT ? u32(data) : [].concat(data))]);
}

// Puts the pieces of an answer together. feed() gives the whole answer with the last piece, else null.
export class Pieces {
  constructor() { this.got = []; this.next = 0; }
  feed(p) {
    const i = p[0] & 127;
    if (i === 0) { this.got = []; this.next = 0; }
    if (i !== this.next) { this.next = -1; return null; }        // one got lost: wait for the next answer
    this.next++; this.got.push(...p.slice(1));
    if (!(p[0] & 128)) return null;
    this.next = -1;
    return parseAnswer(Uint8Array.from(this.got));
  }
}

export function parseAnswer(a) {
  if (a.length < 3 || a[0] !== 1) return null;
  const r = { op: a[1], result: a[2], ok: a[2] === 0, text: ANSWERS[a[2]] || "The bridge didn't do that.", wrongPin: a[2] === WRONG_PIN };
  const s = a.slice(3);
  if (s.length < 28 || s.length < 28 + s[27]) return r;
  const age = get32(s, 23);
  return { ...r, connected: s[4] === 3, offWanted: !!(s[6] & 1), timed: !!(s[6] & 2), left: get32(s, 9), age, frame: s.slice(28, 28 + s[27]), fresh: s[4] === 3 && s[27] > 0 && age < 10000 };
}

// --- a box at home ------------------------------------------------------------------------------------
export function boxAddress(text) {
  text = String(text || "").trim();
  if (!text) return null;
  try {
    const u = new URL(/^https?:\/\//i.test(text) ? text : "http://" + text);
    if (!/^https?:$/.test(u.protocol) || u.username || u.password) return null;
    if (u.protocol === "http:" && !u.port && !/:80(\/|$)/.test(text)) u.port = "8440";
    return u.origin;
  } catch { return null; }
}

export async function mayAsk() {                 // "granted", "prompt", "denied", or "" when this browser doesn't say
  for (const name of ["local-network", "local-network-access"]) {
    try { return (await navigator.permissions.query({ name })).state; } catch { /* another name, or no such rule here */ }
  }
  return "";
}

export class Box {
  constructor(address) { this.address = address; this.plain = !address.startsWith("http://"); }

  // A page from the web may ask a device at home only when it says so and the person allows it once.
  async ask(path, init = {}, wait = 5000) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), wait);
    try {
      const o = { cache: "no-store", credentials: "omit", ...init, signal: stop.signal };
      const r = await fetch(this.address + path, this.plain ? o : { ...o, targetAddressSpace: "local" });
      const got = await r.json();
      if (typeof got !== "object" || !got) throw new Error("not an answer");
      return got;
    } finally { clearTimeout(timer); }
  }
  async status(house = "", wait = 5000) {
    try {
      const d = await this.ask("/api/status" + (house ? "?house=" + encodeURIComponent(house) : ""), {}, wait);
      if (d.app !== "diesel-heater") throw new Error("not the heater app");
      return d;
    } catch (e) {
      if (e.name === "TypeError" && this.address.startsWith("http://")) this.plain = !this.plain;     // some home addresses count as public ones; next time without the hint
      throw e;
    }
  }
  // Sent once. When no answer comes, nobody knows whether it arrived, so the readings decide.
  async order(order, house = "") {
    try {
      return await this.ask("/api/do", { method: "POST", headers: { "Content-Type": "application/json", "X-Diesel-Heater": "1" }, body: JSON.stringify({ ...order, house }) }, 60000);
    } catch { return { ok: false, lost: true, text: "The box stopped answering, so it isn't clear whether that arrived. Check the readings before trying again." }; }
  }
}

export const fromHex = (h) => Uint8Array.from((h || "").match(/[0-9a-f]{2}/gi) || [], (x) => parseInt(x, 16));

// Which house to look at: the one picked before, else the box's own when the heater is there, else the first one with a heater.
export function pickHouse(d, before = "") {
  const all = d.houses || [], mine = all.find((h) => h.here);
  if (before && all.some((h) => h.id === before && h.heater)) return before;
  if (d.here && d.heater?.has_heater) return mine?.id || "";
  return all.find((h) => h.heater)?.id || "";
}
