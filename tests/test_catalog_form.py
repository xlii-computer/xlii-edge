"""The shared catalog (owner 2026-10-25: Skills and Tasks "just are ugly now
compared to how plugins looks"; Artifacts "if it had 'views'.. like list, or
grid, or thumbnails"; Input history "the old 'explain' button next to slash
commands … links to questions that were asked and their 'anchor' in the tape")."""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from xlii.catalog_form import Catalog, CatalogRow, form_spec


def _cat(**kw):
    rows = (CatalogRow(address="tasks://diff-review", name="diff-review", badge="stock",
                       desc="Review the diff <against> a base ref", verbs=(("load", "Load"), ("view", "View plan"))),)
    return Catalog(pane="tasks", title="Tasks", rows=kw.pop("rows", rows), **kw)


def test_a_row_carries_its_name_summary_and_the_panes_own_verbs():
    """source: spec the catalog is the Plugins form's look for any pane — every link runs the pane's own action on its row"""
    html = form_spec(_cat(buttons=(("new", "New task…"),)))["html"]
    assert 'data-verb="load" data-address="tasks://diff-review"' in html
    assert 'data-verb="new" data-address=""' in html               # a bar button: no row
    assert "Review the diff &lt;against&gt; a base ref" in html     # strangers' words escaped
    assert "xlii-catalog-verb" in html and "<script>" in html


def test_a_checkbox_only_where_the_pane_has_tick_and_clear_actions():
    """source: owner 2026-10-25 ("its quick checkbox") — skills tick to ride, clear to stop riding"""
    on = CatalogRow(address="skills://a", name="a", checked=True)
    off = CatalogRow(address="skills://b", name="b", checked=False)
    html = form_spec(Catalog(pane="skills", title="Skills", rows=(on, off), check=("attach", "detach")))["html"]
    assert html.count('type="checkbox"') == 2 and 'value="skills://a" checked' in html
    assert 'data-on="attach" data-off="detach"' in html and 'id="apply"' in html
    plain = form_spec(_cat())["html"]
    assert 'type="checkbox"' not in plain and 'id="apply"' not in plain


def test_views_offer_thumbs_grid_and_list_and_every_row_keeps_a_tile():
    """source: owner 2026-10-25 "artifacts, yes, if it had 'views'.. you know like list, or grid, or thumbnails" """
    pic = CatalogRow(address="artifacts://a.png", name="a.png", badge="image", thumb="data:image/jpeg;base64,AAAA")
    clip = CatalogRow(address="artifacts://b.mp4", name="b.mp4", badge="video")
    html = form_spec(Catalog(pane="artifacts", title="Artifacts", rows=(pic, clip),
                             views=("thumbs", "grid", "list")))["html"]
    assert [m for m in re.findall(r'data-view="(\w+)"', html)] == ["thumbs", "grid", "list"]
    assert '<ul id="rows" class="thumbs' in html
    assert 'src="data:image/jpeg;base64,AAAA"' in html and '<div class="thumb none">video</div>' in html


def test_the_rev_changes_only_when_what_is_shown_changes():
    """source: invariant a re-projected deck keeps the live frame — the rev moves only when the rows do"""
    a, b = form_spec(_cat())["rev"], form_spec(_cat())["rev"]
    assert a == b
    changed = _cat(rows=(CatalogRow(address="tasks://x", name="x"),))
    assert form_spec(changed)["rev"] != a


def test_history_rows_prefill_a_slash_explains_and_a_question_jumps(monkeypatch):
    """source: owner 2026-10-25 "we can have the old 'explain' button next to slash commands used.. or links to questions that were asked and their 'anchor' in the tape" """
    from xlii.panes import history as H

    monkeypatch.setattr(H, "load_repl_history_strings", lambda xli: ["/tier heavy", "where is kansas?", "!ls"])
    monkeypatch.setattr(H, "_xli_dir", lambda: "x")
    pane = H.HistoryPane("history://")
    html = pane.render().form["html"]
    assert 'data-verb="explain" data-address="history://0"' in html
    assert 'data-jump="where is kansas?"' in html
    assert html.count("data-jump=") == 1                            # a shell line is no question
    pane.select_index(0)
    explain = [a for a in pane.actions() if a.name == "explain"]
    assert explain and explain[0].outcome.text == "/describe tier"


def test_tasks_show_their_own_description_and_skills_their_summary(tmp_path, monkeypatch):
    """source: owner 2026-10-25 "its not like skills and tasks dont say their general idea in the first line of their text based file existenance anyways" """
    from xlii.panes.skills import SkillsPane
    from xlii.tasks.store import peek_task_description

    f = tmp_path / "t.toml"
    f.write_text('name = "t"\ndescription = "Draft a release   note"\n[[step]]\nrun = "true"\n')
    assert peek_task_description(f) == "Draft a release note"
    skill = NS(name="grounded-analysis", scope="global", short_description="Map an area to citeable facts",
               description="long")
    pane = SkillsPane.__new__(SkillsPane)
    pane._skills, pane._sel = [skill], 0
    pane._riding_names = lambda: {"grounded-analysis"}
    html = pane.render().form["html"]
    assert "Map an area to citeable facts" in html and 'value="skills://grounded-analysis" checked' in html


def test_a_picture_becomes_a_small_cached_thumbnail(tmp_path):
    """source: invariant a thumbnail is made once per file and change, and a file that is not a picture stays a plain row"""
    from PIL import Image

    from xlii.panes import artifacts as A

    p = tmp_path / "a.png"
    Image.new("RGB", (800, 400), "red").save(p)
    uri = A.thumbnail_uri(str(p), 1.0)
    assert uri.startswith("data:image/jpeg;base64,") and len(uri) < 20000
    assert A.thumbnail_uri(str(p), 1.0) is A._THUMBS[(str(p), 1.0)]
    bad = tmp_path / "b.png"
    bad.write_text("not a picture")
    assert A.thumbnail_uri(str(bad), 1.0) == ""


def test_a_glass_full_grant_may_apply_a_catalog_and_a_preview_may_not():
    """source: invariant the catalog's Apply reaches what the Plugins form's Apply reaches — a full grant only"""
    from xlii.serve_face.glass import glass_verb_allowed

    assert glass_verb_allowed("catalog_apply", mode="full")[0]
    assert not glass_verb_allowed("catalog_apply", mode="preview")[0]


def test_apply_runs_the_panes_tick_and_clear_action_on_each_changed_row(tmp_path):
    """source: spec Apply posts the changed boxes as one message and each runs the pane's own action on its row"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    seen: list[dict] = []
    server.deck.handle = seen.append
    server.send = lambda ev: None
    server._turn_mutation_busy = lambda: False
    server._dispatch_client_message("catalog_apply", {"type": "catalog_apply", "pane": "left", "on": ["skills://a"],
                                    "off": ["skills://b"], "on_verb": "attach", "off_verb": "detach"},
                                    conn_glass=False, mode="full")
    assert [(m["op"], m.get("address") or m.get("name")) for m in seen] == [
        ("select", "skills://a"), ("action", "attach"), ("select", "skills://b"), ("action", "detach")]
