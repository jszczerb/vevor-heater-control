if(CONFIG_PRETEND)
    set(link pretend.c)
else()
    set(link ble.c screen.c)
endif()
idf_component_register(SRCS main.c core.c phone.c network.c panel.c gfx.c fonts.c reading.c ${link} INCLUDE_DIRS .
    PRIV_REQUIRES bt esp_wifi esp_eth esp_netif esp_event nvs_flash app_update esp_partition esp_timer mbedtls driver esp_app_format lwip esp_lcd esp_driver_i2c esp_driver_ledc)
