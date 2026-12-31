#include "gfx.h"
#include <math.h>
#include <string.h>

static const font_t *const fonts[] = {&font_small, &font_text, &font_large, &font_huge};

static item_t *add(picture_t *p, uint8_t kind, int x, int y, int w, int h, int r, uint16_t color) {
    static item_t spare;
    item_t *i = p->n < ITEMS ? &p->it[p->n++] : &spare;
    memset(i, 0, sizeof *i);
    i->kind = kind, i->x = x, i->y = y, i->w = w, i->h = h, i->r = r, i->color = color;
    return i;
}
void gfx_box(picture_t *p, int x, int y, int w, int h, int r, uint16_t c) { if (w > 0 && h > 0) add(p, BOX, x, y, w, h, r, c); }
void gfx_disc(picture_t *p, int x, int y, int r, uint16_t c) { add(p, DISC, x, y, 0, 0, r, c); }
void gfx_line(picture_t *p, int x0, int y0, int x1, int y1, int half, uint16_t c) { add(p, LINE, x0, y0, x1, y1, half, c); }

static int next_char(const char **s) {               // UTF-8, as far as the fonts go
    const uint8_t *u = (const uint8_t *)*s;
    int n = u[0] < 0x80 ? 1 : u[0] < 0xE0 ? 2 : 3;
    for (int i = 1; i < n; i++) if ((u[i] & 0xC0) != 0x80) { *s += i; return '?'; }
    *s += n;
    return n == 1 ? u[0] : n == 2 ? (u[0] & 31) << 6 | (u[1] & 63) : (u[0] & 15) << 12 | (u[1] & 63) << 6 | (u[2] & 63);
}
static const glyph_t *glyph(const font_t *f, int ch) {
    int a = 0, b = f->n - 1;
    while (a <= b) {
        int m = (a + b) / 2;
        if (f->g[m].ch == ch) return &f->g[m];
        if (f->g[m].ch < ch) a = m + 1; else b = m - 1;
    }
    return NULL;
}
int gfx_width(const font_t *f, const char *t) {
    int w = 0;
    while (*t) { const glyph_t *g = glyph(f, next_char(&t)); w += g ? g->next : 0; }
    return w;
}
int gfx_words(picture_t *p, int x, int y, int align, const font_t *f, uint16_t color, const char *text) {
    item_t *i = add(p, WORDS, x, y, 0, 0, 0, color);
    size_t n = strlen(text);
    if (n >= sizeof i->text) for (n = sizeof i->text - 1; n && (text[n] & 0xC0) == 0x80; n--) {}
    memcpy(i->text, text, n);
    for (int k = 0; k < 4; k++) if (fonts[k] == f) i->font = k;
    i->align = align;
    int w = gfx_width(f, i->text);
    if (align) i->x -= align == CENTER ? w / 2 : w;
    i->w = w;
    return w;
}

static void rows(const item_t *i, int *a, int *b) {
    switch (i->kind) {
    case BOX: *a = i->y, *b = i->y + i->h; break;
    case DISC: *a = i->y - i->r - 1, *b = i->y + i->r + 2; break;
    case LINE: *a = (i->y < i->h ? i->y : i->h) - i->r - 1, *b = (i->y > i->h ? i->y : i->h) + i->r + 2; break;
    default: { int c = fonts[i->font]->cap; *a = i->y - c, *b = i->y + c + 2; }
    }
}

uint32_t gfx_mark(const picture_t *p, int band) {
    uint32_t h = 2166136261u;
    for (int k = 0; k < p->n; k++) {
        int a, b;
        rows(&p->it[k], &a, &b);
        if (a >= (band + 1) * BAND || b <= band * BAND) continue;
        const uint8_t *d = (const uint8_t *)&p->it[k];
        for (size_t i = 0; i < sizeof(item_t); i++) h = (h ^ d[i]) * 16777619u;
    }
    return h;
}

static uint16_t mix(uint16_t a, uint16_t b, int t) {         // t of 16 parts b
    uint32_t x = (a | (uint32_t)a << 16) & 0x07E0F81F, y = (b | (uint32_t)b << 16) & 0x07E0F81F;
    x = (x + ((y - x) * (t * 2) >> 5)) & 0x07E0F81F;
    return x | x >> 16;
}
static void dot(uint16_t *px, int x, int y, uint16_t c, float in) {      // in: how far inside the shape, in pixels
    if (x < 0 || x >= SCREEN_W || in <= 0) return;
    uint16_t *q = px + y * SCREEN_W + x;
    *q = in >= 1 ? c : mix(*q, c, in * 16);
}

static void paint(const item_t *i, int top, uint16_t *px) {
    int a, b;
    rows(i, &a, &b);
    a = a < top ? top : a;
    b = b > top + BAND ? top + BAND : b;
    for (int y = a; y < b; y++) {
        int r = i->r;
        if (i->kind == BOX) {
            int from = i->x < 0 ? 0 : i->x, to = i->x + i->w > SCREEN_W ? SCREEN_W : i->x + i->w;
            bool edge = y < i->y + r || y >= i->y + i->h - r;
            for (int x = from; x < to; x++) {
                if (edge && (x < i->x + r || x >= i->x + i->w - r)) {
                    float dx = x < i->x + r ? i->x + r - x - .5f : x - (i->x + i->w - r) + .5f, dy = y < i->y + r ? i->y + r - y - .5f : y - (i->y + i->h - r) + .5f;
                    dot(px, x, y - top, i->color, r + .5f - sqrtf(dx * dx + dy * dy));
                } else px[(y - top) * SCREEN_W + x] = i->color;
            }
        } else if (i->kind == DISC) {
            for (int x = i->x - r - 1; x <= i->x + r + 1; x++) {
                float dx = x - i->x, dy = y - i->y;
                dot(px, x, y - top, i->color, r + .5f - sqrtf(dx * dx + dy * dy));
            }
        } else if (i->kind == LINE) {
            float vx = i->w - i->x, vy = i->h - i->y, len = vx * vx + vy * vy;
            int from = (i->x < i->w ? i->x : i->w) - r - 1, to = (i->x > i->w ? i->x : i->w) + r + 1;
            for (int x = from; x <= to; x++) {
                float t = len ? ((x - i->x) * vx + (y - i->y) * vy) / len : 0;
                t = t < 0 ? 0 : t > 1 ? 1 : t;
                float dx = x - i->x - t * vx, dy = y - i->y - t * vy;
                dot(px, x, y - top, i->color, r + .5f - sqrtf(dx * dx + dy * dy));
            }
        }
    }
    if (i->kind != WORDS) return;
    const font_t *f = fonts[i->font];
    int x = i->x, base = i->y + f->cap / 2;
    for (const char *t = i->text; *t;) {
        const glyph_t *g = glyph(f, next_char(&t));
        if (!g) continue;
        const uint8_t *d = f->d + g->at;
        for (int gy = 0; gy < g->h; gy++) {
            int y = base + g->y + gy - top;
            if (y < 0 || y >= BAND) continue;
            for (int gx = 0; gx < g->w; gx++) {
                int k = gy * g->w + gx, v = k & 1 ? d[k / 2] & 15 : d[k / 2] >> 4, X = x + g->x + gx;
                if (!v || X < 0 || X >= SCREEN_W) continue;
                uint16_t *q = px + y * SCREEN_W + X;
                *q = v == 15 ? i->color : mix(*q, i->color, v);
            }
        }
        x += g->next;
    }
}

void gfx_paint(const picture_t *p, int band, uint16_t back, uint16_t *px) {
    for (int i = 0; i < SCREEN_W * BAND; i++) px[i] = back;
    for (int i = 0; i < p->n; i++) paint(&p->it[i], band * BAND, px);
}
