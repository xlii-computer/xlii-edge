"""Mojo-keeper Phase C — bearings block: body · surface · desk · reach · delta."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from xlii.bearings import (
    LAST_TURN_FILENAME,
    bearings_block,
    compute,
    read_last_turn_sidecar,
    render,
    stamp_last_turn,
    write_last_turn_sidecar,
)
from xlii.fabric import last_sync_stamp, stamp_pull


def _cfg(*, node="", throne=False, **extra):
    return SimpleNamespace(
        jobs={"node": node} if node else {},
        node_name=node,
        management_api_key="k" if throne else "",
        **extra,
    )


def _state(*, project=None, hire=None, scratch=False, no_sync=False, cfg=None):
    return SimpleNamespace(
        project=project,
        hire=hire,
        scratch=scratch,
        no_sync=no_sync,
        journal_mute=False,
        cfg=cfg or _cfg(),
        agent=None,
        journal=None,
    )


def _folder_desk(name="xlii-lab", root="/home/b/xlii-lab"):
    return SimpleNamespace(name=name, project_root=root, xli_dir=None)


def _home_desk():
    return SimpleNamespace(name="scratch/home", project_root=None, xli_dir=None)


def _persona(tmp_path: Path):
    turns = tmp_path / "turns"
    turns.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(turns_dir=turns, project_root=tmp_path, name="mojo")


def test_same_body_surface_desk_twice_has_no_changed(tmp_path):
    """source: spec proposals/mojo-keeper.md Phase C (the bearings block: body, surface, desk, reach, delta)"""
    persona = _persona(tmp_path)
    cfg = _cfg(node="throne", throne=True)
    desk = _folder_desk()
    state = _state(project=desk, hire="write", cfg=cfg)
    write_last_turn_sidecar(
        persona.turns_dir, body="throne", surface="desk face", desk="xlii-lab",
    )
    text = render(compute(
        state, surface="desk face", cfg=cfg, persona_project=persona,
    ))
    assert "[bearings]" in text and "[/bearings]" in text
    assert "CHANGED" not in text
    assert "body: throne (this is the throne)" in text
    assert "surface: desk face" in text
    assert "desk: xlii-lab" in text


def test_sidecar_delta_emits_changed_body_surface_desk(tmp_path):
    """source: spec proposals/mojo-keeper.md Phase C (the bearings block: body, surface, desk, reach, delta)"""
    persona = _persona(tmp_path)
    write_last_turn_sidecar(
        persona.turns_dir, body="throne", surface="desk face", desk="xlii-lab",
    )
    cfg = _cfg(node="vm-1", throne=False)
    state = _state(project=_home_desk(), hire="read", cfg=cfg)
    text = render(compute(
        state, surface="phone glass", cfg=cfg, persona_project=persona,
    ))
    assert "CHANGED since last turn: body, surface, desk" in text
    assert "body: vm-1 (a node, not the throne)" in text
    assert "surface: phone glass" in text
    assert "desk: none (Home / scratch)" in text
    assert "last turn:" in text
    assert "body throne" in text
    assert "surface desk face" in text
    assert "desk xlii-lab" in text
    assert "confirm: desk modal" in text


def test_no_sidecar_last_turn_none_recorded_no_changed(tmp_path):
    """source: shape"""
    persona = _persona(tmp_path)
    cfg = _cfg(node="throne", throne=True)
    state = _state(project=_folder_desk(), hire="write", cfg=cfg)
    text = render(compute(
        state, surface="repl", cfg=cfg, persona_project=persona,
    ))
    assert "last turn: none recorded" in text
    assert "CHANGED" not in text


def test_a_node_never_says_the_throne_is_unreachable(tmp_path, monkeypatch):
    """source: live the box 2026-12-07 — cloudbox told the owner "Throne unreachable right now" and "I can't see its desk from here" a minute before the throne pulled that turn; a node never pulls, so its own pull stamp is always empty"""
    persona = _persona(tmp_path)
    (persona.turns_dir / "20261208T034135Z-0163.md").write_text("# turn\n")
    cfg = _cfg(node="limb", throne=False)
    state = _state(project=_home_desk(), hire="read", cfg=cfg)

    def reach():
        text = render(compute(state, surface="repl", cfg=cfg, persona_project=persona))
        return next(ln for ln in text.splitlines() if ln.startswith("reach:"))

    monkeypatch.setattr("xlii.fabric.last_sync_stamp", lambda path=None: None)
    line = reach()
    assert "unreachable" not in line and "last pull" not in line and "not yet home" not in line
    assert line.startswith("reach: the throne reads this node from its side (turns, ledger, brain test)")
    assert "this node never calls the throne" in line and "not a fault" in line
    # a node that pulls a roster of its own: that stamp is about its nodes, not about the throne
    monkeypatch.setattr("xlii.fabric.last_sync_stamp", lambda path=None: 1000.0)
    assert reach() == line


def test_the_box_is_a_node_by_its_daemon_file_alone(tmp_path, monkeypatch):
    """source: live the box 2026-12-08 — cloudbox's config.json holds no node name; `node_name = "cloudbox"` and `[house] throne` are in its daemon.toml, and the first fix told it "no throne is recorded on this machine" in the preflight"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    persona = _persona(tmp_path)
    cfg = _cfg(throne=False)                                   # config.json names nothing

    def reach():
        text = render(compute(_state(project=_home_desk(), hire="read", cfg=cfg),
                              surface="xmpp door", cfg=cfg, persona_project=persona))
        return next(ln for ln in text.splitlines() if ln.startswith("reach:"))

    toml = tmp_path / "config" / "daemon.toml"
    toml.write_text('[daemon]\njid = "daemon@home.example"\nnode_name = "cloudbox"\n\n[house]\nthrone = "throne@home.example"\n')
    assert reach().startswith("reach: the throne reads this node from its side")
    toml.write_text('[daemon]\njid = "daemon@home.example"\n\n[house]\nthrone = "throne@home.example"\n')
    assert reach().startswith("reach: the throne reads this node from its side")      # a recorded throne is enough
    toml.write_text('[daemon]\njid = "daemon@home.example"\n')
    assert reach() == "reach: n/a (this machine has no node name and its daemon records no throne)"
    toml.write_text("not toml [")
    assert reach() == "reach: n/a (this machine has no node name and its daemon records no throne)"


BOX_TOML = '[daemon]\njid = "daemon@home.example"\nnode_name = "cloudbox"\n\n[house]\nthrone = "throne@home.example"\n'


def test_a_machine_named_in_its_daemon_file_goes_by_that_name(tmp_path, monkeypatch):
    """source: owner 2026-12-07 "fix the box calling itself limb" (cloudbox is named in daemon.toml only; its bearings said "body: limb", Mojo there said "This body: limb", and the map said it posts jobs as "limb")"""
    from xlii import house_map as H
    from xlii.farm import job_node_name
    from xlii.persona import limb_addendum

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    (cfg_dir / "daemon.toml").write_text(BOX_TOML)
    persona = _persona(tmp_path)
    cfg = SimpleNamespace(jobs={}, management_api_key="", fabric_nodes={}, ftp_connections={})   # the box's config.json names nothing
    text = render(compute(_state(project=_home_desk(), hire="read", cfg=cfg),
                          surface="xmpp door", cfg=cfg, persona_project=persona))
    assert "body: cloudbox (a node, not the throne)" in text and "limb" not in text
    said = limb_addendum(cfg)                                   # the [BODY] line names it too, in the same words
    assert said.startswith("[BODY] You are speaking from the node `cloudbox`.")
    assert "this machine is a node of it, not a second mind and not a second throne" in said
    assert "limb" not in said and "larynx" not in said
    assert job_node_name(cfg) == "cloudbox"                      # and a turn's ticket is posted under it
    monkeypatch.setattr(H, "_hostname", lambda: "ip-172-31-43-140")
    monkeypatch.setattr(H, "_config", lambda: cfg)
    H._CACHE.clear()
    try:
        assert ('this machine: ip-172-31-43-140 — a node, not the throne (it posts jobs as "cloudbox")'
                in H.nodes_line(H.build()))
    finally:
        H._CACHE.clear()


def test_the_config_files_own_name_wins_and_no_name_is_still_no_name(tmp_path, monkeypatch):
    """source: invariant one machine has one name: jobs.node in config.json first, then the caller's (the daemon's own), then daemon.toml; a machine named nowhere is not given one, and no machine is called a limb"""
    from xlii.farm import job_node_name
    from xlii.persona import limb_addendum

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    named = SimpleNamespace(jobs={"node": "laptop"}, management_api_key="")
    bare = SimpleNamespace(jobs={}, management_api_key="")
    assert job_node_name(bare) == "node" and limb_addendum(bare) == ""          # no daemon.toml at all
    (cfg_dir / "daemon.toml").write_text(BOX_TOML)
    assert job_node_name(named) == "laptop" and "`laptop`" in limb_addendum(named)
    assert job_node_name(bare, "shop-a") == "shop-a"                             # the daemon's own name, passed in
    (cfg_dir / "daemon.toml").write_text('[daemon]\njid = "daemon@home.example"\n')
    assert job_node_name(bare) == "node" and limb_addendum(bare) == ""
    persona = _persona(tmp_path)
    text = render(compute(_state(project=_home_desk(), hire="read", cfg=bare),
                          surface="repl", cfg=bare, persona_project=persona))
    assert "body: this machine (it has no node name and its daemon records no throne)" in text
    assert "limb" not in text
    (cfg_dir / "daemon.toml").write_text('[daemon]\njid = "daemon@home.example"\n\n[house]\nthrone = "throne@home.example"\n')
    text = render(compute(_state(project=_home_desk(), hire="read", cfg=bare),
                          surface="repl", cfg=bare, persona_project=persona))
    assert "body: a node with no name of its own, not the throne" in text


def test_the_throne_is_told_it_is_the_throne_not_a_node(tmp_path, monkeypatch):
    """source: live the desk 2026-12-07 — the throne's own one-off turns were told "You are speaking from fabric node `throne` … this is a limb of one body" (jobs.node is `throne` there); owner the same day: "fix the role word too" (the throne is told it is the throne)"""
    from xlii.persona import limb_addendum

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "config"))
    said = limb_addendum(SimpleNamespace(jobs={"node": "throne", "gig": "kimi"}, management_api_key="mgmt"))
    assert said.startswith("[BODY] You are speaking from the throne, named `throne`.")
    assert "This machine's chat backend is `kimi`." in said
    assert "limb" not in said and "larynx" not in said and "this machine is a node" not in said


def test_a_machine_with_no_node_name_is_told_of_no_throne(tmp_path, monkeypatch):
    """source: invariant an install that was never named is not a limb of anything (persona.limb_addendum: "do not invent a body"), so its reach line names no throne to reach"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "config"))
    persona = _persona(tmp_path)
    cfg = _cfg(throne=False)
    text = render(compute(_state(project=_home_desk(), hire="read", cfg=cfg),
                          surface="repl", cfg=cfg, persona_project=persona))
    assert "reach: n/a (this machine has no node name and its daemon records no throne)" in text
    throne = _cfg(node="throne", throne=True)
    text = render(compute(_state(project=_home_desk(), hire="read", cfg=throne),
                          surface="repl", cfg=throne, persona_project=persona))
    assert "reach: n/a (I am the throne)" in text


def test_home_desk_hire_read_only_folder_desk_write(tmp_path):
    """source: invariant home desk hire read only folder desk write"""
    persona = _persona(tmp_path)
    cfg = _cfg(throne=True)
    home = render(compute(
        _state(project=_home_desk(), hire="read", cfg=cfg),
        surface="repl", cfg=cfg, persona_project=persona,
    ))
    assert "hire: read only (no desk)" in home
    folder = render(compute(
        _state(project=_folder_desk(), hire="write", cfg=cfg),
        surface="repl", cfg=cfg, persona_project=persona,
    ))
    assert "hire: read+write on this desk" in folder


def test_source_raise_that_line_reads_unknown(tmp_path, monkeypatch):
    """source: shape"""
    def boom(*a, **k):
        raise RuntimeError("nope")

    monkeypatch.setattr("xlii.bearings._node_name", boom)
    persona = _persona(tmp_path)
    cfg = _cfg(node="vm-1", throne=False)
    text = render(compute(
        _state(project=_folder_desk(), hire="write", cfg=cfg),
        surface="repl", cfg=cfg, persona_project=persona,
    ))
    assert "reach: unknown" in text
    assert "[bearings]" in text and "[/bearings]" in text
    assert "desk: xlii-lab" in text  # other lines still render


def test_stamp_last_turn_writes_sidecar_fields(tmp_path):
    """source: shape"""
    persona = _persona(tmp_path)
    cfg = _cfg(node="throne", throne=True)
    stamp_last_turn(
        persona.turns_dir, cfg=cfg, surface="desk face", desk=_folder_desk(),
    )
    data = read_last_turn_sidecar(persona.turns_dir)
    assert data is not None
    assert data["body"] == "throne"
    assert data["surface"] == "desk face"
    assert data["desk"] == "xlii-lab"
    assert "at" in data
    assert (Path(persona.turns_dir) / LAST_TURN_FILENAME).is_file()


def test_last_sync_stamp_none_then_epoch(tmp_path):
    """source: shape"""
    stamp = tmp_path / "fabric-last-pull.json"
    assert last_sync_stamp(stamp) is None
    stamp_pull(now=1000.0, path=stamp)
    assert last_sync_stamp(stamp) == 1000.0


def test_bearings_block_never_raises_on_empty_state():
    """source: invariant bearings block never raises on empty state"""
    text = bearings_block(SimpleNamespace(), surface="repl", cfg=None, persona_project=None)
    assert text.startswith("[bearings]")
    assert "[/bearings]" in text


def test_build_mojo_ambient_prepends_bearings_before_desk_banner():
    """source: spec proposals/mojo-keeper.md Phase C (the bearings block: body, surface, desk, reach, delta)"""
    from xlii.repl_cmds.mojo import build_mojo_ambient

    state = SimpleNamespace(
        project=_folder_desk(), journal=None, workbench=None,
        cfg=_cfg(throne=True), agent=None, scratch=False, no_sync=False,
        hire="write",
    )
    out = build_mojo_ambient(state, "hello", surface="desk face")
    assert "[bearings]" in out
    assert "current desk: xlii-lab" in out
    assert out.find("[bearings]") < out.find("current desk")
