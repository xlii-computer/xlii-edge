"""The face's chip row moves into the menu bar; the menu is show-while-used
(owner, 2026-09-30).

The tape's row (folder · model · mode · jrnl · safe · tier) sat on a line of
its own under the top menu. At rest it now sits in the menu bar where the
titles were, the tape's emptied header folds away, and ≡ shows the titles for
at least ten seconds and while you are in them. The footer names Ctrl+M."""

from __future__ import annotations

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state


def test_the_menu_bar_carries_the_chip_dock():
    """source: shape"""
    menu = (ASSETS / "js/menubar.js").read_text()
    assert 'this._hudDock.id = "menu-hud";' in menu and 'here.id = "menu-here";' in menu
    assert menu.index("this.root.insertBefore(this._restoreEl, this._trail);") < menu.index(
        "this.root.insertBefore(this._hudDock, this._trail);")


def test_the_desk_parks_the_chips_in_the_bar_and_folds_the_tape_header():
    """source: shape"""
    panes = (ASSETS / "js/panes.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    park = panes.split("_parkHud(a, viewB, elA, elB) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'const dock = !this._isPhone() && document.getElementById("menu-hud");' in park
    assert "dock.appendChild(hud)" in park and "this._mirrorHere(liveEl);" in park
    assert '.slot-chrome.hud-lifted:not(:has(.slot-pick:not([hidden]))) { display: none; }' in css
    # the bar's copy of the tape label follows every repaint of the label
    assert 'this._mirrorHere(document.querySelector(".slot.slot-live"))' in panes


def test_the_footer_names_ctrl_m_and_chat_drops_the_old_hint(tmp_path):
    """source: shape"""
    from types import SimpleNamespace

    from xlii.serve_face import FaceServer

    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert '<span id="flip-hint"' in html and "Ctrl+M · talk ⇄ lab" in html
    assert 'html[data-view="phone"] #flip-hint { display: none; }' in css
    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    server.posture = "chat"
    assert server.mode_state()["exit_hint"] == ""


def test_the_bar_keeps_menu_first_and_names_the_folder_once():
    """source: invariant the bar keeps menu first and names the folder once"""
    menu = (ASSETS / "js/menubar.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert "this.root.insertBefore(this._restoreEl, this.root.firstChild);" in menu
    assert ".menu-hud:has(#menu-here:not([hidden])) #hud-cwd { display: none; }" in css
