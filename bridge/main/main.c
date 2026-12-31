// Heater bridge: Bluetooth to the heater on one side, the home's Wi-Fi to the box on the other. On a board with a touch
// screen it's a panel for the heater too. It's one program for both kinds of board; it finds out where it runs.
//
// It answers only messages that carry the right signature (HMAC-SHA256 with the key put on it over USB), and stays
// silent for everything else. Each start of the bridge has its own number, and orders count up, so an old message
// that someone recorded is worth nothing.
//   order:  "DHB1" | op 1 | message id 8 | bridge's start number 8 | count 8 | length 2 | data | signature 16
//   answer: "DHR1" | op 1 | message id 8 | start number 8 | result 1 | length 2 | data | signature 16
#include "config.h"
#include "core.h"
#include "link.h"
#include "panel.h"
#include "screen.h"
#include "driver/gpio.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_random.h"
#include "esp_rom_crc.h"
#include "esp_system.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "mbedtls/md.h"
#include "mbedtls/sha256.h"
#include "nvs_flash.h"
#include <stdio.h>
#include <string.h>

#define PORT 8441
#define HEAD_IN 31
#define HEAD_OUT 24
#define SIG 16
#define LED GPIO_NUM_21
#if CONFIG_PRETEND
#define TRIAL_MS 25000
#else
#define TRIAL_MS 300000          // how long a new program has to hear from the box before the old one comes back
#endif

static const char *TAG = "bridge";
static setup_t setup;
static core_t core;
static uint8_t start_no[8];
static uint64_t last_count, first_word;
static bool on_trial;                                   // a new program that hasn't heard from the box yet

static uint64_t now_ms(void) { return esp_timer_get_time() / 1000 + 1; }
static uint64_t get64(const uint8_t *p) { uint64_t v = 0; for (int i = 7; i >= 0; i--) v = v << 8 | p[i]; return v; }

static void sign(const uint8_t *d, size_t len, uint8_t out[32]) {
    mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), setup.key, 32, d, len, out);
}
static bool signed_right(const uint8_t *d, size_t len) {
    uint8_t s[32], diff = 0;
    sign(d, len, s);
    for (int i = 0; i < SIG; i++) diff |= s[i] ^ d[len + i];
    return !diff;
}

static struct { volatile uint8_t state, percent; uint32_t size, ip; uint16_t port; uint8_t sha[32]; } up;     // a new program on its way
enum { UP_NONE, UP_LOADING, UP_FAILED, UP_READY };

// --- what's kept over a restart ---------------------------------------------------------------------
static nvs_handle_t kept;
static void save(const saved_t *s) {
    esp_err_t e = nvs_set_blob(kept, "core", s, sizeof *s);
    if (!e) e = nvs_commit(kept);
    if (e) ESP_LOGE(TAG, "couldn't keep the settings: %s", esp_err_to_name(e));
}

// --- the touch screen, when there is one ------------------------------------------------------------------
static panel_t panel;
static struct __attribute__((packed)) { uint8_t version; prefs_t p; uint8_t screen; } look = {.version = 1};
static uint32_t shown[BANDS];
static int lit = -1;

static void keep_look(const prefs_t *p) {
    if (p->turned != look.p.turned) screen_turn(p->turned), memset(shown, 0, sizeof shown);
    look.p = *p;
    if (nvs_set_blob(kept, "look", &look, sizeof look) || nvs_commit(kept)) ESP_LOGE(TAG, "couldn't keep how the screen looks");
}

static void find_screen(void) {
    size_t n = sizeof look;
    if (nvs_get_blob(kept, "look", &look, &n) || n != sizeof look || look.version != 1) memset(&look, 0, sizeof look), look.version = 1;
    core.screen = screen_start(look.p.turned == 1, look.screen == 1);
    if (core.screen && !look.screen) look.screen = 1, keep_look(&look.p);
}

static void show(uint64_t now) {
    static picture_t o;
    static uint64_t at;
    if (!core.screen || now - at < 50) return;
    at = now;
    facts_t f = {.set_up = setup.version, .wifi = network_up(), .wifi_rssi = network_rssi(), .updating = up.state == UP_LOADING || up.state == UP_READY, .percent = up.percent};
    strlcpy(f.version, esp_app_get_description()->version, sizeof f.version);
    panel_draw(&panel, &f, &o, now);
    for (int i = 0; i < BANDS; i++) {
        uint32_t m = gfx_mark(&o, i);
        if (m == shown[i]) continue;
        uint16_t *px = screen_band();
        if (!px) return;
        gfx_paint(&o, i, BACK, px);
        screen_send(i);
        shown[i] = m;
    }
    int l = panel_light(&panel, now);
    if (l != lit) screen_light(l), lit = l;
}

// --- a new program, fetched from the box that ordered it ---------------------------------------------

static bool fetch(void) {
    const esp_partition_t *to = esp_ota_get_next_update_partition(NULL);
    if (!to || up.size > to->size) return false;
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = up.port, .sin_addr.s_addr = up.ip};
    int s = socket(AF_INET, SOCK_STREAM, 0);
    struct timeval t = {.tv_sec = 15};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &t, sizeof t);
    static const char ask[] = "GET /bridge.bin HTTP/1.0\r\n\r\n";
    static uint8_t buf[2048];
    esp_ota_handle_t h = 0;
    bool ok = false, body = false;
    uint32_t got = 0;
    int have = 0;
    mbedtls_sha256_context sha;
    mbedtls_sha256_init(&sha);
    mbedtls_sha256_starts(&sha, 0);
    if (connect(s, (void *)&a, sizeof a) || send(s, ask, sizeof ask - 1, 0) < 0 || esp_ota_begin(to, OTA_WITH_SEQUENTIAL_WRITES, &h)) goto out;
    while (got < up.size) {
        int n = recv(s, buf + have, sizeof buf - have, 0);
        if (n <= 0) goto out;
        have += n;
        uint8_t *from = buf;
        if (!body) {
            uint8_t *end = memmem(buf, have, "\r\n\r\n", 4);
            if (!end) { if (have == sizeof buf) goto out; continue; }
            if (memcmp(buf, "HTTP/1.", 7) || memcmp(buf + 9, "200", 3)) goto out;
            from = end + 4;
            have -= from - buf;
            body = true;
        }
        if (got + have > up.size) goto out;
        if (have && esp_ota_write(h, from, have)) goto out;
        mbedtls_sha256_update(&sha, from, have);
        got += have;
        have = 0;
        up.percent = got * 100ULL / up.size;
    }
    uint8_t sum[32];
    mbedtls_sha256_finish(&sha, sum);
    if (memcmp(sum, up.sha, 32)) { ESP_LOGE(TAG, "the new program isn't the one that was announced"); goto out; }
    esp_err_t e = esp_ota_end(h);
    h = 0;
    ok = !e && !esp_ota_set_boot_partition(to);
out:
    if (h) esp_ota_abort(h);
    mbedtls_sha256_free(&sha);
    close(s);
    return ok;
}

static void fetching(void *x) {
    bool ok = fetch();
    ESP_LOGI(TAG, "new program: %s", ok ? "loaded" : "failed, staying on this one");
    up.state = ok ? UP_READY : UP_FAILED;
    vTaskDelete(NULL);
}

// --- orders ---------------------------------------------------------------------------------------------
static int sock = -1;
static struct { bool on; struct sockaddr_in to; uint8_t head[13]; uint32_t seq; uint64_t until; } waiting;
static struct { uint8_t id[8]; int len; uint8_t d[HEAD_OUT + PAYLOAD_MAX + SIG]; } last;

static int status(uint8_t *o, uint64_t now) {
    static uint8_t version[3];
    if (!version[0]) {
        int a = 0, b = 0, c = 0;
        sscanf(esp_app_get_description()->version, "%d.%d.%d", &a, &b, &c);
        version[0] = a, version[1] = b, version[2] = c;
    }
    memcpy(o, version, 3);
    o[3] = (uint8_t)network_rssi();
    o[4] = esp_reset_reason();
    o[5] = up.state;
    o[6] = up.percent;
    o[7] = on_trial;
    return 8 + core_status(&core, o + 8, now);
}

static void answer(const struct sockaddr_in *to, uint8_t op, const uint8_t id[8], uint8_t result, int len) {      // the data is already in last.d
    uint8_t *d = last.d, s[32];
    memcpy(d, "DHR1", 4);
    d[4] = op;
    memcpy(d + 5, id, 8);
    memcpy(d + 13, start_no, 8);
    d[21] = result;
    d[22] = len, d[23] = len >> 8;
    sign(d, HEAD_OUT + len, s);
    memcpy(d + HEAD_OUT + len, s, SIG);
    memcpy(last.id, id, 8);
    last.len = HEAD_OUT + len + SIG;
    sendto(sock, d, last.len, 0, (const void *)to, sizeof *to);
}

static void handle(uint8_t *d, int n, const struct sockaddr_in *from, uint64_t now) {
    if (n < HEAD_IN + SIG || memcmp(d, "DHB1", 4)) return;
    int len = d[29] | d[30] << 8;
    if (len > PAYLOAD_MAX || n != HEAD_IN + len + SIG || !signed_right(d, HEAD_IN + len)) return;
    uint8_t op = d[4], *id = d + 5, *in = d + HEAD_IN, *out = last.d + HEAD_OUT;
    if (last.len && !memcmp(last.id, id, 8)) {          // the same message again, because the answer got lost: the same answer, and nothing done twice
        sendto(sock, last.d, last.len, 0, (const void *)from, sizeof *from);
        return;
    }
    if (waiting.on && !memcmp(waiting.head + 5, id, 8)) return;
    if (memcmp(d + 13, start_no, 8)) return answer(from, op, id, AGAIN, 0);
    uint64_t count = get64(d + 21);
    if (count <= last_count) {
        for (int i = 0; i < 8; i++) out[i] = last_count >> 8 * i;
        return answer(from, op, id, STALE, 8);
    }
    last_count = count;
    core_heard(&core, now);
    if (!first_word) first_word = now;
    if (on_trial && esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
        on_trial = false;
        ESP_LOGI(TAG, "the new program works, keeping it");
    }
    if (op == OP_SCAN) {
        if (len == 1 && in[0] >= 1 && in[0] <= 120 && core.link != LINK_CONNECTED) link_scan(in[0], now);
        return answer(from, op, id, len == 1 ? DONE : BAD, 0);
    }
    if (op == OP_FOUND) return answer(from, op, id, DONE, link_found(len ? in[0] : 0, out, 1000));
    if (op == OP_UPDATE) {
        uint8_t r = len == 38 ? core_order(&core, op, in, len, now) : BAD;
        if (r == DONE && up.state != UP_LOADING && up.state != UP_READY) {
            up.size = in[0] | in[1] << 8 | in[2] << 16 | (uint32_t)in[3] << 24;
            up.port = htons(in[4] | in[5] << 8);
            up.ip = from->sin_addr.s_addr;
            memcpy(up.sha, in + 6, 32);
            up.percent = 0;
            up.state = UP_LOADING;
            if (xTaskCreate(fetching, "update", 6144, NULL, 3, NULL) != pdPASS) up.state = UP_FAILED;
        }
        return answer(from, op, id, r, 0);
    }
    if (op == OP_INFO) return answer(from, op, id, core.screen && panel_info(&panel, in, len, now) ? DONE : BAD, status(out, now));
    if (up.state == UP_READY && op == OP_ON) return answer(from, op, id, RUNNING, 0);
    uint32_t seq = core.frame_seq;
    uint8_t r = core_order(&core, op, in, len, now);
    if (op != OP_STATUS) ESP_LOGI(TAG, "order %d: %d", op, r);
    if (op == OP_STATUS && in[0] && r == DONE && !waiting.on) {      // answer as soon as the heater does
        waiting.on = true;
        waiting.to = *from;
        memcpy(waiting.head, d, 13);
        waiting.seq = seq;
        waiting.until = now + 1800;
        return;
    }
    answer(from, op, id, r, status(out, now));
}

static void led(uint64_t now) {
    uint32_t t = now % 2000;
    bool lit = !setup.version ? t % 250 < 125 : !network_up() ? t % 1000 < 500 : core.link == LINK_CONNECTED ? true : t < 100;
    gpio_set_level(LED, !lit);
}
static void face(uint64_t now) { if (core.screen) show(now); else led(now); }

static bool read_setup(void) {
    const esp_partition_t *p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, 0x40, "setup");
    return p && !esp_partition_read(p, 0, &setup, sizeof setup) && !memcmp(setup.magic, "DHBSETUP", 8) && setup.version == 1 && setup.ssid_len <= 32
           && setup.pass_len <= 64 && esp_rom_crc32_le(0, (void *)&setup, sizeof setup - 4) == setup.crc;
}

void app_main(void) {
    ESP_LOGI(TAG, "Heater bridge %s", esp_app_get_description()->version);
    esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) nvs_flash_erase(), e = nvs_flash_init();
    ESP_ERROR_CHECK(e);
    ESP_ERROR_CHECK(nvs_open("bridge", NVS_READWRITE, &kept));
    bool ready = read_setup();
    if (!ready) memset(&setup, 0, sizeof setup);
    static saved_t s;
    size_t len = sizeof s;
    bool had = !nvs_get_blob(kept, "core", &s, &len) && len == sizeof s;
    core_init(&core, had ? &s : NULL, (core_calls_t){.heater_write = link_write, .save = save}, now_ms());
    find_screen();
    panel_init(&panel, &core, &look.p, keep_look);
    if (!core.screen) {                                 // on the other board that pin belongs to something else
        gpio_config_t g = {.pin_bit_mask = 1ULL << LED, .mode = GPIO_MODE_OUTPUT};
        gpio_config(&g);
    }
    if (!ready) {
        ESP_LOGE(TAG, "not set up yet");
        for (;;) face(now_ms()), vTaskDelay(5);
    }

    esp_ota_img_states_t st;
    on_trial = !esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) && st == ESP_OTA_IMG_PENDING_VERIFY;
    network_start(&setup);                              // the radio also makes the random numbers below truly random
    esp_fill_random(start_no, 8);
    link_start();

    sock = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(PORT)};
    int yes = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &yes, sizeof yes);
    ESP_ERROR_CHECK(bind(sock, (void *)&a, sizeof a) ? ESP_FAIL : ESP_OK);
    esp_task_wdt_add(NULL);

    static uint8_t in[HEAD_IN + PAYLOAD_MAX + SIG + 1];
    uint64_t ticked = 0, net_at = now_ms(), ready_at = 0;
    for (;;) {
        esp_task_wdt_reset();
        fd_set r;
        FD_ZERO(&r);
        FD_SET(sock, &r);
        struct timeval t = {.tv_usec = 30000};
        if (select(sock + 1, &r, NULL, NULL, &t) > 0) {
            struct sockaddr_in from;
            socklen_t fl = sizeof from;
            int n = recvfrom(sock, in, sizeof in, MSG_DONTWAIT, (void *)&from, &fl);
            if (n > 0) handle(in, n, &from, now_ms());
        }
        uint64_t now = now_ms();
        link_event_t ev;
        while (link_next(&ev)) {
            if (ev.len) core_frame(&core, ev.data, ev.len, now);
            else core_link(&core, ev.link);
        }
        phone_order_t ask;
        while (link_phone(&ask)) {
            uint8_t o[PHONE_OUT];
            int n = phone_order(&core, ask.d, ask.len, up.state == UP_LOADING || up.state == UP_READY, o, now);
            if (n && ask.d[0] != OP_STATUS) ESP_LOGI(TAG, "a phone's order %d: %d", ask.d[0], o[2]);
            if (n) link_phone_answer(ask.who, o, n);
        }
        core.rssi = link_rssi();
        bool want = core_wants_link(&core, now);
        link_run(want, core.s.addr, now);
        if (!want && core.link != LINK_CONNECTED) core_link(&core, core.lent_until > now ? LINK_LENT : LINK_NONE);
        else if (want && (core.link == LINK_NONE || core.link == LINK_LENT)) core_link(&core, LINK_LOOKING);
        if (waiting.on && (core.frame_seq != waiting.seq || now > waiting.until)) {
            waiting.on = false;
            answer(&waiting.to, waiting.head[4], waiting.head + 5, DONE, status(last.d + HEAD_OUT, now));
        }
        if (now - ticked >= 200) ticked = now, core_tick(&core, now);
        if (core.screen) {
            int x = 0, y = 0, n = screen_finger(&x, &y);
            panel_touch(&panel, n, x, y, now);
        }
        face(now);

        if (network_up()) net_at = now;
        if (up.state == UP_READY && core_may_restart(&core, now)) {
            if (!ready_at) ready_at = now;
            if (now - ready_at > 1500) {
                ESP_LOGI(TAG, "starting the new program");
                esp_restart();
            }
        }
        if (on_trial && now > TRIAL_MS && core_may_restart(&core, now)) esp_ota_mark_app_invalid_rollback_and_reboot();
        if (now - net_at > 1800000 && core_may_restart(&core, now)) esp_restart();      // half an hour without Wi-Fi: a clean start may help
    }
}
