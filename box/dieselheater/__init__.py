"""Diesel Heater: looks after a Bluetooth diesel heater from a small computer in the same house."""

import os

__version__ = "1.3.0"
APP_ID = "diesel-heater"
NAME = "Diesel Heater"
# The page for a phone, which can use Bluetooth when the Wi-Fi is down. It's the only website that may talk to this app.
PHONE_PAGE = os.environ.get("HEATER_PHONE_PAGE", "https://jszczerb.github.io/vevor-heater-control/")
