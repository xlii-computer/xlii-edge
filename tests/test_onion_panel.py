"""The onion pages panel (proposals/onion-pages.md; owner 2026-11-05: "lets get
some of this now out of the cli only and as a panel in the tauri face")."""

from __future__ import annotations

from urllib.parse import urlencode

import pytest

from xlii import onion_setup, pages, pages_inbox

SECRET_TEXT = "my private number is 555-0199, call me"


@pytest.fixture
def house(tmp_path, monkeypatch):
    store = tmp_path / "pages"
    monkeypatch.setattr(pages, "store_dir", lambda: store)
    monkeypatch.setattr(onion_setup, "instance_dir", lambda: tmp_path / "tor")
    import xlii.tor as tor

    monkeypatch.setattr(tor, "daemon_status", lambda *a, **k: None)
    src = tmp_path / "proposal"
    src.mkdir()
    (src / "index.html").write_text("<body>The plan</body>")
    pub = pages.publish(src, allow_identity=True)
    token = pages.add_client(pub.slug, "sample-org")
    rec = pages_inbox.receive(pub.slug, "sample-org", urlencode(
        {"choice": "accept", "fingerprint": pub.fingerprint, "text": SECRET_TEXT}).encode())
    pages.set_payment(pub.slug, amount="0.015 BTC", address="bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")
    return {"slug": pub.slug, "token": token, "id": rec["id"], "fp": pub.fingerprint}


def test_the_onion_address_never_carries_a_client_link_or_an_answers_text(house):
    """source: invariant onion:// is readable by a model through the VFS — a client link is a key and an answer is a stranger's words, so neither is ever in it"""
    from xlii.addressing import Address
    from xlii.addressing.builtins.onion import OnionProvider

    p = OnionProvider()
    top = p.read(Address.parse("onion://")).decode()
    one = p.read(Address.parse(f"onion://{house['slug']}")).decode()
    assert "tor: not set up" in top and house["slug"][:8] in top and "deal: 1 client(s)" in top
    assert "client sample-org" in one and "accept on v1" in one and "0.015 BTC" in one and house["fp"] in one
    for text in (top, one):
        assert house["token"] not in text and SECRET_TEXT not in text and "555-0199" not in text
    assert [n.name for n in p.list(Address.parse("onion://"))] == [house["slug"]]
    assert not p.exists(Address.parse("onion://" + "A" * 22)) and p.exists(Address.parse(f"onion://{house['slug']}"))


def test_the_pane_lists_and_every_action_only_prefills_a_page_line(house):
    """source: spec the Commander Panel law (panes prefill, the command writes) for the onion pane"""
    from xlii.panes import NAVIGATE, PREFILL
    from xlii.panes.onion import OnionPane

    top = OnionPane("onion://")
    rows = [r.text for r in top.render().rows]
    assert rows[0].startswith("tor: not set up") and any(house["slug"][:8] in r for r in rows)
    acts = {a.name: a.outcome for a in top.actions()}
    assert acts["open"].kind == NAVIGATE and acts["open"].address == f"onion://{house['slug']}"
    assert acts["client"].text == f"/page deal {house['slug']} --client "
    assert acts["unpublish"].text == f"/page unpublish {house['slug']}"
    one = OnionPane(f"onion://{house['slug']}")
    shown = "\n".join(r.text for r in one.render().rows)
    assert "sample-org · since" in shown and "accept on v1" in shown and "0.015 BTC" in shown
    assert house["token"] not in shown and SECRET_TEXT not in shown
    texts = {}
    for i in range(3):                                             # client, answer, payment
        one.select_index(i)
        texts[one.selection().node.extra["row"]] = {a.name: a.outcome for a in one.actions()}
    assert texts["client"]["revoke"].text == f"/page deal {house['slug']} --revoke sample-org"
    assert texts["answer"]["read"].text == f"/page inbox --show {house['id']}"
    assert texts["payment"]["clear"].text == f"/page pay {house['slug']} --clear"
    for outcomes in texts.values():
        assert all(o.kind in (PREFILL, NAVIGATE) for o in outcomes.values())


def test_slash_page_runs_the_cli_commands_but_not_serve(house):
    """source: invariant /page in a session is xlii page — the same parser and handlers — and refuses serve, which runs until stopped"""
    from xlii.repl_cmds.page import run_page

    code, out = run_page("/page ls")
    assert code == 0 and house["slug"] in out and "deal: 1 client link(s)" in out
    code, out = run_page(f"/page inbox --show {house['id']}")
    assert code == 0 and SECRET_TEXT in out                       # the owner's command shows the text
    code, out = run_page("/page serve")
    assert code == 1 and "terminal" in out
    code, out = run_page("/page deal nope --client x")
    assert code == 1 and "no page" in out
    assert run_page("/page frobnicate")[0] != 0


def test_the_panel_is_reachable_from_the_face(house):
    """source: shape"""
    from xlii.face_panes.views import FACE_PANE_LABELS, pane_for_panel_command
    from xlii.home_catalog import HOME_CATALOG

    assert FACE_PANE_LABELS["onion"] == "Onion pages" and pane_for_panel_command("/panel onion") == "onion"
    assert any(e.target == "onion://" and e.pane == "onion" for e in HOME_CATALOG)
