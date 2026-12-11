"""Locales and unit conversion.

Every user-visible string lives in ``app/locales/<code>.json``, one file per language. The available languages are simply
the files present there; ``en.json`` is the reference and the fallback for any missing key. Adding a language means copying
``en.json`` to ``<code>.json``, translating the values and restarting the service.

Locale groups: ``meta`` (name shown in language pickers, BCP 47 tag for browser date formatting, plural rule id),
``screen`` (device screen), ``dates`` (day/month names and date patterns), ``units``, ``errors`` (settings validation),
``holidays``, ``sky`` (Night tab catalogues), ``og`` (link preview card), ``web`` (browser UI) and ``plurals``.

Grammar is data, not code:
  * date patterns such as ``"{weekday}, {day} {month}"`` set the word order; ``months_in_date`` holds the month form used
    inside a date (genitive in Russian, the plain name in English);
  * ``plurals.<key>`` maps plural categories to forms; which categories a language uses is set by ``meta.plural``, one of
    the rule ids in ``PLURAL_RULES`` below.
"""
import functools
import json
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).parent / "locales"
FALLBACK = "en"
CODE_RE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})?")       # file name = language code, e.g. en, ru, pt-br


def _east_slavic(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "one"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "few"
    return "many"


# rule id -> (categories a locale must provide, function: integer -> category)
PLURAL_RULES = {
    "none": (("other",), lambda n: "other"),                                    # ja, zh, ko…
    "one_other": (("one", "other"), lambda n: "one" if n == 1 else "other"),    # en, de, es, it…
    "french": (("one", "other"), lambda n: "one" if n in (0, 1) else "other"),  # fr, pt-br
    "east_slavic": (("one", "few", "many"), _east_slavic),                      # ru, uk, be
}


@functools.cache
def _load(directory: str) -> dict:
    out = {}
    for p in sorted(Path(directory).glob("*.json")):
        if not CODE_RE.fullmatch(p.stem):
            log.warning("locale file %s ignored: the name must be a language code like en.json", p.name)
            continue
        out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
    if FALLBACK not in out:
        raise RuntimeError(f"{FALLBACK}.json is missing in {directory}")
    return out


def locales() -> dict:
    """code -> parsed locale file (read once; reload() re-reads)."""
    return _load(str(LOCALES_DIR))


def reload():
    _load.cache_clear()


def languages() -> list:
    """Available language codes: English first, then the rest alphabetically."""
    return sorted(locales(), key=lambda c: (c != FALLBACK, c))


def language_names() -> list:
    """[{code, name}] for language pickers."""
    return [{"code": c, "name": locales()[c].get("meta", {}).get("name", c)} for c in languages()]


def _lookup(data: dict, path: str):
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def plural_category(rule: str, n: int) -> str:
    return PLURAL_RULES.get(rule, PLURAL_RULES["one_other"])[1](abs(int(n)))


def web_bundle() -> dict:
    """What the browser UI needs: per language its name, BCP 47 tag, plural rule and the web + plurals groups,
    with English filling any key a translation lacks."""
    en = locales()[FALLBACK]
    out = {}
    for code in languages():
        loc = locales()[code]
        meta = {**en["meta"], **loc.get("meta", {})}
        out[code] = {"name": meta["name"], "locale": meta["locale"], "plural": meta["plural"],
                     "web": {**en["web"], **loc.get("web", {})}, "plurals": {**en["plurals"], **loc.get("plurals", {})}}
    return out


class T:
    """Translator for one language.

    ``T.feels``, ``T['cond_clear']`` and ``T.weekdays_short[i]`` look in the ``screen`` and ``dates`` groups;
    ``T.get('sky.planets.mars')`` takes any dotted path. A missing key falls back to English, then to the key itself."""

    _GROUPS = ("screen", "dates")

    def __init__(self, lang: str):
        self.lang = lang if lang in locales() else FALLBACK
        self._d, self._en = locales()[self.lang], locales()[FALLBACK]

    def get(self, path: str, default=None):
        v = _lookup(self._d, path)
        if v is None:
            v = _lookup(self._en, path)
            if v is not None and self.lang != FALLBACK:
                log.debug("locale %s has no %s, using English", self.lang, path)
        return default if v is None else v

    def __getattr__(self, key):
        if key.startswith("_"):
            raise AttributeError(key)
        for g in self._GROUPS:
            v = self.get(f"{g}.{key}")
            if v is not None:
                return v
        return key

    __getitem__ = __getattr__

    def msg(self, key: str, **kw) -> str:
        return str(self[key]).format(**kw)

    def error(self, code: str) -> str:
        """Settings validation message for an error code such as ``err_tz``."""
        return self.get("errors." + code.removeprefix("err_"), code)

    def plural(self, key: str, n: int, **kw) -> str:
        forms = self.get("plurals." + key) or {}
        cat = plural_category(self.get("meta.plural", "one_other"), n)
        text = forms.get(cat) or forms.get("other") or next(iter(forms.values()), key)
        return text.format(n=n, **kw)

    # ---- dates: word order and month forms come from the locale ----
    def _date(self, pattern: str, d, **extra) -> str:
        m = d.month - 1
        return self.get("dates." + pattern).format(
            weekday=self.weekdays[d.weekday()], weekday_short=self.weekdays_short[d.weekday()], day=d.day,
            month=self.months_in_date[m], month_short=self.months_short[m], **extra)

    def date_long(self, d) -> str:
        return self._date("date_long", d)

    def date_short(self, d) -> str:
        return self._date("date_short", d)

    def date_span(self, start, end) -> str:
        """Short date, or a range of days in end's month: 'Dec 25–26' in English, day first in Russian."""
        if start == end:
            return self.date_short(start)
        return self.get("dates.date_range_short").format(day=start.day, day_end=end.day,
                                                         month_short=self.months_short[end.month - 1])

    def hm(self, minutes: int) -> str:
        return f"{minutes // 60} {self.hour} {minutes % 60:02d} {self.minute}"


# ----------------------------------------------------------------------------- units
class U:
    """Converts from metric (everything is stored in °C, m/s, hPa) to the chosen units; labels come from the locale."""

    def __init__(self, lang: str, temp: str = "c", wind: str = "ms", pressure: str = "hpa"):
        self.lang, self.temp, self.wind, self.pressure = lang, temp, wind, pressure
        self._t = T(lang)

    def _label(self, unit: str) -> str:
        return self._t.get("units." + unit, unit)

    # temperature
    def tv(self, c):                      # number in the chosen unit
        return c * 9 / 5 + 32 if self.temp == "f" else c

    def t(self, c) -> str:                # "-9°"
        return f"{round(self.tv(c)):d}°"

    def t1(self, c) -> str:               # "21.8°"
        return f"{self.tv(c):.1f}°"

    @property
    def tu(self) -> str:
        return self._label(self.temp)

    # wind
    def wv(self, ms):
        return ms * {"ms": 1, "kmh": 3.6, "kn": 1.943844}[self.wind]

    def w(self, ms) -> str:
        return f"{round(self.wv(ms)):d}"

    @property
    def wu(self) -> str:
        return self._label(self.wind)

    # pressure
    def p(self, hpa) -> str:
        if self.pressure == "mmhg":
            return f"{round(hpa * 0.750062):d}"
        if self.pressure == "inhg":
            return f"{hpa * 0.02953:.2f}"
        if self.pressure == "kpa":
            return f"{hpa / 10:.1f}"
        return f"{round(hpa):d}"

    @property
    def pu(self) -> str:
        return self._label(self.pressure)

    @property
    def mm(self) -> str:
        return self._label("mm")

    @property
    def cm(self) -> str:
        return self._label("cm")
