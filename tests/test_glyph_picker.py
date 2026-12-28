"""The glyph table (xlii/glyphs.py) and the face's picker: one table for the
TUI's :shortcode: popup and the Tauri face's emoji/symbol button."""
from __future__ import annotations

from pathlib import Path

from xlii import glyphs


def test_the_picker_shows_every_group_with_emoji_first():
    """source: owner 2026-11-08 — "just a button to show em all and let a user insert em when needed like a normal modern interface" """
    groups = glyphs.picker_groups()
    assert [g["name"] for g in groups] == ["Emoji", "Arrows", "Boxes", "Math", "Greek", "Marks"]
    emoji = dict((code, glyph) for code, glyph in groups[0]["items"])
    assert emoji["fire"] == "🔥" and emoji["rocket"] == "🚀"


def test_an_alias_does_not_draw_a_second_cell():
    """source: spec xlii/glyphs.py picker_groups (the first code wins when aliases share a glyph)"""
    cells = [glyph for g in glyphs.picker_groups() for _code, glyph in g["items"] if glyph == "👍"]
    assert cells == ["👍"]                                  # thumbsup and +1 are one cell


def test_the_tui_reads_the_same_table():
    """source: owner 2026-11-08 — "we already have the emoticons in the tui. not sure why they arent working in the tauri face" (one table, so the two faces never drift)"""
    from xlii.tui import shortcodes

    assert shortcodes._EMOJI == glyphs.EMOJI and shortcodes._RAW == glyphs.SYMBOLS
    assert set(shortcodes.SHORTCODES) <= set(glyphs.EMOJI) | set(glyphs.SYMBOLS)


def test_the_face_answers_the_picker_and_the_glass_may_ask(tmp_path):
    """source: spec face_assets/js/glyphs.js (the table is asked for once; read-only, so the phone's glass may ask)"""
    from tests.test_image_preview import _server
    from xlii.serve_face.glass import glass_verb_allowed

    server, sent = _server(tmp_path)
    server.handle_glyphs({})
    assert sent[-1]["type"] == "glyphs" and sent[-1]["groups"][0]["name"] == "Emoji"
    assert glass_verb_allowed("glyphs")[0] and glass_verb_allowed("glyphs", mode="preview")[0]


def test_the_button_and_the_picker_are_on_the_page():
    """source: owner 2026-11-08 — a button by the input bar"""
    root = Path(glyphs.__file__).parent / "face_assets"
    html = (root / "index.html").read_text(encoding="utf-8")
    app = (root / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id="glyph-btn"' in html and 'id="glyphs"' in html and 'id="glyphs-grid"' in html
    assert "./glyphs.js" in app and 'case "glyphs"' in app and "installGlyphs(wire)" in app
