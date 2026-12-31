#include "panel.h"
#include <stdio.h>
#include <string.h>

#define S 1000ULL
#define HOLD (2 * S)
#define IDLE (60 * S)
#define CARD RGB(27, 32, 43)
#define KEY RGB(46, 54, 70)
#define KEY_ON RGB(70, 84, 112)
#define INK RGB(242, 245, 250)
#define DIM RGB(150, 160, 178)
#define ORANGE RGB(255, 122, 40)
#define RED RGB(226, 52, 44)
#define GREEN RGB(62, 200, 120)
#define AMBER RGB(255, 190, 70)
#define BLUE RGB(96, 170, 255)
#define NAVY RGB(30, 92, 190)
#define STRIP 172

static const uint16_t runs[] = {30, 60, 120, 180, 240, 360, 480, 720};        // the same choices as in the app
#define RUNS ((int)(sizeof runs / sizeof *runs))

typedef struct { uint8_t id; int16_t x, y, w, h; } key_t_;

void panel_init(panel_t *p, core_t *c, const prefs_t *kept, void (*keep)(const prefs_t *)) {
    memset(p, 0, sizeof *p);
    p->core = c;
    p->keep = keep;
    if (kept) p->prefs = *kept;
    if (p->prefs.turned > 1) p->prefs.turned = 0;
    if (p->prefs.bright > 2) p->prefs.bright = 0;
    p->want = -1;
    p->run_i = 2;
}

static int16_t i16(const uint8_t *d) { return d[0] | d[1] << 8; }
bool panel_info(panel_t *p, const uint8_t *d, int len, uint64_t now) {
    if (len < 22 || d[0] != 1) return false;
    info_t i = {.at = now, .weather = d[1] & 1, .indoor = d[1] & 2, .day = d[1] & 4, .clock = d[2] | d[3] << 8 | d[4] << 16 | (uint32_t)d[5] << 24,
                .temp = i16(d + 6), .feels = i16(d + 8), .high = i16(d + 10), .low = i16(d + 12), .code = d[14], .chance = d[15],
                .age_min = d[16] | d[17] << 8, .room = i16(d + 18)};
    p->info = i;
    return true;
}

// --- what's going on ------------------------------------------------------------------------------------
static bool chosen(const core_t *c) { static const uint8_t none[6]; return memcmp(c->s.addr, none, 6) != 0; }
static bool reading(const panel_t *p, reading_t *r) { return p->core->have && reading_from(r, p->core->frame, p->core->frame_len); }
static bool fresh(const panel_t *p, uint64_t now) { return p->core->link == LINK_CONNECTED && p->core->have && now - p->core->good_at < 10 * S; }
static bool starting(const panel_t *p, uint64_t now) { return p->start_at && now - p->start_at < 15 * S; }
// Only when the heater itself just said so. Whenever there's a doubt, the button is Off.
static bool surely_off(const panel_t *p, uint64_t now) {
    const core_t *c = p->core;
    return fresh(p, now) && !c->on && (c->step == 0 || c->step == 5) && !c->s.off_wanted && !starting(p, now);
}

static uint8_t screen_now(const panel_t *p, uint64_t now) {
    if (p->screen == START && !surely_off(p, now)) return HOME;
    if (p->screen == HEATER && !fresh(p, now)) return HOME;
    return p->screen;
}

static int keys(const panel_t *p, key_t_ *k, uint64_t now) {
    int n = 0;
    uint8_t s = screen_now(p, now);
    if (!chosen(p->core)) {
        if (s != ABOUT) { k[n++] = (key_t_){B_ABOUT, 200, 0, 120, 40}; return n; }
    } else if (surely_off(p, now)) { if (s != START) k[n++] = (key_t_){B_START, 206, STRIP + 4, 110, 62}; }
    else k[n++] = (key_t_){B_OFF, 206, STRIP + 4, 110, 62};
    if (s == HOME) k[n++] = (key_t_){B_ABOUT, 200, 0, 120, 28};
    else k[n++] = (key_t_){B_BACK, 0, 0, 110, 34};
    if ((s == HOME || s == HEATER) && fresh(p, now)) {
        int y = s == HOME ? 116 : 78, h = s == HOME ? 50 : 44;
        k[n++] = (key_t_){B_LESS, 8, y, 66, h};
        k[n++] = (key_t_){B_PLUS, 246, y, 66, h};
        if (s == HOME) k[n++] = (key_t_){B_MORE, 80, y, 160, h};
    }
    if (s == HEATER) {
        k[n++] = (key_t_){B_LEVEL, 8, 30, 150, 42};
        k[n++] = (key_t_){B_TEMP, 162, 30, 150, 42};
        if (!surely_off(p, now) && p->core->on) {
            k[n++] = (key_t_){B_EARLIER, 8, 126, 66, 42};
            k[n++] = (key_t_){B_LATER, 246, 126, 66, 42};
        }
    }
    if (s == START) {
        k[n++] = (key_t_){B_EARLIER, 8, 30, 66, 44};
        k[n++] = (key_t_){B_LATER, 246, 30, 66, 44};
        k[n++] = (key_t_){B_HOLD, 8, 110, 304, 56};
    }
    if (s == ABOUT) {
        k[n++] = (key_t_){B_TURN, 8, 124, 150, 44};
        k[n++] = (key_t_){B_BRIGHT, 162, 124, 150, 44};
    }
    return n;
}
static uint8_t key_at(const panel_t *p, int x, int y, uint64_t now) {
    key_t_ k[12];
    int n = keys(p, k, now);
    for (int i = 0; i < n; i++) if (x >= k[i].x && x < k[i].x + k[i].w && y >= k[i].y && y < k[i].y + k[i].h) return k[i].id;
    return B_NONE;
}

// --- what a finger does ------------------------------------------------------------------------------------
static void say(panel_t *p, const char *t, uint64_t now) {
    snprintf(p->say, sizeof p->say, "%s", t);
    p->say_until = now + 6 * S;
}
static const char *no(uint8_t code) {
    switch (code) {
    case NOT_CONNECTED: return "No connection to the heater";
    case NO_READING: return "No fresh reading, so not sent";
    case ALREADY_ON: return "It's already on";
    case COOLING: return "Still cooling down, try later";
    case TIMED: return "It's being switched off";
    default: return "That didn't get through, try again";
    }
}
static uint8_t order(panel_t *p, uint8_t op, uint32_t v, int len, uint64_t now) {
    uint8_t d[4] = {v, v >> 8, v >> 16, v >> 24};
    return core_touched(p->core, op, d, len, now);
}

static void off(panel_t *p, uint64_t now) {
    p->start_at = 0;
    p->want = -1;
    p->screen = p->screen == START ? HOME : p->screen;
    uint8_t r = order(p, OP_OFF, 0, 0, now);
    say(p, r == DONE ? "Switching off" : r == NOT_CONNECTED ? "Off as soon as it's in reach" : no(r), now);
}
static void start(panel_t *p, uint64_t now) {
    uint8_t r = order(p, OP_ON, runs[p->run_i] * 60, 4, now);
    if (r == DONE) p->start_at = now, p->screen = HOME, say(p, "Starting", now);
    else say(p, no(r), now);
}

static void step(panel_t *p, int by, uint64_t now) {
    reading_t r;
    if (!fresh(p, now) || !reading(p, &r)) return;
    bool temp = r.mode == 2;
    int a = temp ? (r.fahrenheit ? 46 : 8) : 1, b = temp ? (r.fahrenheit ? 97 : 36) : r.max_level;
    int v = (p->want >= 0 && p->want_mode == r.mode ? p->want : temp ? r.target : r.level) + by;
    p->want = v < a ? a : v > b ? b : v;
    p->want_mode = r.mode;
    p->want_at = now;
    p->sent = false;
}

static void later(panel_t *p, int by, uint64_t now) {
    if (screen_now(p, now) == START) {
        int i = p->run_i + by;
        p->run_i = i < 0 ? 0 : i >= RUNS ? RUNS - 1 : i;
        return;
    }
    int32_t left = core_left(p->core, now);
    int32_t to = !left ? (by > 0 ? 3600 : 0) : left + by * 1800;
    if (to < 600) return say(p, left ? "Use Off to stop it now" : "It has no time set", now);
    if (to > 43200) to = 43200;
    uint8_t r = order(p, OP_LIMIT, to, 4, now);
    if (r != DONE) say(p, no(r), now);
}

static void press(panel_t *p, uint8_t b, uint64_t now) {
    switch (b) {
    case B_START: p->screen = START; break;
    case B_MORE: p->screen = HEATER; break;
    case B_ABOUT: p->screen = ABOUT; break;
    case B_BACK: p->screen = HOME; break;
    case B_LESS: step(p, -1, now); break;
    case B_PLUS: step(p, 1, now); break;
    case B_EARLIER: later(p, -1, now); break;
    case B_LATER: later(p, 1, now); break;
    case B_LEVEL: case B_TEMP: {
        p->want = -1;
        uint8_t r = order(p, OP_MODE, b == B_LEVEL ? 1 : 2, 1, now);
        if (r != DONE) say(p, no(r), now);
        break;
    }
    case B_TURN: p->prefs.turned ^= 1; p->keep(&p->prefs); break;
    case B_BRIGHT: p->prefs.bright = (p->prefs.bright + 1) % 3; p->keep(&p->prefs); break;
    }
}
static bool repeats(uint8_t b) { return b == B_LESS || b == B_PLUS; }

static void tidy(panel_t *p, uint64_t now) {
    reading_t r;
    if (p->want >= 0 && !p->finger) {
        if (!p->sent && now - p->want_at >= 700) {
            uint8_t e = fresh(p, now) ? order(p, OP_TARGET, p->want, 1, now) : NOT_CONNECTED;
            p->sent = true;
            p->want_at = now;
            if (e != DONE) say(p, no(e), now), p->want = -1;
        } else if (p->sent && (now - p->want_at > 6 * S || (now - p->want_at > 300 && reading(p, &r) && (p->want_mode == 2 ? r.target : r.level) == p->want))) p->want = -1;
    }
    if (p->core->on) p->start_at = 0;
    if (!p->finger && p->screen != HOME && now - p->seen_at > IDLE) p->screen = HOME;
}

void panel_touch(panel_t *p, int fingers, int x, int y, uint64_t now) {
    bool finger = fingers > 0;
    if (finger && !p->finger) {
        bool dark = now - p->seen_at > IDLE;
        p->finger = true;
        p->button = key_at(p, x, y, now);
        p->x0 = x, p->y0 = y;
        p->down_at = now;
        p->waking = dark && p->button != B_OFF;            // the first touch on a dark screen only lights it, unless it's Off
        if (p->waking) p->button = B_NONE;
        if (p->button == B_OFF) off(p, now), p->button = B_NONE;
        else if (repeats(p->button)) press(p, p->button, now), p->again_at = now + 500;
        p->seen_at = now;
    } else if (finger) {
        p->seen_at = now;
        if (p->button && key_at(p, x, y, now) != p->button) p->button = B_NONE;        // slid off, so it wasn't meant
        if (repeats(p->button) && now >= p->again_at) press(p, p->button, now), p->again_at = now + 160;
        if (p->button == B_HOLD && fingers > 1) p->button = B_NONE;        // a palm or water, not a finger
        if (p->button == B_HOLD && now - p->down_at >= HOLD) p->button = B_NONE, start(p, now);
    } else if (p->finger && now - p->seen_at >= 60) {       // the chip may miss a finger for a moment
        p->finger = false;
        if (p->button && p->button != B_HOLD && !repeats(p->button)) press(p, p->button, now);
        if (p->button == B_HOLD) say(p, "Keep your finger on it for 2 seconds", now);
        p->button = B_NONE;
    }
    tidy(p, now);
}

int panel_light(const panel_t *p, uint64_t now) {
    static const uint8_t full[] = {100, 60, 30}, idle[] = {14, 9, 5};
    return now - p->seen_at > IDLE && p->say_until < now ? idle[p->prefs.bright] : full[p->prefs.bright];
}

// --- the picture ------------------------------------------------------------------------------------
static int f10(int c10) { int v = c10 * 9 + 1600; return (v >= 0 ? v + 25 : v - 25) / 50; }        // 0.1 °C to °F, rounded
static const char *span(char *o, size_t n, uint32_t s) {
    uint32_t m = (s + 59) / 60;
    if (m < 60) snprintf(o, n, "%u min", (unsigned)m);
    else if (m % 60) snprintf(o, n, "%u h %u min", (unsigned)(m / 60), (unsigned)(m % 60));
    else snprintf(o, n, "%u hour%s", (unsigned)(m / 60), m == 60 ? "" : "s");
    return o;
}
static void key(picture_t *o, const panel_t *p, key_t_ k, uint16_t color, uint16_t ink, const font_t *f, const char *t) {
    bool down = p->finger && p->button == k.id;
    gfx_box(o, k.x, k.y, k.w, k.h, 10, down ? KEY_ON : color);
    if (k.id == B_LESS || k.id == B_PLUS || k.id == B_EARLIER || k.id == B_LATER) {
        int cx = k.x + k.w / 2, cy = k.y + k.h / 2;
        gfx_line(o, cx - 9, cy, cx + 9, cy, 1, ink);
        if (k.id == B_PLUS || k.id == B_LATER) gfx_line(o, cx, cy - 9, cx, cy + 9, 1, ink);
    } else gfx_words(o, k.x + k.w / 2, k.y + k.h / 2, CENTER, f, ink, t);
}

static void cloud(picture_t *o, int x, int y, uint16_t c) {
    gfx_disc(o, x - 15, y + 5, 11, c);
    gfx_disc(o, x + 1, y - 4, 16, c);
    gfx_disc(o, x + 18, y + 5, 11, c);
    gfx_box(o, x - 15, y + 4, 34, 13, 0, c);
}
static void sun(picture_t *o, int x, int y, int r, uint16_t c) {
    static const int8_t d[8][2] = {{10, 0}, {7, 7}, {0, 10}, {-7, 7}, {-10, 0}, {-7, -7}, {0, -10}, {7, -7}};
    gfx_disc(o, x, y, r, c);
    for (int i = 0; i < 8; i++) gfx_line(o, x + d[i][0] * (r + 6) / 10, y + d[i][1] * (r + 6) / 10, x + d[i][0] * (r + 12) / 10, y + d[i][1] * (r + 12) / 10, 1, c);
}
static void moon(picture_t *o, int x, int y, int r, uint16_t c) { gfx_disc(o, x, y, r, c); gfx_disc(o, x + r / 2, y - r / 3, r - 1, BACK); }

static void fits(picture_t *o, int x, int y, uint16_t c, const char *full, const char *brief) {      // the longest one there's room for
    if (x + gfx_width(&font_small, full) <= 316) gfx_words(o, x, y, LEFT, &font_small, c, full);
    else if (x + gfx_width(&font_small, brief) <= 316) gfx_words(o, x, y, LEFT, &font_small, c, brief);
}
static const char *weather(uint8_t c) {
    switch (c) {
    case 0: return "Clear";
    case 1: return "Mostly clear";
    case 2: return "Partly cloudy";
    case 3: return "Cloudy";
    case 45: case 48: return "Fog";
    case 51: case 53: case 55: return "Drizzle";
    case 56: case 57: case 66: case 67: return "Freezing rain";
    case 61: return "Light rain";
    case 63: return "Rain";
    case 65: return "Heavy rain";
    case 71: return "Light snow";
    case 73: case 77: return "Snow";
    case 75: return "Heavy snow";
    case 80: case 81: case 82: return "Showers";
    case 85: case 86: return "Snow showers";
    case 95: case 96: case 99: return "Thunderstorm";
    }
    return "";
}
static bool snows(uint8_t c) { return (c >= 71 && c <= 77) || c == 85 || c == 86; }
static void sky(picture_t *o, int x, int y, uint8_t c, bool day) {
    const uint16_t pale = RGB(205, 214, 228), gray = RGB(140, 151, 170);
    if (c <= 1) { if (day) sun(o, x, y, 17, AMBER); else moon(o, x, y, 21, pale); return; }
    if (c == 2) { if (day) sun(o, x + 12, y - 10, 11, AMBER); else moon(o, x + 14, y - 12, 13, AMBER); }
    if (c == 45 || c == 48) { for (int i = 0; i < 4; i++) gfx_line(o, x - 24 + i % 2 * 8, y - 18 + i * 12, x + 18 + i % 2 * 8, y - 18 + i * 12, 2, gray); return; }
    bool wet = c > 48;
    cloud(o, x, wet ? y - 8 : y, c == 2 || snows(c) ? pale : gray);
    if (!wet) return;
    if (c >= 95) { gfx_line(o, x + 4, y + 11, x - 4, y + 21, 1, AMBER); gfx_line(o, x - 4, y + 21, x + 4, y + 21, 1, AMBER); gfx_line(o, x + 4, y + 21, x - 3, y + 31, 1, AMBER); return; }
    for (int i = -1; i <= 1; i++) {
        int X = x + 2 + i * 14, Y = y + 20 + (i ? 0 : 6);
        if (snows(c)) gfx_disc(o, X, Y, 2, INK);
        else gfx_line(o, X + 2, Y - 5, X - 2, Y + 5, 1, BLUE);
    }
}

static void top(const panel_t *p, const facts_t *f, picture_t *o, uint8_t s, uint64_t now) {
    char t[24];
    if (s == HOME) {
        if (p->info.at && p->info.clock) {
            uint32_t m = (p->info.clock + (now - p->info.at) / S) / 60 % 1440;
            snprintf(t, sizeof t, "%u:%02u %s", (unsigned)((m / 60 + 11) % 12 + 1), (unsigned)(m % 60), m < 720 ? "AM" : "PM");
            gfx_words(o, 10, 15, LEFT, &font_text, INK, t);
        } else gfx_words(o, 10, 15, LEFT, &font_text, INK, "Diesel heater");
    } else gfx_words(o, 10, 15, LEFT, &font_text, BLUE, "‹ Back");
    static const char *const name[] = {"Heater", "Box", "Wi-Fi"};
    bool ok[] = {fresh(p, now), p->core->heard_at && now - p->core->heard_at < 60 * S, f->wifi};
    int x = 312;
    for (int i = 0; i < 3; i++) {
        x -= gfx_words(o, x, 15, RIGHT, &font_small, ok[i] ? DIM : INK, name[i]) + 8;
        gfx_disc(o, x, 14, 4, ok[i] ? GREEN : RED);
        x -= 13;
    }
}

static void strip(const panel_t *p, picture_t *o, uint8_t s, uint64_t now) {
    const core_t *c = p->core;
    reading_t r;
    char a[42] = "", b[42] = "", d[42] = "", t[24];
    uint16_t ca = INK, cb = DIM, cd = DIM;
    bool have = reading(p, &r), live = fresh(p, now), cool = surely_off(p, now);
    uint32_t left = core_left(c, now);
    gfx_box(o, 0, STRIP, SCREEN_W, SCREEN_H - STRIP, 0, CARD);
    if (!chosen(c)) {
        gfx_words(o, 12, STRIP + 24, LEFT, &font_text, INK, "No heater chosen yet");
        gfx_words(o, 12, STRIP + 46, LEFT, &font_small, DIM, "Pick it in the Diesel Heater app on the box");
        return;
    }
    if (!live) {
        snprintf(a, sizeof a, "%s", c->link == LINK_LENT ? "Free for a phone" : c->link == LINK_CONNECTED ? "No answer" : "Not connected");
        ca = AMBER;
        if (have) snprintf(b, sizeof b, "Last seen: %s", reading_step(&r));
        else snprintf(b, sizeof b, "Looking for the heater");
    } else if (have) {
        const char *fault = reading_fault(&r);
        bool burns = core_burning(c);
        snprintf(a, sizeof a, "%s", starting(p, now) && !c->on ? "Starting" : c->s.off_wanted && burns ? "Switching off" : reading_step(&r));
        ca = burns ? ORANGE : INK;
        int low = reading_supply(&r);
        if (*fault) snprintf(b, sizeof b, "%s", fault), cb = RED;
        else {
            snprintf(b, sizeof b, "%s%d.%d V%s", low ? "Battery low: " : "Battery ", r.volts10 / 10, r.volts10 % 10, low == VERY_LOW ? "!" : "");
            if (low) cb = low == VERY_LOW ? RED : AMBER;
        }
        if (r.co >= 30) snprintf(a, sizeof a, "CO %d ppm!", (int)r.co), snprintf(b, sizeof b, "Get out into fresh air"), ca = cb = RED;
        else if (r.step == 4) snprintf(d, sizeof d, "Leave the power on");
        else if (burns && !left) snprintf(d, sizeof d, "Burner %d°F, no time set", f10(r.case_c * 10));
        else if (!burns && s != START) snprintf(d, sizeof d, "Burner %d°F", f10(r.case_c * 10));
    }
    if (left && !(live && r.step == 4)) snprintf(d, sizeof d, "Off in %s", span(t, sizeof t, left)), cd = INK;
    if (now < p->say_until) snprintf(d, sizeof d, "%s", p->say), cd = BLUE;
    gfx_words(o, 12, STRIP + 16, LEFT, &font_text, ca, a);
    gfx_words(o, 12, STRIP + 37, LEFT, &font_small, cb, b);
    gfx_words(o, 12, STRIP + 56, LEFT, &font_small, cd, d);
    if (cool && s == START) return;
    key_t_ k = {cool ? B_START : B_OFF, 212, STRIP + 7, 102, 54};
    key(o, p, k, cool ? NAVY : RED, INK, cool ? &font_text : &font_large, cool ? "Start" : "OFF");
}

static void dial(const panel_t *p, picture_t *o, const reading_t *r, key_t_ less, key_t_ plus, bool wide) {
    char t[24], u[42];
    bool temp = r->mode == 2, mine = p->want >= 0 && p->want_mode == r->mode;
    int v = mine ? p->want : temp ? r->target : r->level, mid = (less.x + less.w + plus.x) / 2, y = less.y + less.h / 2;
    key(o, p, less, KEY, INK, NULL, NULL);
    key(o, p, plus, KEY, INK, NULL, NULL);
    if (temp) snprintf(t, sizeof t, "%d°%s", v, r->fahrenheit ? "F" : "C");
    else snprintf(t, sizeof t, "Level %d", v);
    if (temp) snprintf(u, sizeof u, "At the heater %d°F", f10(r->room_c10));
    else snprintf(u, sizeof u, wide ? "of %d" : "Tap for time and mode", r->max_level);
    gfx_words(o, mid, y - 9, CENTER, &font_large, mine ? BLUE : INK, t);
    gfx_words(o, mid, y + 15, CENTER, &font_small, DIM, u);
}

static void home(const panel_t *p, picture_t *o, uint64_t now) {
    const info_t *i = &p->info;
    char t[42];
    uint32_t old = i->at ? i->age_min + (now - i->at) / 60000 : 0;
    if (i->at && i->weather && old < 24 * 60) {
        // With a room sensor, the outside keeps the left half and the room gets the right one.
        sky(o, 44, 66, i->code, i->day);
        snprintf(t, sizeof t, "%s%d°", i->temp < 0 ? "−" : "", i->temp < 0 ? -i->temp : i->temp);
        int w = gfx_words(o, 88, 62, LEFT, &font_huge, INK, t), x = 88 + w + 14;
        if (i->indoor) {
            gfx_words(o, 88, 98, LEFT, &font_small, DIM, weather(i->code));
            snprintf(t, sizeof t, "%d°", i->room);
            gfx_words(o, 312, 62, RIGHT, &font_huge, INK, t);
            gfx_words(o, 312, 98, RIGHT, &font_small, DIM, "Inside");
        } else {
            char u[42];
            if (x + gfx_width(&font_text, weather(i->code)) <= 316) gfx_words(o, x, 45, LEFT, &font_text, INK, weather(i->code));
            else fits(o, x, 45, INK, weather(i->code), strrchr(weather(i->code), ' ') ? strrchr(weather(i->code), ' ') + 1 : "Storm");
            snprintf(t, sizeof t, "Feels like %d°", i->feels);
            snprintf(u, sizeof u, "Feels %d°", i->feels);
            fits(o, x, 66, DIM, t, u);
            snprintf(t, sizeof t, "High %d° · Low %d°", i->high, i->low);
            snprintf(u, sizeof u, "%d° to %d°", i->low, i->high);
            fits(o, x, 84, DIM, t, u);
            if (old >= 90) snprintf(t, sizeof t, "From %u h ago", (unsigned)(old + 30) / 60), snprintf(u, sizeof u, "%u h old", (unsigned)(old + 30) / 60);
            else if (i->chance != 255 && i->chance >= 10) snprintf(t, sizeof t, "%s %d%%", snows(i->code) ? "Snow" : "Rain or snow", i->chance), snprintf(u, sizeof u, "Wet %d%%", i->chance);
            else *t = *u = 0;
            fits(o, x, 102, old >= 90 ? AMBER : DIM, t, u);
        }
    } else {
        gfx_words(o, 160, 58, CENTER, &font_large, DIM, chosen(p->core) ? "Diesel heater" : "Hello");
        gfx_words(o, 160, 86, CENTER, &font_small, DIM, "The weather shows here when the box has it");
    }
    reading_t r;
    if (fresh(p, now) && reading(p, &r)) {
        gfx_box(o, 8, 116, 304, 50, 10, CARD);
        dial(p, o, &r, (key_t_){B_LESS, 8, 116, 66, 50}, (key_t_){B_PLUS, 246, 116, 66, 50}, false);
    }
}

void panel_draw(const panel_t *p, const facts_t *f, picture_t *o, uint64_t now) {
    char t[42], u[24];
    reading_t r;
    o->n = 0;
    if (!f->set_up) {
        gfx_words(o, 160, 70, CENTER, &font_large, INK, "Not set up yet");
        gfx_words(o, 160, 112, CENTER, &font_text, DIM, "Plug it into the box and run");
        gfx_words(o, 160, 144, CENTER, &font_text, BLUE, "sudo diesel-heater bridge");
        return;
    }
    uint8_t s = screen_now(p, now);
    top(p, f, o, s, now);
    if (s == HOME) home(p, o, now);
    if (s == HEATER && reading(p, &r)) {
        key(o, p, (key_t_){B_LEVEL, 8, 30, 150, 42}, r.mode != 2 ? NAVY : KEY, INK, &font_text, "Level");
        key(o, p, (key_t_){B_TEMP, 162, 30, 150, 42}, r.mode == 2 ? NAVY : KEY, INK, &font_text, "Temperature");
        dial(p, o, &r, (key_t_){B_LESS, 8, 78, 66, 44}, (key_t_){B_PLUS, 246, 78, 66, 44}, true);
        if (p->core->on && !surely_off(p, now)) {
            uint32_t left = core_left(p->core, now);
            key(o, p, (key_t_){B_EARLIER, 8, 126, 66, 42}, KEY, INK, NULL, NULL);
            key(o, p, (key_t_){B_LATER, 246, 126, 66, 42}, KEY, INK, NULL, NULL);
            gfx_words(o, 160, 140, CENTER, &font_text, INK, left ? span(u, sizeof u, left) : "No time set");
            gfx_words(o, 160, 158, CENTER, &font_small, DIM, left ? "until it switches off" : "It runs until Off");
        } else gfx_words(o, 160, 147, CENTER, &font_small, DIM, "For the next start");
    }
    if (s == START) {
        key(o, p, (key_t_){B_EARLIER, 8, 30, 66, 44}, KEY, INK, NULL, NULL);
        key(o, p, (key_t_){B_LATER, 246, 30, 66, 44}, KEY, INK, NULL, NULL);
        snprintf(t, sizeof t, "Run for %s", span(u, sizeof u, runs[p->run_i] * 60));
        gfx_words(o, 160, 52, CENTER, &font_text, INK, t);
        gfx_words(o, 160, 84, CENTER, &font_small, AMBER, "Exhaust outside and clear? Hot parts free?");
        gfx_words(o, 160, 101, CENTER, &font_small, AMBER, "Carbon monoxide alarm working?");
        bool held = p->finger && p->button == B_HOLD;
        int w = held ? (int)(304 * (now - p->down_at) / HOLD) : 0;
        gfx_box(o, 8, 110, 304, 56, 12, KEY);
        if (w > 24) gfx_box(o, 8, 110, w > 304 ? 304 : w, 56, 12, ORANGE);
        gfx_words(o, 160, 138, CENTER, &font_text, INK, held ? "Keep holding" : "Hold 2 seconds to start");
    }
    if (s == ABOUT) {
        if (f->wifi) snprintf(t, sizeof t, "Wi-Fi: connected, %d dBm", f->wifi_rssi);
        else snprintf(t, sizeof t, "Wi-Fi: not connected");
        gfx_words(o, 12, 44, LEFT, &font_small, f->wifi ? INK : AMBER, t);
        if (!p->core->heard_at) snprintf(t, sizeof t, "Box: not heard yet");
        else if (now - p->core->heard_at < 60 * S) snprintf(t, sizeof t, "Box: connected");
        else snprintf(t, sizeof t, "Box: last heard %s ago", span(u, sizeof u, (now - p->core->heard_at) / S));
        gfx_words(o, 12, 63, LEFT, &font_small, INK, t);
        if (fresh(p, now)) snprintf(t, sizeof t, "Heater: connected, %d dBm", p->core->rssi);
        else snprintf(t, sizeof t, "Heater: not connected");
        gfx_words(o, 12, 82, LEFT, &font_small, INK, t);
        if (f->updating) snprintf(t, sizeof t, "Getting a new program: %d%%", f->percent);
        else snprintf(t, sizeof t, "Heater panel %s", f->version);
        gfx_words(o, 12, 101, LEFT, &font_small, f->updating ? BLUE : DIM, t);
        static const char *const light[] = {"Bright", "Medium", "Soft"};
        key(o, p, (key_t_){B_TURN, 8, 124, 150, 44}, KEY, INK, &font_small, "Turn picture around");
        snprintf(t, sizeof t, "Light: %s", light[p->prefs.bright]);
        key(o, p, (key_t_){B_BRIGHT, 162, 124, 150, 44}, KEY, INK, &font_small, t);
    }
    strip(p, o, s, now);
}
