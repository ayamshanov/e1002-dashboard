#pragma once
// E1002 frame: RLE (PackBits-like) → 4 bits/pixel (native Spectra 6 codes) → ESPHome display.
#include <string>
#include "esp_heap_caps.h"
#include "esp_partition.h"
#include "esp_sleep.h"
#include "esp_app_desc.h"
#include "driver/rtc_io.h"
#include "esphome/components/wifi/wifi_component.h"
#include <time.h>
#include "esphome/components/http_request/http_request.h"
#include "esphome/core/log.h"
#include "esphome/components/display/display.h"

static const int FRAME_W = 800, FRAME_H = 480;
static const size_t FRAME_BYTES = (size_t) FRAME_W * FRAME_H / 2;   // 192000
static uint8_t *g_frame = nullptr;                                  // lives in PSRAM
static const int MAX_PAGES = 7;                                    // slots in the cache partition: 1 index + up to 7 frames of 64 KB
RTC_DATA_ATTR static uint8_t g_pages = 0;                          // how many tabs the server sent (0 = not known yet)
#define PAGE_COUNT page_count()

// RLE format: c<128 → c+1 literal bytes follow; c>=128 → repeat the next byte (c-128)+2 times.
inline bool frame_decode_raw(const uint8_t *d, size_t n) {
  if (!g_frame) {
    g_frame = (uint8_t *) heap_caps_malloc(FRAME_BYTES, MALLOC_CAP_SPIRAM);
    if (!g_frame) { ESP_LOGE("frame", "out of memory for the frame"); return false; }
  }
  size_t i = 0, o = 0;
  while (i < n && o < FRAME_BYTES) {
    uint8_t c = d[i++];
    if (c < 128) {
      size_t len = (size_t) c + 1;
      if (i + len > n || o + len > FRAME_BYTES) return false;
      memcpy(g_frame + o, d + i, len); i += len; o += len;
    } else {
      size_t len = (size_t) (c - 128) + 2;
      if (i >= n || o + len > FRAME_BYTES) return false;
      memset(g_frame + o, d[i++], len); o += len;
    }
  }
  return o == FRAME_BYTES;
}

// ---------- cache of all tabs in flash ("cache" partition, 64 KB slots; slot 0 is the index) ----------
static const size_t SLOT = 0x10000;
static const uint32_t CACHE_MAGIC = 0xE6CA0002;
// count = number of cached tabs; svc is reserved (always 0)
struct CacheIndex { uint32_t magic; uint32_t count; uint32_t svc; uint32_t len[8]; };

inline const esp_partition_t *cache_part() {
  static const esp_partition_t *p =
      esp_partition_find_first(ESP_PARTITION_TYPE_DATA, (esp_partition_subtype_t) 0x40, "cache");
  return p;
}

inline bool cache_valid() {
  auto *p = cache_part();
  CacheIndex ix;
  if (!p || esp_partition_read(p, 0, &ix, sizeof ix) != ESP_OK) return false;
  return ix.magic == CACHE_MAGIC && ix.count >= 1 && ix.count <= (uint32_t) MAX_PAGES;
}

// Tab count = what the cache holds (the server can add tabs without a firmware update).
inline int page_count() {
  if (g_pages) return g_pages;
  auto *p = cache_part();
  CacheIndex ix;
  if (p && esp_partition_read(p, 0, &ix, sizeof ix) == ESP_OK && ix.magic == CACHE_MAGIC && ix.count >= 1 && ix.count <= (uint32_t) MAX_PAGES)
    g_pages = (uint8_t) ix.count;
  return g_pages ? g_pages : 6;
}

inline bool cache_load(int page) {
  auto *p = cache_part();
  CacheIndex ix;
  if (!p || page < 0 || page >= MAX_PAGES || esp_partition_read(p, 0, &ix, sizeof ix) != ESP_OK) return false;
  if (ix.magic != CACHE_MAGIC || page >= (int) ix.count || ix.len[page] == 0 || ix.len[page] > SLOT) return false;
  static uint8_t *tmp = (uint8_t *) heap_caps_malloc(SLOT, MALLOC_CAP_SPIRAM);
  if (!tmp || esp_partition_read(p, (page + 1) * SLOT, tmp, ix.len[page]) != ESP_OK) return false;
  bool ok = frame_decode_raw(tmp, ix.len[page]);
  ESP_LOGD("cache", "tab %d from cache: %u bytes, ok=%d", page, (unsigned) ix.len[page], ok);
  return ok;
}

// Reads exactly n bytes from an HTTP response (blocking, with a timeout).
inline bool read_exact(esphome::http_request::HttpContainer *r, uint8_t *buf, size_t n) {
  size_t got = 0;
  uint32_t last = millis();
  while (got < n) {
    int k = r->read(buf + got, n - got);
    auto res = esphome::http_request::http_read_loop_result(k, last, 15000, r->is_read_complete());
    if (res == esphome::http_request::HttpReadLoopResult::DATA) got += k;
    else if (res == esphome::http_request::HttpReadLoopResult::RETRY) continue;
    else return false;
  }
  return true;
}

// /frames.bin format: "E6FR", u8 frame count, then per frame a u32 LE length + data. Written straight to flash.
inline bool cache_sync_stream(std::shared_ptr<esphome::http_request::HttpContainer> r) {
  auto *p = cache_part();
  if (!p || r->status_code != 200) return false;
  uint8_t hdr[5];
  if (!read_exact(r.get(), hdr, 5) || memcmp(hdr, "E6FR", 4) != 0 || hdr[4] < 1 || hdr[4] > MAX_PAGES) return false;
  const int n = hdr[4];
  esp_partition_erase_range(p, 0, 4096);                 // index stays invalid until everything is written
  CacheIndex ix{};
  static uint8_t buf[1024];
  for (int i = 0; i < n; i++) {
    uint8_t lb[4];
    if (!read_exact(r.get(), lb, 4)) return false;
    uint32_t len = lb[0] | (lb[1] << 8) | (lb[2] << 16) | ((uint32_t) lb[3] << 24);
    if (len == 0 || len > SLOT) { ESP_LOGE("cache", "frame %d: bad length %u", i, (unsigned) len); return false; }
    size_t off = (size_t) (i + 1) * SLOT;
    if (esp_partition_erase_range(p, off, SLOT) != ESP_OK) return false;
    size_t done = 0;
    while (done < len) {
      size_t k = std::min((size_t) sizeof buf, (size_t) len - done);
      if (!read_exact(r.get(), buf, k)) return false;
      if (esp_partition_write(p, off + done, buf, k) != ESP_OK) return false;
      done += k;
    }
    ix.len[i] = len;
  }
  ix.magic = CACHE_MAGIC;
  ix.count = n;
  g_pages = (uint8_t) n;
  bool ok = esp_partition_write(p, 0, &ix, sizeof ix) == ESP_OK;
  ESP_LOGI("cache", "cache of %d tabs updated, ok=%d", n, ok);
  return ok;
}

// /photo.bin: a single RLE frame. Not cached: it is shown once per evening, so it goes straight to the screen buffer.
static const size_t PHOTO_MAX = 200000;                   // incompressible dithering is slightly longer than 192000 bytes
inline bool photo_read(std::shared_ptr<esphome::http_request::HttpContainer> r) {
  if (r->status_code != 200) return false;
  uint8_t *tmp = (uint8_t *) heap_caps_malloc(PHOTO_MAX, MALLOC_CAP_SPIRAM);
  if (!tmp) { ESP_LOGE("photo", "out of memory"); return false; }
  size_t got = 0;
  uint32_t last = millis();
  while (got < PHOTO_MAX) {
    int k = r->read(tmp + got, PHOTO_MAX - got);
    auto res = esphome::http_request::http_read_loop_result(k, last, 15000, r->is_read_complete());
    if (res == esphome::http_request::HttpReadLoopResult::DATA) got += k;
    else if (res != esphome::http_request::HttpReadLoopResult::RETRY) break;
  }
  bool ok = frame_decode_raw(tmp, got);                   // true only for a complete frame
  free(tmp);
  ESP_LOGI("photo", "frame %u bytes, ok=%d", (unsigned) got, ok);
  return ok;
}

inline esphome::Color frame_color(uint8_t code) {
  switch (code) {
    case 0: return esphome::Color(0, 0, 0);
    case 2: return esphome::Color(255, 255, 0);
    case 3: return esphome::Color(255, 0, 0);
    case 5: return esphome::Color(0, 0, 255);
    case 6: return esphome::Color(0, 255, 0);
    default: return esphome::Color(255, 255, 255);
  }
}

inline void frame_draw(esphome::display::Display &it) {
  if (!g_frame) return;
  size_t px = 0;
  for (size_t i = 0; i < FRAME_BYTES; i++) {
    uint8_t b = g_frame[i];
    it.draw_pixel_at(px % FRAME_W, px / FRAME_W, frame_color(b >> 4)); px++;
    it.draw_pixel_at(px % FRAME_W, px / FRAME_W, frame_color(b & 0x0F)); px++;
  }
}


// ====================== RTC memory: survives deep sleep, lost on a full power cut ======================
struct Sample { uint32_t ts; int16_t t100; uint16_t h100; uint16_t mv; };
static const int MAX_SAMPLES = 160;                       // ≈ 40 hours at one sample every 15 minutes
RTC_DATA_ATTR static Sample g_buf[MAX_SAMPLES];
RTC_DATA_ATTR static uint16_t g_count = 0;                // samples waiting to be uploaded
RTC_DATA_ATTR static uint32_t g_next_screen = 0;          // epoch of the next scheduled screen refresh (0 = due now)
RTC_DATA_ATTR static uint32_t g_cache_time = 0;           // when the tab cache was last updated
RTC_DATA_ATTR static uint32_t g_last_try = 0;             // last upload attempt
RTC_DATA_ATTR static uint8_t g_fail = 0;                  // consecutive failed network attempts
RTC_DATA_ATTR static uint8_t g_home = 0;                  // tab the server wants shown after a scheduled refresh (Home by day, Night at night)
RTC_DATA_ATTR static uint8_t g_photo_on = 0;              // the evening photo frame is on screen now
RTC_DATA_ATTR static uint32_t g_photo_until = 0;          // end of the evening window (from the X-Photo header)
RTC_DATA_ATTR static uint32_t g_photo_off = 0;            // user dismissed the frame: don't show it again before this time
RTC_DATA_ATTR static uint8_t g_page = 0;                  // tab currently on screen
RTC_DATA_ATTR static uint32_t g_boots = 0;
RTC_DATA_ATTR static uint32_t g_sync_t0 = 0;              // start time of the frames request (the server's schedule counts from it)
RTC_DATA_ATTR static uint8_t g_time_ok = 0;               // time confirmed by SNTP since the last power-up

#ifndef CFG_SAMPLE_PERIOD_S
#define CFG_SAMPLE_PERIOD_S 900                              // defaults; overridden from config.yaml
#endif
#ifndef CFG_UPLOAD_MIN_SAMPLES
#define CFG_UPLOAD_MIN_SAMPLES 4
#endif
static const uint32_t SAMPLE_PERIOD_S = CFG_SAMPLE_PERIOD_S;   // sampling period, s
static const uint16_t UPLOAD_MIN_SAMPLES = CFG_UPLOAD_MIN_SAMPLES;   // upload in batches of at least this many
static const uint32_t TIME_OK = 1700000000;

inline uint32_t now_s() { return (uint32_t) ::time(nullptr); }
inline bool time_valid() { return now_s() > TIME_OK; }

inline void add_sample(float t, float h, float v) {
  if (!g_time_ok || !time_valid() || std::isnan(t) || std::isnan(h)) return;   // no sample without confirmed time
  if (g_count >= MAX_SAMPLES) {                           // buffer full: drop the oldest
    memmove(&g_buf[0], &g_buf[1], sizeof(Sample) * (MAX_SAMPLES - 1));
    g_count = MAX_SAMPLES - 1;
  }
  g_buf[g_count++] = Sample{now_s(), (int16_t) lroundf(t * 100), (uint16_t) lroundf(h * 100),
                            (uint16_t) (std::isnan(v) ? 0 : lroundf(v * 1000))};
}

inline std::string build_telemetry(const char *device, const std::string &reason) {
  std::string j = std::string("{\"device\":\"") + device + "\",\"wake_reason\":\"" + reason + "\"";
  if (g_count && g_buf[g_count - 1].mv) {
    char b[32]; snprintf(b, sizeof b, ",\"battery_v\":%.3f", g_buf[g_count - 1].mv / 1000.0f); j += b;
  }
  j += ",\"samples\":[";
  char b[96];
  for (int i = 0; i < g_count; i++) {
    const Sample &s = g_buf[i];
    int n = snprintf(b, sizeof b, "%s{\"ts\":%u,\"t\":%.2f,\"h\":%.2f", i ? "," : "", (unsigned) s.ts, s.t100 / 100.0f, s.h100 / 100.0f);
    if (s.mv) n += snprintf(b + n, sizeof b - n, ",\"v\":%.3f", s.mv / 1000.0f);
    snprintf(b + n, sizeof b - n, "}");
    j += b;
  }
  return j + "]}";
}

// ---------- evening photo frame ----------
inline bool photo_due() { uint32_t now = now_s(); return g_photo_until > now && now >= g_photo_off; }

// Any button while the frame is shown dismisses it for the rest of the evening. true = open Home instead of paging.
inline bool photo_dismiss() {
  if (!g_photo_on) return false;
  g_photo_on = 0;
  g_photo_off = g_photo_until;
  return true;
}

// Which button woke us: 1 = left white (GPIO5), 2 = right white (GPIO4), 3 = green (GPIO3), 0 = not a button.
inline int wake_button() {
  if (esp_sleep_get_wakeup_cause() != ESP_SLEEP_WAKEUP_EXT1) return 0;
  uint64_t m = esp_sleep_get_ext1_wakeup_status();
  if (m & (1ULL << 5)) return 1;
  if (m & (1ULL << 4)) return 2;
  if (m & (1ULL << 3)) return 3;
  return 0;
}

// Maximum cache age per tab (s): bus arrivals go stale quickly, the calendar does not.
inline uint32_t page_max_age(int page) {
  static const uint32_t age[] = {600, 300, 7200, 1800, 3600, 43200, 3600};   // main, bus, forecast, sensors, trends, calendar, …
  return age[page % 7];
}

inline bool cache_fresh_for(int page) {
  return cache_valid() && time_valid() && g_cache_time && now_s() - g_cache_time <= page_max_age(page);
}

// Back-off between network attempts after failures: immediately, then 15, 30, 45, 60 minutes. A button press ignores it.
inline bool net_due() {
  if (!g_fail) return true;
  return now_s() >= g_last_try + std::min<uint32_t>(g_fail, 4) * 900;
}

inline bool upload_due() { return g_count >= UPLOAD_MIN_SAMPLES && net_due(); }

inline void net_failed() { g_last_try = now_s(); if (g_fail < 250) g_fail++; }

inline uint32_t compute_sleep_s() {
  uint32_t now = now_s();
  if (now < TIME_OK) return SAMPLE_PERIOD_S;
  uint32_t slot = (now / SAMPLE_PERIOD_S + 1) * SAMPLE_PERIOD_S;
  if (slot - now < 20) slot += SAMPLE_PERIOD_S;
  uint32_t target = slot;
  if (g_next_screen > now && g_next_screen < target) target = g_next_screen;   // scheduled screen refresh comes first
  return std::max<uint32_t>(15, target - now);
}

// Buttons are wake-up sources: enable the internal pull-ups in the RTC domain.
inline void arm_buttons() {
  for (int g : {3, 4, 5}) {
    rtc_gpio_init((gpio_num_t) g);
    rtc_gpio_set_direction((gpio_num_t) g, RTC_GPIO_MODE_INPUT_ONLY);
    rtc_gpio_pulldown_dis((gpio_num_t) g);
    rtc_gpio_pullup_en((gpio_num_t) g);
  }
  esp_sleep_pd_config(ESP_PD_DOMAIN_RTC_PERIPH, ESP_PD_OPTION_ON);
}


// ====================== Over-the-air update (OTA) ======================
// Firmware build-id: first 8 hex digits of the ELF SHA-256 from the app descriptor (the server computes it the same way from an uploaded image).
inline std::string my_build_id() {
  const esp_app_desc_t *d = esp_app_get_description();
  char b[9];
  for (int i = 0; i < 4; i++) snprintf(b + 2 * i, 3, "%02x", d->app_elf_sha256[i]);
  return std::string(b, 8);
}

RTC_DATA_ATTR static uint32_t g_ota_tag = 0;    // build-id we have already tried to install
RTC_DATA_ATTR static uint8_t g_ota_tries = 0;   // how many times (at most 3 per build-id, to spare the battery)

inline bool ota_wanted(const std::string &remote_sha, const std::string &remote_md5, float battery_v, float min_v) {
  if (remote_sha.size() != 8 || remote_md5.size() != 32 || remote_sha == my_build_id()) return false;
  if (!std::isnan(battery_v) && battery_v < min_v) return false;                 // low battery: don't risk dying mid-flash
  uint32_t tag = (uint32_t) strtoul(remote_sha.c_str(), nullptr, 16);
  if (tag != g_ota_tag) { g_ota_tag = tag; g_ota_tries = 0; }
  if (g_ota_tries >= 3) return false;
  g_ota_tries++;
  return true;
}


// ====================== Locales: the few strings the firmware draws itself ======================
// Every locales/<code>.yaml registers its strings at boot with locale_add(); the server picks the language with the
// X-Language header of /frames.bin, and the code is kept in a restore_value global (packed by lang_pack()).
struct Locale {
  uint32_t code;           // lang_pack() of the language code
  const char *no_wifi;     // badge after a button press: Wi-Fi did not connect
  const char *no_server;   // badge after a button press: Wi-Fi is up, the server did not answer
};
static const int MAX_LOCALES = 8;
static Locale g_locales[MAX_LOCALES];
static int g_locale_n = 0;

// "ru", "EN", "pt-BR" → primary subtag, lower case, packed into 4 bytes. 0 for anything that is not 2-4 ASCII letters.
inline uint32_t lang_pack(const std::string &s) {
  uint32_t c = 0;
  size_t i = 0;
  for (; i < s.size() && s[i] != '-' && s[i] != '_'; i++) {
    char ch = s[i];
    if (ch >= 'A' && ch <= 'Z') ch += 'a' - 'A';
    if (ch < 'a' || ch > 'z' || i >= 4) return 0;
    c |= (uint32_t) (uint8_t) ch << (8 * i);
  }
  return i >= 2 ? c : 0;
}

inline void locale_add(const char *code, const char *no_wifi, const char *no_server) {
  if (g_locale_n >= MAX_LOCALES) { ESP_LOGE("locale", "too many locales, '%s' ignored", code); return; }
  g_locales[g_locale_n++] = Locale{lang_pack(code), no_wifi, no_server};
}

// The locale for a packed code; English when the code is unknown or not set yet (0).
inline const Locale &locale_get(uint32_t code) {
  static const Locale none{0, "", ""};                 // only if no locale file is included at all
  const Locale *en = nullptr;
  for (int i = 0; i < g_locale_n; i++) {
    if (g_locales[i].code == code) return g_locales[i];
    if (g_locales[i].code == lang_pack("en")) en = &g_locales[i];
  }
  if (en) return *en;
  return g_locale_n ? g_locales[0] : none;
}
