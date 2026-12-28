"""Panes on the face (typed-workbenches B1) — the FaceDeck and its wire shapes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import active_session, tasks as T
from xlii.face_panes import STREAM_VIEW, FaceDeck, _FaceTurnSink
from xlii.workbench import BUILTIN_WORKBENCHES, WorkbenchType
from xlii.ws_protocol import serialize_event


@pytest.fixture(autouse=True)
def _ambient_session():
    """The addressing builtins reach the project via the ambient session seam
    (production: serve_face swaps it in; tests must set + restore it)."""
    prev = active_session.set_active_session(None)
    yield
    active_session.set_active_session(prev)


class _FakeServer:
    """The FaceServer seam FaceDeck consumes: state, send, submit."""

    def __init__(self, state):
        self.state = state
        self.sent = []
        self.submitted = []

    def send(self, obj):
        self.sent.append(obj)

    def pin_canvas_work(self, address):
        title = str(address).split("://", 1)[-1]
        self.send({
            "type": "focus_state",
            "items": [{
                "address": address,
                "title": title,
                "kind": "canvas",
                "once": False,
            }],
        })

    def submit(self, text):
        self.submitted.append(text)
        return True

    def events(self, type_name):
        return [o for o in self.sent if o.get("type") == type_name]

    def chrome_state(self):
        # mirrors the real chrome_state: the face's ONE side is hub_side
        cfg = getattr(self.state, "cfg", None)
        raw = str(getattr(cfg, "hub_side", "") or "left").lower()
        side = "right" if raw == "right" else "left"
        return {
            "type": "chrome_state",
            "pane_side": side,
            "hub_side": side,
            "pane_width_pct": int(getattr(cfg, "panel_width_pct", 0) or 0),
        }

    def live_stream_id(self):
        row = self.live_stream_row()
        return str((row or {}).get("id") or "")

    def live_stream_row(self):
        return getattr(self, "_live_stream", None)

    def open_streams(self):
        return list(getattr(self, "_open_streams", []) or [])

    def emit_stream_peek(self, slot, sid):
        self.send({"type": "stream_peek", "slot": slot, "id": sid})

    def forget_open_stream(self, sid):
        want = (sid or "").strip()
        self._open_streams = [
            r for r in getattr(self, "_open_streams", []) if r.get("id") != want
        ]
        self.forgotten = getattr(self, "forgotten", []) + [want]

    def enter_open_stream(self, sid):
        self.entered = sid
        if not getattr(self, "_enter_ok", False):
            return False
        for r in getattr(self, "_open_streams", []) or []:
            if r.get("id") == sid:
                self._live_stream = r
                break
        return True


def _state(tmp_path, workbench):
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    xli = root / ".xlii"
    xli.mkdir()
    return SimpleNamespace(
        workbench=workbench,
        shell_cwd=None,
        project=SimpleNamespace(project_root=root, xli_dir=xli),
    )


def _deck(tmp_path, type_name="code"):
    state = _state(tmp_path, BUILTIN_WORKBENCHES[type_name])
    active_session.set_active_session(state)
    server = _FakeServer(state)
    return FaceDeck(server), server, state


def _pane(snapshot_ev, pane_id):
    return next(p for p in snapshot_ev["panes"] if p["id"] == pane_id)


def test_ensure_pane_does_not_rebuild_dock_when_already_packed(tmp_path):
    """source: shape
    Opening home/files must not remount git/vfs on every click."""
    deck, _server, _state = _deck(tmp_path, "home")
    assert deck.ensure_pane("home")
    deck.send_snapshot()
    key = deck._mounted_for
    assert key is not None
    assert deck.ensure_pane("home")
    assert deck._mounted_for is key


def test_face_config_cycles_tier_and_yolo(tmp_path):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    sess = SimpleNamespace(chat_tier=None, yolo=False, budget_note=None)
    saves: list[int] = []
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "grok-build-0.1",
        chat=lambda: "grok-4.3",
        worker=lambda: "grok-build-0.1",
        chat_tier="off",
        save=lambda: saves.append(1),
    )
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(session=sess, cfg=cfg)
    state.cfg = cfg
    state.yolo = False
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    rendered = pane.render()
    labels = [r.text for r in rendered.rows]
    assert any(t.startswith("── account") for t in labels)
    assert any("orchestrator ·" in t for t in labels)
    assert any("chat tier · off" in t for t in labels)
    # select the tier leaf and cycle
    leaf_ids = [r.address for r in rendered.rows if r.kind == "leaf"]
    tier_i = next(i for i, a in enumerate(leaf_ids) if a.endswith("/tier"))
    pane.select_index(tier_i)
    assert pane.apply_selection() is True
    assert sess.chat_tier == "auto"
    assert cfg.chat_tier == "auto"
    assert saves
    tier_row = next(r for r in pane.render().rows if r.address.endswith("/tier"))
    assert tier_row.choices and any(c[0] == "expert" for c in tier_row.choices)
    assert pane.apply_value("faceconfig://tier", "expert") is True
    assert sess.chat_tier == "expert"


def test_face_config_lists_desk_knobs(tmp_path):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        editor="", image_editor="", browser="", tui_terminal="",
        max_tool_iterations=20, max_chat_tool_iterations=8,
        max_worker_iterations=10, import_foreign_skills=True,
        fallback_persona="",
        save=lambda: None,
    )
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    state.cfg = cfg
    active_session.set_active_session(state)
    labels = [r.text for r in FaceConfigPane("faceconfig://").render().rows]
    assert any(t.startswith("editor ·") for t in labels)
    assert any(t.startswith("image editor ·") for t in labels)
    assert any(t.startswith("os browser ·") for t in labels)
    assert any(t.startswith("terminal ·") for t in labels)
    assert any(t.startswith("new terminal ·") for t in labels)
    assert any(t.startswith("open terminal ·") for t in labels)
    assert any(t.startswith("tool iterations ·") for t in labels)
    assert any(t.startswith("mojo ·") for t in labels)
    assert any(t.startswith("hub + panel side ·") for t in labels)   # ONE side: hub + panels
    assert not any(t.startswith(("panel side ·", "hub side ·")) for t in labels)
    assert any(t.startswith("panel width ·") for t in labels)
    pane = FaceConfigPane("faceconfig://")
    leaves = [r for r in pane.render().rows if r.kind == "leaf"]
    i = next(n for n, r in enumerate(leaves) if r.address.endswith("/mojo"))
    pane.select_index(i)
    acts = pane.actions()
    assert acts and acts[0].outcome.text == "/name "


def test_face_config_cycles_editor(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    monkeypatch.setattr("xlii.desk.installed", lambda cands: ["nano", "pluma"])
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        editor="", image_editor="", browser="", tui_terminal="",
        max_tool_iterations=20, max_chat_tool_iterations=8,
        max_worker_iterations=10, import_foreign_skills=True,
        saves=0,
    )
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    state.cfg = cfg
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    rendered = pane.render()
    leaf_ids = [r.address for r in rendered.rows if r.kind == "leaf"]
    i = next(n for n, a in enumerate(leaf_ids) if a.endswith("/editor"))
    pane.select_index(i)
    assert pane.apply_selection() is True
    assert cfg.editor == "nano"
    assert cfg.saves == 1


def test_face_config_cycles_panel_side_and_width(tmp_path):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        tui_panel_side="right", hub_side="left", panel_width_pct=0,
        saves=0,
    )
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    state.cfg = cfg
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    leaves = [r.address for r in pane.render().rows if r.kind == "leaf"]
    assert not any(a.endswith("/side") for a in leaves)          # the second side row is gone
    pane.select_index(next(i for i, a in enumerate(leaves) if a.endswith("/hubside")))
    side_row = next(r for r in pane.render().rows if (r.address or "").endswith("/hubside"))
    assert side_row.tone == "knob"
    assert pane.apply_selection() is True
    assert cfg.hub_side == "right" and cfg.tui_panel_side == "right"   # the TUI's knob untouched
    pane.select_index(next(i for i, a in enumerate(
        [r.address for r in pane.render().rows if r.kind == "leaf"]
    ) if a.endswith("/width")))
    assert pane.apply_selection() is True
    assert cfg.panel_width_pct == 25


def test_face_config_cycles_new_terminal_dest(tmp_path):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        tui_terminal_cwd="project", tui_terminal_cwd_path="",
        saves=0,
    )
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    state.cfg = cfg
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    leaves = [r.address for r in pane.render().rows if r.kind == "leaf"]
    pane.select_index(next(i for i, a in enumerate(leaves) if a.endswith("/termcwd")))
    assert pane.apply_selection() is True
    assert cfg.tui_terminal_cwd == "home"
    pane.select_index(next(i for i, a in enumerate(
        [r.address for r in pane.render().rows if r.kind == "leaf"]
    ) if a.endswith("/termcwd")))
    assert pane.apply_selection() is True
    assert cfg.tui_terminal_cwd == "root"
    labels = [r.text for r in pane.render().rows]
    assert any("new terminal · root" in t for t in labels)
    pane.select_index(next(i for i, a in enumerate(
        [r.address for r in pane.render().rows if r.kind == "leaf"]
    ) if a.endswith("/termcwd")))
    assert pane.apply_selection() is True
    assert cfg.tui_terminal_cwd == "custom"
    ev = pane.pop_wire()
    assert ev and ev["type"] == "claim_line"
    assert ev["submit"] == "set_terminal_cwd_path"


def test_config_enter_pushes_chrome_side(tmp_path):
    """source: shape
    Enter on the side row (not only the Cycle button) must move the dock —
    the face's ONE side: hub + panels (2026-09-29)."""
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        tui_panel_side="left", hub_side="left", panel_width_pct=50,
        save=lambda: None,
    )
    deck, server, state = _deck(tmp_path, "code")
    state.cfg = cfg
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    assert deck.ensure_pane("config")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    cfg_pane = _pane(snap, "config")
    idx = next(i for i, r in enumerate(cfg_pane["rows"])
               if (r.get("address") or "").endswith("/hubside"))
    deck.handle({"pane": "config", "op": "select", "index": idx})
    deck.handle({"pane": "config", "op": "key", "key": "enter"})
    assert cfg.hub_side == "right" and cfg.tui_panel_side == "left"   # the TUI's own knob is untouched
    chromes = server.events("chrome_state")
    assert chromes, "enter must push chrome_state so the dock flips"
    assert chromes[-1].get("pane_side") == "right" and chromes[-1].get("hub_side") == "right"


def test_face_config_loads_account_snapshot(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    monkeypatch.setattr(
        "xlii.cmds.account.account_snapshot",
        lambda: {"team": "Personal", "tier": "100", "spend": "$1 / $10 (10%)",
                 "keys": "2 active / 2", "prepaid": "$5.00", "models": "all"},
    )
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=SimpleNamespace(
            retrieval_mode="hybrid", fabric_pull_interval_s=0,
            orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        ),
    )
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    pane.select_index(0)  # first leaf is load-account
    pane.apply_selection()
    labels = [r.text for r in pane.render().rows]
    assert any("Personal" in t for t in labels)
    assert any("credits ·" in t for t in labels)


# --- availability -------------------------------------------------------------


def test_chat_type_mounts_companion_research_panes(tmp_path):
    """source: shape"""
    deck, server, _ = _deck(tmp_path, "chat")
    assert deck.available()
    snap = serialize_event(deck.snapshot())
    # chat pack absorbs research doors: fetch · keep · show panes
    assert [p["id"] for p in snap["panes"]] == [
        "menu", "locker", "bookmarks", "sources", "wiki", "artifacts", "canvas",
        "results", "roster", "plugins",
    ]


def test_code_type_mounts_its_pane_set(tmp_path):
    """source: shape"""
    deck, _, _ = _deck(tmp_path, "code")
    assert deck.available()
    snap = serialize_event(deck.snapshot())
    assert snap["workbench"] == "code"
    assert {p["id"] for p in snap["panes"]} == {
        "explorer", "git", "tasks", "plan", "jobs", "farm", "roster", "skills", "menu"
    }


def test_planned_panes_are_skipped_not_fatal(tmp_path):
    """source: invariant planned panes are skipped not fatal"""
    wb = WorkbenchType("half", panes=("explorer", "holodeck"))  # no such pane (yet)
    state = _state(tmp_path, wb)
    deck = FaceDeck(_FakeServer(state))
    snap = serialize_event(deck.snapshot())
    assert [p["id"] for p in snap["panes"]] == ["explorer"]


# --- projection ----------------------------------------------------------------


def test_explorer_rows_mirror_the_project_root(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _, state = _deck(tmp_path)
    (state.project.project_root / "hello.txt").write_text("hi")
    snap = serialize_event(deck.snapshot())
    explorer = _pane(snap, "explorer")
    assert any("hello.txt" in r["text"] for r in explorer["rows"])
    assert all(set(r) >= {"text", "address", "kind", "selected"} for r in explorer["rows"])


def test_failed_mount_degrades_to_a_note(tmp_path):
    """source: invariant failed mount degrades to a note"""
    from xlii.face_panes import _FailedPane

    deck, _, _ = _deck(tmp_path)
    deck._ensure_dock()
    deck._dock.place("git", _FailedPane("git", "not a git repo"))
    snap = serialize_event(deck.snapshot())
    git = _pane(snap, "git")
    assert git["note"] == "not a git repo" and git["empty"]


# --- inbound ops -----------------------------------------------------------------


def test_skills_select_survives_reproject(tmp_path, monkeypatch):
    """source: invariant skills select survives reproject
    Clicking a non-first skill must stick after FaceDeck remounts the pane."""
    monkeypatch.setattr("xlii.skills.load_skills", lambda *a, **k: {
        "alpha": SimpleNamespace(name="alpha", scope="stock",
                                 short_description="", description=""),
        "zeta": SimpleNamespace(name="zeta", scope="grok",
                                short_description="", description=""),
    })
    deck, server, _ = _deck(tmp_path, "code")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    skills = _pane(snap, "skills")
    idx = next(i for i, r in enumerate(skills["rows"]) if "zeta" in r["text"])
    deck.handle({"pane": "skills", "op": "select", "index": idx})
    snap = server.events("pane_deck")[-1]
    skills = _pane(snap, "skills")
    selected = [r["text"] for r in skills["rows"] if r["selected"]]
    assert len(selected) == 1
    assert "zeta" in selected[0]


def test_select_marks_the_row(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _, state = _deck(tmp_path)
    (state.project.project_root / "a.txt").write_text("a")
    (state.project.project_root / "b.txt").write_text("b")
    deck.send_snapshot()
    snap = deck._server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "a.txt" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    snaps = deck._server.events("pane_deck")
    explorer = _pane(snaps[-1], "explorer")
    selected = [r for r in explorer["rows"] if r["selected"]]
    assert len(selected) == 1
    assert "a.txt" in selected[0]["text"]
    assert explorer["actions"]  # a selection offers actions


def test_explorer_hidden_toggle_via_key(tmp_path):
    """source: shape"""
    deck, server, state = _deck(tmp_path)
    (state.project.project_root / "a.txt").write_text("a")
    (state.project.project_root / ".env").write_text("s")
    deck.send_snapshot()
    rows = _pane(server.events("pane_deck")[-1], "explorer")["rows"]
    assert any("hidden" in r["text"] and r["kind"] == "caption" for r in rows)
    assert not any(".env" in r["text"] for r in rows)
    deck.handle({"pane": "explorer", "op": "key", "key": "hidden"})
    rows = _pane(server.events("pane_deck")[-1], "explorer")["rows"]
    assert any(".env" in r["text"] for r in rows)
    assert any(r["text"] == "hidden · on" for r in rows)


def test_enter_on_a_container_navigates(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _, state = _deck(tmp_path)
    sub = state.project.project_root / "sub"
    sub.mkdir()
    deck.send_snapshot()
    snap = deck._server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "sub" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "key", "key": "enter"})
    snap = deck._server.events("pane_deck")[-1]
    explorer = _pane(snap, "explorer")
    assert "sub" in explorer["title"]


def test_parent_address_walks_nested_scheme(tmp_path):
    """source: property parent address walks nested scheme"""
    from xlii.addressing import Address
    from xlii.face_panes import _parent_address

    assert str(_parent_address(Address.parse("plugins://demo/source"))) == "plugins://demo"
    assert str(_parent_address(Address.parse("plugins://demo"))) == "plugins://"
    assert _parent_address(Address.parse("locker://")) is None


def test_parent_address_fences_session_files_root(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from xlii.addressing import Address
    from xlii.face_panes import _parent_address

    _face_deck, _server, state = _deck(tmp_path)
    root = state.project.project_root
    assert _parent_address(Address.parse(f"file://{root}")) is None
    parent = _parent_address(Address.parse(f"file://{root / 'sub'}"))
    assert parent is not None
    assert str(parent) == f"file://{root}"


def test_back_at_scheme_root_gives_the_tape_back(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)
    panel-hub H6: back at a scheme root bottoms out on the TAPE (the ↩ row is
    the trace), never on the Home pane — that was a second copy of the hub."""
    deck, _server, _ = _deck(tmp_path, "code")
    assert deck.open_pane("locker")
    assert "locker" in deck.slot_tuple()[:2]
    deck.handle({"pane": "locker", "op": "key", "key": "back"})
    assert "home" not in deck.slot_tuple()[:2]
    assert "locker" not in deck.slot_tuple()[:2]
    assert STREAM_VIEW in deck.slot_tuple()[:2]


def test_explorer_back_at_files_root_bottoms_out_on_the_tape(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)
    Project Files must not walk out of the desk — Back at the Files root
    bottoms out on the tape, same as other scheme roots (H6)."""
    from xlii.addressing import Address
    from xlii.panes.explorer import ExplorerPane

    deck, _server, state = _deck(tmp_path)
    assert deck.open_pane("explorer")
    assert "explorer" in deck.slot_tuple()[:2]
    root = Address.parse(f"file://{state.project.project_root}")
    assert ExplorerPane._parent(root) is None
    deck.handle({"pane": "explorer", "op": "key", "key": "back"})
    # H6: bottoms out on the tape (not the host filesystem, not the Home pane)
    assert "explorer" not in deck.slot_tuple()[:2] and "home" not in deck.slot_tuple()[:2]
    assert STREAM_VIEW in deck.slot_tuple()[:2]


def test_unknown_pane_and_op_are_errors(tmp_path):
    """source: invariant unknown pane and op are errors"""
    deck, server, _ = _deck(tmp_path)
    deck.handle({"pane": "nope", "op": "select", "index": 0})
    deck.handle({"pane": "explorer", "op": "dance"})
    msgs = [e["message"] for e in server.events("error")]
    assert any("no pane" in m for m in msgs)
    assert any("select|key|action" in m for m in msgs)


# --- outcomes over the wire -------------------------------------------------------


def test_tasks_load_action_emits_the_first_prefill(tmp_path):
    """source: shape"""
    deck, server, state = _deck(tmp_path)
    T.tasks_dir(state.project.xli_dir).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(state.project.xli_dir) / "nightly.toml").write_text(
        'name="nightly"\n[[step]]\nrun="printf hi"\n'
    )
    deck.handle({"pane": "tasks", "op": "select", "index": 0})
    snap = server.events("pane_deck")[-1]
    tasks = _pane(snap, "tasks")
    names = [a["name"] for a in tasks["actions"]]
    assert "load" in names
    deck.handle({"pane": "tasks", "op": "action", "name": "load"})
    prefill = server.events("prefill")
    assert prefill and prefill[-1]["text"] == "/tasks run nightly"


def test_pdf_context_folds_extracted_text(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from xlii import pdf_text
    from xlii.face_panes import _with_context

    p = tmp_path / "doc.pdf"
    p.write_bytes(b"%PDF-1.4 stub")
    monkeypatch.setattr(pdf_text, "extract_pdf_text", lambda path, **k: "EXTRACTED BODY")
    text = _with_context("Summarize this PDF.", f"file://{p}")
    assert "Summarize this PDF." in text and "EXTRACTED BODY" in text


def test_enqueue_turn_rides_the_one_input_queue(tmp_path):
    """source: invariant enqueue turn rides the one input queue"""
    _, server, state = _deck(tmp_path)
    leaf = state.project.project_root / "note.md"
    leaf.write_text("remember this")
    sink = _FaceTurnSink(server)
    sink.submit("Summarize this file.", context=f"file://{leaf}")
    assert len(server.submitted) == 1
    text = server.submitted[0]
    assert "Summarize this file." in text and "remember this" in text  # context folded


def test_view_action_emits_feed_view_for_leaf(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, server, state = _deck(tmp_path)
    (state.project.project_root / "a.txt").write_text("a")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "a.txt" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "action", "name": "view"})
    views = server.events("feed_view")
    assert len(views) == 1
    assert "a.txt" in views[0]["address"] or "a.txt" in views[0].get("text", "")
    explorer = _pane(server.events("pane_deck")[-1], "explorer")
    assert "a.txt" not in explorer["title"]  # leaf view projects to the main feed


def test_view_pdf_opens_other_slot_not_feed(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)
    F3 on a PDF: listing stays, viewer takes the other slot, no feed_view."""
    from tests.test_panes_pdf import _minimal_pdf

    deck, server, state = _deck(tmp_path)
    root = state.project.project_root
    sub = root / "papers"
    sub.mkdir()
    (sub / "note.txt").write_text("keep")
    (sub / "paper.pdf").write_bytes(_minimal_pdf("Inside the paper"))
    deck.open_pane("explorer")
    snap = server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "papers" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "key", "key": "enter"})
    snap = server.events("pane_deck")[-1]
    explorer = _pane(snap, "explorer")
    assert "papers" in explorer["title"]
    idx = next(i for i, r in enumerate(explorer["rows"]) if "paper.pdf" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "action", "name": "view"})
    assert not server.events("feed_view")
    snap = server.events("pane_deck")[-1]
    ids = [p["id"] for p in snap["panes"]]
    assert "pdf" in ids
    assert "papers" in _pane(snap, "explorer")["title"]  # listing did not remount to root
    slots = server.events("slot_state")
    assert slots
    views = {slots[-1].get("a"), slots[-1].get("b")}
    assert views == {"pdf", "explorer"}
    catalog = deck.slot_catalog()
    assert any(r["id"] == "pdf" for r in catalog)


def test_pdf_scan_projects_image_b64(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from tests.test_panes_pdf import _minimal_pdf
    from xlii.panes import pdf as pdf_mod

    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000154a24f8b0000000049454e44ae426082"
    )
    monkeypatch.setattr(pdf_mod, "render_pdf_page", lambda *a, **k: png)
    deck, server, state = _deck(tmp_path)
    (state.project.project_root / "scan.pdf").write_bytes(_minimal_pdf("x"))
    deck.open_pane("explorer")
    snap = server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "scan.pdf" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    # Force the viewer to treat the page as textless so it rasters.
    deck.handle({"pane": "explorer", "op": "action", "name": "view"})
    pdf_pane = deck._dock.slots.get("pdf")
    assert pdf_pane is not None
    pdf_pane._pages = ("",)
    pdf_pane._page = 1
    pdf_pane._raster = {}
    deck.send_snapshot()
    pane = _pane(server.events("pane_deck")[-1], "pdf")
    assert pane.get("image_b64")


def test_open_taskmake_from_solo_stream_takes_large_slot(tmp_path):
    """source: shape
    Panels → Task maker: form occupies a, stream parks in b."""
    deck, server, _state = _deck(tmp_path)
    assert deck.open_pane("taskmake")
    a, b, focus = deck.slot_tuple()
    assert a == "taskmake" and b == STREAM_VIEW and focus == "a"
    snap = server.events("pane_deck")[-1]
    assert "taskmake" in [p["id"] for p in snap["panes"]]


def test_tasks_new_opens_maker_other_slot(tmp_path):
    """source: shape
    Tasks → New: listing stays, form takes the other slot, no feed_view."""
    deck, server, _state = _deck(tmp_path)
    assert deck.open_pane("tasks")
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "tasks")
    deck.handle({"pane": "tasks", "op": "action", "name": "new"})
    views = {deck.slot_tuple()[0], deck.slot_tuple()[1]}
    assert views == {"tasks", "taskmake"}
    assert not server.events("feed_view")
    snap = server.events("pane_deck")[-1]
    ids = [p["id"] for p in snap["panes"]]
    assert "taskmake" in ids and "tasks" in ids


def test_plugins_click_selects_the_row_under_the_cursor(tmp_path, monkeypatch):
    """source: shape
    Rendered click index includes the keys caption; the landed row
    must be the plugin the mouse was on, not the one above it."""
    from xlii.panes import plugins as plugins_pane

    class _P:
        def __init__(self, pid):
            self.id = pid

        def auth_env_vars(self):
            return ["K"] if self.id == "alpha" else []

        def effect_trust(self):
            return ("read-only", "subscription")

        def description(self):
            return ""

    monkeypatch.setattr(plugins_pane, "_subscribed", lambda: {"alpha"})
    monkeypatch.setattr("xlii.plugin.list_plugins", lambda: [_P("alpha"), _P("beta")])
    monkeypatch.setattr("xlii.plugin_form.missing_vault_vars", lambda p: ["K"])
    deck, server, _state = _deck(tmp_path)
    assert deck.open_pane("plugins")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    pane = _pane(snap, "plugins")
    assert pane["rows"][0]["kind"] == "caption"
    idx = next(i for i, r in enumerate(pane["rows"]) if r.get("address") == "plugins://beta")
    deck.handle({"pane": "plugins", "op": "select", "index": idx})
    deck.send_snapshot()
    painted = _pane(server.events("pane_deck")[-1], "plugins")
    selected = [r for r in painted["rows"] if r.get("selected")]
    assert [r["address"] for r in selected] == ["plugins://beta"]


def test_plugins_new_opens_maker_other_slot(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    assert deck.open_pane("plugins")
    deck.handle({"pane": "plugins", "op": "action", "name": "new"})
    views = {deck.slot_tuple()[0], deck.slot_tuple()[1]}
    assert views == {"plugins", "pluginmake"}
    assert not server.events("feed_view")


def test_plugin_form_closes_on_success(tmp_path):
    """source: property plugin form closes on success"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.open_plugin_form("bluesky_login", "login")
    assert "pluginform" in deck.slot_tuple()
    assert deck.close_plugin_form() is True
    assert "pluginform" not in deck.slot_tuple()
    assert deck._form_address is None


def test_open_plugin_form_without_seed_clears_previous_seed(tmp_path, monkeypatch):
    """source: property open plugin form without seed clears previous seed"""
    deck, _server, _state = _deck(tmp_path)
    monkeypatch.setattr(deck, "_open_html_slot", lambda *a, **k: True)
    assert deck.open_plugin_form("demo", "login", seed={"token": "abc"})
    assert deck._form_seed == {"token": "abc"}
    assert deck.open_plugin_form("demo", "ping")
    assert deck._form_seed == {}


def test_open_plugin_form_reseeds_when_already_open(tmp_path, monkeypatch):
    """source: property open plugin form reseeds when already open"""
    deck, _server, _state = _deck(tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(
        deck,
        "_open_html_slot",
        lambda pane, **k: (opened.append(pane), True)[1],
    )
    deck._slot_a = "pluginform"
    deck._form_address = "pluginform://demo/login"
    assert deck.open_plugin_form("demo", "login", seed={"token": "new"})
    assert deck._form_seed == {"token": "new"}
    assert opened == ["pluginform"]


def test_taskmake_back_restores_stream(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _deck(tmp_path)
    deck.open_pane("tasks")
    deck.handle({"pane": "tasks", "op": "action", "name": "new"})
    assert "taskmake" in deck.slot_tuple()
    deck.handle({"pane": "taskmake", "op": "key", "key": "back"})
    a, b, _ = deck.slot_tuple()
    assert "taskmake" not in (a, b)
    assert STREAM_VIEW in (a, b)


def test_pdf_back_restores_stream(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from tests.test_panes_pdf import _minimal_pdf

    deck, server, state = _deck(tmp_path)
    (state.project.project_root / "paper.pdf").write_bytes(_minimal_pdf("x"))
    deck.open_pane("explorer")
    snap = server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "paper.pdf" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "action", "name": "view"})
    assert "pdf" in deck.slot_tuple()
    deck.handle({"pane": "pdf", "op": "key", "key": "back"})
    a, b, _ = deck.slot_tuple()
    assert "pdf" not in (a, b)
    assert STREAM_VIEW in (a, b) or a == STREAM_VIEW or b == STREAM_VIEW


def test_reveal_canvas_opens_other_slot(tmp_path):
    """source: shape"""
    from xlii.artifacts import artifacts_dir, write_artifact

    deck, server, state = _deck(tmp_path)
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000154a24f8b0000000049454e44ae426082"
    )
    rel = write_artifact(state.project.project_root, png, ext="png")
    name = rel.rsplit("/", 1)[-1]
    path = artifacts_dir(state.project.project_root) / name
    deck.open_pane("explorer")
    assert deck.reveal_canvas(str(path))
    assert "canvas" in deck.slot_tuple()
    snap = server.events("pane_deck")[-1]
    pane = _pane(snap, "canvas")
    assert name in pane["title"] or any(name in r["text"] for r in pane["rows"])
    assert pane.get("image_b64")
    focus = server.events("focus_state")[-1]
    assert focus["items"]
    assert focus["items"][0]["title"] == name
    assert focus["items"][0]["once"] is False
    assert str(focus["items"][0]["address"]).startswith("canvas://")


def test_canvas_chosen_make_survives_snapshot(tmp_path, monkeypatch):
    """source: invariant canvas chosen make survives snapshot
    A chosen make stays the work — dock refresh must not remount latest."""
    from xlii.artifacts import write_artifact

    deck, server, state = _deck(tmp_path)
    root = state.project.project_root
    monkeypatch.setattr("xlii.active_session.active_session", lambda: state)
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000154a24f8b0000000049454e44ae426082"
    )
    older = write_artifact(root, png, ext="png")
    newer = write_artifact(root, png, ext="png")
    older_name = older.rsplit("/", 1)[-1]
    newer_name = newer.rsplit("/", 1)[-1]
    assert deck.reveal_canvas(str(root / older))
    pane = _pane(server.events("pane_deck")[-1], "canvas")
    assert older_name in pane["title"]
    deck.send_snapshot()
    after = _pane(server.events("pane_deck")[-1], "canvas")
    assert older_name in after["title"]
    assert newer_name not in after["title"]


def test_artifacts_on_canvas_reveals_that_make(tmp_path, monkeypatch):
    """source: shape
    Opening a canvas-worthy artifact puts that file on the canvas and focuses it."""
    from xlii.artifacts import write_artifact

    deck, server, state = _deck(tmp_path, "chat")
    root = state.project.project_root
    monkeypatch.setattr("xlii.active_session.active_session", lambda: state)
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000154a24f8b0000000049454e44ae426082"
    )
    older = write_artifact(root, png, ext="png")
    newer = write_artifact(root, png, ext="png")
    older_name = older.rsplit("/", 1)[-1]
    newer_name = newer.rsplit("/", 1)[-1]
    deck.open_pane("artifacts")
    snap = server.events("pane_deck")[-1]
    rows = _pane(snap, "artifacts")["rows"]
    idx = next(i for i, r in enumerate(rows) if older_name in r["text"])
    deck.handle({"pane": "artifacts", "op": "select", "index": idx})
    deck.handle({"pane": "artifacts", "op": "action", "name": "open"})
    a, b, focus = deck.slot_tuple()
    assert "canvas" in (a, b)
    assert (a if focus == "a" else b) == "canvas"
    after = _pane(server.events("pane_deck")[-1], "canvas")
    assert older_name in after["title"]
    assert newer_name not in after["title"]
    assert after.get("image_b64")
    focus = server.events("focus_state")[-1]
    assert focus["items"][0]["title"] == older_name
    assert focus["items"][0]["once"] is False


def test_canvas_edit_prefills_named_ref(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.artifacts import write_artifact

    deck, server, state = _deck(tmp_path, "chat")
    root = state.project.project_root
    monkeypatch.setattr("xlii.active_session.active_session", lambda: state)
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000154a24f8b0000000049454e44ae426082"
    )
    rel = write_artifact(root, png, ext="png")
    name = rel.rsplit("/", 1)[-1]
    deck.reveal_canvas(str(root / rel))
    deck.handle({"pane": "canvas", "op": "action", "name": "edit"})
    prefills = [o for o in server.sent if o.get("type") == "prefill"]
    assert prefills
    text = prefills[-1]["text"]
    assert "/image edit" in text
    assert f"--ref {name}" in text


def test_rebuild_when_the_workbench_changes(tmp_path):
    """source: property rebuild when the workbench changes"""
    deck, server, state = _deck(tmp_path)
    deck.send_snapshot()
    assert server.events("pane_deck")[-1]["workbench"] == "code"
    state.workbench = BUILTIN_WORKBENCHES["chat"]
    snap = serialize_event(deck.snapshot())
    assert [p["id"] for p in snap["panes"]] == [
        "menu", "locker", "bookmarks", "sources", "wiki", "artifacts", "canvas",
        "results", "roster", "plugins",
    ]
    state.workbench = BUILTIN_WORKBENCHES["home"]
    snap = serialize_event(deck.snapshot())
    assert {p["id"] for p in snap["panes"]} == {
        "projects", "home", "roster", "locker", "menu", "plugins",
    }


def test_switching_to_a_paneless_type_takes_the_strip_down_once(tmp_path):
    """source: invariant switching to a paneless type takes the strip down once
    A pane-less type must CLEAR the client's deck, then stay quiet.

    Since F3 every builtin row mounts at least the menu tab, so the pane-less
    case is a user-authored row (workbench.toml with no panes)."""
    deck, server, state = _deck(tmp_path)
    deck.send_snapshot()
    state.workbench = WorkbenchType(name="bare", panes=())
    deck.send_snapshot()
    decks = server.events("pane_deck")
    assert decks[-1]["panes"] == [] and decks[-1]["workbench"] == "bare"
    before = len(decks)
    deck.send_snapshot()  # still pane-less — nothing more on the wire
    assert len(server.events("pane_deck")) == before


def test_reprojection_picks_up_files_written_after_mount(tmp_path):
    """source: property reprojection picks up files written after mount
    Re-projection IS the refresh: a turn's new file shows without a remount."""
    deck, server, state = _deck(tmp_path)
    deck.send_snapshot()
    (state.project.project_root / "late.txt").write_text("written by a turn")
    deck.send_snapshot()
    explorer = _pane(server.events("pane_deck")[-1], "explorer")
    assert any("late.txt" in r["text"] for r in explorer["rows"])


def test_enter_on_a_leaf_falls_back_to_the_primary_action(tmp_path):
    """source: shape
    The Dock surface's rule: an Enter local nav declines runs actions()[0]."""
    deck, server, state = _deck(tmp_path)
    (state.project.project_root / "a.txt").write_text("a")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    idx = next(i for i, r in enumerate(_pane(snap, "explorer")["rows"]) if "a.txt" in r["text"])
    deck.handle({"pane": "explorer", "op": "select", "index": idx})
    deck.handle({"pane": "explorer", "op": "key", "key": "enter"})
    views = server.events("feed_view")
    assert len(views) == 1
    assert "a.txt" in views[0]["address"] or "a.txt" in views[0].get("text", "")


def test_show_media_only_inlines_images(tmp_path):
    """source: shape"""
    from xlii.face_panes import _FaceMediaSink

    _, server, state = _deck(tmp_path)
    doc = state.project.project_root / "paper.pdf"
    doc.write_bytes(b"%PDF-1.4 not an image")
    _FaceMediaSink(server).show(f"file://{doc}")
    out = server.events("file_out")[-1]
    assert out["kind"] == "pdf" and not out.get("b64") and out["path"] == str(doc)

    png = state.project.project_root / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    _FaceMediaSink(server).show(f"file://{png}")
    # image-preview K3 (2026-10-07): View on a picture is the preview over the
    # tape, not a card — nothing written; a header Pillow cannot read says so
    out = server.events("preview")[-1]
    assert out["item"]["name"] == "shot.png" and out["item"]["path"] == str(png)
    assert out["item"]["address"].endswith(png.name) and out["item"]["problem"].startswith("not a readable image")
    assert len(server.events("file_out")) == 1                                    # the PDF's card alone


# --- the FaceServer integration seam ----------------------------------------------


def test_face_server_deck_property_and_reader_route(tmp_path):
    """source: shape"""
    from xlii.serve_face import FaceServer

    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    server = FaceServer(boot=SimpleNamespace(state=state))
    assert server.deck.available()
    server.send = lambda obj: None  # no client; deck ops must not raise
    server.deck.handle({"pane": "explorer", "op": "select", "index": 0})


def test_face_menu_follows_posture_scope(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from xlii.repl_cmds import register_all
    from xlii.serve_face import FaceServer

    register_all()
    state = _state(tmp_path, BUILTIN_WORKBENCHES["chat"])
    active_session.set_active_session(state)
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None

    assert state.command_scope == "chat"
    snap = serialize_event(server.deck.snapshot())
    menu = _pane(snap, "menu")
    row_text = "\n".join(r["text"] for r in menu["rows"])
    assert "/status" in row_text
    assert "/providers" not in row_text
    assert "/workbench" not in row_text

    server._set_posture("code")
    snap = serialize_event(server.deck.snapshot())
    menu = _pane(snap, "menu")
    row_text = "\n".join(r["text"] for r in menu["rows"])
    assert state.command_scope == "code"
    assert "/providers" in row_text
    assert "/workbench" in row_text


def test_face_chat_slash_input_uses_chat_command_scope(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.serve_face import FaceServer

    state = _state(tmp_path, BUILTIN_WORKBENCHES["chat"])
    server = FaceServer(boot=SimpleNamespace(state=state))
    called = {}

    def fake_process_repl_input(seen_state, text):
        called["scope"] = seen_state.command_scope
        called["text"] = text
        return None, True

    monkeypatch.setattr("xlii.repl.process_repl_input", fake_process_repl_input)
    assert server._run_chat_input("/help")
    assert called == {"scope": "chat", "text": "/help"}


def test_switch_to_a_paneless_type_clears_the_client_deck(tmp_path):
    """source: shape
    A deck already on the client must be told to go away — an empty
    snapshot hides it; a fresh pane-less connection still says nothing."""
    deck, server, state = _deck(tmp_path)
    deck.send_snapshot()
    assert server.events("pane_deck")[-1]["panes"]
    state.workbench = WorkbenchType(name="bare", panes=())
    deck.send_snapshot()
    assert server.events("pane_deck")[-1]["panes"] == []
    deck.send_snapshot()  # still pane-less: no repeat
    assert len(server.events("pane_deck")) == 2


def test_explorer_remounts_when_the_shell_cwd_moves(tmp_path):
    """source: shape"""
    deck, server, state = _deck(tmp_path)
    sub = state.project.project_root / "elsewhere"
    sub.mkdir()
    (sub / "over_here.txt").write_text("x")
    snap = serialize_event(deck.snapshot())
    assert not any("over_here.txt" in r["text"] for r in _pane(snap, "explorer")["rows"])
    state.shell_cwd = str(sub)
    snap = serialize_event(deck.snapshot())
    assert any("over_here.txt" in r["text"] for r in _pane(snap, "explorer")["rows"])


def test_visual_slots_default_stream_and_open_fills_b(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.slot_tuple() == ("stream", "", "a")
    assert deck.open_pane("explorer")
    assert deck.slot_tuple() == ("stream", "explorer", "b")


def test_visual_slots_reject_mirrors(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.open_pane("wiki")
    assert deck.set_slot("a", "wiki") is False
    assert deck.slot_tuple()[0] == "stream"
    assert deck.slot_tuple()[1] == "wiki"


def test_visual_slots_solo_pick_opens_the_empty_side(tmp_path):
    """source: shape
    Full-screen stream + pick Files → stream | files, not replace stream."""
    deck, _server, _state = _deck(tmp_path)
    assert deck.set_slot("a", "explorer")
    assert deck.slot_tuple()[:2] == ("stream", "explorer")


def test_visual_slots_close_last_becomes_stream(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    deck.set_slot("a", "explorer")
    deck.close_slot("a")  # leave files solo
    views = [v for v in deck.slot_tuple()[:2] if v]
    assert views == ["explorer"]
    solo = "b" if deck.slot_tuple()[1] == "explorer" else "a"
    assert deck.close_slot(solo)
    assert "stream" in deck.slot_tuple()[:2]


def test_visual_slots_two_panes_hides_stream(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    deck.open_pane("explorer")
    assert deck.set_slot("a", "git")
    a, b, _ = deck.slot_tuple()
    assert a == "git" and b == "explorer"
    assert "stream" not in (a, b)


def test_swap_slots_exchanges_views(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    deck.open_pane("explorer")
    assert deck.set_slot("a", "git")
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    assert deck.swap_slots()
    assert deck.slot_tuple()[:2] == ("explorer", "git")
    deck.close_slot("b")
    assert deck.swap_slots() is False


def test_slot_catalog_leads_with_stream(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    cat = deck.slot_catalog()
    assert cat[0]["id"] == "stream"
    assert cat[0]["label"] == "Home Stream"
    ids = {r["id"] for r in cat}
    assert "home" not in ids   # H6: the hub is the sidebar (F2), never a slot view
    assert "explorer" in ids and "git" in ids
    assert "wiki" not in ids  # chat view — not on the code pack
    assert "switch" not in ids and "attach" not in ids
    assert deck.set_slot("b", "attach") is False
    assert deck.set_slot("b", "switch") is False
    assert deck.slot_tuple()[1] == ""


def test_pane_catalog_keeps_shared_doors_stable(tmp_path):
    """source: shape
    Same door stays in the same place when the pack filter changes."""
    deck, _server, state = _deck(tmp_path)
    state.scratch = True
    ranks = {}
    for name in ("home", "code", "chat"):
        state.workbench = BUILTIN_WORKBENCHES[name]
        ids = [r["id"] for r in deck.pane_catalog()]
        ranks[name] = ids
        assert "home" not in ids, ids
        assert "projects" not in ids
    shared = set(ranks["home"]) & set(ranks["code"]) & set(ranks["chat"])
    def _rel(seq):
        return [x for x in seq if x in shared]
    assert _rel(ranks["home"]) == _rel(ranks["code"]) == _rel(ranks["chat"])


def test_home_on_the_face_opens_the_hub_not_a_pane(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)
    panel-hub H6: the Home PANE in a slot was the pre-hub door and duplicated
    the sidebar. Every road to "home" on the face now opens the hub; slots do
    not change. (The TUI keeps its Home pane — see test_panel_home.)"""
    deck, server, _state = _deck(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_pane("home") is True
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "")
    assert any(e.get("type") == "open_hub" for e in server.sent)
    assert "home" not in deck.slot_tuple()[:2]


def test_slot_catalog_follows_the_workbench(tmp_path):
    """source: shape"""
    deck, _server, state = _deck(tmp_path, "chat")
    ids = {r["id"] for r in deck.slot_catalog()}
    assert ids == {
        "stream", "menu", "locker", "bookmarks", "sources", "wiki",
        "canvas", "results", "roster", "plugins",
    }
    assert "explorer" not in ids
    state.workbench = BUILTIN_WORKBENCHES["code"]
    deck.constrain_slots_to_pack()
    code_ids = {r["id"] for r in deck.slot_catalog()}
    assert "explorer" in code_ids and "git" in code_ids
    assert "wiki" not in code_ids and "plugins" not in code_ids


def test_slot_catalog_lists_other_open_streams(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._live_stream = {"id": "here", "label": "here"}
    server._open_streams = [
        {"id": "here", "label": "here"},
        {"id": "other", "label": "other-lab"},
    ]
    ids = [r["id"] for r in deck.slot_catalog()]
    assert ids[0] == "stream"
    assert "stream:other" in ids
    assert "home" not in ids                      # H6: never a slot view
    assert ids.index("stream:other") < ids.index("explorer")   # tapes before panes
    labels = {r["id"]: r["label"] for r in deck.slot_catalog()}
    assert labels["stream"] == "here"
    assert labels["stream:other"] == "other-lab"
    assert "stream:here" not in ids


def test_set_slot_peek_keeps_live_focus(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._open_streams = [{"id": "other", "label": "other"}]
    assert deck.set_slot("a", "stream:other")
    a, b, focus = deck.slot_tuple()
    assert a == "stream" and b == "stream:other"
    assert focus == "a"
    peeks = server.events("stream_peek")
    assert peeks and peeks[-1]["id"] == "other" and peeks[-1]["slot"] == "b"


def test_set_slot_live_dropdown_keeps_other_peek(tmp_path):
    """source: shape
    Picking a third tape in the live slot must not collapse both to it."""
    deck, server, _state = _deck(tmp_path)
    server._live_stream = {"id": "here", "label": "here"}
    server._open_streams = [
        {"id": "here", "label": "here"},
        {"id": "other", "label": "other"},
        {"id": "third", "label": "third"},
    ]
    server._enter_ok = True
    deck.set_slot("b", "stream:other")
    assert deck.slot_tuple()[:2] == ("stream", "stream:other")
    assert deck.set_slot("a", "stream:third")
    a, b, focus = deck.slot_tuple()
    assert a == "stream" and b == "stream:other"
    assert focus == "a"
    assert server.entered == "third"
    assert server.live_stream_id() == "third"


def test_coerce_live_peek_is_not_a_second_copy(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._live_stream = {"id": "here", "label": "here"}
    deck._slot_a = "stream"
    deck._slot_b = "stream:here"
    deck._coerce_live_peeks()
    a, b, _ = deck.slot_tuple()
    assert a == "stream"
    assert b != "stream" and b != "stream:here"


def test_set_slot_rejects_live_stream_mirror(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._live_stream = {"id": "here", "label": "here"}
    assert deck.set_slot("b", "stream:here") is False
    assert deck.slot_tuple()[1] == ""


def test_remap_streams_promotes_peek(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._open_streams = [
        {"id": "here", "label": "here"},
        {"id": "other", "label": "other"},
    ]
    deck.set_slot("b", "stream:other")
    deck.remap_streams("here", "other")
    assert deck.slot_tuple() == ("stream:here", "stream", "b")


def test_remap_streams_menu_switch_leaves_slots(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    deck.remap_streams("here", "other")
    assert deck.slot_tuple() == ("stream", "", "a")


def test_remap_streams_leaving_home_leaves_the_slot_empty(tmp_path):
    """source: shape
    H6: the slot Home's tape vacates stays EMPTY — it used to fill with the
    Home pane, the third panel beside the sidebar and the tape."""
    deck, server, _state = _deck(tmp_path)
    server._open_streams = [{"id": "other", "label": "other"}]
    deck.set_slot("b", "stream:other")
    deck.remap_streams("", "other")
    a, b, focus = deck.slot_tuple()
    assert (a, b) == ("", "stream")
    assert focus == "b"


def test_home_never_reaches_a_slot_by_any_road(tmp_path):
    """source: invariant home never reaches a slot by any road"""
    deck, server, _state = _deck(tmp_path)
    assert deck.set_slot("a", "home") is True          # routed to the hub
    assert any(e.get("type") == "open_hub" for e in server.sent)
    assert "home" not in deck.slot_tuple()[:2]
    deck._slot_put("b", "home")                         # the last line of defense
    assert deck.slot_tuple()[1] == ""


def test_close_peek_forgets_open_stream(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._open_streams = [{"id": "other", "label": "other"}]
    deck.set_slot("b", "stream:other")
    assert deck.close_slot("b")
    assert deck.slot_tuple()[1] == ""
    assert server.forgotten == ["other"]
    assert server.open_streams() == []


def test_focus_slot_enters_peek(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    server._open_streams = [{"id": "other", "label": "other"}]
    server._enter_ok = True
    deck.set_slot("b", "stream:other")
    assert deck.focus_slot("b")
    assert server.entered == "other"


def test_constrain_keeps_peek_stream(tmp_path):
    """source: shape"""
    deck, server, state = _deck(tmp_path, "code")
    server._open_streams = [{"id": "other", "label": "other"}]
    deck.set_slot("b", "stream:other")
    state.workbench = BUILTIN_WORKBENCHES["chat"]
    deck._sticky_panes = []
    deck.constrain_slots_to_pack()
    assert deck.slot_tuple()[1] == "stream:other"


def test_constrain_slots_evicts_off_pack_views(tmp_path):
    """source: shape"""
    deck, _server, state = _deck(tmp_path, "code")
    deck.set_slot("a", "explorer")
    deck.set_slot("b", "git")
    state.workbench = BUILTIN_WORKBENCHES["chat"]
    deck._sticky_panes = []
    deck.constrain_slots_to_pack()
    a, b, focus = deck.slot_tuple()
    assert {a, b} == {"stream", ""}
    assert focus == "a"


def test_show_media_inlines_images_only(tmp_path):
    """source: shape"""
    from xlii.face_panes import _FaceMediaSink

    deck, server, state = _deck(tmp_path)
    sink = _FaceMediaSink(server)
    png = state.project.project_root / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    pdf = state.project.project_root / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    sink.show(f"file://{png}")
    sink.show(f"file://{pdf}")
    outs = server.events("file_out")
    assert server.events("preview")[-1]["item"]["name"] == "shot.png"            # the picture: the preview (K3)
    assert len(outs) == 1 and outs[0]["kind"] == "pdf" and not outs[0].get("b64")
    assert outs[0]["path"] == str(pdf)


# ---------------------------------------------------------------------------
# V4 stream-handle — unmounted tape, reply pill, pin/evict
# ---------------------------------------------------------------------------


def _two_panes(tmp_path):
    """Explorer in b, git in a — stream unmounted. Git is the newer touch."""
    deck, server, state = _deck(tmp_path)
    deck.open_pane("explorer")
    deck.set_slot("a", "git")
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    assert not deck.stream_mounted()
    return deck, server, state


def test_stream_reply_counter_stays_zero_while_stream_mounted(tmp_path):
    """source: invariant stream reply counter stays zero while stream mounted"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.stream_mounted()
    assert deck.bump_stream_reply_if_needed(True) == 0
    assert deck._stream_replies == 0


def test_stream_reply_counter_bumps_when_stream_unmounted(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    assert deck.bump_stream_reply_if_needed(True) == 1
    assert deck.bump_stream_reply_if_needed(True) == 2
    assert deck.bump_stream_reply_if_needed(False) == 2


def test_finished_jobs_share_the_reply_counter(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    assert deck.note_finished_jobs(["t1"]) == 1
    assert deck.note_finished_jobs(["t1", "t2"]) == 2
    assert deck.bump_stream_reply_if_needed(True) == 3


def test_finished_jobs_do_not_count_while_stream_mounted(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.note_finished_jobs(["t1"]) == 0
    assert deck._stream_replies == 0


def test_mounting_stream_clears_the_reply_counter(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    assert deck.bump_stream_reply_if_needed(True) == 1
    assert deck.set_slot("b", "stream")
    assert deck.stream_mounted()
    assert deck._stream_replies == 0


def test_reveal_stream_evicts_least_recently_touched(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.bump_stream_reply_if_needed(True)
    assert deck.reveal_stream_evicting_unpinned()
    assert deck.slot_tuple()[:2] == ("git", "stream")
    assert deck._stream_replies == 0


def test_reveal_stream_spares_the_pinned_slot(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck.bump_stream_reply_if_needed(True)
    assert deck.reveal_stream_evicting_unpinned()
    assert deck.slot_tuple()[:2] == ("git", "stream")
    assert deck._stream_replies == 0


def test_reveal_stream_refuses_when_both_pinned(tmp_path):
    """source: invariant reveal stream refuses when both pinned"""
    deck, server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck.toggle_slot_pin("b")
    assert deck.reveal_stream_evicting_unpinned() is False
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    texts = [e.get("text", "") for e in server.events("meta_message")]
    assert any("both panes pinned — unpin one" in t for t in texts)


def test_open_pane_evicts_unpinned_not_pinned(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    assert deck.open_pane("tasks")
    assert deck.slot_tuple()[:2] == ("git", "tasks")


def test_open_pane_refuses_when_both_pinned(tmp_path):
    """source: invariant open pane refuses when both pinned"""
    deck, server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck.toggle_slot_pin("b")
    server.sent.clear()
    assert deck.open_pane("tasks") is False
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    texts = [e.get("text", "") for e in server.events("meta_message")]
    assert any("both panes pinned — unpin one" in t for t in texts)
    assert server.events("slot_state"), "refuse must echo occupancy so the client drops the skeleton"


def test_toggle_slot_pin_emits_pin_bits(tmp_path):
    """source: shape"""
    deck, server, _state = _deck(tmp_path)
    deck.open_pane("explorer")
    server.sent.clear()
    assert deck.toggle_slot_pin("b")
    ev = server.events("slot_state")[-1]
    assert ev["pin_b"] is True
    assert ev["pin_a"] is False


def test_reveal_view_will_not_evict_a_pinned_slot(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck._reveal_view("tasks")
    assert deck.slot_tuple()[:2] == ("git", "tasks")


def test_reveal_view_refuses_when_both_pinned(tmp_path):
    """source: invariant reveal view refuses when both pinned"""
    deck, server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck.toggle_slot_pin("b")
    server.sent.clear()
    deck._reveal_view("tasks")
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    texts = [e.get("text", "") for e in server.events("meta_message")]
    assert any("both panes pinned — unpin one" in t for t in texts)


def test_reveal_stream_from_feed_spares_the_pinned_keep(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck._reveal_stream(keep_view="explorer")
    assert deck.slot_tuple()[:2] == ("git", "stream")


def test_job_completion_bumps_the_same_reply_counter(tmp_path):
    """source: spec proposals/panel-hub.md (the deck and its panes)"""
    from xlii.jobs import JobRegistry
    from xlii.serve_face.jobs_mixin import FaceJobsMixin

    deck, server, state = _two_panes(tmp_path)
    state.job_registry = JobRegistry()

    class Host(FaceJobsMixin):
        def __init__(self):
            self.deck = deck
            self.state = state

        def send(self, obj):
            server.send(obj)

        def chrome_state(self):
            return {"type": "chrome_state"}

    host = Host()
    jid = state.job_registry.adopt("task", "build")
    server.sent.clear()
    state.job_registry.finish(jid)
    host._on_job_change()
    assert deck._stream_replies == 1
    evs = [e for e in server.sent if e.get("type") == "stream_replies"]
    assert evs and evs[-1]["stream_replies"] == 1
    host._on_job_change()
    assert deck._stream_replies == 1
    assert len([e for e in server.sent if e.get("type") == "stream_replies"]) == 1


def _jobs_host(tmp_path):
    from xlii.jobs import JobRegistry
    from xlii.serve_face.jobs_mixin import FaceJobsMixin

    deck, server, state = _two_panes(tmp_path)
    state.job_registry = JobRegistry()

    class Host(FaceJobsMixin):
        def __init__(self):
            self.deck = deck
            self.state = state

        def send(self, obj):
            server.send(obj)

        def chrome_state(self):
            return {"type": "chrome_state"}

    return Host(), server, state


def test_finished_house_job_lands_as_the_seats_answer_once(tmp_path):
    """source: invariant finished house job lands as the seats answer once
    A finished seat job lands the way a live turn does: one collapsed
    receipt row (seat · verb · time · jobs:// · spend), then the reply as an
    answer bubble under the seat's own chip — never a system note in another
    voice (owner, 2026-10-04)."""
    from xlii.farm import JobResult

    host, server, state = _jobs_host(tmp_path)
    jid = state.job_registry.adopt("house", "newton")
    server.sent.clear()
    state.job_registry.finish(jid, result=JobResult(
        id="t1", status="ok", node="local", job="explore",
        text="**jev.score**\n\n| item | verdict |\n|---|---|\n| a | keep |",
        spent_usd=0.03,
    ))
    host._on_job_change()
    assert not [e for e in server.sent if e.get("type") == "meta_message"]
    landed = [e for e in server.sent if e.get("type") in ("tool_finished", "assistant_answer")]
    assert [e["type"] for e in landed] == ["tool_finished", "assistant_answer"]
    receipt, answer = landed
    assert receipt["name"] == "newton · explore" and not receipt["is_error"]
    assert f"jobs://{jid}" in receipt["args_preview"] and "$0.03" in receipt["args_preview"]
    assert receipt["content"] == ""                      # no captured turn → no body
    assert answer["role"] == "newton" and answer["mode"] == "chat"
    assert "| a | keep |" in answer["markdown"], "the reply rides the tape as markdown, not a repr"
    # Fire-once: a later unrelated job event must not replay it.
    host._on_job_change()
    assert len([e for e in server.sent if e.get("type") == "assistant_answer"]) == 1


def test_failed_house_job_notes_the_error(tmp_path):
    """source: shape"""
    host, server, state = _jobs_host(tmp_path)
    jid = state.job_registry.adopt("house", "newton")
    server.sent.clear()
    state.job_registry.finish(jid, error="TYPESAFE_API_KEY missing from vault")
    host._on_job_change()
    notes = [e for e in server.sent if e.get("type") == "meta_message"]
    assert len(notes) == 1
    assert "failed" in notes[0]["text"]
    assert "TYPESAFE_API_KEY missing from vault" in notes[0]["text"]
    assert notes[0]["level"] == "error"


def test_task_job_completion_stays_off_the_tape(tmp_path):
    """source: invariant task job completion stays off the tape"""
    host, server, state = _jobs_host(tmp_path)
    jid = state.job_registry.adopt("task", "build")
    server.sent.clear()
    state.job_registry.finish(jid, result="ok")
    host._on_job_change()
    assert not [e for e in server.sent if e.get("type") == "meta_message"], (
        "sticky notes are the house-job delivery seam; tasks keep their pills"
    )


# --- V6 pane-open spans -------------------------------------------------------


def _init_git(root):
    import subprocess

    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "v6@test"], cwd=root, check=True, capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "v6"], cwd=root, check=True, capture_output=True,
    )
    (root / "README").write_text("v6\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True,
    )


def _span_from_open(tmp_path, pane_id, *, t_click=None):
    deck, server, state = _deck(tmp_path, "code")
    _init_git(state.project.project_root)
    if t_click is None:
        t_click = FaceDeck._epoch_ms()
    assert deck.open_pane(pane_id, span_id=f"test:{pane_id}", t_click=t_click)
    decks = server.events("pane_deck")
    assert decks, f"no pane_deck after open_pane({pane_id})"
    span = None
    for ev in decks:
        if ev.get("open_span"):
            span = ev["open_span"]
    assert span is not None, f"no open_span on pane_deck for {pane_id}"
    return span, deck, server


def test_open_pane_slot_diff_is_one_pane(tmp_path):
    """source: shape
    Open rebuilds only the clicked pane — other dock slots stay off the wire."""
    span, _deck, server = _span_from_open(tmp_path, "git")
    last = [e for e in server.events("pane_deck") if e.get("open_span")][-1]
    assert last.get("diff") is True
    assert [p["id"] for p in last["panes"]] == ["git"]
    assert list(span.get("pane_ms") or {}) == ["git"]


def test_open_pane_attaches_open_span(tmp_path):
    """source: shape"""
    t_click = FaceDeck._epoch_ms()
    span, deck, _server = _span_from_open(tmp_path, "git", t_click=t_click)
    assert span["pane"] == "git"
    assert span["span_id"] == "test:git"
    assert span["t_click"] == t_click
    assert span["t_recv"] <= span["t_mounted"] <= span["t_built"]
    assert span["t_built"] - span["t_recv"] < 30_000
    assert isinstance(span.get("pane_ms"), dict)
    assert deck.last_open_span == span


def test_pane_open_spans_five_panes(tmp_path):
    """source: shape
    Characterization: four timestamps for git, explorer, roster, a maker, canvas.

    Prints the spans table (pytest -s). Does not pin absolute ms — CI is noisy;
    the PR body carries the measured numbers from a live run.
    """
    panes = ("git", "explorer", "roster", "taskmake", "canvas")
    rows = []
    for pid in panes:
        # Isolated first-open: fresh deck per pane.
        span, _deck_obj, _server = _span_from_open(tmp_path / pid, pid)
        t_paint = FaceDeck._epoch_ms()
        click, recv, mounted, built = (
            span["t_click"], span["t_recv"], span["t_mounted"], span["t_built"],
        )
        rows.append({
            "pane": pid,
            "click_to_recv": recv - click,
            "recv_to_mounted": mounted - recv,
            "mounted_to_built": built - mounted,
            "built_to_paint": t_paint - built,
            "click_to_paint": t_paint - click,
            "pane_ms": span.get("pane_ms") or {},
        })
        assert recv <= mounted <= built <= t_paint
    print("\nV6 pane-open spans (first-open, isolated deck, ms)")
    print(f"{'pane':<10} {'c→recv':>8} {'recv→mnt':>8} {'mnt→blt':>8} "
          f"{'blt→pnt':>8} {'c→paint':>8}")
    for r in rows:
        print(f"{r['pane']:<10} {r['click_to_recv']:>8} {r['recv_to_mounted']:>8} "
              f"{r['mounted_to_built']:>8} {r['built_to_paint']:>8} "
              f"{r['click_to_paint']:>8}")
        top = sorted(r["pane_ms"].items(), key=lambda kv: -kv[1])[:4]
        if top:
            print("           pane_ms " + " ".join(f"{k}={v}" for k, v in top))
    # Keep a handle so a later assertion can dump the same numbers.
    test_pane_open_spans_five_panes.rows = rows  # type: ignore[attr-defined]


# --- pin vs close: a pin survives every door -------------------------------- #


def test_close_refuses_a_pinned_slot(tmp_path):
    """source: shape"""
    deck, server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    server.sent.clear()
    assert deck.close_slot("a") is False
    assert deck.slot_tuple()[0] == "git", "pinned content must survive close"
    texts = [e.get("text", "") for e in server.events("meta_message")]
    assert any("pinned — unpin to close" in t for t in texts)


def test_close_pane_skips_the_pinned_slot(tmp_path):
    """source: shape"""
    deck, _server, _state = _two_panes(tmp_path)  # a=git, b=explorer
    deck.toggle_slot_pin("a")
    deck._slot_focus = "a"
    assert deck.close_pane() is True
    a, b, _ = deck.slot_tuple()
    assert a == "git", "the pinned pane stays"
    assert b != "explorer", "the unpinned pane is the one that closes"


def test_vacated_slot_drops_its_pin(tmp_path):
    """source: shape"""
    deck, _server, _state = _two_panes(tmp_path)
    deck.toggle_slot_pin("a")
    deck.toggle_slot_pin("a")  # unpin again so close is allowed
    deck.toggle_slot_pin("b")
    deck.close_slot("a")
    # slot a was vacated (unpinned close) — any pin bit it held must be gone
    ev = _server_last_slots(deck)
    assert ev["pin_a"] is False


def test_pin_refuses_an_empty_slot(tmp_path):
    """source: invariant pin refuses an empty slot"""
    deck, _server, _state = _deck(tmp_path)
    deck.open_pane("git")  # occupies one slot; the other stays empty
    a, b, _ = deck.slot_tuple()
    empty = "a" if not a else ("b" if not b else "")
    if empty:
        assert deck.toggle_slot_pin(empty) is False


def _server_last_slots(deck):
    for ev in reversed(deck._server.sent):
        if ev.get("type") == "slot_state":
            return ev
    raise AssertionError("no slot_state emitted")


def test_face_config_toggles_claim_confirm(tmp_path):
    """source: shape"""
    from xlii.panes.face_config import FaceConfigPane

    sess = SimpleNamespace(chat_tier=None, yolo=False, budget_note=None)
    saves: list[int] = []
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "grok-build-0.1", chat=lambda: "grok-4.3",
        worker=lambda: "grok-build-0.1", chat_tier="off",
        claim_check_confirm=False,
        save=lambda: saves.append(1),
    )
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(session=sess, cfg=cfg)
    state.cfg = cfg
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    rows = pane.render().rows
    assert any("claim confirm · off" in r.text for r in rows)
    leaf_ids = [r.address for r in rows if r.kind == "leaf"]
    ci = next(i for i, a in enumerate(leaf_ids) if a.endswith("/claimconfirm"))
    pane.select_index(ci)
    assert pane.apply_selection() is True
    assert cfg.claim_check_confirm is True
    assert saves
    assert any("claim confirm · on" in r.text for r in pane.render().rows)


# --- panel-hub H0: the deck binds the hole's panel-view store -------------------


def _explorer_slot(deck):
    from xlii.panes.explorer import ExplorerPane

    for slot, pane in deck._dock.slots.items():
        if isinstance(pane, ExplorerPane) and str(pane.address).startswith("file://"):
            return slot, pane
    raise AssertionError("no file:// explorer in the deck")


def test_deck_binds_panel_views_beside_the_hole_tape(tmp_path):
    """source: shape"""
    deck, _server, state = _deck(tmp_path)
    deck._ensure_dock()
    store = deck._dock.view_store
    assert store is not None
    assert store.path == (state.project.project_root / ".xlii" / "panel_views.json").resolve()


def test_deck_rebuild_keeps_the_panel_where_it_was(tmp_path):
    """source: shape
    A dock rebuild (a sticky pane joins) discards every pane object; H0 saves
    their views first so the rebuilt explorer reopens in the folder it was in."""
    from xlii.panes import NAVIGATE, Outcome

    deck, _server, state = _deck(tmp_path)
    root = state.project.project_root
    (root / "sub").mkdir()
    (root / "sub" / "x.txt").write_text("x")
    deck._ensure_dock()
    slot, pane = _explorer_slot(deck)
    deck._dock.dispatch(Outcome(NAVIGATE, address=f"file://{root / 'sub'}"), from_slot=slot)
    assert str(pane.address).rstrip("/").endswith("/sub")
    deck._mounted_for = None  # what ensure_pane() does when a new slot joins
    deck._ensure_dock()
    slot2, pane2 = _explorer_slot(deck)
    assert slot2 == slot and pane2 is not pane
    assert str(pane2.address).rstrip("/").endswith("/sub")
    assert (root / ".xlii" / "panel_views.json").exists()


def test_deck_save_views_is_quiet_without_a_dock(tmp_path):
    """source: shape"""
    deck, _server, _state = _deck(tmp_path)
    assert deck.save_views() == 0
