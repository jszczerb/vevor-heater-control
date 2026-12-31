// The 2.8 inch touch screen board ZX2D80CE02S (sold by AITRIP and others, made by PanelLan / Wireless-Tag):
// ESP32-S3 with 8 MB, an ST7789 display on an 8-bit bus and an FT5x06 or FT6336 touch chip.
// The wiring and the display's start values come from the maker's own code, github.com/smartpanle/PanelLan_esp32_arduino
// and PanelLan-ESP32-SDK (MIT License, Copyright (c) 2023 PanelLan, 2026 PanelLan-ESP32-SDK).
//
// The same program runs on boards without a screen. The touch chip tells which one it is: it answers on its two wires, or it
// isn't there. The board without a screen (XIAO ESP32S3) has nothing on these pins.
#include "screen.h"
#include "gfx.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/ledc.h"
#include "esp_lcd_panel_io.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#define RESET GPIO_NUM_3            // the display and the touch chip together
#define LIGHT GPIO_NUM_47
#define SDA GPIO_NUM_8
#define SCL GPIO_NUM_9
#define TOUCH 0x38

static const char *TAG = "screen";
static i2c_master_dev_handle_t chip;
static esp_lcd_panel_io_handle_t io;
static uint16_t *band;
static SemaphoreHandle_t sent;
static bool works, turned;

static bool on_sent(esp_lcd_panel_io_handle_t h, esp_lcd_panel_io_event_data_t *e, void *x) {
    BaseType_t woke = pdFALSE;
    xSemaphoreGiveFromISR(sent, &woke);
    return woke;
}
static void command(int c, const void *d, int n) { esp_lcd_panel_io_tx_param(io, c, d, n); }

static const struct { uint8_t c, n, d[14]; } begin[] = {
    {0x3A, 1, {0x05}}, {0xB2, 5, {0x0C, 0x0C, 0x00, 0x33, 0x33}}, {0xB7, 1, {0x46}}, {0xBB, 1, {0x1B}}, {0xC0, 1, {0x2C}}, {0xC2, 1, {0x01}},
    {0xC3, 1, {0x0F}}, {0xC4, 1, {0x20}}, {0xC6, 1, {0x0F}}, {0xD0, 2, {0xA4, 0xA1}}, {0xD6, 1, {0xA1}},
    {0xE0, 14, {0xF0, 0x00, 0x06, 0x04, 0x05, 0x05, 0x31, 0x44, 0x48, 0x36, 0x12, 0x12, 0x2B, 0x34}},
    {0xE1, 14, {0xF0, 0x0B, 0x0F, 0x0F, 0x0D, 0x26, 0x31, 0x43, 0x47, 0x38, 0x14, 0x14, 0x2C, 0x32}},
    {0x21, 0, {0}},
};

static bool find_touch(void) {
    i2c_master_bus_config_t bc = {.i2c_port = I2C_NUM_0, .sda_io_num = SDA, .scl_io_num = SCL, .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7, .flags.enable_internal_pullup = true};
    i2c_master_bus_handle_t bus;
    if (i2c_new_master_bus(&bc, &bus)) return false;
    bool there = false;
    for (int i = 0; i < 12 && !there; i++) {             // the chip needs up to 0.3 s after its reset
        vTaskDelay(pdMS_TO_TICKS(50));
        there = i2c_master_probe(bus, TOUCH, 30) == ESP_OK;
    }
    i2c_device_config_t dc = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = TOUCH, .scl_speed_hz = 400000};
    if (there && !i2c_master_bus_add_device(bus, &dc, &chip)) return true;
    chip = NULL;
    i2c_del_master_bus(bus);
    return false;
}

static bool start_display(void) {
    sent = xSemaphoreCreateBinary();
    esp_lcd_i80_bus_handle_t bus;
    esp_lcd_i80_bus_config_t bc = {.dc_gpio_num = 18, .wr_gpio_num = 17, .clk_src = LCD_CLK_SRC_DEFAULT, .data_gpio_nums = {16, 40, 15, 7, 41, 42, 2, 1},
                                   .bus_width = 8, .max_transfer_bytes = SCREEN_W * BAND * 2, .dma_burst_size = 64};
    esp_lcd_panel_io_i80_config_t ic = {.cs_gpio_num = -1, .pclk_hz = 16000000, .trans_queue_depth = 4, .on_color_trans_done = on_sent, .lcd_cmd_bits = 8, .lcd_param_bits = 8,
                                        .dc_levels = {.dc_data_level = 1}, .flags.swap_color_bytes = 1};
    if (!sent || esp_lcd_new_i80_bus(&bc, &bus) || esp_lcd_new_panel_io_i80(bus, &ic, &io)) return false;
    band = esp_lcd_i80_alloc_draw_buffer(io, SCREEN_W * BAND * 2, MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA);
    if (!band) return false;
    command(0x11, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(120));
    for (int i = 0; i < sizeof begin / sizeof *begin; i++) command(begin[i].c, begin[i].d, begin[i].n);
    return true;
}

bool screen_start(bool way, bool sure) {
    gpio_config_t g = {.pin_bit_mask = 1ULL << RESET, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&g);
    gpio_set_level(RESET, 0);
    vTaskDelay(pdMS_TO_TICKS(20));
    gpio_set_level(RESET, 1);
    bool touch = find_touch();
    if (!touch && !sure) {
        gpio_reset_pin(RESET);
        ESP_LOGI(TAG, "a board without a screen");
        return false;
    }
    if (!touch) ESP_LOGE(TAG, "the touch chip doesn't answer");
    ledc_timer_config_t tc = {.speed_mode = LEDC_LOW_SPEED_MODE, .duty_resolution = LEDC_TIMER_10_BIT, .timer_num = LEDC_TIMER_0, .freq_hz = 21000, .clk_cfg = LEDC_AUTO_CLK};
    ledc_channel_config_t cc = {.gpio_num = LIGHT, .speed_mode = LEDC_LOW_SPEED_MODE, .channel = LEDC_CHANNEL_0, .timer_sel = LEDC_TIMER_0};
    works = !ledc_timer_config(&tc) && !ledc_channel_config(&cc) && start_display();
    if (!works) ESP_LOGE(TAG, "the display didn't start");
    screen_turn(way);
    for (int i = 0; works && i < BANDS; i++) {
        for (int k = 0; k < SCREEN_W * BAND; k++) band[k] = 0;
        screen_send(i);
    }
    if (works) command(0x29, NULL, 0);
    ESP_LOGI(TAG, "the board with the touch screen");
    return true;
}

uint16_t *screen_band(void) { return works ? band : NULL; }

void screen_send(int i) {
    if (!works) return;
    int a = i * BAND, b = a + BAND - 1;
    command(0x2A, (uint8_t[]){0, 0, (SCREEN_W - 1) >> 8, (SCREEN_W - 1) & 255}, 4);
    command(0x2B, (uint8_t[]){a >> 8, a & 255, b >> 8, b & 255}, 4);
    if (esp_lcd_panel_io_tx_color(io, 0x2C, band, SCREEN_W * BAND * 2) || xSemaphoreTake(sent, pdMS_TO_TICKS(200)) != pdTRUE) {
        ESP_LOGE(TAG, "the display stopped taking pictures");       // the bridge goes on without it
        works = false;
    }
}

// Both ways are on their side, 320 wide; they differ by half a turn. The touch chip counts like the display's own memory.
void screen_turn(bool way) {
    turned = way;
    if (works) command(0x36, (uint8_t[]){way ? 0x60 : 0xA0}, 1);
}

void screen_light(int percent) {
    if (!works) return;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, percent * 1023 / 100);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0);
}

int screen_finger(int *x, int *y) {
    uint8_t d[5];
    if (!chip || i2c_master_transmit_receive(chip, (uint8_t[]){0x02}, 1, d, 5, 20)) return 0;
    int n = d[0] & 15, tx = (d[1] & 15) << 8 | d[2], ty = (d[3] & 15) << 8 | d[4];
    if (n < 1 || n > 5 || tx >= 240 || ty >= 320) return 0;
    *x = turned ? ty : 319 - ty;
    *y = turned ? 239 - tx : tx;
    return n;
}
