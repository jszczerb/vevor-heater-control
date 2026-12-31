#include "reading.h"
#include <stdio.h>
#include <string.h>

static int16_t s16(int v) { return v > 32767 ? v - 65536 : v; }
static int clamp(int v, int a, int b) { return v < a ? a : v > b ? b : v; }

bool reading_from(reading_t *r, const uint8_t *raw, int len) {
    uint8_t d[64];
    if (len < 18) return false;
    if (len > 64) len = 64;
    memcpy(d, raw, len);
    memset(r, 0, sizeof *r);
    if (len >= 48 && !(d[0] == 0xAA && (d[1] == 0x55 || d[1] == 0x66))) {
        for (int i = 0; i < 48; i++) d[i] ^= "password"[i % 8];
        r->scrambled = true;
    }
    if (d[0] != 0xAA || (d[1] != 0x55 && d[1] != 0x66)) return false;
    r->v66 = d[1] == 0x66;
    r->on = d[3] != 0;
    r->step = d[5];
    r->mode = d[8];
    r->max_level = 10;
    r->target = -1000;
    r->co = -1;
    if (r->scrambled) {
        r->fault = r->v66 ? d[35] : d[4];
        r->fahrenheit = (d[27] & 0x0F) == 1;
        r->level = d[10];
        r->target = d[9];
        r->volts10 = s16(d[11] << 8 | d[12]);
        r->case_c = s16(d[13] << 8 | d[14]);
        r->room_c10 = s16(d[32] << 8 | d[33]);
        if (d[44] == 6) r->max_level = 5;
        else if (d[17] == 0xF0) r->max_level = 4;
        if (d[37] == 1) r->co = d[38] << 8 | d[39];
    } else {
        int room = s16(d[16] << 8 | d[15]);
        r->fault = r->v66 ? d[17] : d[4];
        if (r->mode == 1) r->level = d[9];
        else {
            r->level = d[10] + 1;
            if (r->mode == 2) r->target = d[9];
        }
        r->volts10 = s16(d[12] << 8 | d[11]);
        r->case_c = s16(d[14] << 8 | d[13]);
        if (room < -60 || room > 120) return false;
        r->room_c10 = room * 10;
    }
    if (r->volts10 < 0 || r->volts10 > 600 || r->room_c10 < -600 || r->room_c10 > 1200) return false;
    r->level = clamp(r->level, 1, r->max_level);
    return true;
}

const char *reading_step(const reading_t *r) {
    static const char *const words[] = {"Off", "Checking itself", "Lighting", "Heating", "Cooling down", "Off", "Fan only"};
    return r->step < sizeof words / sizeof *words ? words[r->step] : r->on ? "On" : "Off";
}

// The two formats number their faults differently.
const char *reading_fault(const reading_t *r) {
    static const char *const a55[12] = {[1] = "E1: it didn't light", [2] = "E2: out of fuel", [3] = "E3: supply voltage too high or too low", [4] = "E4: outlet sensor", [5] = "E5: inlet sensor", [6] = "E6: fuel pump", [7] = "E7: fan", [8] = "E8: glow plug", [9] = "E9: overheated", [10] = "E10: overheat sensor", [11] = "E11: carbon monoxide warning"};
    static const char *const a66[12] = {[1] = "E1: supply voltage too high or too low", [2] = "E2: low battery", [3] = "E3: glow plug", [4] = "E4: fuel pump", [5] = "E5: overheated", [6] = "E6: fan", [7] = "E7: air inlet sensor", [8] = "E8: out of fuel, or the flame went out", [9] = "E9: overheat sensor", [10] = "E10: it didn't light twice", [11] = "E11: carbon monoxide warning"};
    static char other[20];
    if (!r->fault) return "";
    const char *w = r->fault < 12 ? (r->v66 ? a66 : a55)[r->fault] : !r->v66 && r->fault == 50 ? "low battery" : NULL;
    if (w) return w;
    snprintf(other, sizeof other, "fault code %d", r->fault);
    return other;
}

// The same limits as in the box app: at rest, while the glow plug pulls its current, and while it runs. 24 V heaters: doubled.
int reading_supply(const reading_t *r) {
    int v = r->volts10 * 10 / (r->volts10 > 170 ? 2 : 1);           // in 0.01 V
    if (r->on || (r->step >= 1 && r->step <= 4)) {
        bool lighting = r->step == 1 || r->step == 2;
        return v < (lighting ? 1000 : 1080) ? VERY_LOW : v < (lighting ? 1050 : 1150) ? LOW : FINE;
    }
    return v < 1220 ? LOW : FINE;
}
