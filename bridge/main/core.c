#include "core.h"
#include <string.h>

#define S 1000ULL
#define FRESH (10 * S)
#define MAX_RUN_S (12 * 3600)
#define ALONE (600 * S)       // after a restart in a timed run, how long to wait for the box

static void put32(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }
static uint32_t get32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

// AA 55 | PIN/100 | PIN%100 | command | argument low, high | checksum. Anything but the four commands is refused.
bool core_command(uint8_t o[8], uint8_t cmd, uint16_t arg, uint16_t pin) {
    if (cmd < 1 || cmd > 4 || pin > 9999) return false;
    uint8_t b[8] = {0xAA, 0x55, pin / 100, pin % 100, cmd, arg & 0xFF, arg >> 8, 0};
    b[7] = b[2] + b[3] + b[4] + b[5] + b[6];
    memcpy(o, b, 8);
    return true;
}

static bool send(core_t *c, uint8_t cmd, uint16_t arg, bool urgent) {
    uint8_t b[8];
    return c->link == LINK_CONNECTED && core_command(b, cmd, arg, c->s.pin) && c->call.heater_write(b, urgent);
}

static bool has_heater(const core_t *c) {
    static const uint8_t none[6];
    return memcmp(c->s.addr, none, 6) != 0;
}

uint32_t core_left(const core_t *c, uint64_t now) { return c->s.run && c->run_end > now ? (c->run_end - now + S - 1) / S : 0; }

static void save(core_t *c, uint64_t now) {
    c->s.left_s = core_left(c, now);
    c->saved_at = now;
    c->call.save(&c->s);
}

static void limit(core_t *c, uint32_t s, uint64_t now) {
    c->s.run = s > 0;
    c->run_end = now + s * S;
    c->run_since = now;
    c->restored = false;
    save(c, now);
}

static void want_off(core_t *c, uint8_t why, uint64_t now) {
    c->s.off_wanted = 1;
    c->s.run = 0;
    c->restored = false;
    c->why = why;
    if (why != WHY_ORDER) c->offs++;
    c->calm = 0;
    save(c, now);
    c->off_at = send(c, 3, 0, true) ? now : 0;
}

void core_init(core_t *c, const saved_t *kept, core_calls_t call, uint64_t now) {
    memset(c, 0, sizeof *c);
    c->call = call;
    c->boot_at = now;
    if (kept && kept->version == 1) c->s = *kept;
    else c->s = (saved_t){.version = 1, .pin = 1234};
    if (c->s.run) {           // the time without power isn't known, so the run can only have become shorter
        c->run_end = now + (c->s.left_s > MAX_RUN_S ? MAX_RUN_S : c->s.left_s) * S;
        c->run_since = now;
        c->restored = true;
    }
    c->saved_at = now;
    c->link = has_heater(c) ? LINK_LOOKING : LINK_NONE;
}

void core_link(core_t *c, uint8_t link) {
    if (link == LINK_CONNECTED && c->link != LINK_CONNECTED) c->polled_at = 0, c->off_at = 0;
    c->link = link;
}

bool core_burning(const core_t *c) { return c->have && (c->on || (c->step >= 1 && c->step <= 3)); }

void core_frame(core_t *c, const uint8_t *raw, int len, uint64_t now) {
    static const char key[] = "password";
    uint8_t d[FRAME_MAX];
    if (len <= 0) return;
    if (len > FRAME_MAX) len = FRAME_MAX;
    memcpy(c->frame, raw, len);
    c->frame_len = len;
    c->frame_seq++;
    c->frame_at = now;
    memcpy(d, raw, len);
    if (len >= 48 && !(d[0] == 0xAA && (d[1] == 0x55 || d[1] == 0x66)))
        for (int i = 0; i < 48; i++) d[i] ^= key[i % 8];
    if (len < 18 || d[0] != 0xAA || (d[1] != 0x55 && d[1] != 0x66)) return;
    c->have = true;
    c->on = d[3] != 0;
    c->step = d[5];
    c->mode = d[8];
    c->good_at = now;
    if (core_burning(c)) c->calm = 0;
    else if (c->calm < 255) c->calm++;
    if (c->calm >= 3) {       // the heater itself says it's off, three times in a row
        bool changed = false;
        if (c->s.off_wanted) c->s.off_wanted = 0, changed = true;
        if (c->s.run && now - c->run_since > 30 * S) c->s.run = 0, c->restored = false, changed = true;
        if (changed) save(c, now);
    }
}

void core_heard(core_t *c, uint64_t now) {
    c->heard_at = now;
    c->restored = false;
}

static bool fresh(const core_t *c, uint64_t now) { return c->have && now - c->good_at < FRESH; }

uint8_t core_order(core_t *c, uint8_t op, const uint8_t *in, int len, uint64_t now) {
    switch (op) {
    case OP_STATUS:
        if (len != 1) return BAD;
        if (in[0]) {
            if (!send(c, 1, 0, false)) return c->link == LINK_CONNECTED ? NOT_SENT : NOT_CONNECTED;
            c->polled_at = now;
        }
        return DONE;
    case OP_ON: {
        if (len != 4 || get32(in) > MAX_RUN_S) return BAD;
        if (c->link != LINK_CONNECTED) return NOT_CONNECTED;
        if (!fresh(c, now)) return NO_READING;
        if (c->on) return ALREADY_ON;
        if (c->step == 4) return COOLING;
        c->s.off_wanted = 0;
        c->calm = 0;
        limit(c, get32(in), now);             // kept before the flame, so a restart one moment later still ends in off
        if (send(c, 3, 1, false)) return DONE;
        limit(c, 0, now);
        return NOT_SENT;
    }
    case OP_OFF:
        if (!has_heater(c)) return NO_HEATER;
        want_off(c, WHY_ORDER, now);
        return c->link == LINK_CONNECTED ? DONE : NOT_CONNECTED;
    case OP_MODE:
        if (len != 1 || in[0] < 1 || in[0] > 2) return BAD;
        if (c->link != LINK_CONNECTED) return NOT_CONNECTED;
        return send(c, 2, in[0], false) ? DONE : NOT_SENT;
    case OP_TARGET:                           // a level (1 to 10), or a temperature in the heater's own unit: 8 to 36 °C, 46 to 97 °F
        if (len != 1 || in[0] < 1 || in[0] > 97 || (in[0] > 36 && in[0] < 46)) return BAD;
        if (c->link != LINK_CONNECTED) return NOT_CONNECTED;
        if (c->have && c->mode == 1 && in[0] > 10) return BAD;
        return send(c, 4, in[0], false) ? DONE : NOT_SENT;
    case OP_LIMIT:
        if (len != 4 || get32(in) > MAX_RUN_S) return BAD;
        if (c->s.off_wanted) return TIMED;    // off is on its way, and a new time doesn't stop that
        if (get32(in) || c->s.run) {
            uint64_t since = c->s.run ? c->run_since : now;
            limit(c, get32(in), now);
            c->run_since = since;
        }
        return DONE;
    case OP_HEATER: {
        if (len != 9 || (in[7] | in[8] << 8) > 9999) return BAD;
        bool same = !memcmp(c->s.addr, in, 6);
        if (!same && (c->s.run || c->s.off_wanted)) return TIMED;
        if (same && c->s.type == in[6] && c->s.pin == (in[7] | in[8] << 8)) return DONE;
        memcpy(c->s.addr, in, 6);
        c->s.type = in[6];
        c->s.pin = in[7] | in[8] << 8;
        if (!same) c->have = false, c->frame_len = 0, c->calm = 0;
        save(c, now);
        return DONE;
    }
    case OP_LEND:
        if (len != 2 || (in[0] | in[1] << 8) > 3600) return BAD;
        if (c->s.run || c->s.off_wanted) return TIMED;
        c->lent_until = now + (in[0] | in[1] << 8) * S;
        return DONE;
    case OP_UPDATE:
        return core_burning(c) || c->s.run || c->s.off_wanted ? RUNNING : DONE;
    }
    return BAD;
}

// The box reads from the count that someone was at the panel, and takes over what they did.
uint8_t core_touched(core_t *c, uint8_t op, const uint8_t *in, int len, uint64_t now) {
    if (op != OP_ON && op != OP_OFF && op != OP_MODE && op != OP_TARGET && op != OP_LIMIT) return BAD;
    if ((op == OP_ON || op == OP_LIMIT) && (len != 4 || !get32(in))) return BAD;      // at the panel there's always a time limit
    uint8_t r = core_order(c, op, in, len, now);
    if (r == DONE || (op == OP_OFF && r == NOT_CONNECTED)) c->acts++, c->act = op, c->act_at = now;
    return r;
}

void core_tick(core_t *c, uint64_t now) {
    if (c->s.run && now >= c->run_end) want_off(c, WHY_TIME, now);
    else if (c->s.run && c->restored && now - c->boot_at > ALONE) want_off(c, WHY_RESTART, now);
    else if (c->s.run && now - c->saved_at >= 60 * S) save(c, now);
    if (c->link != LINK_CONNECTED) return;
    if (c->s.off_wanted && (!c->off_at || now - c->off_at >= 5 * S) && (!c->calm || !c->have) && send(c, 3, 0, true)) c->off_at = now;
    if ((!c->polled_at || now - c->polled_at >= (c->s.off_wanted ? 1 : 3) * S) && send(c, 1, 0, false)) c->polled_at = now;
}

bool core_wants_link(const core_t *c, uint64_t now) { return has_heater(c) && now >= c->lent_until; }

bool core_may_restart(const core_t *c, uint64_t now) {
    return !c->s.run && !c->s.off_wanted && !(core_burning(c) && now - c->good_at < 3600 * S);
}

int core_status(const core_t *c, uint8_t *o, uint64_t now) {
    put32(o, (now - c->boot_at) / S);
    o[4] = c->link;
    o[5] = (uint8_t)c->rssi;
    o[6] = c->s.off_wanted | c->s.run << 1 | (c->restored && c->s.run) << 2;
    o[7] = c->why;
    o[8] = c->offs;
    put32(o + 9, core_left(c, now));
    memcpy(o + 13, c->s.addr, 6);
    put32(o + 19, c->frame_seq);
    uint64_t age = c->frame_seq ? now - c->frame_at : 0xFFFFFFFF;
    put32(o + 23, age > 0xFFFFFFFF ? 0xFFFFFFFF : age);
    o[27] = c->frame_len;
    memcpy(o + 28, c->frame, c->frame_len);
    uint8_t *e = o + 28 + c->frame_len;       // newer than the rest, so at the end
    e[0] = c->screen;
    e[1] = c->acts;
    e[2] = c->act;
    put32(e + 3, c->act_at ? (now - c->act_at) / S : 0);
    return 35 + c->frame_len;
}
