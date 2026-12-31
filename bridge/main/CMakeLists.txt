if(CONFIG_PRETEND)
    set(link pretend.c)
else()
    set(link ble.c)
endif()
idf_component_register(SRCS main.c core.c network.c ${link} INCLUDE_DIRS .
    PRIV_REQUIRES bt esp_wifi esp_eth esp_netif esp_event nvs_flash app_update esp_partition esp_timer mbedtls driver esp_app_format lwip)
