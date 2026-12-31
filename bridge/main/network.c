// Joins the home's Wi-Fi, and keeps trying for as long as it takes. In the emulator: a pretend network cable.
#include "config.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "sdkconfig.h"
#include <string.h>

static const char *TAG = "network";
static volatile bool up;
bool network_up(void) { return up; }

static void on_ip(void *x, esp_event_base_t b, int32_t id, void *data) {
    if (id == IP_EVENT_STA_GOT_IP || id == IP_EVENT_ETH_GOT_IP) {
        up = true;
        ESP_LOGI(TAG, "on the network");
    }
    if (id == IP_EVENT_STA_LOST_IP) up = false;
}

#if CONFIG_PRETEND
#include "esp_eth.h"
int8_t network_rssi(void) { return -50; }
void network_start(const setup_t *s) {
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_config_t nc = ESP_NETIF_DEFAULT_ETH();
    esp_netif_t *n = esp_netif_new(&nc);
    eth_mac_config_t mc = ETH_MAC_DEFAULT_CONFIG();
    eth_phy_config_t pc = ETH_PHY_DEFAULT_CONFIG();
    pc.autonego_timeout_ms = 100;
    esp_eth_config_t ec = ETH_DEFAULT_CONFIG(esp_eth_mac_new_openeth(&mc), esp_eth_phy_new_dp83848(&pc));
    esp_eth_handle_t h;
    ESP_ERROR_CHECK(esp_eth_driver_install(&ec, &h));
    ESP_ERROR_CHECK(esp_netif_attach(n, esp_eth_new_netif_glue(h)));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, on_ip, NULL));
    ESP_ERROR_CHECK(esp_eth_start(h));
}
#else
static esp_timer_handle_t again;
static void join(void *x) { esp_wifi_connect(); }

static void on_wifi(void *x, esp_event_base_t b, int32_t id, void *data) {
    if (id == WIFI_EVENT_STA_START) esp_wifi_connect();
    if (id == WIFI_EVENT_STA_DISCONNECTED) {
        up = false;
        ESP_LOGW(TAG, "no Wi-Fi (reason %d), trying again", ((wifi_event_sta_disconnected_t *)data)->reason);
        esp_timer_stop(again);
        esp_timer_start_once(again, 3000000);
    }
}

int8_t network_rssi(void) {
    int r;
    return up && esp_wifi_sta_get_rssi(&r) == ESP_OK ? r : 0;
}

void network_start(const setup_t *s) {
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_t *n = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(n, "heater-bridge");
    wifi_init_config_t ic = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&ic));
    esp_timer_create_args_t t = {.callback = join, .name = "join"};
    ESP_ERROR_CHECK(esp_timer_create(&t, &again));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, on_ip, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));      // the password stays in the one place it was put
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    wifi_config_t c = {.sta = {.scan_method = WIFI_ALL_CHANNEL_SCAN, .sort_method = WIFI_CONNECT_AP_BY_SIGNAL,
                               .threshold.authmode = s->pass_len ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN, .sae_pwe_h2e = WPA3_SAE_PWE_BOTH, .pmf_cfg.capable = true}};
    memcpy(c.sta.ssid, s->ssid, s->ssid_len);
    memcpy(c.sta.password, s->pass, s->pass_len);
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &c));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_MIN_MODEM));          // Bluetooth on the same antenna needs the Wi-Fi to rest now and then
}
#endif
