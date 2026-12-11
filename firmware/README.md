# E1002 firmware (ESPHome)

Tested with ESPHome **2026.11.3** (CI pins the same version: `pip install esphome==2026.11.3`).

```bash
cp secrets.example.yaml secrets.yaml      # Wi-Fi (2.4 GHz), access token (= the server's API_TOKEN) and base_url
$EDITOR config.yaml                       # sampling period, sound, timeouts, battery calibration
esphome run e1002.yaml --device /dev/cu.usbserial-110
```

- `config.yaml` holds every user-tunable firmware variable, with comments.
- `secrets.yaml` holds Wi-Fi and the token and is not in git.
- Refresh times, bus stop, city, language, units and time zone are set **on the server** (ENV or the form in the web
  emulator), not here: the device receives its schedule at every sync.
- Debugging without sleep: `sleep_enabled: "false"` in `config.yaml`. Verbose USB log: `log_level: DEBUG` (default `INFO`).
- A push update over Wi-Fi (`esphome upload e1002.yaml --device <ip>`, debug mode only, while the device is awake)
  is password-protected with `api_token` from `secrets.yaml`; ESPHome takes it from the config, nothing to type.
  The password is the one the running firmware was built with: after changing `api_token`, update via the server or a cable.

## Languages

The server draws everything on screen. The firmware draws only one thing itself: the red badge shown when a button press
could not refresh the data ("No Wi-Fi · 21:30" / "Server unreachable · 21:30"). Its texts live in `locales/<code>.yaml`.

All locales listed under `packages:` in `e1002.yaml` are compiled in. The server tells the device which one to use with the
`X-Language` header of `/frames.bin` (a language code such as `en` or `ru`); the device keeps the last value in flash
(written only when it changes). Before the first sync, or for a language without a locale file, the badge is in English.

To add a language, e.g. German:

1. Copy `locales/en.yaml` to `locales/de.yaml`, rename the substitutions (`de_no_wifi`, `de_no_server`), translate them and
   change the code in `locale_add("de", …)`.
2. Replace the `glyphs:` line with the characters your texts use that no other file lists yet (here `ÄÖÜäöüß`).
   Latin letters come from `en.yaml`; digits, space and punctuation from the `f_badge` font in `e1002.yaml`.
   A character listed twice fails the build ("Found duplicate glyph"); a missing one is simply not drawn.
3. Add `locale_de: !include locales/de.yaml` under `packages:` in `e1002.yaml`.

`en.yaml` is the fallback and must stay included.

## Over-the-air update (OTA)

The device sleeps almost all the time, so firmware cannot be pushed to it; it pulls new firmware during a sync:

1. `esphome compile e1002.yaml` → image `.esphome/build/e1002/build/firmware.ota.bin`.
2. Upload it to the server: the **Firmware** tab of the emulator (token required) or
   `curl -X PUT $BASE/api/firmware -H "X-Token: $API_TOKEN" --data-binary @firmware.ota.bin`.
3. At the next sync (scheduled refresh or the **green button**) the device compares its build-id (`fw=` in the request)
   with the one the server offers and, if they differ, downloads the image over HTTPS, checks the MD5, flashes itself
   and reboots.

Safeguards: the image is served only with the token (it contains the Wi-Fi password and the token); the update is postponed
while the battery is below `ota_min_v`; at most 3 attempts per build-id. The first flash, and any flash after changing
`partitions.csv`, must be done over a cable.
