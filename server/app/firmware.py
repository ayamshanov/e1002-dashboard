"""Firmware store for over-the-air (OTA) updates.

The device sleeps almost all the time and accepts no incoming connections, so updates are pulled: the user uploads
an .ota.bin here (PUT /api/firmware); on its next sync the device compares its build-id with the one the service
advertises and, if they differ, downloads and flashes the new image.
The build-id is the first 8 hex characters of the ELF SHA-256 from the ESP-IDF app descriptor (present both in the image
and in the running firmware).
"""
import datetime as dt
import hashlib
import json
import struct

from .config import DATA_DIR

DIR = DATA_DIR / "firmware"
BIN = DIR / "e1002.ota.bin"
META = DIR / "meta.json"
MAX_BUILDS = 50
BUILDS = DIR / "builds.json"      # build-id -> upload time (upload history, to label the build that is actually running)
MAX_SIZE = 4 * 1024 * 1024
APP_DESC_MAGIC = 0xABCD5432


def parse_image(data: bytes) -> dict:
    """Checks that this is an ESP32 app image (ESPHome *.ota.bin) and extracts its descriptor. Raises ValueError otherwise."""
    if len(data) < 300 or len(data) > MAX_SIZE:
        raise ValueError("size")
    if data[0] != 0xE9:
        raise ValueError("not_esp_image")
    # 24-byte image header + 8-byte segment header -> esp_app_desc_t
    magic = struct.unpack_from("<I", data, 32)[0]
    if magic != APP_DESC_MAGIC:
        raise ValueError("no_app_desc")

    def cstr(off, n):
        return data[32 + off:32 + off + n].split(b"\0", 1)[0].decode("utf-8", "replace")

    elf_sha = data[32 + 144:32 + 144 + 32].hex()
    return {"sha": elf_sha[:8], "elf_sha": elf_sha, "version": cstr(16, 32), "project": cstr(48, 32),
            "compiled": f"{cstr(96, 16)} {cstr(80, 16)}".strip(), "idf": cstr(112, 32)}


def save(data: bytes) -> dict:
    info = parse_image(data)
    DIR.mkdir(parents=True, exist_ok=True)
    BIN.write_bytes(data)
    meta = {**info, "md5": hashlib.md5(data).hexdigest(), "size": len(data),
            "uploaded_at": int(dt.datetime.now(dt.timezone.utc).timestamp())}
    META.write_text(json.dumps(meta))
    try:
        b = json.loads(BUILDS.read_text())
    except Exception:  # noqa: BLE001
        b = {}
    b[info["sha"]] = meta["uploaded_at"]   # the image has no build date (reproducible build), so use the upload time
    b = dict(sorted(b.items(), key=lambda kv: kv[1])[-MAX_BUILDS:])     # upload history: the latest builds are enough
    BUILDS.write_text(json.dumps(b))
    return meta


def meta() -> dict | None:
    try:
        return json.loads(META.read_text()) if META.exists() and BIN.exists() else None
    except Exception:  # noqa: BLE001
        return None


def delete() -> bool:
    existed = BIN.exists() or META.exists()
    for p in (BIN, META):
        p.unlink(missing_ok=True)
    return existed


def label(sha: str | None) -> str:
    """Version label for the screen corner: 'e663c4bf · 02.12 09:15' (when this build was uploaded to the service, if it was)."""
    if not sha:
        return ""
    try:
        from . import settings
        ts = json.loads(BUILDS.read_text())[sha]
        return f"{sha} · {dt.datetime.fromtimestamp(int(ts), settings.tz()).strftime('%d.%m %H:%M')}"
    except Exception:  # noqa: BLE001
        return sha
