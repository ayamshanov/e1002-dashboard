"""Evening photo frame: one picture per evening, the mode is picked "at random, without repeats".

Modes: space, nature, painting, chess puzzle (Lichess), Bulgarian lesson, history fact.
Collections and texts are personal, in $DATA_DIR/content/*.yaml (one file per theme and locale; no locale -> English); the
owner uploads them with PUT /api/content/<file>. Until there are any, the small examples in app/content_examples are used.
Pictures and puzzles are downloaded by the background task (prefetch); a device request never touches the network: if
nothing is ready for the chosen mode, the next one in line is used."""
import contextlib
import contextvars
import datetime as dt
import functools
import io
import json
import logging
import random
import re
import time
import warnings
from pathlib import Path

import httpx
import yaml
from PIL import Image, ImageEnhance, ImageOps

from .config import DATA_DIR

log = logging.getLogger("photoframe")
USER_CONTENT = DATA_DIR / "content"
EXAMPLES = Path(__file__).parent / "content_examples"
CACHE = DATA_DIR / "photo"
MODES = ("space", "nature", "painting", "chess", "bulgarian", "history", "photos")      # photos only if the owner uploaded some
IMAGE_MODES = ("space", "nature", "painting")
TEXT_MODES = ("bulgarian", "history")
THEMES = IMAGE_MODES + TEXT_MODES
FILE_RE = re.compile(r"(%s)(\.[a-z]{2})?\.yaml" % "|".join(THEMES))
MAX_CONTENT = 1024 * 1024
PHOTOS = USER_CONTENT / "photos"       # personal photos: shown only on the device, never to site visitors
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PHOTOS = 2000
OVERRIDE = USER_CONTENT / "today.json"      # the owner picked the frame for a specific day
CHESS_LEVELS = ("easiest", "easier", "normal", "harder", "hardest")
PICTURE_H = 416                       # picture; the caption below it is 480-416 = 64 px
MAX_DOWNLOAD = 8 * 1024 * 1024
RETRY_AFTER_FAIL = 3600
UA = {"User-Agent": "e1002-dashboard/1.0 (self-hosted e-paper dashboard)"}
PUZZLE_URL = "https://lichess.org/api/puzzle/next"
_failed: dict = {}
# Picture size limit in pixels: a compressed file of a few megabytes can expand to gigabytes of memory (a "bomb").
# Pillow warns above the limit and fails above twice the limit; we already refuse anything above it (open_image).
MAX_PIXELS = 50_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def open_image(src) -> Image.Image:
    """Image.open, but a picture larger than MAX_PIXELS is an error (ValueError), not a warning."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            return Image.open(src)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
            raise ValueError("picture has too many pixels") from e


# ---------------------------------------------------------------- content
@functools.lru_cache(maxsize=64)
def _read(path: str, mtime: float):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


_public: contextvars.ContextVar = contextvars.ContextVar("photo_public", default=False)


@contextlib.contextmanager
def public(on: bool = True):
    """For site visitors: only the repository examples; the owner's personal collections are never shown."""
    token = _public.set(on)
    try:
        yield
    finally:
        _public.reset(token)


def theme_dir(theme: str) -> Path:
    """At least one own file for a theme -> the whole theme is the owner's (not mixed with the examples)."""
    if _public.get():
        return EXAMPLES
    own = any((USER_CONTENT / n).exists() for n in [f"{theme}.yaml"] + [p.name for p in USER_CONTENT.glob(f"{theme}.*.yaml")])
    return USER_CONTENT if own else EXAMPLES


def _yaml(theme: str, suffix: str = ""):
    p = theme_dir(theme) / f"{theme}{suffix}.yaml"
    return _read(str(p), p.stat().st_mtime) if p.exists() else None


def cards(theme: str, lang: str) -> list:
    return _yaml(theme, f".{lang}") or _yaml(theme, ".en") or []


def catalog(mode: str) -> list:
    return _yaml(mode) or []


def caption(mode: str, item_id: str, lang: str) -> dict:
    en = (_yaml(mode, ".en") or {}).get(item_id) or {}
    return {**en, **((_yaml(mode, f".{lang}") or {}).get(item_id) or {})}


def validate_content(name: str, body: bytes) -> str | None:
    """Validates an uploaded file. Returns an error text or None."""
    m = FILE_RE.fullmatch(name)
    if not m:
        return "file name must be <theme>.yaml or <theme>.<lang>.yaml, theme: " + ", ".join(THEMES)
    if len(body) > MAX_CONTENT:
        return "file is too large"
    try:
        data = yaml.safe_load(body.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as e:
        return f"not valid YAML: {e}"
    theme, lang = m.group(1), m.group(2)
    if theme in IMAGE_MODES and lang:                               # captions: {id: {title, text}}
        ok = isinstance(data, dict) and data and all(isinstance(v, dict) and v.get("title") for v in data.values())
        return None if ok else "captions must be a mapping id -> {title, text}"
    if not isinstance(data, list) or not data or not all(isinstance(x, dict) and x.get("id") for x in data):
        return "must be a non-empty list of mappings with an id"
    if theme in IMAGE_MODES:
        return None if all(str(x.get("url", "")).startswith("https://") for x in data) else "every picture needs an https url"
    if not lang:
        return "text cards are per language: use <theme>.<lang>.yaml"
    need = ("title", "rule", "examples", "level", "note") if theme == "bulgarian" else ("title", "text", "topic")
    bad = [x["id"] for x in data if not all(k in x for k in need)]
    return f"cards miss fields {need}: {bad[:3]}" if bad else None


# ---------------------------------------------------------------- choice for the evening
def _shuffled(seq, seed: str) -> list:
    out = list(seq)
    random.Random(seed).shuffle(out)
    return out


def available_modes() -> tuple:
    return MODES if not _public.get() and photos() else tuple(m for m in MODES if m != "photos")


def mode_order(day: dt.date) -> list:
    """Modes starting from this day's mode: every round goes through all available modes in a new random order."""
    modes = available_modes()
    cycle, pos = divmod(day.toordinal(), len(modes))
    order = _shuffled(modes, f"modes:{cycle}")
    return order[pos:] + order[:pos]


def item_index(mode: str, day: dt.date, n: int) -> int:
    """Which entry of the mode to show on this day: no repeats until all n have been shown."""
    cycle = day.toordinal() // len(available_modes())
    return _shuffled(range(n), f"{mode}:{cycle // n}")[cycle % n]


# ---------------------------------------------------------------- personal photos
def photos() -> list:
    return sorted(PHOTOS.glob("*.jpg")) if PHOTOS.exists() else []


def photo_taken(path: Path) -> dt.date | None:
    try:
        ex = open_image(path).getexif()
        raw = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        return dt.datetime.strptime(str(raw)[:10], "%Y:%m:%d").date()
    except Exception:  # noqa: BLE001
        return None


def pick_photo(day: dt.date) -> dict | None:
    """First 'on this day' (same day and month taken), otherwise the next photo without repeats."""
    files = photos()
    if not files:
        return None
    today = [f for f in files if (d := photo_taken(f)) and (d.month, d.day) == (day.month, day.day) and d.year < day.year]
    path = today[day.year % len(today)] if today else files[item_index("photos", day, len(files))]
    stem = path.stem.replace("_", " ").strip()
    camera = re.fullmatch(r"(?i)(img|dsc|dscn|pxl|photo|image|signal|whatsapp image)?[\s\d\-.()]*[\s\d\-.()a-f]*", stem) is not None
    return {"title": "" if camera else stem, "taken": photo_taken(path), "path": path, "id": path.stem}


def store_photo(name: str, body: bytes) -> str:
    """Accepts JPEG/PNG/WebP, rotates by EXIF, scales down to 1600 px and keeps only the capture date from the metadata
    (no location, no camera model). A taken name becomes name-2.jpg, name-3.jpg… Returns the saved file name."""
    if len(body) > MAX_PHOTO_BYTES:
        raise ValueError("photo is larger than 15 MB")
    if len(photos()) >= MAX_PHOTOS:
        raise ValueError("too many photos")
    stem = re.sub(r"[^\w() \-]", "_", Path(name).stem).strip(" ._")[:80] or "photo"
    try:
        src = open_image(io.BytesIO(body))
    except ValueError:
        raise ValueError("picture is too large (over 50 megapixels)") from None
    except Exception as e:  # noqa: BLE001
        raise ValueError("not a supported picture (use JPEG, PNG or WebP)") from e
    try:
        ex = src.getexif()
        taken = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        im = ImageOps.exif_transpose(src).convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise ValueError("not a supported picture (use JPEG, PNG or WebP)") from e
    im.thumbnail((1600, 1600), Image.LANCZOS)
    out, keep = io.BytesIO(), Image.Exif()
    if taken:
        keep[306] = str(taken)
    im.save(out, "JPEG", quality=88, exif=keep.tobytes())
    name, k = f"{stem}.jpg", 1
    while (PHOTOS / name).exists():                    # the name exists: never silently overwrite another photo
        k += 1
        name = f"{stem}-{k}.jpg"
    _store(PHOTOS / name, out.getvalue())
    return name


def image_path(mode: str, item_id: str) -> Path:
    return CACHE / mode / (re.sub(r"[^\w.-]", "_", item_id) + ".img")


def puzzle_path(day: dt.date, level: str) -> Path:
    return CACHE / "chess" / f"{day.isoformat()}-{level}.json"


def set_override(day: dt.date, mode: str, item_id: str) -> dict:
    """Stores the manual choice for the day and downloads the picture now. Raises ValueError on error."""
    if mode not in THEMES:
        raise ValueError("mode must be one of: " + ", ".join(THEMES))
    items = catalog(mode) if mode in IMAGE_MODES else cards(mode, "en")
    it = next((x for x in items if x["id"] == item_id), None) if item_id else (items[item_index(mode, day, len(items))] if items else None)
    if not it:
        raise ValueError("no such item")
    if mode in IMAGE_MODES and not image_path(mode, it["id"]).exists():
        try:
            _store(image_path(mode, it["id"]), _check_image(_download(it["url"])))
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"cannot download the picture: {e}") from e
    _store(OVERRIDE, json.dumps({"date": day.isoformat(), "mode": mode, "id": it["id"]}).encode())
    return {"mode": mode, "id": it["id"]}


def override_for(day: dt.date, lang: str):
    """(mode, data) of the manual choice for this day, or None. Never applies to site visitors."""
    if _public.get() or not OVERRIDE.exists():
        return None
    o = json.loads(OVERRIDE.read_text())
    if o.get("date") != day.isoformat():
        return None
    mode, item_id = o["mode"], o["id"]
    if mode in TEXT_MODES:
        it = next((x for x in cards(mode, lang) if x["id"] == item_id), None)
        return (mode, it) if it else None
    it = next((x for x in catalog(mode) if x["id"] == item_id), None)
    return (mode, {**it, **caption(mode, item_id, lang), "path": image_path(mode, item_id)}) if it and image_path(mode, item_id).exists() else None


def choose(day: dt.date, lang: str, level: str):
    """(mode, data) from what is already stored locally. Text modes are always available."""
    picked = override_for(day, lang)
    if picked:
        return picked
    for mode in mode_order(day):
        if mode == "photos":
            ph = pick_photo(day)
            if ph:
                return mode, ph
        elif mode in TEXT_MODES:
            items = cards(mode, lang)
            if items:
                # entry order is shared by all languages: look up by id from the English list
                base = cards(mode, "en") or items
                wanted = base[item_index(mode, day, len(base))]["id"]
                return mode, next((x for x in items if x["id"] == wanted), items[0])
        elif mode in IMAGE_MODES:
            items = catalog(mode)
            if not items:
                continue
            it = items[item_index(mode, day, len(items))]
            ready = it if image_path(mode, it["id"]).exists() else next((x for x in items if image_path(mode, x["id"]).exists()), None)
            if ready:
                return mode, {**ready, **caption(mode, ready["id"], lang), "path": image_path(mode, ready["id"])}
        else:
            p = puzzle_path(day, level)
            if not p.exists():
                old = sorted((CACHE / "chess").glob(f"*-{level}.json"))
                p = old[-1] if old else None
            if p:
                return mode, json.loads(p.read_text())
    raise RuntimeError("no photo frame content at all")


# ---------------------------------------------------------------- downloads (background task only)
def _download(url: str) -> bytes:
    with httpx.stream("GET", url, headers=UA, timeout=60, follow_redirects=True) as r:
        r.raise_for_status()
        data = bytearray()
        for chunk in r.iter_bytes():
            data += chunk
            if len(data) > MAX_DOWNLOAD:
                raise ValueError("image too large")
        return bytes(data)


def _store(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def prefetch(day: dt.date, level: str) -> None:
    """Downloads what this evening needs. Leaves what is already downloaded; waits an hour after an error."""
    mode = mode_order(day)[0]
    wanted = []
    if mode in IMAGE_MODES and catalog(mode):
        it = catalog(mode)[item_index(mode, day, len(catalog(mode)))]
        wanted.append((image_path(mode, it["id"]), lambda it=it: _check_image(_download(it["url"]))))
    if mode == "chess" or not list((CACHE / "chess").glob(f"*-{level}.json")):       # always keep one puzzle in reserve
        wanted.append((puzzle_path(day, level), lambda: _fetch_puzzle(level)))
    for m in IMAGE_MODES:                                                           # and one picture of each kind in reserve
        items = catalog(m)
        if items and not any(image_path(m, x["id"]).exists() for x in items):
            it = items[item_index(m, day, len(items))]
            wanted.append((image_path(m, it["id"]), lambda it=it: _check_image(_download(it["url"]))))
    now = time.time()
    for path in [p for p, t in _failed.items() if now - t >= RETRY_AFTER_FAIL]:      # old failures: forget them
        del _failed[path]
    for path, fetch in wanted:
        if path.exists() or time.time() - _failed.get(path, 0) < RETRY_AFTER_FAIL:
            continue
        try:
            _store(path, fetch())
        except Exception as e:  # noqa: BLE001
            _failed[path] = time.time()
            log.warning("photo prefetch %s failed: %s", path.name, e)
    prune_puzzles(day)


PUZZLE_KEEP_DAYS = 14


def prune_puzzles(today: dt.date) -> None:
    """One puzzle file is stored per day and level: drop those older than two weeks, keeping the newest of each level
    (it is the reserve when a fresh download fails)."""
    files = sorted((CACHE / "chess").glob("*.json"))
    newest = {}
    for p in files:
        newest[p.stem.split("-", 3)[-1]] = p                # file name: YYYY-MM-DD-<level>.json, sorted by date
    for p in files:
        try:
            day = dt.date.fromisoformat(p.stem[:10])
        except ValueError:
            continue
        if (today - day).days > PUZZLE_KEEP_DAYS and p not in newest.values():
            p.unlink(missing_ok=True)


def _check_image(data: bytes) -> bytes:
    open_image(io.BytesIO(data)).verify()
    return data


def _fetch_puzzle(level: str) -> bytes:
    r = httpx.get(PUZZLE_URL, params={"difficulty": level}, headers=UA, timeout=20)
    r.raise_for_status()
    p = r.json()["puzzle"]
    return json.dumps({k: p[k] for k in ("id", "fen", "rating", "themes")}).encode()


# ---------------------------------------------------------------- rendering
_GLYPH = {"k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟"}


def board(fen: str) -> dict:
    """Board from the side to move (that side solves the puzzle)."""
    placement, side = fen.split()[:2]
    grid = []
    for row in placement.split("/"):
        line = []
        for ch in row:
            line += [None] * int(ch) if ch.isdigit() else [ch]
        grid.append(line)
    files, ranks = list("abcdefgh"), list("87654321")
    if side == "b":
        grid = [r[::-1] for r in grid[::-1]]
        files, ranks = files[::-1], ranks[::-1]
    cells = [[{"dark": (y + x) % 2 == 1, "g": _GLYPH[p.lower()] if p else "", "white": bool(p) and p.isupper()}
              for x, p in enumerate(line)] for y, line in enumerate(grid)]
    return {"rows": cells, "files": files, "ranks": ranks, "side": side}


def mate_in(themes) -> int | None:
    for t in themes:
        m = re.fullmatch(r"mateIn(\d)", t)
        if m:
            return int(m.group(1))
    return None


def trim_dark_border(im: Image.Image, limit: float = 0.08) -> Image.Image:
    """Museum photos of paintings often have black borders; trim them (at most limit on each side)."""
    box = im.convert("L").point(lambda v: 255 if v > 28 else 0).getbbox()
    if not box:
        return im
    w, h = im.size
    return im.crop((min(box[0], int(w * limit)), min(box[1], int(h * limit)), max(box[2], int(w * (1 - limit))), max(box[3], int(h * (1 - limit)))))


def prepare_picture(path: Path, trim: bool = False) -> Image.Image:
    im = ImageOps.exif_transpose(open_image(path)).convert("RGB")
    if trim:
        im = trim_dark_border(im)
    if im.width / im.height < 1.2:                      # a portrait frame is not cropped (heads!) but fitted on a dark background
        im = ImageOps.pad(im, (800, PICTURE_H), Image.LANCZOS, color=(0, 0, 0))
    else:
        im = ImageOps.fit(im, (800, PICTURE_H), Image.LANCZOS, centering=(0.5, 0.4))
    return ImageEnhance.Color(ImageEnhance.Contrast(im).enhance(1.12)).enhance(1.35)


def html(day: dt.date, T_, level: str, templates) -> tuple:
    """(mode, data, html). For pictures the html is only the 64 px caption."""
    mode, data = choose(day, T_.lang, level)
    if mode == "photos":
        taken = data["taken"]
        years = day.year - taken.year if taken else 0
        text = "" if not taken else f"{T_.date_short(taken)} {taken.year}" + (f" · {T_.msg('photo_years', n=years)}" if years > 0 else "")
        data = {**data, "title": data["title"] or T_.photo_family, "text": text, "credit": ""}
    ctx = {"T": T_, "lang": T_.lang, "mode": mode, "d": data, "date_str": T_.date_long(day)}
    if mode == "chess":
        ctx.update(board=board(data["fen"]), mate=mate_in(data["themes"]))
        name = "photo_chess.html"
    else:
        name = "photo_caption.html" if mode in IMAGE_MODES or mode == "photos" else "photo_card.html"
    return mode, data, templates.get_template(name).render(**ctx)


async def render(day: dt.date, T_, level: str, templates, renderer):
    """Finished frame: an image of panel colour indices (mode P, order as render.PALETTE)."""
    from .render import MUTED, indices
    mode, data, page = html(day, T_, level, templates)
    if mode not in IMAGE_MODES and mode != "photos":
        return indices(Image.open(io.BytesIO(await renderer.png(page))))
    strip = indices(Image.open(io.BytesIO(await renderer.png(page, 800, 480 - PICTURE_H))))
    pic = indices(prepare_picture(data["path"], trim=mode == "painting"), MUTED, dither=True)           # dither against the colours the panel really shows
    out = Image.new("P", (800, 480))
    out.putpalette(pic.getpalette())
    out.paste(pic, (0, 0))
    out.paste(strip, (0, PICTURE_H))
    return out
