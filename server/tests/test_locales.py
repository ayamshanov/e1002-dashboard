"""Locale files (app/locales/*.json): every language has the same keys and placeholders as English, languages are
discovered from the files present, and anything missing falls back to English.

Key-set rule: the flattened key paths of every locale equal those of en.json, with one exception: entries under
"plurals" list the plural categories of the locale's own rule (meta.plural), so their keys follow that rule instead.
Lists (weekday/month names, compass points) must have the same length as in English."""
import json
import logging
import re
import shutil
import string

import pytest
from fastapi.testclient import TestClient

from app import holidays, i18n, main, settings
from tests.conftest import NOW

EN = i18n.locales()["en"]
CODES = i18n.languages()


def _flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and prefix + k != "plurals":
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[prefix + k] = v
    return out


def _placeholders(v) -> set:
    texts = v if isinstance(v, list) else list(v.values()) if isinstance(v, dict) else [v]
    return {f for t in texts for _, f, _, _ in string.Formatter().parse(t) if f is not None}


def test_english_and_russian_are_present():
    assert CODES[0] == "en" and "ru" in CODES
    assert settings.LANGS == CODES


@pytest.mark.parametrize("code", CODES)
def test_locale_has_exactly_the_english_keys(code):
    loc, en = _flat(i18n.locales()[code]), _flat(EN)
    assert set(loc) == set(en), f"{code}: missing {sorted(set(en) - set(loc))}, extra {sorted(set(loc) - set(en))}"
    for k, v in en.items():
        assert type(loc[k]) is type(v), k
        if isinstance(v, list):
            assert len(loc[k]) == len(v) and all(loc[k]), k
        elif isinstance(v, str):
            assert loc[k].strip(), f"{code}: empty {k}"


@pytest.mark.parametrize("code", CODES)
def test_placeholders_match_english(code):
    loc, en = _flat(i18n.locales()[code]), _flat(EN)
    for k, v in en.items():
        if isinstance(v, (str, list)):
            assert _placeholders(loc[k]) == _placeholders(v), f"{code}: {k}"
    for k, forms in EN["plurals"].items():
        own = i18n.locales()[code]["plurals"][k]
        assert all(_placeholders(f) == _placeholders(forms) for f in own.values()), f"{code}: plurals.{k}"


@pytest.mark.parametrize("code", CODES)
def test_meta_and_plural_categories(code):
    loc = i18n.locales()[code]
    assert loc["meta"]["name"] and re.fullmatch(r"[a-z]{2,3}(-[A-Z]{2})?", loc["meta"]["locale"])
    assert loc["meta"]["plural"] in i18n.PLURAL_RULES
    cats = set(i18n.PLURAL_RULES[loc["meta"]["plural"]][0])
    for k, forms in loc["plurals"].items():
        assert set(forms) == cats and all(forms.values()), f"{code}: plurals.{k}"


def test_every_code_used_by_the_app_has_a_string():
    src = (main.BASE / "settings.py").read_text()
    for code in set(re.findall(r'"err_(\w+)"', src)):
        assert code in EN["errors"], code
    for page in main.PAGES:
        assert "tab_" + page in EN["screen"], page
    for _, _, name, _ in holidays.FIXED:
        assert name in EN["holidays"]
    for name in ("good_friday", "holy_saturday", "easter", "easter_monday", "off_for"):
        assert name in EN["holidays"]
    html = (main.BASE / "static" / "index.html").read_text()
    used = set(re.findall(r'data-i18n(?:-aria|-alt)?="(\w+)"', html)) | set(re.findall(r"\btr\('(\w+)'[,)]", html))
    assert used and not used - set(EN["web"]), sorted(used - set(EN["web"]))
    assert set(re.findall(r"\btrn\('(\w+)'", html)) <= set(EN["plurals"])


def test_locale_files_are_tidy_json():
    for p in i18n.LOCALES_DIR.glob("*.json"):
        text = p.read_text(encoding="utf-8")
        json.loads(text)
        assert text.endswith("\n") and "\t" not in text, p.name


@pytest.fixture
def extra_locale(tmp_path, monkeypatch):
    """A copy of the real locales plus xx.json (English with one key removed), as a translator would add it."""
    for p in i18n.LOCALES_DIR.glob("*.json"):
        shutil.copy(p, tmp_path / p.name)
    xx = json.loads((tmp_path / "en.json").read_text(encoding="utf-8"))
    xx["meta"]["name"] = "Xx-lang"
    xx["screen"]["feels"] = "xx-feels"
    del xx["screen"]["humidity"]
    (tmp_path / "xx.json").write_text(json.dumps(xx, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES_DIR", tmp_path)
    i18n.reload()
    settings.invalidate()
    yield "xx"
    monkeypatch.undo()
    i18n.reload()
    settings.invalidate()


def test_extra_locale_is_discovered(extra_locale, caplog):
    assert extra_locale in i18n.languages() and extra_locale in settings.LANGS
    assert {"code": "xx", "name": "Xx-lang"} in i18n.language_names()
    t = i18n.T("xx")
    assert t.lang == "xx" and t.feels == "xx-feels"
    with caplog.at_level(logging.DEBUG, logger="app.i18n"):
        assert t.humidity == "humidity"                                    # missing key -> English, no crash
    assert any("xx" in r.getMessage() and "humidity" in r.getMessage() for r in caplog.records)
    assert settings.validate({"language": "xx"})["clean"]["language"] == "xx"
    assert settings.visitor_override({"lang": "xx"})["language"] == "xx"
    assert main.build_context("main", NOW, "none", {"lang": "xx"})["lang"] == "xx"
    client = TestClient(main.app)
    assert "xx" in client.get("/api/settings").json()["options"]["language"]
    assert '"xx":{"name":"Xx-lang"' in client.get("/").text                 # the web UI lists it too


def test_bad_locale_file_names_are_ignored(tmp_path, monkeypatch):
    shutil.copy(i18n.LOCALES_DIR / "en.json", tmp_path / "en.json")
    shutil.copy(i18n.LOCALES_DIR / "en.json", tmp_path / "Not A Code.json")
    monkeypatch.setattr(i18n, "LOCALES_DIR", tmp_path)
    i18n.reload()
    try:
        assert i18n.languages() == ["en"]
    finally:
        monkeypatch.undo()
        i18n.reload()


def test_web_strings_are_injected_safely():
    html = TestClient(main.app).get("/").text
    assert "/*I18N*/null" not in html
    m = re.search(r"const I18N = (\{.*?\}) \|\| \{\};", html)
    data = json.loads(m.group(1))
    assert set(data) == set(CODES) and data["ru"]["web"]["save"] == i18n.locales()["ru"]["web"]["save"]
    assert "<" not in m.group(1)                                           # markup in strings is escaped as <
