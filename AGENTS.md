# AGENTS.md — guide for AI coding agents

Operational guide for working in this repository. Humans: see [README.md](README.md). Keep this file accurate — if you change how
something is built, tested or deployed, update it in the same commit.

## What this project is

A self-hosted dashboard for the **Seeed reTerminal E1002** (7.3" 800×480 six-colour e-ink, ESP32-S3).
Two programs that talk over HTTPS:

| Part | Where | What it does |
|---|---|---|
| **server** | `server/` (Python, FastAPI, Playwright) | Collects data (weather, air quality, bus arrivals, sensor history), renders each screen as HTML → PNG → 6-colour frame, serves a browser emulator, settings API, telemetry intake, OTA firmware store |
| **firmware** | `firmware/` (ESPHome, C++ header) | Sleeps almost always; wakes on a timer or any of 3 buttons, samples SHT4x + battery, uploads batches, caches all tabs in flash, draws a frame, can update itself over the air |

The device renders nothing itself: **the server draws pixels, the device only displays them.** Anything visual is a change in
`server/app/templates/*.html`, `server/app/chart.py` or `server/app/render.py`.

## Repository map

```
server/app/main.py        FastAPI routes, build_context() (data for templates), schedule maths
server/app/settings.py    settings: ENV defaults + DB overrides + validation (stop via GTFS, city via geocoder, time zone…)
server/app/i18n.py        locale loading and lookup (class T), units conversion (class U)
server/app/locales/       one JSON file per language: <code>.json (en.json is the reference); languages are discovered from the files
server/app/templates/     base.html (tab bar, battery pill), one template per tab, _fonts.css (embedded DejaVu), og.html
server/app/chart.py       SVG charts: climate (48 h), meteogram (24 h), 7-day, 30-day range
server/app/render.py      HTML → PNG (Playwright) → 6-colour palette → native 4 bpp RLE frame
server/app/weather.py     Open-Meteo forecast / air quality / sun times, wind colour scale, caches
server/app/transit.py     Sofia GTFS (static + realtime) → upcoming arrivals for one stop
server/app/holidays.py    Bulgarian public holidays (computed, no network)
server/app/photoframe.py  evening photo frame: mode choice, content/photos, prefetch, render
server/app/content_examples/  tiny CC0 examples (texts per language: *.<code>.yaml); real collections live in $DATA_DIR/content
                          (locally: private-content/, git-ignored)
server/app/sky.py         astronomy for the Night tab: Sun/Moon/planets, phases, rise/set (tests compare to JPL DE421)
server/app/skydata.py     star/constellation/fact/meteor-shower/eclipse catalogues (names come from the locale files)
server/app/skyview.py     Night tab: SVG sky map + data for night.html; label placement
server/app/firmware.py    OTA image store: parse ESP image, build-id, md5
server/app/db.py          SQLite: samples, battery, devices, settings
server/app/static/index.html   the whole web UI (vanilla JS, no build step)
server/app/static/sw.js, icons/   PWA service worker (network-first) and icons (`python server/tools/make_icons.py`); manifest is `main.manifest()`
server/tests/             pytest suite (see Testing)
server/tools/             check_layout.py (live layout check), make_screenshots.py, make_icons.py
firmware/e1002.yaml       ESPHome config: scripts = the wake cycle
firmware/e1002.h          C++: RLE decoder, flash cache, RTC sample buffer, OTA helpers
firmware/config.yaml      user-tunable firmware variables;  secrets.yaml (git-ignored) = Wi-Fi, token, base_url
firmware/locales/         <code>.yaml: the few texts the device draws itself; language chosen by the server's X-Language header
firmware/partitions.csv   custom partition table (has the `cache` partition)
docs/PROTOCOL.md          device ↔ server wire formats — read before touching either side
docs/HARDWARE.md          pins, memory, what was verified on the real device
scripts/deploy-dokploy.sh deploy the server to Dokploy (all ids from env vars)
scripts/upload-content.sh upload private photo-frame collections/photos to a running server
```

## Setup, run, test

```bash
make setup          # venv in server/.venv, dependencies, Playwright Chromium
make run            # http://localhost:8000  (DEV=1: settings editable without a token)
make test-fast      # ~2 s, no browser — run constantly
make test           # everything incl. Chromium render + layout tests (~30 s) — run before every commit
make help
```

### Python dependencies (pinned)

`server/requirements.txt` is a **full lock**: direct dependencies first, then every transitive one, all with `==`
(the Docker image, CI and `make setup` install exactly this set; `requirements-dev.txt` adds pytest and its deps).
Dependabot (`.github/dependabot.yml`) opens weekly PRs for pip, GitHub Actions and the base image; CI runs `pip-audit` and the
whole test suite inside the image built from `server/Dockerfile` (so a base-image or Python bump is tested as deployed).
To bump by hand: change the direct pin, then refresh the transitive section for the image's Python and check that it still
resolves for Linux:

```bash
server/.venv/bin/pip install <pkg>==<ver> && make test                       # tests must pass on the new version
cd server && uv pip compile requirements.txt --python-version 3.12 --python-platform x86_64-manylinux_2_28 --no-header --no-annotate
#   → copy the resulting versions into the "transitive" section (same for pytest's deps in requirements-dev.txt)
uvx pip-audit --strict -r requirements-dev.txt
```

Tests never touch the network: weather, air quality and GTFS are monkeypatched in `server/tests/conftest.py`, time is frozen
(`NOW` = Tue 2026-12-01 21:30 Europe/Sofia), DB is a temp dir. **Do not add tests that need the internet.**
Screens depend on live weather/GTFS, so screenshots (`make screenshots`) are the only thing that does hit the network.

### What the tests protect (and what you must add when you change things)

| Change | Required test update |
|---|---|
| Any template/CSS/chart change | `tests/test_layout.py` must pass — **nothing may leave the 800×480 frame**, in every language, every unit set, low battery, no data, extreme values |
| New/changed string | add the key to `server/app/locales/en.json` (the reference: it must contain every key) **and** translate it in `ru.json` (keep it complete); the i18n tests enforce both. Device-drawn texts: every `firmware/locales/*.yaml` |
| New setting | `settings.py` (env default, validation, `get()`), `main.py` `_settings_view`, `index.html` (`FIELDS`, form), labels in the locale files, `.env.example`, README table, tests in `test_settings.py`/`test_api.py` |
| New tab | `config.PAGES`, template, `tab_<name>` in the locale files, firmware `page_max_age()` array order, layout test picks it up automatically, README screenshots |
| Frame format / `frames.bin` / telemetry / headers | `tests/test_protocol.py`, `tests/test_render.py` **and** the firmware side (`e1002.h`, `e1002.yaml`) — see `docs/PROTOCOL.md` |
| Bug fix | add a regression test first (see `test_axis_always_contains_the_data`) |

A test that cannot fail is worthless: when you add one, break the code on purpose once and confirm it goes red.

### The layout rule (history: why it exists)

The screen is a picture; if text is cut off at the bottom there is no way to fix it on the device. Once the main tab was clipped in
production because Docker rendered with a wider font than the developer's Mac. Therefore the **DejaVu Sans font is embedded**
(`templates/_fonts.css`, subset woff2) so metrics are identical everywhere, and `test_layout.py` renders every tab in
every language × 3 unit sets × several data scenarios. Russian is currently the longest language; low battery adds a red pill to the tab bar.
After deploying, also run `make check-layout URL=https://<host> DEVICE=<id>` against the real service and **look at the production PNG**
(`/screen.png?page=main&emu=1&preview=1`).

## Deploying the server

Production runs the `server/Dockerfile` image in Dokploy (any Docker host works, see README). Dokploy builds straight from the
GitHub repository (branch `main`, build path `/server`, watch path `server/**`). **A push to `main` deploys only after every CI check
is green**: the last CI job (`deploy`) forwards the push to the Dokploy deploy webhook (repository secret `DOKPLOY_DEPLOY_HOOK`),
and Dokploy skips commits that do not touch `server/**`. There is no direct GitHub → Dokploy webhook (it would deploy before the
tests). Nothing is uploaded by hand. To redeploy and verify:

```bash
export DOKPLOY_URL=https://dokploy.example.com DOKPLOY_KEY=… DOKPLOY_APP_ID=… SERVICE_URL=https://e1002.example.com
CHECK_DEVICE=e1002 ./scripts/deploy-dokploy.sh      # fast tests → build origin/main in Dokploy → /healthz → layout check
```

- The app is configured by **ENV** in Dokploy (`API_TOKEN`, `PUBLIC_URL`, `LANGUAGE`, …, see `server/.env.example`).
  Changing env = `application.saveEnvironment` (replaces the *whole* env string — read it first, modify, write back) then redeploy.
- **Never fetch from the network inside a device request** (the firmware times out at 25 s): a background task (`main._warmer`)
  refreshes timetable (GTFS zip: once a day after 04:00 local; the city server has no ETag, so it is a full 19 MB download),
  forecast (1 h), air quality (3 h) and, 75 s before every `WAKE_TIMES` entry, pre-renders `frames.bin`; failures back off 10 min.
  Request paths call `weather.forecast()` / `air()` / `transit.ensure_static()` without `max_age` and only read caches.
  Tests: `tests/test_freshness.py`, `test_transit.py`. Realtime bus delays are fetched at render time (30 s cache), by design.
- **The web UI is public and anonymous**: `emu=1`, `/page/*`, `og.png` and every request without `X-Token` render the public profile
  (`settings.visitor_override`) with no home data. Anything new that reads `db` for a page must respect `anon` in `main._context`;
  new data endpoints need `require_owner`. Tests: `tests/test_privacy.py`.
- **Web UI security** (the owner's token lives in `localStorage`): `/` is served with a per-request **CSP nonce**
  (`main.security_headers`, `CSP_SHELL`; every inline `<script>` gets it), `/page/*` allows no scripts at all, everything else
  gets `default-src 'none'`. So in `index.html`: **no inline handlers** (`onclick=`, `onsubmit=` — use `addEventListener`),
  no `eval`/`new Function`, no external CDNs, and **never `innerHTML` with server, external (GTFS, geocoder, device firmware) or
  `localStorage` data** — build nodes with `textContent`/the `mk()` helper. Bump `CACHE` in `sw.js` when the shell changes.
  Anonymous renders are throttled: 60/min per client IP (`ANON_RENDERS_PER_MIN`), at most 2 at once (`ANON_RENDERS`),
  the device always goes first. Tests: `tests/test_web_csp.py`, `tests/test_security.py`.
- **Never commit the owner's collections or photos** (`private-content/`); the repository only carries a few freely licensed examples,
  and anonymous visitors only ever see those (`photoframe.public()`). Wikimedia rejects scripted requests without contact details in
  the User-Agent — don't put the owner's contacts there without asking.
- Persistent data lives in the `/data` volume: SQLite DB, cached GTFS zip, uploaded firmware. Never delete it casually.
- **The container runs as the unprivileged user `app` (uid 10001).** The entrypoint (generated inside `server/Dockerfile`,
  so the image is self-contained in one file) starts as root only to `chown -R app:app /data` when something
  there is owned by someone else (volumes created by older root images), then drops privileges with `setpriv` and execs uvicorn.
  Chromium lives in `/ms-playwright` (`PLAYWRIGHT_BROWSERS_PATH`). Don't write outside `/data` and `/tmp` at runtime.
  The base image is pinned by digest (`python:3.12-slim@sha256:…`; Dependabot bumps it).
- uvicorn runs with `--proxy-headers` and `FORWARDED_ALLOW_IPS=*` (image ENV): the real client IP comes from the reverse proxy's
  `X-Forwarded-For` (Traefik in Dokploy). If the port is ever exposed without a proxy, set `FORWARDED_ALLOW_IPS` to the proxy address.
- The service must be reachable at a **valid public HTTPS** URL: the firmware verifies certificates.
- After a deploy that changes the number/order of tabs the device keeps showing its cached frames until its next sync
  (green button or scheduled wake). The firmware reads the tab count from the server, so no reflash is needed for that.

## Firmware: build, flash, update

Toolchain: **ESPHome 2026.11.3** (`pip install esphome==2026.11.3`; CI validates the YAML with the same version — bump both together).

```bash
cd firmware && cp secrets.example.yaml secrets.yaml      # fill Wi-Fi (2.4 GHz), api_token (= service API_TOKEN), base_url
make firmware-config                                      # validate YAML
make firmware-build                                       # first build downloads the toolchain (~10 min)
make firmware-flash PORT_DEV=/dev/cu.usbserial-110        # USB; needed for the first flash and after changing partitions.csv
```

Afterwards update **over the air**: `PUT /api/firmware` (emulator → Firmware tab, or `curl -X PUT $BASE/api/firmware -H "X-Token: $T" --data-binary @firmware.ota.bin`)
and press the **green button** on the device. The device compares the build-id (`fw=` request parameter) with the server's, downloads the image over HTTPS,
checks MD5, flashes and reboots (~1 min). It refuses below `ota_min_v` and tries each build-id at most 3 times.

Watching logs: the USB bridge is wired to **UART0**, so `logger: hardware_uart: UART0` is mandatory (default would use native USB and print nothing).
`esphome logs` only shows what happens after it attaches; to see a boot, reset with a pyserial RTS toggle. A sleeping device prints nothing.
`sleep_enabled: "false"` in `config.yaml` keeps it awake for debugging; set `log_level: DEBUG` there too for verbose logs
(the default is `INFO`). In that mode `esphome upload --device <ip>` works over Wi-Fi; the native OTA password is `api_token`
from `secrets.yaml` (no extra secret), i.e. the one the running firmware was built with.

### Firmware gotchas learnt the hard way

- `time` is ambiguous inside ESPHome namespaces → use `::time(nullptr)`; `millis` is a macro → plain `millis()`.
- ext1 wake pins must also be declared in `binary_sensor` → every pin needs `allow_other_uses: true` (GPIO3 is a strapping pin: `ignore_strapping_warning`).
- `flash_size: 32MB` needs an experimental flag → we declare 16MB (partitions live in the first 4 MB). Changing `partitions.csv` = cable flash.
- PSRAM is **wiped in deep sleep**. Only RTC memory (`RTC_DATA_ATTR`, ≈8 KB) and flash survive; that is why samples live in RTC and frames in the `cache` partition.
- RTC clock: PCF8563 stores UTC. The device must confirm time via SNTP once after every power-up (`g_time_ok`) before it records samples.
- `safe_mode: boot_is_good_after: 1s` — default 1 min would count every short wake as a failed boot.
- The e-ink refresh takes ~30 s and flashes colours — that is normal, not a bug. Never sleep or reboot while `epaper.is_updating()`.
- **OTA and the panel** (all verified on the device, see git log): (1) after `component.update: epaper` the driver only starts on the next
  loop tick, so `!is_updating()` is briefly true — always `delay: 3s` before waiting, otherwise OTA starts mid-transfer and the panel keeps
  coloured noise; (2) the OTA reboot is a software reset (`ESP_RST_SW`), after which the panel stayed noisy — we sleep 2 s right after boot
  so the next boot is a normal deep-sleep wake; (3) never sleep/reset before `safe_mode.boot_is_good_after` (1 s): the bootloader then
  **rolls the new image back** and the device re-downloads it in a loop (delete the image via `DELETE /api/firmware` to stop it);
  (4) `g_next_screen = 0` before flashing makes the device sync and redraw right after the reboot.
  An "updating firmware" screen was tried and removed: drawn right before flashing it ended up smeared over the old picture on the panel.
  OTA is silent; the version label in the bottom-right corner shows that it worked.
- Do not call `wifi.enable` blindly: `wifi: enable_on_boot: false` is deliberate (battery).
- Extra compiler defines go to `esphome: build_flags:` (the old `platformio_options: build_flags:` is removed in ESPHome 2026.12).

## Conventions

- **English only** in code, comments, docs, commit messages and file names. Other languages appear only in locale files
  (`server/app/locales/*.json`, `firmware/locales/*.yaml`) and per-language content files (`*.<code>.yaml`).
- No to-do / fix-me marker comments anywhere: fix it now, or describe the idea in the README roadmap.
- Commits: small, imperative subject, body explains *why*. Do not commit secrets, `.env`, `firmware/secrets.yaml`, build output,
  personal hostnames, IPs or infrastructure ids, or the owner's photo-frame collections.
- **Every UI string goes into the locale files**: `en.json` is the reference and must contain every key, keep `ru.json` complete;
  code reads strings through `i18n.T` and units through `U`; templates and `index.html` must not contain literal UI text.
- Internally everything is metric (°C, m/s, hPa, mm); conversion happens only at render time.
- Time zone is a runtime setting (`settings.tz()`), never a module-level constant.
- Be careful with shared state in production: the DB holds real measurements. `POST /api/admin/purge` is destructive — ask first.

## Things that look wrong but are intentional

- The scheduled refresh does not always open the main tab: the server sends `X-Home-Page` (night tab after civil dusk, see `main.home_page`).
- Only three buttons and no "page" parameter: paging is done by the device from its flash cache; the server renders **all** tabs in one `frames.bin`.
- The firmware, not the server, decides when to hit the network (battery): cache age limits per tab live in `page_max_age()`.
- `X-Next-Wake` is relative to the *start* of the request (the device adds it to its own `g_sync_t0`).
- Frames are quantised to the 6 palette colours **without dithering** (sharp text); `dither=1` exists for photos.
- ECMWF is the default weather model (see README for the Sofia accuracy check); UV index is fetched separately because ECMWF doesn't provide it.
- Public holidays exist only for Bulgaria; transit only for Sofia unless `GTFS_*` env vars are changed.
