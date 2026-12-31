// A pretend heater instead of Bluetooth, for running the real program in the emulator. Never in the board's build.
// UDP port 8442 takes one word: gone, back, hand_on, hand_off, deaf (ignores off), hears, or volts 118.
// For the pretend screen: touch X Y MILLISECONDS, and shot, which answers with the picture in pieces.
#include "core.h"
#include "link.h"
#include "gfx.h"
#include "screen.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "lwip/sockets.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static QueueHandle_t events, phones;
static struct sockaddr_in phone_from;
static bool connected, gone, deaf, on;
static uint8_t step, mode = 1, level = 3;
static int volts = 128;
static uint64_t step_at, now_, up_at;
static int cmd_sock = -1;
static const uint8_t ME[6] = {2, 0xAA, 0, 0, 0, 1};

static void go(uint8_t s) { step = s; step_at = now_; }

static void answer(void) {
    uint8_t d[48] = {0xAA, 0x66, 0, on, 0, step, 0, 0, mode, 20, level, volts >> 8, volts & 255, 0, step == 3 ? 118 : 20};
    d[33] = 120;
    d[44] = 10;
    link_event_t e = {.link = LINK_CONNECTED, .len = 48};
    for (int i = 0; i < 48; i++) e.data[i] = d[i] ^ "password"[i % 8];
    xQueueSend(events, &e, 0);
}

void link_start(void) { events = xQueueCreate(24, sizeof(link_event_t)), phones = xQueueCreate(6, sizeof(phone_order_t)); }
bool link_next(link_event_t *e) { return xQueueReceive(events, e, 0) == pdTRUE; }
int8_t link_rssi(void) { return -52; }

bool link_write(const uint8_t c[8], bool urgent) {
    if (!connected) return false;
    uint8_t sum = c[2] + c[3] + c[4] + c[5] + c[6];
    ESP_LOGI("pretend", "got command %d %d", c[4], c[5]);
    if (c[0] != 0xAA || c[1] != 0x55 || sum != c[7] || c[2] != 12 || c[3] != 34) return true;
    if (c[4] == 3 && c[5] && !on) on = true, go(1);
    if (c[4] == 3 && !c[5] && on && !deaf) on = false, go(4);
    if (c[4] == 2) mode = c[5];
    if (c[4] == 4) level = c[5];
    answer();
    return true;
}

static uint16_t band[SCREEN_W * BAND], glass[SCREEN_W * SCREEN_H];
static int fx, fy;
static uint64_t f_until;
bool screen_start(bool turned, bool sure) { return true; }
uint16_t *screen_band(void) { return band; }
void screen_send(int i) { memcpy(glass + i * BAND * SCREEN_W, band, sizeof band); }
void screen_turn(bool turned) { ESP_LOGI("pretend", "turned %d", turned); }
void screen_light(int percent) { ESP_LOGI("pretend", "light %d", percent); }
int screen_finger(int *x, int *y) { *x = fx, *y = fy; return now_ < f_until; }

static void shot(const struct sockaddr_in *to) {
    static uint8_t d[1282];
    for (int i = 0; i < 120; i++) {
        d[0] = i;
        memcpy(d + 2, (uint8_t *)glass + i * 1280, 1280);
        sendto(cmd_sock, d, sizeof d, 0, (const void *)to, sizeof *to);
        if (i % 8 == 7) vTaskDelay(1);
    }
}

static void hear(void) {
    if (cmd_sock < 0) {
        struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(8442)};
        cmd_sock = socket(AF_INET, SOCK_DGRAM, 0);
        bind(cmd_sock, (void *)&a, sizeof a);
    }
    char w[48] = "";
    struct sockaddr_in from;
    socklen_t fl = sizeof from;
    int n = recvfrom(cmd_sock, w, 47, MSG_DONTWAIT, (void *)&from, &fl);
    if (n <= 0) return;
    w[n] = 0;
    if (!strcmp(w, "gone")) gone = true;
    if (!strcmp(w, "back")) gone = false;
    if (!strcmp(w, "deaf")) deaf = true;
    if (!strcmp(w, "hears")) deaf = false;
    if (!strcmp(w, "hand_on") && !on) on = true, go(1);
    if (!strcmp(w, "hand_off") && on) on = false, go(4);
    if (!strncmp(w, "volts ", 6)) volts = atoi(w + 6);
    if (!strncmp(w, "phone ", 6)) {            // phone 0104d2: what a phone would send, answered in the same pieces
        phone_order_t o = {.who = 1};
        unsigned v;
        for (char *p = w + 6; o.len < PHONE_IN && sscanf(p, "%2x", &v) == 1; p += 2) o.d[o.len++] = v;
        phone_from = from;
        xQueueSend(phones, &o, 0);
    }
    int ms;
    if (sscanf(w, "touch %d %d %d", &fx, &fy, &ms) == 3) f_until = now_ + ms;
    if (!strcmp(w, "shot")) shot(&from);
    if (!strcmp(w, "crash")) abort();
}

void link_run(bool want, const uint8_t addr[6], uint64_t now) {
    now_ = now;
    hear();
    if (step == 1 && now - step_at > 1000) go(2);
    if (step == 2 && now - step_at > 1500) go(3);
    if (step == 4 && now - step_at > 3000) go(0);
    bool can = want && !gone && !memcmp(addr, ME, 6);
    if (!can) up_at = now + 700;
    if (connected != (can && now >= up_at)) {
        connected = !connected;
        link_event_t e = {.link = connected ? LINK_CONNECTED : LINK_LOOKING};
        xQueueSend(events, &e, 0);
    }
}

void link_scan(uint8_t s, uint64_t now) {}

int link_found(int from, uint8_t *o, int max) {
    static const uint8_t two[] = {2, 2, 0xAA, 0, 0, 0, 1, 0, 0xCC, 1, 10, 'B', 'Y', 'D', '-', '1', 'A', '2', 'B', '3', 'C',
                                  2, 0xAA, 0, 0, 0, 2, 1, 0xBA, 0, 0};
    if (from) { o[0] = 2; return 1; }
    memcpy(o, two, sizeof two);
    return sizeof two;
}

bool link_phone(phone_order_t *o) { return xQueueReceive(phones, o, 0) == pdTRUE; }
void link_phone_answer(uint16_t who, const uint8_t *d, int len) {
    uint8_t p[PHONE_PIECE];
    for (int i = 0, n; (n = phone_piece(d, len, i, p)); i++) sendto(cmd_sock, p, n, 0, (const void *)&phone_from, sizeof phone_from);
}
