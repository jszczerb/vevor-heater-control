// Drawing for the small screen. A picture is a short list of things; it's painted one band at a time, so it needs little memory,
// and only the bands where something changed are sent to the screen. Nothing here knows about the board.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SCREEN_W 320
#define SCREEN_H 240
#define BAND 20
#define BANDS (SCREEN_H / BAND)
#define ITEMS 96

typedef struct { uint16_t ch, at; uint8_t w, h; int8_t x, y; uint8_t next; } glyph_t;
typedef struct { const glyph_t *g; uint16_t n; uint8_t cap; const uint8_t *d; } font_t;
extern const font_t font_small, font_text, font_large, font_huge;

enum { BOX, DISC, LINE, WORDS };
enum { LEFT, CENTER, RIGHT };
typedef struct {
    uint8_t kind, r, align, font;    // r: corner, disc or half the line's width
    int16_t x, y, w, h;              // LINE: from x,y to w,h. WORDS: x and the middle of the capitals
    uint16_t color;
    char text[50];
} item_t;
typedef struct { int n; item_t it[ITEMS]; } picture_t;

#define RGB(r, g, b) ((uint16_t)(((r) & 0xF8) << 8 | ((g) & 0xFC) << 3 | (b) >> 3))

void gfx_box(picture_t *p, int x, int y, int w, int h, int r, uint16_t color);
void gfx_disc(picture_t *p, int x, int y, int r, uint16_t color);
void gfx_line(picture_t *p, int x0, int y0, int x1, int y1, int half, uint16_t color);
int gfx_words(picture_t *p, int x, int y, int align, const font_t *f, uint16_t color, const char *text);     // returns the width
int gfx_width(const font_t *f, const char *text);
uint32_t gfx_mark(const picture_t *p, int band);                      // changes when that band looks different
void gfx_paint(const picture_t *p, int band, uint16_t back, uint16_t *px);   // px: SCREEN_W * BAND
