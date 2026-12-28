"""speak-easy #79: the throne (Mojo's own chat) wears a look the house sets,
the stock 42 mark otherwise.

The throne's picture rides the seats' road: the same look store
(``~/.xlii/agents/<name>/look/``), the same writer, the same cut to a PNG of at
most 256 px. Nothing in the package changes. No real image of the owner's and
no daemon: the pictures are made here, the XMPP side is a fake.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import daemon_avatar as DA
from xlii import seat_look as SL


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A scratch home: the look store lives under it, the package does not."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    SL._uncut.clear()
    return tmp_path


def _picture(path: Path, w: int, h: int, fmt: str = "JPEG") -> Path:
    from PIL import Image

    Image.new("RGB", (w, h), (30, 120, 60)).save(path, format=fmt)
    return path


class _Fake0153:
    def __init__(self) -> None:
        self.set_calls: list[tuple[bytes, str]] = []
        self.api = {"set_hash": self._set_hash}

    async def _set_hash(self, jid, args=None, **_kw) -> None:
        return None

    async def set_avatar(self, jid=None, avatar=None, mtype=None, **_kw) -> None:
        self.set_calls.append((avatar, mtype))


class _FakeXMPP:
    def __init__(self) -> None:
        self.boundjid = SimpleNamespace(bare="throne@home.example")
        self._plugins = {"xep_0153": _Fake0153()}

    def __getitem__(self, key: str):
        return self._plugins[key]


def _published(avatar) -> bytes:
    xmpp = _FakeXMPP()
    assert asyncio.run(DA.publish_daemon_avatar(xmpp, avatar=avatar)) == "set"
    ((data, mime),) = xmpp["xep_0153"].set_calls
    assert mime == "image/png"
    return data


def test_a_house_look_is_the_throne_avatar_cut_to_at_most_256(house):
    """source: spec speak-easy #79 (point 1: "The throne takes a house look first … the same cut to a PNG of at most 256 px")"""
    src = _picture(house / "dragon.jpg", 2048, 1536)
    name, why = SL.save_look_file(DA.THRONE_LOOK, "icon", src)
    assert why == "" and name == "icon.jpg"
    got = DA.throne_avatar()
    assert got is not None and got.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert (got.width, got.height) == (256, 256)
    assert _published(got) == got.data
    assert got.data != DA.load_avatar().data
    # the look lives in the house's own store, never in the package
    assert SL.look_dir(DA.THRONE_LOOK).resolve().is_relative_to(house.resolve())
    assert not DA.package_root().resolve().is_relative_to(house.resolve())


def test_with_no_look_the_throne_keeps_the_stock_mark(house):
    """source: spec speak-easy #79 ("a house with no look of its own keeps the 42 mark")"""
    assert DA.throne_avatar() is None
    assert _published(DA.throne_avatar() or DA.load_avatar()) == DA.load_avatar().data
    xmpp = _FakeXMPP()
    assert asyncio.run(DA.publish_daemon_avatar(xmpp, avatar=DA.throne_avatar())) == "set"
    assert xmpp["xep_0153"].set_calls == [(DA.load_avatar().data, "image/png")]


@pytest.mark.parametrize("junk", [
    b"\x89PNG\r\n\x1a\n" + b"SECRET-PIXELS-" * 40,
    b"\xff\xd8\xff\xe0" + b"SECRET-PIXELS-" * 40,
    b"SECRET-PIXELS-" * 40,
], ids=["png-header", "jpeg-header", "no-header"])
def test_an_unreadable_look_keeps_the_stock_mark_and_logs_one_line_without_its_bytes(house, caplog, junk):
    """source: spec speak-easy #79 (point 4: "an unreadable file keeps the stock mark and logs one line; the image's bytes never reach a log")"""
    d = SL.look_dir(DA.THRONE_LOOK)
    d.mkdir(parents=True)
    (d / "icon.png").write_bytes(junk)                     # placed by hand: the writer would refuse it
    with caplog.at_level(logging.DEBUG, logger="xlii"):
        assert DA.throne_avatar() is None
    lines = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(lines) == 1 and "throne" in lines[0].getMessage()
    assert "SECRET" not in caplog.text
    xmpp = _FakeXMPP()
    asyncio.run(DA.publish_daemon_avatar(xmpp, avatar=DA.throne_avatar()))
    assert xmpp["xep_0153"].set_calls == [(DA.load_avatar().data, "image/png")]


def test_the_throne_pictures_bytes_never_reach_a_log(house, caplog):
    """source: spec speak-easy #79 (point 4: "the image's bytes never reach a log")"""
    src = _picture(house / "dragon.png", 900, 900, "PNG")
    with caplog.at_level(logging.DEBUG):
        SL.save_look_file(DA.THRONE_LOOK, "icon", src)
        got = DA.throne_avatar()
        assert got is not None
        _published(got)
    raw = src.read_bytes()
    said = caplog.text
    for blob in (raw, got.data):
        assert blob[16:48].hex() not in said and base64.b64encode(blob[16:64]).decode() not in said
        assert repr(blob[16:48])[2:-1] not in said


@pytest.mark.parametrize("name", ["throne", "mojo"])
def test_the_seat_look_verb_sets_the_throne_by_name(house, capsys, name):
    """source: spec speak-easy #79 (point 2: "by the same verb seats use (/seat look, and its terminal twin), naming the throne")"""
    from xlii.cmds.roster import cmd_seat_look
    from xlii.repl_cmds.roster import _seat_look

    src = _picture(house / "dragon.jpg", 1200, 1200)
    rc = cmd_seat_look(argparse.Namespace(name=name, role="icon", file=str(src), clear=None))
    out = capsys.readouterr()
    assert rc == 0 and "throne" in out.out, out
    assert DA.throne_avatar() is not None
    assert src.read_bytes() and src.is_file()                  # read, never moved

    lines: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: lines.append(" ".join(map(str, a))))
    _seat_look([name], console)
    assert lines and "icon" in lines[0]
    _seat_look([name, "--clear", "icon"], console)
    assert DA.throne_avatar() is None
    assert _seat_look([name, "talk", str(src)], console) is True
    assert any("throne" in line or "set" in line for line in lines)


def test_the_daemon_publishes_the_throne_look_at_its_start(house, monkeypatch):
    """source: spec speak-easy #79 (point 3: "It is published at the daemon's start, as today")"""
    text = (Path(__file__).resolve().parents[1] / "xlii" / "daemon.py").read_text(encoding="utf-8")
    assert "mine = throne_avatar()" in text and "publish_daemon_avatar(self, avatar=mine)" in text
    pytest.importorskip("slixmpp")
    from xlii.daemon import CommandDaemon

    src = _picture(house / "dragon.jpg", 640, 640)
    SL.save_look_file(DA.THRONE_LOOK, "icon", src)
    xmpp = _FakeXMPP()
    asyncio.run(CommandDaemon._publish_avatar(xmpp))
    ((data, _mime),) = xmpp["xep_0153"].set_calls
    assert data == DA.throne_avatar().data and data != DA.load_avatar().data
