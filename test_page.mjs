// node test_page.mjs: the page's own logic, without a browser.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { OP, bridgeOrder, Pieces, boxAddress, fromHex, pickHouse, Box } from "./ways.js";
import { parseStatus, buildCommand } from "./protocol.js";

test("orders for the bridge", () => {
  assert.deepEqual([...bridgeOrder(OP.ON, 1234, 7200)], [2, 0xd2, 4, 0x20, 0x1c, 0, 0]);
  assert.deepEqual([...bridgeOrder(OP.OFF, 1234)], [3, 0xd2, 4]);
  assert.deepEqual([...bridgeOrder(OP.TARGET, 1234, 5)], [5, 0xd2, 4, 5]);
  for (const bad of [0, undefined, []]) assert.throws(() => bridgeOrder(OP.ON, 1234, bad), /needs a time/);
  for (const op of [0, 7, 8, 10, 11, 12]) assert.throws(() => bridgeOrder(op, 1234), /not allowed/);
  assert.throws(() => buildCommand(5, 0, 1234), /not allowed/);
});

const cut = (d) => Array.from({ length: Math.ceil(d.length / 19) }, (_, i) => Uint8Array.from([i | ((i + 1) * 19 >= d.length ? 128 : 0), ...d.slice(i * 19, i * 19 + 19)]));
const answer = (over = {}) => {
  const plain = new Uint8Array(48); plain.set([0xaa, 0x66, 0, 1, 0, 3, 0, 0, 1, 20, 4, 0, 118]); plain[33] = 120;
  const frame = plain.map((b, i) => b ^ "password".charCodeAt(i % 8));
  const s = new Uint8Array(35 + 48); s[4] = 3; s[6] = 2; s[9] = 0x10; s[10] = 0x0e; s[23] = over.age ?? 40; s[24] = over.old ?? 0; s[27] = 48; s.set(frame, 28);
  return Uint8Array.from([1, 1, 0, ...s]);
};
test("answers in pieces", () => {
  const p = new Pieces(), all = cut(answer());
  assert.equal(all.length, 5);
  assert.deepEqual(all.slice(0, 4).map((x) => p.feed(x)), [null, null, null, null]);
  const a = p.feed(all[4]);
  assert.ok(a.ok && a.connected && a.timed && a.fresh); assert.equal(a.left, 3600);
  const { state } = parseStatus(a.frame);
  assert.ok(state.on); assert.equal(state.level, 4); assert.equal(state.voltage, 11.8); assert.equal(state.roomTempC, 12);
  p.feed(all[0]); p.feed(all[2]);                     // one is lost: nothing is made up
  assert.equal(p.feed(all[3]), null); assert.equal(p.feed(all[4]), null);
  assert.equal(all.map((x) => p.feed(x)).at(-1).left, 3600);
  assert.equal(cut(answer({ old: 60 })).map((x) => p.feed(x)).at(-1).fresh, false);
  assert.ok(p.feed(Uint8Array.from([128, 1, 2, 32])).wrongPin);
});

test("addresses", () => {
  assert.equal(boxAddress("192.168.1.20:8440"), "http://192.168.1.20:8440");
  assert.equal(boxAddress(" 192.168.1.20 "), "http://192.168.1.20:8440");
  assert.equal(boxAddress("http://box.local:8440/?x=1"), "http://box.local:8440");
  assert.equal(boxAddress("https://box.example.ts.net"), "https://box.example.ts.net");
  for (const bad of ["", "javascript:alert(1)", "http://a:b@c/", "::::"]) assert.equal(boxAddress(bad), null, bad);
  assert.deepEqual([...fromHex("aa5501")], [170, 85, 1]);
});

test("which house", () => {
  const houses = [{ id: "a", here: true, heater: false }, { id: "b", heater: true }, { id: "c", heater: true }];
  assert.equal(pickHouse({ here: true, heater: { has_heater: false }, houses }), "b");
  assert.equal(pickHouse({ here: true, heater: { has_heater: false }, houses }, "c"), "c");
  assert.equal(pickHouse({ here: true, heater: { has_heater: true }, houses }), "a");
  assert.equal(pickHouse({ here: true, heater: { has_heater: true }, houses: [] }), "");
});

test("an order that gets no answer isn't sent again", async () => {
  let n = 0; globalThis.fetch = async () => { n++; throw new TypeError("Failed to fetch"); };
  const r = await new Box("http://192.168.1.20:8440").order({ do: "on" });
  assert.ok(r.lost && !r.ok); assert.equal(n, 1);
});

test("the kept copy has a new name when a file changed", () => {
  const sw = readFileSync("sw.js", "utf8"), h = createHash("sha256");
  for (const f of ["index.html", "protocol.js", "ways.js", "manifest.webmanifest", "icon.svg"]) h.update(readFileSync(f));
  assert.match(sw, new RegExp('KEEP = "heater-control-' + h.digest("hex").slice(0, 8) + '"'), "put this name in sw.js");
});
