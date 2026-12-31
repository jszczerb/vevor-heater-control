// The touch panel: what's on the screen and what a finger does. No screen, touch chip or radio in here, so all of it is tested on a computer.
//
// - The strip at the bottom is on every screen: the heater's state and Off. Off works on one touch, the moment it's touched.
// - A start takes two steps: a run time, then a finger that stays on the button for two seconds. Always with a time limit.
// - Nothing on the panel starts by itself, and nothing waits for the box or the Wi-Fi.
#pragma once
#include "core.h"
#include "gfx.h"
#include "reading.h"

#define BACK RGB(10, 13, 20)            // behind everything

typedef struct {                 // from the box, now and then
    uint64_t at;                 // when it came, 0: never
    uint32_t clock;              // local time in seconds since 1970
    bool weather, indoor, day;   // indoor: for a room sensor, later
    int16_t temp, feels, high, low, room;       // °F
    uint8_t code, chance;        // the weather's WMO number, and the chance of rain or snow in percent (255: not known)
    uint16_t age_min;            // how old the weather was when it came
} info_t;

typedef struct {
    bool set_up, wifi, updating;
    int8_t wifi_rssi;
    uint8_t percent;
    char version[12];
} facts_t;

typedef struct { uint8_t turned, bright; } prefs_t;          // kept: which way up, and 0 to 2 for how bright

enum { HOME, HEATER, START, ABOUT };
enum { B_NONE, B_OFF, B_START, B_MORE, B_BACK, B_ABOUT, B_LESS, B_PLUS, B_LEVEL, B_TEMP, B_EARLIER, B_LATER, B_HOLD, B_TURN, B_BRIGHT };

typedef struct {
    core_t *core;
    void (*keep)(const prefs_t *p);
    prefs_t prefs;
    info_t info;
    uint8_t screen, button;      // the one under the finger
    bool finger, waking;
    int16_t x0, y0;
    uint64_t down_at, seen_at, again_at, start_at, say_until, want_at;
    int16_t want;                // a level or temperature being picked, -1: none
    uint8_t want_mode, run_i;
    bool sent;
    char say[42];
} panel_t;

void panel_init(panel_t *p, core_t *c, const prefs_t *kept, void (*keep)(const prefs_t *));
bool panel_info(panel_t *p, const uint8_t *d, int len, uint64_t now);        // the box's message: time and weather
void panel_touch(panel_t *p, int fingers, int x, int y, uint64_t now);       // called for every look at the touch chip
void panel_draw(const panel_t *p, const facts_t *f, picture_t *out, uint64_t now);
int panel_light(const panel_t *p, uint64_t now);                             // percent
