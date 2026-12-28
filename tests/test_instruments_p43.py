"""Instruments P4.3 (proposals/instruments.md): Iris's hands. Her loadout
subscribes the shipped pillow and pypdf cards beside GIMP, her charter says
when to reach for them, and the gate: she resizes a dropped image through the
pillow card, a new file beside an untouched input, and GIMP is never opened."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

import xlii
from xlii import instrument_run as ir
from xlii.stock_seats import STOCK_SEATS

REPO = Path(xlii.__file__).resolve().parents[1]


def _pdf(path: Path) -> bytes:
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=100)
    with open(path, "wb") as fh:
        w.write(fh)
    return path.read_bytes()


def test_iris_holds_the_shipped_cards_and_her_charter_names_the_hands():
    """source: spec proposals/instruments.md P4.3 (Iris's hands)"""
    iris = STOCK_SEATS["iris"]
    assert iris.plugins is True and iris.images is True
    assert "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in iris.persona_md
    from xlii.seat_room import parse_loadout_plugins

    assert parse_loadout_plugins({"plugins": ["gimp", "pillow", "pypdf"]}) == ["gimp", "pillow", "pypdf"]
    for phrase in ("HANDS.", "plugin_call pillow identify | resize | thumbnail | convert-format | crop | strip-exif | montage",
                   "plugin_call pypdf page-count | metadata | extract-text | split | merge",
                   "a NEW file, never over an existing one", "no window opens", "GIMP is for a painted edit",
                   "stays the propose_play road", "imagemagick, poppler, tesseract"):
        assert phrase in iris.role, phrase


def _iris_subscriptions(tmp_path):
    """The production road: the stock persona's frontmatter → the loadout's
    plugins → session.extra_subscriptions → live_subscriptions."""
    from xlii.frontmatter import parse_frontmatter
    from xlii.plugin import live_subscriptions
    from xlii.seat_room import parse_loadout_plugins

    meta, _body = parse_frontmatter(STOCK_SEATS["iris"].persona_md)
    ids = parse_loadout_plugins(meta)
    project = SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii")
    session = SimpleNamespace(extra_subscriptions=ids)
    return live_subscriptions(project, session)


def test_her_hands_reach_her_through_her_own_loadout_on_every_surface(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.3 (Iris's hands)"""
    assert _iris_subscriptions(tmp_path) == ["gimp", "pillow", "pypdf", "mugshots", "magick", "grok-video", "gemini-video", "gemini-image", "muse-image", "mediainfo", "exiftool"]
    # the REPL room: /chat iris points her at the desk AND hands her the loadout cards, like a house run
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "cfg" / "personas")
    from xlii.repl_cmds.switch import _point_seat_room_at_desk
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("iris")[0]
    from xlii.persona import Persona

    island = SimpleNamespace(name="chat/iris", project_root=tmp_path / "island", xli_dir=tmp_path / "island" / ".xlii")
    desk = SimpleNamespace(name="proj", project_root=tmp_path / "proj", xli_dir=tmp_path / "proj" / ".xlii")
    (tmp_path / "proj" / ".xlii").mkdir(parents=True)
    (tmp_path / "proj" / ".xlii" / "project.json").write_text("{}")
    agent = SimpleNamespace(session=SimpleNamespace(), base_system_prompt="", project=island, lab_project=None)
    ctx = {"state": SimpleNamespace(project=island, agent=agent), "console": None}
    _point_seat_room_at_desk(ctx, Persona("iris"), desk)
    assert agent.session.extra_subscriptions == ["gimp", "pillow", "pypdf", "mugshots", "magick", "grok-video", "gemini-video", "gemini-image", "muse-image", "mediainfo", "exiftool"]
    # a persona that is not a seat takes the previous seat's cards with it
    (tmp_path / "cfg" / "personas" / "muse.md").write_text("---\nid: muse\n---\nA muse.\n")
    _point_seat_room_at_desk(ctx, Persona("muse"), desk)
    assert agent.session.extra_subscriptions == []


def test_a_dropped_image_tells_her_where_it_is(tmp_path):
    """source: spec proposals/instruments.md P4.3 (Iris's hands)"""
    from xlii.multimodal import prepare_user_turn

    dropped = tmp_path / ".xlii" / "uploads" / "20261006T080000Z-shot.png"
    dropped.parent.mkdir(parents=True)
    Image.new("RGB", (8, 8), (1, 2, 3)).save(dropped)
    p = prepare_user_turn("make me a 32-wide copy", [dropped])
    assert p.outgoing[0]["type"] == "text" and f"[image file: {dropped}]" in p.outgoing[0]["text"]   # the path she passes as input
    assert "[image file:" not in p.compact and "shot.png" in p.compact                             # history keeps the name only


def test_an_installed_iris_is_restocked_on_the_owners_word_never_by_itself(tmp_path, monkeypatch, capsys):
    """source: invariant an installed iris is restocked on the owners word never by itself"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "cfg" / "personas")
    from xlii.roster import load_roster
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("iris")[0]
    old = tmp_path / "cfg" / "personas" / "iris.md"
    old.write_text("---\nid: iris\nplugins: [gimp]\n---\nAn older Iris.\n")                  # a desk from before P4.3
    r = load_roster()
    r.seats["iris"].role = "an older charter"
    from xlii.roster import save_roster

    save_roster(r)
    assert install_stock_seat("iris") == (False, "persona kept (already yours) · seat kept (already on the roster)")
    assert "plugins: [gimp]\n" in old.read_text() and load_roster().seats["iris"].role == "an older charter"
    done, note = install_stock_seat("iris", refresh=True)
    assert done and note == "persona refreshed to the shipped set · seat refreshed (role and flags as shipped)"
    assert "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in old.read_text() and "HANDS." in load_roster().seats["iris"].role
    # the doors
    from argparse import Namespace
    from types import SimpleNamespace as NS

    from xlii.cmds.roster import cmd_seat_add
    from xlii.repl_cmds.roster import _seat_handler

    old.write_text("---\nid: iris\nplugins: [gimp]\n---\nAn older Iris.\n")
    lines: list = []
    # Show-first (#58): bare /seat restock previews without writing; --apply writes.
    assert _seat_handler("/seat restock iris", {"console": NS(print=lambda *a, **k: lines.append(str(a[0]))), "state": NS(cfg=None)}) is True
    assert "plugins: [gimp]\n" in old.read_text()
    assert _seat_handler("/seat restock iris --apply", {"console": NS(print=lambda *a, **k: lines.append(str(a[0]))), "state": NS(cfg=None)}) is True
    assert lines[-1].startswith("[green]restocked[/green] iris") and "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in old.read_text()
    old.write_text("---\nid: iris\nplugins: [gimp]\n---\nAn older Iris.\n")
    assert cmd_seat_add(Namespace(name="iris", stock=True, refresh=True, role="", persona="", hire="read", brain="pool", cap="worker")) == 0
    assert "refreshed" in capsys.readouterr().out and "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in old.read_text()
    assert _seat_handler("/seat restock nobody", {"console": NS(print=lambda *a, **k: lines.append(str(a[0]))), "state": NS(cfg=None)}) is True
    assert "no stock agent" in lines[-1]


def test_gate_iris_resizes_a_dropped_image_through_the_pillow_card_and_gimp_never_opens(tmp_path, monkeypatch):
    """source: invariant gate iris resizes a dropped image through the pillow card and gimp never opens"""
    from xlii.tool_handlers.plugins import t_plugin_call

    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in (str(REPO), os.environ.get("PYTHONPATH", "")) if p))
    for name in ("ensure_session", "_launch", "_script_fu_session"):
        monkeypatch.setattr(ir, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("GIMP opened")))
    dropped = tmp_path / "dropped.png"
    Image.new("RGB", (64, 40), (200, 30, 30)).save(dropped)
    before = dropped.read_bytes()
    shown: list = []                                                                       # a raw-mode body goes to the owner's console
    ctx = SimpleNamespace(subscribed_plugins=_iris_subscriptions(tmp_path), seat_name="iris",
                          project=SimpleNamespace(project_root=tmp_path),
                          console=SimpleNamespace(print=lambda *a, **k: shown.append(" ".join(str(x) for x in a))))
    out = tmp_path / "dropped-32.png"
    res = t_plugin_call(ctx, {"plugin": "pillow", "action": "resize", "params": {"input": str(dropped), "output": str(out), "width": 32}})
    assert not res.is_error and f"wrote {out} (32x20 PNG" in res.content, res.content      # the receipt reaches HER
    assert Image.open(out).size == (32, 20)
    assert dropped.read_bytes() == before                                                  # the input is untouched
    res = t_plugin_call(ctx, {"plugin": "pillow", "action": "identify", "params": {"input": str(dropped)}})
    assert not res.is_error and "format=PNG size=64x40" in res.content                    # the size reaches her: identify first
    # the same hands on a PDF
    pdf = tmp_path / "t.pdf"
    pdf_bytes = _pdf(pdf)
    res = t_plugin_call(ctx, {"plugin": "pypdf", "action": "page-count", "params": {"input": str(pdf)}})
    assert not res.is_error and "pages=1" in res.content, res.content
    assert pdf.read_bytes() == pdf_bytes
    # a document's WORDS stay the owner's: extract-text shows them on the console and hands her the receipt
    res = t_plugin_call(ctx, {"plugin": "pypdf", "action": "extract-text", "params": {"input": str(pdf)}})
    assert not res.is_error and res.content.startswith("[pypdf.extract-text played]") and "raw mode" in res.content
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    for card, verb in (("pypdf", "extract-text"), ("pypdf", "metadata"), ("tesseract", "image-to-text"), ("poppler", "page-count")):
        assert parse_manifest(Plugin(id=card).read_raw()).get_action(verb).output == "raw", (card, verb)
    for card, verb in (("pillow", "identify"), ("pillow", "resize"), ("pypdf", "page-count"), ("pypdf", "split"),
                       ("imagemagick", "identify"), ("poppler", "pdf-to-images"), ("tesseract", "list-langs")):
        assert parse_manifest(Plugin(id=card).read_raw()).get_action(verb).output == "interpret", (card, verb)
    # a painted edit is still GIMP's, through the proposal road — never a direct play
    res = t_plugin_call(ctx, {"plugin": "gimp", "action": "auto-levels", "params": {}})
    assert res.is_error and "propose_play" in res.content
