// A phone that reaches the bridge by Bluetooth, for when the Wi-Fi is down. The heater takes one connection and the bridge
// has it, so the phone asks the bridge, and the bridge does it by its own rules: the same time limit, the same sure Off.
//   order:  op 1 | the heater's PIN 2 | data
//   answer: version 1 | op 1 | result 1 | what core_status gives. After a wrong PIN there's no status.
// It goes back in pieces that fit any connection: number of the piece (+128 on the last one) 1 | up to 19 bytes.
#pragma once
#include "core.h"

#define PHONE_IN 16
#define PHONE_OUT 128
#define PHONE_PIECE 20
#define WRONG_PIN 32
#define BY_PHONE 64             // added to core_t.act

typedef struct { uint16_t who; uint8_t len, d[PHONE_IN]; } phone_order_t;

int phone_order(core_t *c, const uint8_t *in, int len, bool updating, uint8_t out[PHONE_OUT], uint64_t now);
int phone_piece(const uint8_t *d, int len, int i, uint8_t out[PHONE_PIECE]);       // piece i, 0: there's no more
