"""Firmware locales: every character the device draws itself must be in the badge font.

ESPHome fails the build on a glyph listed twice, but silently skips a missing one on the device,
so this test catches a forgotten letter when someone adds or edits firmware/locales/<code>.yaml.
"""
import pathlib
import re

import yaml

FIRMWARE = pathlib.Path(__file__).resolve().parents[2] / "firmware"


class _AnyTagLoader(yaml.SafeLoader):
    """ESPHome YAML uses custom tags (!extend, !secret, !include, !lambda); keep their scalar values."""


_AnyTagLoader.add_multi_constructor("!", lambda loader, suffix, node:
                                    loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else None)


def _load(path: pathlib.Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_AnyTagLoader) or {}


def _badge_glyphs(doc: dict) -> list[str]:
    out = []
    for font in doc.get("font") or []:
        if font.get("id") == "f_badge":
            out += [c for chunk in font.get("glyphs") or [] for c in chunk]
    return out


def _locale_files() -> list[pathlib.Path]:
    return sorted((FIRMWARE / "locales").glob("*.yaml"))


def test_every_locale_is_registered_in_packages():
    main = (FIRMWARE / "e1002.yaml").read_text(encoding="utf-8")
    for path in _locale_files():
        assert re.search(rf"!include\s+locales/{re.escape(path.name)}\b", main), f"{path.name} is not listed under packages:"


def test_badge_font_covers_all_locale_strings_without_duplicates():
    glyphs = _badge_glyphs(_load(FIRMWARE / "e1002.yaml"))
    strings = []
    for path in _locale_files():
        doc = _load(path)
        glyphs += _badge_glyphs(doc)
        strings += [v for v in (doc.get("substitutions") or {}).values() if isinstance(v, str)]
    assert strings, "no firmware locale strings found"
    dupes = sorted({c for c in glyphs if glyphs.count(c) > 1})
    assert not dupes, f"glyphs listed more than once (ESPHome build fails): {dupes}"
    used = set("".join(strings)) | set(" ·:0123456789")     # the badge also prints the time "HH:MM" after " · "
    missing = sorted(used - set(glyphs))
    assert not missing, f"characters used by firmware locales but missing from the badge font: {missing}"
