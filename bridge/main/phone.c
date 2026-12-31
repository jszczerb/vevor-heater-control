#include "phone.h"
#include <string.h>

int phone_order(core_t *c, const uint8_t *in, int len, bool updating, uint8_t out[PHONE_OUT], uint64_t now) {
    if (len < 3 || len > PHONE_IN) return 0;
    uint8_t op = in[0], r;
    bool right = (in[1] | in[2] << 8) == c->s.pin;
    out[0] = 1, out[1] = op;
    if (!right && op != OP_OFF) return out[2] = WRONG_PIN, 3;          // Off always works, like at the panel
    if (op == OP_STATUS) r = len == 3 ? DONE : BAD;                    // the bridge asks the heater often enough by itself
    else if (op == OP_ON && updating) r = RUNNING;
    else {
        uint8_t acts = c->acts;
        r = core_touched(c, op, in + 3, len - 3, now);
        if (c->acts != acts) c->act |= BY_PHONE;
    }
    out[2] = r;
    return right ? 3 + core_status(c, out + 3, now) : 3;
}

int phone_piece(const uint8_t *d, int len, int i, uint8_t out[PHONE_PIECE]) {
    int at = i * (PHONE_PIECE - 1), n = len - at;
    if (n <= 0) return 0;
    if (n > PHONE_PIECE - 1) n = PHONE_PIECE - 1;
    out[0] = i | (at + n == len) << 7;
    memcpy(out + 1, d + at, n);
    return n + 1;
}
