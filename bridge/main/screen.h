// The board's own screen and touch chip: screen.c on the real board, pretend.c in the emulator.
#pragma once
#include <stdbool.h>
#include <stdint.h>

bool screen_start(bool turned, bool sure);                    // is this the board with the touch screen? sure: it was one before
uint16_t *screen_band(void);                                  // where to paint the next band
void screen_send(int band);                                   // shows it
void screen_turn(bool turned);
void screen_light(int percent);
int screen_finger(int *x, int *y);                             // how many fingers, and where the first one is
