"""Instruments P0 (proposals/instruments.md, 2026-09-27): local programs are a
plugin STYLE — same card, lint, vault and palette, a probe and a local transport
instead of a URL. Doctor's ``instrument_scan`` (and ``xlii doctor
--instruments``) finds what this box can play and which shares it reaches,
saves the ledger, and opening shop puts it in every seat's brief. Nothing is
played in P0."""

from __future__ import annotations

import json
import shutil
import stat
from types import SimpleNamespace

import pytest

import xlii.plugin as plugin_mod
from xlii import instruments as ins
from xlii.plugin_manifest import parse_manifest

GOOD = """---
id: demo-player
name: Demo Player
style: instrument
description: a player
categories: [media]
effect: local-system
trust: subscription
risk: act
probe:
  binary: demo-player
transport:
  kind: ipc-socket
  socket: "${XLII_INSTRUMENT_SOCK}"
actions:
  - id: play
    description: play a path
    risk: act
    send: {command: ["loadfile", "${path}"]}
    params:
      path: {required: true}
  - id: now
    description: what plays
    risk: observe
    send: {command: ["get_property", "media-title"]}
---
body
"""


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


# --- the card --------------------------------------------------------------------------


def test_manifest_exposes_the_instrument_fields():
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    m = parse_manifest(GOOD)
    assert m is not None and m.is_instrument
    assert m.style == "instrument" and m.probe == {"binary": "demo-player"}
    assert m.transport["kind"] == "ipc-socket" and m.risk == "act"
    play = m.get_action("play")
    assert play.send == {"command": ["loadfile", "${path}"]} and play.risk == "act" and play.url == ""
    assert m.get_action("now").risk == "observe"
    # an api card is untouched
    api = parse_manifest(plugin_mod.stock_markdown("coingecko"))
    assert api is not None and not api.is_instrument and api.probe == {} and api.transport == {}


def _lint_one(raw, pid="demo-player"):
    findings = []

    def fake_stock():
        return [(pid, raw)]

    orig_stock, orig_list = plugin_mod.list_stock_plugins, plugin_mod.list_plugins
    plugin_mod.list_stock_plugins, plugin_mod.list_plugins = fake_stock, lambda: []
    try:
        findings = plugin_mod.lint_plugins()
    finally:
        plugin_mod.list_stock_plugins, plugin_mod.list_plugins = orig_stock, orig_list
    return findings[0].problems


def test_lint_accepts_a_good_instrument_and_names_what_a_bad_one_lacks():
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    assert _lint_one(GOOD) == []
    bare = GOOD.replace("probe:\n  binary: demo-player\n", "").replace("risk: act\n", "", 1)
    bare = bare.replace("transport:\n  kind: ipc-socket\n  socket: \"${XLII_INSTRUMENT_SOCK}\"\n", "")
    problems = _lint_one(bare)
    assert any("probe" in p for p in problems)
    assert any("transport.kind" in p for p in problems)
    assert any("risk: observe | act | capture" in p for p in problems)
    with_url = GOOD.replace("    send: {command: [\"loadfile\", \"${path}\"]}\n",
                            "    url: https://example.test/play\n    send: {command: [\"x\"]}\n")
    assert any("has no url" in p for p in _lint_one(with_url))
    argv_missing = GOOD.replace("kind: ipc-socket", "kind: argv")
    assert any("transport argv needs argv" in p for p in _lint_one(argv_missing))


def test_lint_refuses_instrument_fields_on_an_api_card():
    """source: invariant lint refuses instrument fields on an api card"""
    api = plugin_mod.stock_markdown("coingecko")
    assert api
    leaky = api.replace("\nactions:\n", "\nprobe: {binary: curl}\nactions:\n", 1)
    problems = _lint_one(leaky, pid="coingecko")
    assert any("probe is an instrument field" in p for p in problems)


def test_the_stock_pack_lints_clean_and_ships_the_first_instruments():
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    bad = [(f.plugin_id, f.problems) for f in plugin_mod.lint_plugins() if f.problems]
    assert bad == []
    ids = {pid for pid, _m, _man, origin in ins.instrument_cards() if origin == "stock"}
    assert {"mpv", "vlc", "ffmpeg", "gimp", "inkscape", "libreoffice", "obs"} <= ids
    obs = next(man for pid, _m, man, _o in ins.instrument_cards() if pid == "obs")
    assert obs.risk == "capture" and obs.trust == "always-confirm"
    assert obs.get_action("start-recording").risk == "capture"


def test_plugin_call_plays_an_instrument_and_names_a_missing_program():
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)
    P1: an instrument routes to its transport; a card whose launch program
    is not on PATH says so instead of pretending."""
    from xlii.plugin_call import call_plugin_action

    with pytest.raises(RuntimeError, match="not on PATH|no launch line"):
        call_plugin_action("demo-player", GOOD, "play", {"path": "x"})


# --- the probe: never runs anything ---------------------------------------------------


def test_probe_finds_a_binary_on_path_or_a_desktop_entry_and_never_runs_it(tmp_path, monkeypatch):
    """source: invariant probe finds a binary on path or a desktop entry and never runs it"""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "demo-player"
    exe.write_text("#!/bin/sh\necho RAN > " + str(tmp_path / "ran") + "\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(bindir))
    assert ins.probe({"probe": {"binary": "demo-player"}}) == (True, str(exe))
    assert not (tmp_path / "ran").exists()                      # presence, not execution
    assert ins.probe({"probe": {"binary": "nope-not-here"}}) == (False, "")
    apps = tmp_path / "apps"
    apps.mkdir()
    (apps / "org.example.Thing.desktop").write_text("[Desktop Entry]\n")
    monkeypatch.setattr(ins, "desktop_dirs", lambda: [apps])
    assert ins.probe({"probe": {"desktop": "org.example.Thing"}}) == (True, str(apps / "org.example.Thing.desktop"))
    assert ins.probe({"probe": {"desktop": "org.example.Other"}}) == (False, "")
    assert ins.probe({}) == (False, "")


# --- shares -----------------------------------------------------------------------------


MOUNTS = """\
sysfs /sys sysfs rw 0 0
//nas/music /mnt/music cifs rw,vers=3.0 0 0
systemd-1 /mnt/sample_share/Audio autofs rw,relatime 0 0
systemd-1 /proc/sys/fs/binfmt_misc autofs rw 0 0
gvfsd-fuse GVFS fuse.gvfsd-fuse rw 0 0
gdrive: /home/u/gdrive fuse.rclone rw 0 0
nas:/export /srv/nas\\040share nfs4 rw 0 0
//192.0.2.10/Audio /mnt/sample_share/Audio cifs rw,vers=1.0 0 0
"""


def test_network_shares_from_mounts_automounts_gvfs_and_bookmarks(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    gvfs = tmp_path / "gvfs"
    gvfs.mkdir()
    (gvfs / "smb-share:server=nas,share=video").mkdir()
    text = MOUNTS.replace("GVFS", str(gvfs))
    monkeypatch.setattr(ins, "_read_mounts", lambda: text)
    marks = tmp_path / "bookmarks"
    marks.write_text("smb://WORKGROUP;sample_user@192.0.2.10/office/ O: Office\nfile:///home/u/Music Music\nsftp://box/home sftp box\n")
    monkeypatch.setattr(ins, "_bookmark_files", lambda: [marks, tmp_path / "missing"])
    rows = ins.network_shares()
    by = {(r.path, r.source): r for r in rows}
    assert by[("/mnt/music", "mount")].fstype == "cifs" and by[("/mnt/music", "mount")].mounted
    assert by[("/mnt/sample_share/Audio", "automount")].name == "Audio"
    assert ("/proc/sys/fs/binfmt_misc", "automount") not in by       # only under /mnt, /media, /net, /srv
    assert by[(str(gvfs / "smb-share:server=nas,share=video"), "gvfs")].mounted
    assert by[(str(gvfs / "smb-share:server=nas,share=video"), "gvfs")].name == "video on nas"
    # the automount trigger and the cifs mount it spawns share one path: one row
    assert [r.path for r in rows].count("/mnt/sample_share/Audio") == 1
    assert by[("/home/u/gdrive", "mount")].fstype == "fuse.rclone"
    assert by[("/srv/nas share", "mount")].fstype == "nfs4"          # \\040 decoded
    marks_rows = [r for r in rows if r.source == "bookmark"]
    assert [(r.name, r.fstype, r.mounted) for r in marks_rows] == [("O: Office", "smb", False), ("sftp box", "sftp", False)]


# --- the scan, its cache, the ledger ----------------------------------------------------


def test_scan_saves_and_reloads_and_renders(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr(ins, "instrument_cards", lambda: [
        ("demo-player", {"name": "Demo", "probe": {"binary": "demo-player"}, "description": "d"},
         parse_manifest(GOOD), "stock"),
        ("obs", {"name": "OBS", "probe": {"binary": "obs"}, "description": "o"},
         parse_manifest(plugin_mod.stock_markdown("obs")), "stock"),
    ])
    monkeypatch.setattr(ins, "probe", lambda meta: (True, "/usr/bin/demo-player") if meta["probe"]["binary"] == "demo-player" else (False, ""))
    monkeypatch.setattr(ins, "network_shares", lambda: [ins.ShareRow("Audio", "/mnt/sample_share/Audio", "autofs", True, "automount")])
    sc = ins.scan()
    assert [r.id for r in sc.present] == ["demo-player"] and [r.id for r in sc.absent] == ["obs"]
    path = ins.save_scan(sc)
    assert path == cfg_env / "instruments.json" and json.loads(path.read_text())["v"] == 1
    back = ins.load_scan()
    assert back is not None and back.at == sc.at and [r.id for r in back.present] == ["demo-player"]
    assert back.shares[0].source == "automount" and back.shares[0].mounted is True
    text = ins.render_scan(back)
    assert text.startswith("instruments (scanned ") and "1 of 2 present" in text
    assert "demo-player · Demo · ipc-socket · act · /usr/bin/demo-player" in text
    assert "obs · OBS · absent" in text and "Audio · /mnt/sample_share/Audio · mounts on first use" in text
    lines = ins.ledger_lines(back)
    assert lines[0].startswith("instruments (scanned ") and "demo-player (ipc-socket, act)" in lines[0] and "absent: obs" in lines[0]
    assert any(ln.startswith("shares: Audio (/mnt/sample_share/Audio, automount)") for ln in lines)
    # P1 shipped: the door is named, never "not wired" — the DJ obeyed that stale
    # line and refused to play (2026-09-28).
    assert lines[-1].startswith("play: plugin_call <card> <action> on a card subscribed to this desk")
    assert "share_ls" in lines[-1] and "not wired" not in " ".join(lines)
    assert "gimp plays in the owner's window" in lines[-1]
    assert "obs (websocket) is not playable yet" in lines[-1]
    assert ins.ledger_lines(None)[0].startswith("instruments: not scanned")


def test_opening_shop_carries_the_scan_or_says_it_is_missing(cfg_env, monkeypatch):
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    from xlii.opening_shop import opening_shop

    block = opening_shop("stork", SimpleNamespace(gigwork={}))
    assert "instruments: not scanned" in block
    ins.save_scan(ins.Scan(at="2026-09-27T00:00:00Z", instruments=[
        ins.InstrumentRow(id="mpv", name="mpv", present=True, where="/usr/bin/mpv", transport="ipc-socket", risk="act")]))
    block = opening_shop("stork", SimpleNamespace(gigwork={}))
    assert "instruments (scanned 2026-09-27T00:00:00Z): mpv (ipc-socket, act)" in block
    assert "must name one listed under instruments: as present" in block     # stork's procedure
    dj = opening_shop("dj", SimpleNamespace(gigwork={}))
    assert "Your door is plugin_call mpv <action>" in dj and "you have no shell" in dj   # the DJ's procedure
    assert ".xlii/agents/dj/setlist/" in dj                                                # where its setlists live
    assert "not wired" not in dj


def test_doctor_tool_scans_saves_and_is_on_the_doctor_palette(cfg_env, monkeypatch):
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    from xlii.tool_handlers.instruments import t_instrument_scan
    from xlii.tool_schemas import DOCTOR_TOOLS, seat_doctor_tool_schemas

    monkeypatch.setattr(ins, "instrument_cards", lambda: [])
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    res = t_instrument_scan(SimpleNamespace(), {})
    assert not res.is_error and res.content.startswith("instruments (scanned ")
    assert (cfg_env / "instruments.json").exists()
    # node_check joined in proposals/node-install.md N1 (Doctor's read of another machine);
    # node_key_swap in proposals/mojo-knows-its-house.md K8 (the key lane, on the owner's y)
    assert DOCTOR_TOOLS == {"health_check", "instrument_scan", "share_ls", "node_check", "node_key_swap"}
    assert [s["function"]["name"] for s in seat_doctor_tool_schemas()] == [
        "health_check", "instrument_scan", "share_ls", "node_check", "node_key_swap"]


def test_cli_door_prints_the_ledger(cfg_env, monkeypatch, capsys):
    """source: shape"""
    import argparse

    from xlii.cmds.diag import cmd_doctor

    monkeypatch.setattr(ins, "instrument_cards", lambda: [])
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    assert cmd_doctor(argparse.Namespace(instruments=True, online=False, migrate_legacy=False, dry_run=False)) == 0
    out = capsys.readouterr().out
    assert out.startswith("instruments (scanned ") and "saved → " in out


@pytest.mark.skipif(not (shutil.which("gimp") and shutil.which("mpv")), reason="the P0 gate runs on the owner's box")
def test_p0_gate_on_this_box():
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    sc = ins.scan()
    ids = {r.id for r in sc.present}
    assert {"gimp", "inkscape", "mpv", "vlc", "ffmpeg", "libreoffice"} <= ids
    # OBS is a flatpak here: no binary on PATH, but its desktop entry is exported
    # through XDG_DATA_DIRS — the desktop probe is what finds it (2026-09-27).
    obs = next(r for r in sc.instruments if r.id == "obs")
    if obs.present and not shutil.which("obs"):
        assert obs.where.endswith("com.obsproject.Studio.desktop")


# --- P1b: the remote a share implies, proposed ------------------------------------------


def _bookmarked_scan():
    return ins.Scan(at="2026-09-27T00:00:00Z", shares=[
        ins.ShareRow("O: Office", "smb://WORKGROUP;sample_user@192.0.2.10/office/", "smb", False, "bookmark"),
        ins.ShareRow("S: share", "smb://WORKGROUP;sample_user@192.0.2.10/share/", "smb", False, "bookmark"),
        ins.ShareRow("sftp box", "sftp://sample_user_2@box.local:2222/home", "sftp", False, "bookmark"),
        ins.ShareRow("Audio", "/mnt/sample_share/Audio", "autofs", True, "automount"),
        ins.ShareRow("Music", "file:///home/u/Music", "file", False, "bookmark"),
    ])


def test_remote_proposals_one_per_host_with_the_smb_assumption_spelled_out():
    """source: shape"""
    props = ins.remote_proposals(_bookmarked_scan())
    assert [(p.host, p.protocol, p.user) for p in props] == [("192.0.2.10", "ftp", "sample_user"), ("box.local", "sftp", "sample_user_2")]
    assert props[0].line == "/remote add nas-192-0-2-10 --host 192.0.2.10 --protocol ftp --user sample_user"
    assert "ftp assumed" in props[0].why and "--protocol sftp" in props[0].why
    assert props[1].line == "/remote add box-local --host box.local --protocol sftp --user sample_user_2"
    assert ins.remote_proposals(ins.Scan(at="x")) == []


def test_doctor_proposes_remotes_through_the_door_only_when_asked(cfg_env, monkeypatch):
    """source: invariant doctor proposes remotes through the door only when asked"""
    from xlii.tool_handlers.instruments import t_instrument_scan

    monkeypatch.setattr(ins, "instrument_cards", lambda: [])
    monkeypatch.setattr(ins, "network_shares", lambda: _bookmarked_scan().shares)
    doors: list = []
    ctx = SimpleNamespace(emit_door=doors.append)
    res = t_instrument_scan(ctx, {})
    assert doors == [] and "remotes this box implies" not in res.content
    res = t_instrument_scan(ctx, {"propose_remotes": True})
    assert [d["action"] for d in doors] == [
        "propose:/remote add nas-192-0-2-10 --host 192.0.2.10 --protocol ftp --user sample_user",
        "propose:/remote add box-local --host box.local --protocol sftp --user sample_user_2",
    ]
    assert all(d["seat"] == "doctor" for d in doors)
    assert "proposed on the tape — approve or edit it" in res.content
    # no door (a REPL seat run): the line is handed to the owner instead
    res = t_instrument_scan(SimpleNamespace(), {"propose_remotes": True})
    assert "the owner runs this line to add it" in res.content


# --- P1.2: share_ls — one folder under a share the ledger names ---------------------------


def test_nearest_path_hint_names_the_first_missing_component_and_its_neighbours(tmp_path):
    """source: spec proposals/instruments.md P0 (local programs as a plugin style)"""
    (tmp_path / "Music -- A-Z" / "O").mkdir(parents=True)
    (tmp_path / "Music -- Soundtracks").mkdir()
    hint = ins.nearest_path_hint(str(tmp_path / "Muzic -- A-Z" / "O" / "Osbourne, Ozzy"))
    assert hint == f"under {tmp_path} there is no 'Muzic -- A-Z'; closest: 'Music -- A-Z'"
    assert ins.nearest_path_hint(str(tmp_path / "Music -- A-Z" / "O")) == ""
    assert ins.nearest_path_hint(str(tmp_path / "Music -- A-Z" / "Q")).endswith("there is no 'Q'")


def _share_scan(root):
    return ins.Scan(at="2026-09-28T00:00:00Z", shares=[
        ins.ShareRow("Audio", str(root / "Audio"), "autofs", True, "automount"),
        ins.ShareRow("nas", str(root / "nas"), "cifs", True, "mount"),
        ins.ShareRow("O: Office", "smb://WORKGROUP;sample_user@192.0.2.10/office/", "smb", False, "bookmark"),
    ])


def test_share_ls_lists_one_folder_under_a_share_and_refuses_the_rest(tmp_path):
    """source: invariant share ls lists one folder under a share and refuses the rest"""
    audio = tmp_path / "Audio"
    (audio / "Music -- A-Z" / "O" / "Osbourne, Ozzy" / "1980 Blizzard of Ozz").mkdir(parents=True)
    (audio / "Music -- A-Z" / "O" / "Osbourne, Ozzy" / "cover.jpg").write_bytes(b"")
    (audio / ".hidden").mkdir()
    (audio / "treeinfo.wc").write_text("x")
    (tmp_path / "nas").mkdir()
    sc = _share_scan(tmp_path)
    assert ins.share_roots(sc) == [str(audio), str(tmp_path / "nas")]        # bookmarks are not on this box
    text = ins.list_share_folder(str(audio), sc)
    assert text.splitlines() == [f"{audio} — 1 folder, 1 file", "  Music -- A-Z/", "  treeinfo.wc"]
    ozzy = audio / "Music -- A-Z" / "O" / "Osbourne, Ozzy"
    assert ins.list_share_folder(str(ozzy), sc).splitlines() == [f"{ozzy} — 1 folder, 1 file", "  1980 Blizzard of Ozz/", "  cover.jpg"]
    with pytest.raises(LookupError, match="outside the shares Doctor found"):
        ins.list_share_folder(str(tmp_path), sc)
    with pytest.raises(LookupError, match="outside the shares"):
        ins.list_share_folder(str(audio / ".." / ".." / "etc"), sc)             # .. is normalised, not trusted
    with pytest.raises(LookupError, match="no such folder: .*there is no 'Muzic -- A-Z'; closest: 'Music -- A-Z'"):
        ins.list_share_folder(str(audio / "Muzic -- A-Z"), sc)
    with pytest.raises(LookupError, match="no shares in the ledger"):
        ins.list_share_folder(str(audio), ins.Scan(at="x"))
    with pytest.raises(LookupError, match="needs a path"):
        ins.list_share_folder("", sc)
    # the cap: 200 names then a count, folders first
    big = tmp_path / "nas" / "big"
    big.mkdir()
    for i in range(205):
        (big / f"f{i:03d}").write_text("")
    (big / "z-folder").mkdir()
    lines = ins.list_share_folder(str(big), sc).splitlines()
    assert lines[0] == f"{big} — 1 folder, 205 files" and lines[1] == "  z-folder/"
    assert len(lines) == 1 + ins.SHARE_LS_LIMIT + 1 and lines[-1] == "  … and 6 more — name a sub-folder"


def test_share_ls_door_reads_the_saved_ledger_and_rides_the_player_palettes(cfg_env, tmp_path):
    """source: shape"""
    from xlii.tool_handlers.instruments import t_share_ls
    from xlii.tool_schemas import (
        DOCTOR_TOOLS,
        INSTRUMENT_SEAT_TOOLS,
        seat_doctor_tool_schemas,
        seat_plugin_tool_schemas,
        tool_schemas,
    )

    (tmp_path / "Audio" / "Comedy").mkdir(parents=True)
    ins.save_scan(_share_scan(tmp_path))
    res = t_share_ls(SimpleNamespace(), {"path": str(tmp_path / "Audio")})
    assert not res.is_error and res.content.splitlines() == [f"{tmp_path / 'Audio'} — 1 folder, 0 files", "  Comedy/"]
    res = t_share_ls(SimpleNamespace(), {"path": str(tmp_path)})
    assert res.is_error and res.content.startswith("share_ls: ") and "outside the shares" in res.content
    res = t_share_ls(SimpleNamespace(), {})
    assert res.is_error and "needs a path" in res.content
    # palettes: the plugin seat (the DJ) and doctor carry it; the default chat/worker set does not
    assert INSTRUMENT_SEAT_TOOLS == {"share_ls", "propose_play"} and "share_ls" in DOCTOR_TOOLS
    assert [s["function"]["name"] for s in seat_plugin_tool_schemas()] == ["plugin_call", "share_ls", "propose_play", "draft_reply"]
    assert [s["function"]["name"] for s in seat_doctor_tool_schemas()][:3] == ["health_check", "instrument_scan",
                                                                                "share_ls"]
    from xlii import door_tools
    door_tools.register()
    assert "share_ls" not in {s["function"]["name"] for s in tool_schemas()}
    assert "share_ls" in STOCK_DJ_ROLE() and "one folder per call" in STOCK_DJ_ROLE()


def STOCK_DJ_ROLE():
    from xlii.stock_seats import STOCK_SEATS
    return STOCK_SEATS["dj"].role
