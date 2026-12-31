// One status message from the heater as plain values. The same reading as box/dieselheater/protocol.py, for the screen.
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    bool v66, scrambled, on, fahrenheit;
    uint8_t step, mode, fault, max_level;
    int16_t level, target;          // target in the heater's own unit, or -1000
    int16_t volts10, case_c, room_c10;
    int32_t co;                     // carbon monoxide in ppm, or -1
} reading_t;

enum { FINE = 0, LOW, VERY_LOW };

bool reading_from(reading_t *r, const uint8_t *raw, int len);
const char *reading_step(const reading_t *r);
const char *reading_fault(const reading_t *r);      // "" when there's none
int reading_supply(const reading_t *r);
