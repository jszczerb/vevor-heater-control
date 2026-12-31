// Finds the heater by its address, connects, listens to FFE1 and writes to it. For phones it's the other way round:
// it announces itself, and they connect to it. NimBLE.
#include "core.h"
#include "link.h"
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"
#include <string.h>

static const char *TAG = "heater";
static const ble_uuid16_t SVC = BLE_UUID16_INIT(0xFFE0), CHR = BLE_UUID16_INIT(0xFFE1), CCCD = BLE_UUID16_INIT(0x2902);

enum { IDLE, LOOKING, CONNECTING, ASKING, READY };
static volatile uint8_t state;
static volatile bool synced, finding;
static uint16_t conn = BLE_HS_CONN_HANDLE_NONE, svc_end, chr_val;
static uint8_t chr_props, own_type, target[6];
static uint64_t since, not_before, wrong_until, find_until, wrote_at;
static volatile bool wrong;
static volatile int8_t rssi;
static QueueHandle_t events;
static SemaphoreHandle_t lock;

typedef struct { uint8_t addr[6], type; int8_t rssi; uint8_t services, name_len; char name[30]; } found_t;
static found_t found[40];
static int n_found;

static struct { uint8_t cmd[4][8]; int n; } out;

static void tell(uint8_t link) {
    link_event_t e = {.link = link};
    xQueueSend(events, &e, 0);
}

static void reversed(uint8_t *to, const uint8_t *from) { for (int i = 0; i < 6; i++) to[i] = from[5 - i]; }

static void note_found(const struct ble_gap_disc_desc *d) {
    struct ble_hs_adv_fields f;
    if (ble_hs_adv_parse_fields(&f, d->data, d->length_data) != 0) memset(&f, 0, sizeof f);
    uint8_t a[6];
    reversed(a, d->addr.val);
    xSemaphoreTake(lock, portMAX_DELAY);
    found_t *x = NULL;
    for (int i = 0; i < n_found; i++) if (!memcmp(found[i].addr, a, 6)) x = &found[i];
    if (!x && n_found < 40) {
        x = &found[n_found++];
        memset(x, 0, sizeof *x);
    } else if (!x) {                          // full: the weakest one without a name makes room
        for (int i = 0; i < n_found; i++) if (!found[i].name_len && !found[i].services && found[i].rssi < d->rssi && (!x || found[i].rssi < x->rssi)) x = &found[i];
        if (x) memset(x, 0, sizeof *x);
    }
    if (x) {
        memcpy(x->addr, a, 6);
        x->type = d->addr.type;
        x->rssi = d->rssi;
        if (f.name && f.name_len) {
            x->name_len = f.name_len > 30 ? 30 : f.name_len;
            memcpy(x->name, f.name, x->name_len);
        }
        static const uint16_t known[] = {0xFFE0, 0xFFF0, 0xBD39, 0xA201, 0xFD50};
        for (int i = 0; i < f.num_uuids16; i++) for (int k = 0; k < 5; k++) if (ble_uuid_u16(&f.uuids16[i].u) == known[k]) x->services |= 1 << k;
        if (f.svc_data_uuid16 && f.svc_data_uuid16_len >= 2) for (int k = 0; k < 5; k++) if ((f.svc_data_uuid16[0] | f.svc_data_uuid16[1] << 8) == known[k]) x->services |= 1 << k;
    }
    xSemaphoreGive(lock);
}

static void give_up(const char *why, int rc) {
    ESP_LOGW(TAG, "%s (%d)", why, rc);
    if (conn != BLE_HS_CONN_HANDLE_NONE) ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM);
    else state = IDLE;
}

static int on_listening(uint16_t h, const struct ble_gatt_error *e, struct ble_gatt_attr *a, void *x) {
    if (e->status) { give_up("couldn't listen to the heater", e->status); return 0; }
    state = READY;
    ESP_LOGI(TAG, "connected");
    tell(LINK_CONNECTED);
    return 0;
}

static int on_dsc(uint16_t h, const struct ble_gatt_error *e, uint16_t chr, const struct ble_gatt_dsc *d, void *x) {
    static uint16_t cccd;
    if (!e->status) {
        if (ble_uuid_cmp(&d->uuid.u, &CCCD.u) == 0 && !cccd) cccd = d->handle;
        return 0;
    }
    uint16_t at = cccd;
    cccd = 0;
    if (e->status != BLE_HS_EDONE || !at) { give_up("no way to listen to the heater", e->status); return 0; }
    uint8_t on[2] = {chr_props & BLE_GATT_CHR_PROP_NOTIFY ? 1 : 2, 0};
    int rc = ble_gattc_write_flat(h, at, on, 2, on_listening, NULL);
    if (rc) give_up("couldn't listen to the heater", rc);
    return 0;
}

static int on_chr(uint16_t h, const struct ble_gatt_error *e, const struct ble_gatt_chr *c, void *x) {
    if (!e->status) {
        chr_val = c->val_handle;
        chr_props = c->properties;
        return 0;
    }
    int rc = e->status == BLE_HS_EDONE && chr_val ? ble_gattc_disc_all_dscs(h, chr_val, svc_end, on_dsc, NULL) : e->status;
    if (e->status == BLE_HS_EDONE && !chr_val) wrong = true;
    if (rc) give_up("no FFE1", rc);
    return 0;
}

static int on_svc(uint16_t h, const struct ble_gatt_error *e, const struct ble_gatt_svc *s, void *x) {
    static uint16_t start;
    if (!e->status) {
        start = s->start_handle;
        svc_end = s->end_handle;
        return 0;
    }
    uint16_t at = start;
    start = chr_val = 0;
    if (e->status == BLE_HS_EDONE && !at) wrong = true;
    int rc = e->status == BLE_HS_EDONE && at ? ble_gattc_disc_chrs_by_uuid(h, at, svc_end, &CHR.u, on_chr, NULL) : e->status;
    if (rc) give_up("no FFE0", rc);
    return 0;
}

static int on_mtu(uint16_t h, const struct ble_gatt_error *e, uint16_t mtu, void *x) {
    ESP_LOGI(TAG, "messages up to %d bytes", mtu);
    int rc = ble_gattc_disc_svc_by_uuid(h, &SVC.u, on_svc, NULL);
    if (rc) give_up("couldn't ask what it is", rc);
    return 0;
}

static int on_gap(struct ble_gap_event *e, void *x);

static void take(const ble_addr_t *a) {
    static const struct ble_gap_conn_params how = {.scan_itvl = 160, .scan_window = 80, .itvl_min = 24, .itvl_max = 40, .latency = 0, .supervision_timeout = 600};
    ble_gap_disc_cancel();
    state = CONNECTING;
    int rc = ble_gap_connect(own_type, a, 15000, &how, on_gap, NULL);
    if (rc) { ESP_LOGW(TAG, "couldn't start connecting (%d)", rc); state = IDLE; }
    else tell(LINK_CONNECTING);
}

static int on_gap(struct ble_gap_event *e, void *x) {
    switch (e->type) {
    case BLE_GAP_EVENT_DISC: {
        if (finding) { note_found(&e->disc); return 0; }
        uint8_t a[6];
        reversed(a, e->disc.addr.val);
        if (state == LOOKING && !memcmp(a, target, 6)) {
            rssi = e->disc.rssi;
            take(&e->disc.addr);
        }
        return 0;
    }
    case BLE_GAP_EVENT_DISC_COMPLETE:
        if (state == LOOKING) state = IDLE;
        finding = false;
        return 0;
    case BLE_GAP_EVENT_CONNECT:
        if (e->connect.status) { state = IDLE; tell(LINK_LOOKING); return 0; }
        conn = e->connect.conn_handle;
        state = ASKING;
        if (ble_gattc_exchange_mtu(conn, on_mtu, NULL)) give_up("couldn't talk to it", 0);
        return 0;
    case BLE_GAP_EVENT_DISCONNECT:
        ESP_LOGI(TAG, "disconnected (%d)", e->disconnect.reason);
        conn = BLE_HS_CONN_HANDLE_NONE;
        state = IDLE;
        tell(wrong ? LINK_WRONG : LINK_LOOKING);
        return 0;
    case BLE_GAP_EVENT_NOTIFY_RX: {
        link_event_t n = {.link = LINK_CONNECTED};
        uint16_t len = OS_MBUF_PKTLEN(e->notify_rx.om);
        n.len = len > sizeof n.data ? sizeof n.data : len;
        if (n.len && e->notify_rx.attr_handle == chr_val) {
            os_mbuf_copydata(e->notify_rx.om, 0, n.len, n.data);
            xQueueSend(events, &n, 0);
        }
        return 0;
    }
    }
    return 0;
}

// --- phones ---------------------------------------------------------------------------------------------
// b8d30001-6c1f-4f0a-9d6e-7a1c5e2f4a10, and ...0002 for the orders and answers
#define ID(n) BLE_UUID128_INIT(0x10, 0x4A, 0x2F, 0x5E, 0x1C, 0x7A, 0x6E, 0x9D, 0x0A, 0x4F, 0x1F, 0x6C, n, 0x00, 0xD3, 0xB8)
static const ble_uuid128_t PHONE_SVC = ID(1), PHONE_CHR = ID(2);
#define PHONES 2
static const char NAME[] = "Bridge to heater";
static struct { uint16_t conn; volatile uint64_t heard; } phone[PHONES];
static uint16_t phone_val;
static QueueHandle_t phones;
static volatile uint64_t clock_ms;

static int on_phone(uint16_t h, uint16_t attr, struct ble_gatt_access_ctxt *x, void *y) {
    if (x->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_UNLIKELY;
    phone_order_t o = {.who = h, .len = 0};
    uint16_t n = OS_MBUF_PKTLEN(x->om);
    if (!n || n > PHONE_IN) return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    os_mbuf_copydata(x->om, 0, n, o.d);
    o.len = n;
    for (int i = 0; i < PHONES; i++) if (phone[i].conn == h) phone[i].heard = clock_ms;
    return xQueueSend(phones, &o, 0) == pdTRUE ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static const struct ble_gatt_svc_def services[] = {
    {.type = BLE_GATT_SVC_TYPE_PRIMARY, .uuid = &PHONE_SVC.u, .characteristics = (struct ble_gatt_chr_def[]){
        {.uuid = &PHONE_CHR.u, .access_cb = on_phone, .val_handle = &phone_val, .flags = BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_NOTIFY}, {0}}},
    {0}};

static int on_phone_gap(struct ble_gap_event *e, void *x) {
    if (e->type == BLE_GAP_EVENT_CONNECT && !e->connect.status) {
        for (int i = 0; i < PHONES; i++) if (phone[i].conn == BLE_HS_CONN_HANDLE_NONE) {
            phone[i].heard = clock_ms;
            phone[i].conn = e->connect.conn_handle;
            ESP_LOGI(TAG, "a phone connected");
            return 0;
        }
        ble_gap_terminate(e->connect.conn_handle, BLE_ERR_REM_USER_CONN_TERM);
    }
    if (e->type == BLE_GAP_EVENT_DISCONNECT)
        for (int i = 0; i < PHONES; i++) if (phone[i].conn == e->disconnect.conn.conn_handle) phone[i].conn = BLE_HS_CONN_HANDLE_NONE;
    return 0;
}

static void for_phones(bool heater, uint64_t now) {
    static uint64_t tried;
    clock_ms = now;
    int busy = 0;
    for (int i = 0; i < PHONES; i++) if (phone[i].conn != BLE_HS_CONN_HANDLE_NONE) {
        busy++;
        if (now - phone[i].heard > 60000) phone[i].heard = now, ble_gap_terminate(phone[i].conn, BLE_ERR_REM_USER_CONN_TERM);      // it went quiet: room for the next one
    }
    bool want = heater && busy < PHONES;
    if (want == (bool)ble_gap_adv_active() || now - tried < 2000) return;
    tried = now;
    if (!want) { ble_gap_adv_stop(); return; }
    struct ble_hs_adv_fields a = {.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP, .uuids128 = &PHONE_SVC, .num_uuids128 = 1, .uuids128_is_complete = 1},
                             more = {.name = (const uint8_t *)NAME, .name_len = sizeof NAME - 1, .name_is_complete = 1};
    struct ble_gap_adv_params how = {.conn_mode = BLE_GAP_CONN_MODE_UND, .disc_mode = BLE_GAP_DISC_MODE_GEN, .itvl_min = 480, .itvl_max = 560};      // three times a second
    int rc = ble_gap_adv_set_fields(&a);
    if (!rc) rc = ble_gap_adv_rsp_set_fields(&more);
    if (!rc) rc = ble_gap_adv_start(own_type, NULL, BLE_HS_FOREVER, &how, on_phone_gap, NULL);
    if (rc) ESP_LOGW(TAG, "couldn't announce itself to phones (%d)", rc);
}

bool link_phone(phone_order_t *o) { return xQueueReceive(phones, o, 0) == pdTRUE; }

void link_phone_answer(uint16_t who, const uint8_t *d, int len) {
    uint8_t p[PHONE_PIECE];
    for (int i = 0, n; (n = phone_piece(d, len, i, p)); i++) {
        struct os_mbuf *m = ble_hs_mbuf_from_flat(p, n);
        if (!m || ble_gatts_notify_custom(who, phone_val, m)) return;       // the phone asks again
    }
}

static void on_sync(void) {
    ble_hs_util_ensure_addr(0);
    ble_hs_id_infer_auto(0, &own_type);
    synced = true;
}
static void on_reset(int why) { ESP_LOGW(TAG, "Bluetooth started again (%d)", why); synced = false; finding = false; conn = BLE_HS_CONN_HANDLE_NONE; for (int i = 0; i < PHONES; i++) phone[i].conn = BLE_HS_CONN_HANDLE_NONE; state = IDLE; tell(LINK_LOOKING); }
static void host(void *x) { nimble_port_run(); nimble_port_freertos_deinit(); }

void link_start(void) {
    events = xQueueCreate(24, sizeof(link_event_t));
    lock = xSemaphoreCreateMutex();
    phones = xQueueCreate(6, sizeof(phone_order_t));
    for (int i = 0; i < PHONES; i++) phone[i].conn = BLE_HS_CONN_HANDLE_NONE;
    ESP_ERROR_CHECK(nimble_port_init());
    ble_svc_gap_init();
    ble_svc_gatt_init();
    ble_svc_gap_device_name_set(NAME);
    ESP_ERROR_CHECK(ble_gatts_count_cfg(services));
    ESP_ERROR_CHECK(ble_gatts_add_svcs(services));
    ble_hs_cfg.sync_cb = on_sync;
    ble_hs_cfg.reset_cb = on_reset;
    ble_att_set_preferred_mtu(247);
    nimble_port_freertos_init(host);
}

bool link_next(link_event_t *e) { return xQueueReceive(events, e, 0) == pdTRUE; }
int8_t link_rssi(void) { return rssi; }

bool link_write(const uint8_t cmd[8], bool urgent) {
    if (state != READY) return false;
    if (urgent) out.n = 0;                    // off goes before anything that waits
    if (out.n == 4) return false;
    memcpy(out.cmd[out.n++], cmd, 8);
    return true;
}

static void pace(uint64_t now) {              // the board drops commands that come too close together
    if (state != READY) { out.n = 0; return; }
    if (!out.n || now - wrote_at < 250) return;
    int rc = chr_props & BLE_GATT_CHR_PROP_WRITE ? ble_gattc_write_flat(conn, chr_val, out.cmd[0], 8, NULL, NULL)
                                                 : ble_gattc_write_no_rsp_flat(conn, chr_val, out.cmd[0], 8);
    if (rc) ESP_LOGW(TAG, "a command didn't go out (%d)", rc);
    wrote_at = now;
    memmove(out.cmd[0], out.cmd[1], 8 * --out.n);
}

void link_run(bool want, const uint8_t addr[6], uint64_t now) {
    static uint64_t rssi_at;
    static uint8_t was;
    pace(now);
    if (state != was) was = state, since = now;
    if (!synced) return;
    static const uint8_t none[6];
    for_phones(memcmp(addr, none, 6) != 0, now);
    bool other = memcmp(target, addr, 6) != 0;
    if (wrong && state == IDLE) wrong = false, wrong_until = now + 120000;
    if (other) wrong_until = 0;
    if ((!want || other) && state != IDLE) {
        if (conn != BLE_HS_CONN_HANDLE_NONE) ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM);
        else if (state == CONNECTING) ble_gap_conn_cancel();
        else if (state == LOOKING) { ble_gap_disc_cancel(); state = IDLE; }
        if (now - since < 10000) return;
    }
    if (state == IDLE && other) memcpy(target, addr, 6);
    if ((state == CONNECTING || state == ASKING) && now - since > 40000) {
        since = now;
        if (conn != BLE_HS_CONN_HANDLE_NONE) give_up("it took too long", 0);
        else { ble_gap_conn_cancel(); state = IDLE; }
    }
    if (state == READY && now - rssi_at > 5000) {
        int8_t r;
        rssi_at = now;
        if (!ble_gap_conn_rssi(conn, &r) && r != 127) rssi = r;
    }
    if (finding && now > find_until) { ble_gap_disc_cancel(); finding = false; }
    if (state == IDLE && want && !finding && now >= wrong_until && now >= not_before && now - since > 300) {
        struct ble_gap_disc_params how = {.itvl = 160, .window = 80, .passive = 1, .filter_duplicates = 0};    // half the time, so the Wi-Fi gets its share
        int rc = ble_gap_disc(own_type, 30000, &how, on_gap, NULL);
        if (rc && rc != BLE_HS_EALREADY) { ESP_LOGW(TAG, "couldn't listen around (%d)", rc); not_before = now + 2000; return; }
        state = LOOKING;
        tell(LINK_LOOKING);
    }
}

void link_scan(uint8_t seconds, uint64_t now) {
    if (state != IDLE || !synced) return;
    struct ble_gap_disc_params how = {.itvl = 160, .window = 80, .passive = 0, .filter_duplicates = 0};
    xSemaphoreTake(lock, portMAX_DELAY);
    n_found = 0;
    xSemaphoreGive(lock);
    ble_gap_disc_cancel();
    finding = true;
    find_until = now + seconds * 1000ULL;
    if (ble_gap_disc(own_type, seconds * 1000, &how, on_gap, NULL)) finding = false;
}

int link_found(int from, uint8_t *o, int max) {
    int at = 1;
    xSemaphoreTake(lock, portMAX_DELAY);
    o[0] = n_found;
    for (int i = from; i < n_found && at + 10 + found[i].name_len <= max; i++) {
        memcpy(o + at, found[i].addr, 6);
        o[at + 6] = found[i].type;
        o[at + 7] = (uint8_t)found[i].rssi;
        o[at + 8] = found[i].services;
        o[at + 9] = found[i].name_len;
        memcpy(o + at + 10, found[i].name, found[i].name_len);
        at += 10 + found[i].name_len;
    }
    xSemaphoreGive(lock);
    return at;
}
