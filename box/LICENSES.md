# Where the heater's Bluetooth language comes from

The byte layouts in `dieselheater/protocol.py` follow these open-source projects. The code here is written new.

- [diesel-heater-ble](https://github.com/Spettacolo83/diesel-heater-ble) and [homeassistant-diesel-heater](https://github.com/Spettacolo83/homeassistant-diesel-heater), MIT License:

  > MIT License
  > 
  > Copyright (c) 2026 Stefano Russello
  > 
  > Permission is hereby granted, free of charge, to any person obtaining a copy
  > of this software and associated documentation files (the "Software"), to deal
  > in the Software without restriction, including without limitation the rights
  > to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
  > copies of the Software, and to permit persons to whom the Software is
  > furnished to do so, subject to the following conditions:
  > 
  > The above copyright notice and this permission notice shall be included in all
  > copies or substantial portions of the Software.
  > 
  > THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
  > IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
  > FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
  > AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
  > LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
  > OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
  > SOFTWARE.

The bridge's program (`dieselheater/board/`, source in `../bridge`) is built with Espressif's ESP-IDF 5.4.1 (Apache 2.0) and holds parts of FreeRTOS (MIT), lwIP (BSD), Mbed TLS (Apache 2.0), Apache NimBLE (Apache 2.0), wpa_supplicant (BSD) and Espressif's own radio libraries.
