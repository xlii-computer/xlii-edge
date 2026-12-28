"""The face's config page as sections (proposals/face-panels-modern.md F2)."""

from __future__ import annotations

from xlii.config_form import ConfigRow, form_spec, render_html, sections, split_label

_ROWS = [
    ConfigRow("hdr:acct", "── account ──", kind="caption"),
    ConfigRow("acct", "xAI account", "select to load", verb="load"),
    ConfigRow("hdr:models", "── models ──", kind="caption"),
    ConfigRow("chatm", "chat", "grok-4.7", verb="prefill:/model --chat "),
    ConfigRow("hdr:session", "── session ──", kind="caption"),
    ConfigRow("tier", "chat tier", "off", verb="cycle:tier",
              choices=(("off", "off"), ("auto", "auto")), current="off"),
    ConfigRow("claimconfirm", "claim confirm", "off", verb="cycle:claimconfirm"),
    ConfigRow("hdr:desk", "── desk ──", kind="caption"),
    ConfigRow("editor", "editor", "auto", verb="cycle:editor"),
    ConfigRow("hubside", "hub + panel side", "left", verb="cycle:hubside"),
    ConfigRow("hdr:identity", "── identity ──", kind="caption"),
    ConfigRow("term", "open terminal", "/tmp", verb="term"),
]


def test_every_setting_lands_in_exactly_one_section_with_its_verb():
    """source: spec proposals/face-panels-modern.md F2 gate (every row from today's pane appears in exactly one section with the same verb)"""
    placed = [(t, r.rid, r.verb) for t, items in sections(_ROWS) for r in items]
    leaves = [r for r in _ROWS if r.kind != "caption"]
    assert sorted(rid for _, rid, _ in placed) == sorted(r.rid for r in leaves)
    assert {rid: verb for _, rid, verb in placed} == {r.rid: r.verb for r in leaves}
    by = {rid: t for t, rid, _ in placed}
    assert by["acct"] == "Account" and by["chatm"] == "Brains" and by["tier"] == "Session"
    assert by["editor"] == "Desk" and by["hubside"] == "Look" and by["term"] == "Identity"


def test_each_control_reaches_the_panes_own_path():
    """source: spec proposals/face-panels-modern.md F2 (only the painting changes; the verbs stay the pane's)"""
    h = render_html(_ROWS)
    assert 'select data-set="faceconfig://tier"' in h and '<option value="off" selected>' in h
    assert 'data-verb="apply" data-address="faceconfig://claimconfirm"' in h
    assert 'data-verb="seed" data-address="faceconfig://chatm"' in h
    assert 'data-verb="apply" data-address="faceconfig://acct"' in h and ">Load<" in h
    assert "xlii-catalog-set" in h and "xlii-catalog-verb" in h


def test_a_setting_reads_label_value_and_one_plain_line_where_certain():
    """source: owner 2026-11-01 "looks like a long run on sentence mono tonish page no matter the theme" """
    h = render_html(_ROWS)
    assert ">chat tier<" in h and "How much brain a chat turn gets" in h
    assert ">claim confirm<" in h
    assert h.count('class="desc"') < len([r for r in _ROWS if r.kind != "caption"])   # absent, not guessed


def test_the_filter_reads_label_value_and_description():
    """source: spec proposals/face-panels-modern.md F2 gate (the filter narrows by label and description)"""
    h = render_html(_ROWS)
    assert 'data-text="session chat tier off how much brain a chat turn gets; auto picks per turn."' in h


def test_split_label_keeps_a_line_without_a_value_whole():
    """source: shape"""
    assert split_label("chat tier · off") == ("chat tier", "off")
    assert split_label("mojo · mojo  (mobile journal)") == ("mojo", "mojo  (mobile journal)")
    assert split_label("no turns recorded") == ("no turns recorded", "")


def test_rev_follows_the_values():
    """source: invariant a changed setting repaints the face; a quiet tick keeps the live frame"""
    a, b = form_spec(_ROWS), form_spec(list(_ROWS))
    changed = [r if r.rid != "tier" else ConfigRow("tier", "chat tier", "auto", verb="cycle:tier",
                                                   choices=r.choices, current="auto") for r in _ROWS]
    assert a["rev"] == b["rev"] != form_spec(changed)["rev"]


def test_the_config_pane_hands_the_face_sections_and_a_button_can_select_its_row():
    """source: spec proposals/face-panels-modern.md F2 (the TUI keeps the rows; a card's button runs the row's own action)"""
    from xlii.panes.face_config import FaceConfigPane

    pane = FaceConfigPane("faceconfig://")
    r = pane.render()
    assert r.form and r.form["plugin"] == "config" and r.rows
    pane.mount(pane.address, select="faceconfig://editor")
    assert pane._rows[pane._sel][0] == "editor"
