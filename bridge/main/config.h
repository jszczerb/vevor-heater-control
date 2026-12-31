#pragma once
#include <stdbool.h>
#include <stdint.h>
// Written over USB when the bridge is set up, and never sent anywhere: "DHBSETUP" | 1 | name length, name (32) |
// password length, password (64) | key (32) | crc32
typedef struct __attribute__((packed)) {
    char magic[8];
    uint8_t version, ssid_len;
    char ssid[32];
    uint8_t pass_len;
    char pass[64];
    uint8_t key[32];
    uint32_t crc;
} setup_t;
_Static_assert(sizeof(setup_t) == 143, "layout");
void network_start(const setup_t *s);
bool network_up(void);
int8_t network_rssi(void);
