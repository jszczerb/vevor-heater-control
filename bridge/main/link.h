// The heater's connection: ble.c on the real board, pretend.c in the emulator.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "phone.h"

typedef struct { uint8_t link, len, data[64]; } link_event_t;      // len 0: the connection's state changed to `link`

void link_start(void);
bool link_next(link_event_t *e);                                    // what happened, oldest first
void link_run(bool want, const uint8_t addr[6], uint64_t now);      // called all the time from the main loop
bool link_write(const uint8_t cmd[8], bool urgent);
int8_t link_rssi(void);
void link_scan(uint8_t seconds, uint64_t now);
int link_found(int from, uint8_t *out, int max);                    // count, then address 6, type, signal, services, name length, name

// Phones that connect to the bridge itself.
bool link_phone(phone_order_t *o);                                  // the next thing a phone asks
void link_phone_answer(uint16_t who, const uint8_t *d, int len);
