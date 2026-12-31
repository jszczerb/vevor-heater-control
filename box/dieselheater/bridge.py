"""The Bluetooth to Wi-Fi bridge: a small board near the heater, used like another Bluetooth adapter.

Every message is signed with a key that only this box and the bridge have (HMAC-SHA256). The bridge gives itself a
new number at each start and orders count up, so a recorded message can't be used again. Nothing is fixed: the bridge
is found on the home network by asking for it, and only the right one can answer.

The bridge's own program is in ../../bridge, and says what each message looks like.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import struct
import time
import zlib
from pathlib import Path

from . import store
from .bluez import BtError

log = logging.getLogger(__name__)
PORT = 8441
STATUS, ON, OFF, MODE, TARGET, LIMIT, HEATER, SCAN, FOUND, LEND, UPDATE, INFO = range(1, 13)
BY_PHONE = 64            # added to what was done last, when a phone did it over the bridge's Bluetooth
OK, AGAIN, STALE, NOT_CONNECTED, NO_READING, ALREADY_ON, COOLING, BAD, TIMED, NOT_SENT, RUNNING, NO_HEATER = range(12)
WORDS = {NOT_CONNECTED: "The bridge isn't connected to the heater right now.", NO_READING: "The bridge has no fresh reading from the heater.",
         ALREADY_ON: "The heater is already on.", COOLING: "The heater is still cooling down. Try again in a few minutes.",
         TIMED: "The bridge is keeping a time limit for the heater. Switch it off first.", RUNNING: "The heater has to be off for that.",
         NOT_SENT: "The bridge couldn't pass that on. Try again.", NO_HEATER: "The bridge has no heater set.", BAD: "The bridge didn't accept that."}
LINKS = {0: "none", 1: "looking", 2: "connecting", 3: "connected", 4: "lent", 5: "wrong"}
FAMILY_BITS = ("ffe0", "fff0", "bd39", "a201", "fd50")
PROGRAM = Path(__file__).with_name("board")          # what goes on the board
SETUP_AT = 0x12000


class Gone(BtError):
    def __init__(self):
        super().__init__("Gone", "The Wi-Fi bridge isn't answering.")


def newest() -> dict:
    """The bridge program that came with this app: version, size, sha256."""
    try:
        return json.loads((PROGRAM / "program.json").read_text())
    except (OSError, ValueError):
        return {}


def setup_block(name: str, password: str, key: bytes) -> bytes:
    """What's written on the board over USB: the Wi-Fi to join and the key it shares with this box."""
    n, w = name.encode(), password.encode()
    if not 1 <= len(n) <= 32:
        raise ValueError("A Wi-Fi name has 1 to 32 characters.")
    if w and not 8 <= len(w) <= 64:
        raise ValueError("A Wi-Fi password has 8 to 63 characters.")
    d = b"DHBSETUP" + bytes([1, len(n)]) + n.ljust(32, b"\0") + bytes([len(w)]) + w.ljust(64, b"\0") + key
    return d + struct.pack("<I", zlib.crc32(d))


def networks() -> list[ipaddress.IPv4Interface]:
    """The home networks this box is on. Tailscale and the inside networks of containers aren't."""
    out = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for name in sorted(os.listdir("/sys/class/net")):    # not socket.if_nameindex(): the service may not use netlink
            if name == "lo" or name.startswith(("tailscale", "docker", "br-", "veth", "virbr", "tun", "wg", "zt", "ppp")):
                continue
            try:
                ask = struct.pack("256s", name.encode()[:15])
                ip, mask = (socket.inet_ntoa(fcntl.ioctl(s.fileno(), what, ask)[20:24]) for what in (0x8915, 0x891B))
                out.append(ipaddress.IPv4Interface(f"{ip}/{mask}"))
            except OSError:                      # no IPv4 there
                pass
    return out


class Bridge(asyncio.DatagramProtocol):
    def __init__(self):
        self.conf = store.read("bridge.json", {})        # id, key, at
        self.key = bytes.fromhex(self.conf.get("key", "")) if self.conf else b""
        self.out: asyncio.DatagramTransport | None = None
        self.waiting: dict[bytes, asyncio.Future] = {}
        self.start, self.count = bytes(8), 0
        self.heard = -1e9
        self.state: dict = {}
        self.swept = -1e9
        self.at: tuple[str, int] | None = None
        fixed = os.environ.get("HEATER_BRIDGE_AT", "")   # for tests
        self.fixed = (fixed.rsplit(":", 1)[0], int(fixed.rsplit(":", 1)[1])) if fixed else None
        self.lock = asyncio.Lock()

    @property
    def there(self) -> bool:
        return bool(self.key)

    @property
    def answers(self) -> bool:
        return self.there and asyncio.get_running_loop().time() - self.heard < 20

    def as_adapter(self) -> dict:
        return {"path": "bridge", "hci": "", "address": "BRIDGE-" + self.conf["id"], "usb": "", "product": "Touch panel (Wi-Fi bridge)" if self.state.get("screen") else "Wi-Fi bridge", "external": True,
                "powered": True, "links": 0, "bridge": True}

    # --- messages ---------------------------------------------------------------------------------
    def sign(self, d: bytes) -> bytes:
        return d + hmac.new(self.key, d, hashlib.sha256).digest()[:16]

    def pack(self, op: int, data: bytes) -> tuple[bytes, bytes]:
        me = os.urandom(8)
        self.count = max(self.count + 1, int(time.time() * 1000))
        return me, self.sign(b"DHB1" + bytes([op]) + me + self.start + struct.pack("<QH", self.count, len(data)) + data)

    def datagram_received(self, d: bytes, at) -> None:
        if len(d) < 40 or d[:4] != b"DHR1" or not hmac.compare_digest(self.sign(d[:-16]), d):
            return
        f = self.waiting.get(d[5:13])
        if f and not f.done():
            f.set_result((d[13:21], d[21], d[24:-16], at))

    def error_received(self, e) -> None:
        log.debug("network: %s", e)

    async def open(self) -> None:
        if self.out is None or self.out.is_closing():
            self.out, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", 0), allow_broadcast=True)

    def throw(self, d: bytes, at) -> None:
        try:
            self.out.sendto(d, at)
        except OSError as e:                     # the network is away for a moment
            log.debug("network: %s", e)

    async def order(self, op: int, data: bytes = b"", wait: float = 1.0, tries: int = 4) -> tuple[int, bytes]:
        """One order and its answer. Sent again when nothing comes back; the bridge does each order only once."""
        if not self.there:
            raise Gone
        async with self.lock:
            await self.open()
            for _ in range(4):
                if not self.at and not await self.find():
                    raise Gone
                me, d = self.pack(op, data)
                f = self.waiting[me] = asyncio.get_running_loop().create_future()
                try:
                    for _ in range(tries):
                        self.throw(d, self.at)
                        try:
                            start, code, got, at = await asyncio.wait_for(asyncio.shield(f), wait)
                            break
                        except asyncio.TimeoutError:
                            pass
                    else:
                        self.at = None
                        raise Gone
                finally:
                    self.waiting.pop(me, None)
                self.heard, self.start = asyncio.get_running_loop().time(), start
                if code == STALE:
                    self.count = max(self.count, struct.unpack("<Q", got)[0])
                if code not in (AGAIN, STALE):
                    if op not in (SCAN, FOUND, UPDATE):
                        self.state = self.read(got)
                    return code, got
            raise Gone

    async def find(self) -> bool:
        """Ask for the bridge where it was, then on the whole home network, then at each address in it."""
        await self.open()
        me, d = self.pack(STATUS, b"\0")
        loop = asyncio.get_running_loop()
        f = self.waiting[me] = loop.create_future()

        async def came(s: float) -> bool:
            await asyncio.wait([f], timeout=s)
            return f.done()
        try:
            if self.fixed:
                self.throw(d, self.fixed)
                await came(2)
            else:
                nets = networks()
                if self.conf.get("at"):
                    self.throw(d, (self.conf["at"], PORT))
                for n in nets * 2:
                    self.throw(d, (str(n.network.broadcast_address), PORT))
                if not await came(2) and loop.time() - self.swept > 90:      # a router or a firewall may drop the shout above
                    self.swept = loop.time()
                    every = [str(ip) for n in nets if n.network.prefixlen >= 22 for ip in n.network.hosts() if ip != n.ip]
                    doors = []
                    try:
                        for i in range(0, len(every), 64):       # a few at a time: messages to empty addresses block the way out for a while
                            door, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", 0))
                            doors.append(door)
                            for k, ip in enumerate(every[i:i + 64]):
                                door.sendto(d, (ip, PORT))
                                if k % 4 == 3:           # slowly, so a small board doesn't miss its own one
                                    await asyncio.sleep(0.02)
                            if f.done():
                                break
                        await came(2.5)
                    finally:
                        for door in doors:
                            door.close()
            if not f.done():
                return False
            self.start, _, _, at = f.result()
            self.at, self.heard = at[:2], loop.time()
            if not self.fixed and self.conf.get("at") != at[0]:
                self.conf["at"] = at[0]
                store.write("bridge.json", self.conf)
            return True
        finally:
            self.waiting.pop(me, None)

    @staticmethod
    def read(d: bytes) -> dict:
        if len(d) < 36 or len(d) < 36 + d[35]:
            return {}
        up, link, rssi, flags, why, offs, left = struct.unpack("<IBbBBBI", d[8:21])
        seq, age, n = struct.unpack("<IIB", d[27:36])
        more = d[36 + n:]                        # from bridge 1.1.0 on: has it a touch panel, and what was done there
        acts, act, act_age = struct.unpack("<BBI", more[1:7]) if len(more) >= 7 else (0, 0, 0)
        return {"screen": bool(more[:1] and more[0]), "acts": acts, "act": act, "act_age": act_age, "version": ".".join(map(str, d[:3])), "wifi": struct.unpack("b", d[3:4])[0], "reset": d[4], "update": d[5], "percent": d[6], "on_trial": bool(d[7]),
                "up": up, "link": LINKS.get(link, "none"), "signal": rssi, "off_wanted": bool(flags & 1), "timed": bool(flags & 2), "restarted": bool(flags & 4),
                "why": why, "offs": offs, "left": left, "address": ":".join(f"{x:02X}" for x in d[21:27]), "seq": seq, "age": age / 1000, "frame": d[36:36 + n]}

    # --- what the app asks of it --------------------------------------------------------------------
    async def heater(self, address: str, pin: int) -> int:
        return (await self.order(HEATER, bytes.fromhex(address.replace(":", "")) + b"\0" + struct.pack("<H", pin)))[0]

    async def let_go(self) -> int:
        return (await self.order(HEATER, bytes(7) + struct.pack("<H", 1234)))[0]

    async def found(self) -> list[dict]:
        out, total = [], 1
        while len(out) < total:
            _, d = await self.order(FOUND, bytes([len(out)]))
            total, i, before = d[0], 1, len(out)
            while i + 10 <= len(d):
                n = d[i + 9]
                bits = d[i + 8]
                out.append({"address": ":".join(f"{x:02X}" for x in d[i:i + 6]), "signal": struct.unpack("b", d[i + 7:i + 8])[0],
                            "ids": [f"0000{f}-0000-1000-8000-00805f9b34fb" for k, f in enumerate(FAMILY_BITS) if bits >> k & 1],
                            "name": "".join(c for c in d[i + 10:i + 10 + n].decode("utf-8", "replace") if c.isprintable())})
                i += 10 + n
            if len(out) == before:
                break
        return out

    async def update(self, port: int) -> int:
        new = newest()
        return (await self.order(UPDATE, struct.pack("<IH", new["size"], port) + bytes.fromhex(new["sha256"])))[0]
