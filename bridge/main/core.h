// What the bridge decides, with no Wi-Fi, Bluetooth or chip in it, so it can be tested on any computer.
//
// The rules it keeps:
// - Only four commands can be built: read status, set mode, on/off, and set level or temperature.
// - It never starts the heater by itself. A start is one order from the paired box or one long press on the touch panel, or one from a phone that knows the heater's PIN, sent once, never kept.
// - Off is kept until the heater itself says it's off, also over a restart.
// - A time limit is kept here too, so the heater goes off when the box or the Wi-Fi is gone.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define FRAME_MAX 64
#define PAYLOAD_MAX 1100

enum { OP_STATUS = 1, OP_ON, OP_OFF, OP_MODE, OP_TARGET, OP_LIMIT, OP_HEATER, OP_SCAN, OP_FOUND, OP_LEND, OP_UPDATE, OP_INFO };
enum { DONE = 0, AGAIN, STALE, NOT_CONNECTED, NO_READING, ALREADY_ON, COOLING, BAD, TIMED, NOT_SENT, RUNNING, NO_HEATER };
enum { LINK_NONE = 0, LINK_LOOKING, LINK_CONNECTING, LINK_CONNECTED, LINK_LENT, LINK_WRONG };
enum { WHY_NONE = 0, WHY_ORDER, WHY_TIME, WHY_RESTART };

typedef struct {            // kept in the chip's memory over a restart
    uint32_t version;
    uint8_t addr[6], type;  // the heater; all zeros: none
    uint16_t pin;
    uint8_t run, off_wanted;
    uint32_t left_s;        // of the time limit, at most a minute old
} saved_t;

typedef struct {
    bool (*heater_write)(const uint8_t cmd[8], bool urgent);   // hands one command to the heater's connection
    void (*save)(const saved_t *s);
} core_calls_t;

typedef struct {
    saved_t s;
    core_calls_t call;
    uint8_t link;
    int8_t rssi;
    uint8_t frame[FRAME_MAX], frame_len;
    uint32_t frame_seq;
    uint64_t frame_at, good_at;       // any message, and the last one that made sense
    bool have, on;
    uint8_t step, mode;
    uint64_t run_end, run_since, saved_at, polled_at, off_at, lent_until, heard_at, boot_at;
    uint8_t calm;                     // messages in a row without a flame
    uint8_t why, offs;                // why it last switched off, and how often it did so by itself
    bool screen;                      // it has a touch panel
    uint8_t acts, act;                // how often something was done on the panel or by a phone, and what it was last
    uint64_t act_at;
    bool restored;                    // the time limit comes from before a restart, and the box hasn't been heard since
} core_t;

void core_init(core_t *c, const saved_t *kept, core_calls_t call, uint64_t now);
void core_link(core_t *c, uint8_t link);
void core_frame(core_t *c, const uint8_t *d, int len, uint64_t now);
uint8_t core_order(core_t *c, uint8_t op, const uint8_t *in, int len, uint64_t now);   // an order that was checked to come from the box
uint8_t core_touched(core_t *c, uint8_t op, const uint8_t *in, int len, uint64_t now); // the same, from a finger on the panel
uint32_t core_left(const core_t *c, uint64_t now);      // seconds until it switches the heater off, 0: no time limit
void core_heard(core_t *c, uint64_t now);
void core_tick(core_t *c, uint64_t now);
bool core_wants_link(const core_t *c, uint64_t now);
bool core_burning(const core_t *c);
bool core_may_restart(const core_t *c, uint64_t now);       // nothing burns and nothing is waited for
int core_status(const core_t *c, uint8_t *out, uint64_t now);
bool core_command(uint8_t out[8], uint8_t cmd, uint16_t arg, uint16_t pin);
