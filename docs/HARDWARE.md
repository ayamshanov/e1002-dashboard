# Hardware notes — Seeed reTerminal E1002

Status legend: **✔ verified** on the author's unit, **◦ documented** by Seeed but not independently verified, **? unknown**.

| Item | Value | Status |
|---|---|---|
| SoC | ESP32-S3 rev 0.2, dual core 240 MHz, Wi-Fi 2.4 GHz + BLE | ✔ (`esptool chip-id`) |
| Memory | 8 MB octal PSRAM (`mode: octal`, 80 MHz), 32 MB quad flash | ✔ |
| Display | 7.3″ E Ink Spectra 6, 800×480, 6 colours, full refresh ≈ 29 s, no partial refresh | ✔ |
| Display pins | SPI CLK 7, MOSI 9; CS 10, DC 11, RST 12, BUSY 13 (inverted, pull-up) — set by ESPHome model `Seeed-reTerminal-E1002` | ◦ (works) |
| Temp/humidity | SHT4x @0x44, I²C SDA 19 / SCL 20 | ✔ |
| RTC | PCF8563 @0x51 (same bus) — keeps UTC | ✔ |
| Buttons | GPIO3 green, GPIO4 right white, GPIO5 left white; active low, internal pull-ups | ✔ |
| Wake from deep sleep | **all three buttons** via ext1 `ANY_LOW` (Seeed's example only shows GPIO4) | ✔ |
| Buzzer | GPIO45, passive → LEDC PWM; ~2.7 kHz, 12 % duty is audible and quiet | ✔ audible |
| LED | GPIO6 (inverted) — unused | ◦ |
| Battery | LiPo (≈2000 mAh assumed), ADC GPIO1 through ×2 divider, enable pin GPIO21 must be HIGH before reading | ✔ readings ≈4.1–4.2 V on USB power |
| microSD | enable GPIO16, detect GPIO15, SPI MISO 8 — unused | ◦ |
| Microphone | PDM, enable GPIO38, CLK 42, DATA 41 — unused | ◦ |
| USB | CH340 USB-UART bridge → **UART0** (`/dev/cu.usbserial-*`), auto-reset works (no boot button needed) | ✔ |

## Flash layout (`firmware/partitions.csv`)

```
nvs      0x009000  24 KB      ESPHome preferences
otadata  0x00F000   8 KB
phy_init 0x011000   4 KB
app0     0x020000  1.75 MB    (firmware ≈ 1.0 MB)
app1     0x1E0000  1.75 MB    OTA target
cache    0x3A0000  512 KB     type data/0x40 — index + up to 7 frames × 64 KB
```
ESPHome is told `flash_size: 16MB` because larger sizes require an experimental flag; everything used lives in the first 4 MB.

## Memory that survives sleep

| Memory | Survives deep sleep | Used for |
|---|---|---|
| PSRAM (8 MB) | no | frame buffer while awake (192 KB) |
| RTC slow RAM (8 KB) | yes (lost on power loss) | sample buffer, schedule, counters |
| Flash | yes | frame cache, OTA slots |

## E-ink behaviour to expect

- A refresh flashes many colours for 20–30 s. Looks like garbage, isn't. The picture stays with zero power.
- The panel should not be refreshed more often than about every few minutes; the firmware refreshes at most on schedule and on button presses.
- Colours on the real panel are more muted than the browser emulator's "device-like" mode; the emulator's palette is an approximation.

## Power (not yet measured)

Deep-sleep current, per-wake energy and real battery life have **not been measured**. The Sensors tab estimates discharge from voltage
(`server/app/battery.py`, LiPo curve) after ~24 h of data. Expectation: a few seconds of Wi-Fi per upload and ~30 s of e-ink refresh dominate the budget.
