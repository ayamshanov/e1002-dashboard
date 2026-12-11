import hashlib
import struct

import pytest

from app import firmware


def make_image(elf_sha=b"\xab\xcd\xef\x01" + bytes(28), version="1.0", project="e1002", size=5000):
    """Minimal image with an ESP-IDF app descriptor where parse_image() expects it."""
    img = bytearray(size)
    img[0] = 0xE9
    desc = bytearray(256)
    struct.pack_into("<I", desc, 0, firmware.APP_DESC_MAGIC)
    desc[16:16 + len(version)] = version.encode()
    desc[48:48 + len(project)] = project.encode()
    desc[144:176] = elf_sha
    img[32:32 + 256] = desc
    return bytes(img)


def test_parse_image_extracts_build_id():
    info = firmware.parse_image(make_image())
    assert info["sha"] == "abcdef01" and info["project"] == "e1002" and info["version"] == "1.0"


@pytest.mark.parametrize("data", [b"", b"x" * 100, b"\x00" * 1000, bytes([0xE9]) + b"\x00" * 1000])
def test_parse_image_rejects_garbage(data):
    with pytest.raises(ValueError):
        firmware.parse_image(data)


def test_save_meta_delete(monkeypatch, tmp_path):
    monkeypatch.setattr(firmware, "DIR", tmp_path); monkeypatch.setattr(firmware, "BIN", tmp_path / "a.bin")
    monkeypatch.setattr(firmware, "META", tmp_path / "m.json"); monkeypatch.setattr(firmware, "BUILDS", tmp_path / "b.json")
    img = make_image()
    meta = firmware.save(img)
    assert meta["md5"] == hashlib.md5(img).hexdigest() and meta["size"] == len(img)
    assert firmware.meta()["sha"] == "abcdef01"
    assert firmware.delete() is True and firmware.meta() is None and firmware.delete() is False


def test_version_label_shows_build_id_and_date(tmp_path, monkeypatch):
    import json
    from app import firmware
    monkeypatch.setattr(firmware, "BUILDS", tmp_path / "builds.json")
    assert firmware.label(None) == ""
    assert firmware.label("abcd1234") == "abcd1234"                       # build never uploaded: id only
    (tmp_path / "builds.json").write_text(json.dumps({"abcd1234": 1796195707}))
    assert firmware.label("abcd1234") == "abcd1234 · 02.12 09:15"


def test_version_is_drawn_in_bottom_right_corner(seeded_device):
    from app import main
    from tests.conftest import NOW
    html = main.render_html("main", NOW, seeded_device)
    assert 'class="fw">e663c4bf' in html
