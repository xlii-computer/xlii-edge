"""save-delivered (owner, 2026-10-12): a copy somewhere normal.

"i think itd be really nice if these strange to reach files in places like
/tmp/xlii-outbox..... we should have a [download] button, so that it can be
saved somewhere normal and localler that the user chooses. or. can i ask it to
place it somewhere else. cause i wanted to use it in another app."

Pinned here: ``save_copy`` (one kernel function: a place or a folder, a new
file never a replaced one), ``/save`` (bare names resolved like ``/seat look``,
then delivered files, then the seats' areas), ``propose_play line=`` (a seat
proposes ``/save`` and nothing else), the delivery event's lasting source, and
the face's Save (the wire message, and the glass download route).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import save_copy as SC


def make_home(tmp_path, monkeypatch) -> Path:
    """A throwaway home with Downloads and Music (no user-dirs map: the
    ``~/<Name>`` fallback names them)."""
    h = tmp_path / "home"
    for d in ("Downloads", "Music", ".config"):
        (h / d).mkdir(parents=True)
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: h)
    monkeypatch.setattr("xlii.project_paths.xdg_config_home", lambda: h / ".config")
    monkeypatch.setattr(sys, "platform", "linux")
    return h


def make_clip(tmp_path) -> Path:
    """The DJ's cut, in its clips folder on the desk."""
    p = tmp_path / "desk" / ".xlii" / "agents" / "dj" / "clips" / "Pendulum-The-Island-0m00-0m30.mp3"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"ID3 the island")
    return p


@pytest.fixture
def home(tmp_path, monkeypatch):
    return make_home(tmp_path, monkeypatch)


@pytest.fixture
def clip(tmp_path):
    return make_clip(tmp_path)


# ── save_copy ──


def test_a_place_name_resolves_to_the_users_folder(home, clip):
    """source: owner 2026-10-12 "saved somewhere normal and localler that the user chooses" """
    dest = SC.save_copy(clip, "music")
    assert dest == home / "Music" / clip.name and dest.read_bytes() == b"ID3 the island"
    assert SC.save_copy(clip, "my music").name == clip.stem + "-2.mp3"      # the place words /play takes
    assert SC.save_copy(clip).parent == home / "Downloads"                  # no place: Downloads
    assert clip.read_bytes() == b"ID3 the island"                           # the source is never touched


def test_a_folder_path_works_and_a_missing_or_non_folder_is_refused(home, clip, tmp_path):
    """source: invariant save_copy writes only into a folder that already exists, never making one"""
    other = tmp_path / "another-app" / "imports"
    other.mkdir(parents=True)
    assert SC.save_copy(clip, str(other)) == other / clip.name
    assert SC.save_copy(clip, "imports", base=other.parent) == other / (clip.stem + "-2.mp3")   # relative to the desk
    with pytest.raises(SC.SaveRefused, match="no such folder"):
        SC.save_copy(clip, str(tmp_path / "nowhere"))
    assert not (tmp_path / "nowhere").exists()
    with pytest.raises(SC.SaveRefused, match="not a folder"):
        SC.save_copy(clip, str(other / clip.name))
    with pytest.raises(SC.SaveRefused, match="no Videos folder"):
        SC.save_copy(clip, "videos")                                       # a place this box lacks, by name


def test_a_taken_name_gets_2_then_3_and_the_original_is_untouched(home, clip):
    """source: owner 2026-10-11 "it never overwrites the orginal source file. its always a copy ... ever. period." """
    music = home / "Music"
    (music / clip.name).write_bytes(b"the owner's own file")
    first = SC.save_copy(clip, "music")
    second = SC.save_copy(clip, "music")
    assert first.name == "Pendulum-The-Island-0m00-0m30-2.mp3"
    assert second.name == "Pendulum-The-Island-0m00-0m30-3.mp3"
    assert (music / clip.name).read_bytes() == b"the owner's own file"
    assert first.read_bytes() == second.read_bytes() == clip.read_bytes()


def test_a_symlink_at_the_destination_name_is_never_followed_or_replaced(home, clip, tmp_path):
    """source: invariant a copy is created exclusively, so a link at its name is never followed or replaced"""
    music = home / "Music"
    target = tmp_path / "elsewhere.txt"
    target.write_bytes(b"keep me")
    (music / clip.name).symlink_to(target)
    dangling = tmp_path / "never-made.mp3"
    (music / (clip.stem + "-2.mp3")).symlink_to(dangling)
    dest = SC.save_copy(clip, "music")
    assert dest.name == clip.stem + "-3.mp3" and not dest.is_symlink()
    assert target.read_bytes() == b"keep me" and os.readlink(music / clip.name) == str(target)
    assert not dangling.exists()                                           # a dangling link made nothing


def test_the_config_dir_and_a_seats_area_are_refused(home, clip, tmp_path):
    """source: invariant save_copy never writes into xlii's config dir or a seat's area"""
    from xlii.config import global_config_dir
    from xlii.project_paths import agent_home

    cfg = global_config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    with pytest.raises(SC.SaveRefused, match="config dir"):
        SC.save_copy(clip, str(cfg))
    seat = agent_home("dj")
    seat.mkdir(parents=True, exist_ok=True)
    with pytest.raises(SC.SaveRefused, match=r"\.xlii folder|seat's area"):
        SC.save_copy(clip, str(seat))
    with pytest.raises(SC.SaveRefused, match=r"\.xlii folder|seat's area"):
        SC.save_copy(clip, str(clip.parent), project_root=tmp_path / "desk")
    assert sorted(p.name for p in clip.parent.iterdir()) == [clip.name]


def test_a_source_that_is_not_a_regular_file_is_refused(home, tmp_path):
    """source: invariant save_copy copies a regular file and nothing else"""
    folder = tmp_path / "a-folder"
    folder.mkdir()
    with pytest.raises(SC.SaveRefused, match="not a regular file"):
        SC.save_copy(folder, "music")
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(SC.SaveRefused, match="not a regular file"):
        SC.save_copy(fifo, "music")
    with pytest.raises(SC.SaveRefused, match="no such file"):
        SC.save_copy(tmp_path / "gone.mp3", "music")
    assert list((home / "Music").iterdir()) == []


def test_mode_and_times_travel_with_the_bytes(home, clip):
    """source: shape"""
    os.chmod(clip, 0o640)
    os.utime(clip, (1_700_000_000, 1_700_000_000))
    dest = SC.save_copy(clip, "music")
    assert (dest.stat().st_mode & 0o777) == 0o640 and int(dest.stat().st_mtime) == 1_700_000_000


def test_a_copy_never_carries_exec_bits(home, clip):
    """source: invariant a saved copy is never executable, whatever the source's mode"""
    os.chmod(clip, 0o755)
    dest = SC.save_copy(clip, "music")
    assert (dest.stat().st_mode & 0o777) == 0o644


def test_a_symlinked_source_is_refused(home, clip, tmp_path):
    """source: invariant save_copy opens its source without following a link"""
    link = tmp_path / "desk" / "looks-like-a-clip.mp3"
    link.symlink_to(clip)
    with pytest.raises(SC.SaveRefused, match="a link, not a file"):
        SC.save_copy(link, "music")
    assert list((home / "Music").iterdir()) == []


@pytest.mark.parametrize("where, why", [
    ("~", "your home folder itself"),
    ("~/.ssh", "~/.ssh is a hidden folder"),
    ("~/.config/xlii-other", "~/.config is a hidden folder"),
    ("~/.local/bin", "~/.local/bin holds programs you run"),
    ("~/.config/autostart", "~/.config/autostart runs at login"),
    ("~/.xlii/scratch", "a .xlii folder is xlii's own"),
    ("DESK/.xlii", "a .xlii folder is xlii's own"),
    ("DESK/.xlii/plans", "a .xlii folder is xlii's own"),
])
def test_a_dangerous_destination_is_refused_by_name(home, clip, tmp_path, monkeypatch, where, why):
    """source: invariant save_copy never writes into home itself, a hidden folder under home, a program or login folder, or any .xlii folder"""
    monkeypatch.setenv("HOME", str(home))
    target = Path(os.path.expanduser(where.replace("DESK", str(tmp_path / "desk"))))
    target.mkdir(parents=True, exist_ok=True)
    with pytest.raises(SC.SaveRefused, match=why.replace(".", r"\.")):
        SC.save_copy(clip, str(target), project_root=tmp_path / "desk")
    assert clip.name not in {p.name for p in target.iterdir()}


def test_ordinary_folders_and_the_project_are_allowed(home, clip, tmp_path):
    """source: invariant the places, the project root and its subfolders, and any ordinary folder the owner names take a copy"""
    desk = tmp_path / "desk"
    (desk / "assets" / "audio").mkdir(parents=True)
    (home / "Mixes").mkdir()
    for where in (str(desk), str(desk / "assets" / "audio"), str(home / "Mixes"), "music"):
        assert SC.save_copy(clip, where, project_root=desk).is_file(), where


def test_a_compound_suffix_stays_whole_when_a_name_is_taken(home, tmp_path):
    """source: shape"""
    src = tmp_path / "archive.tar.gz"
    src.write_bytes(b"gz")
    dot = tmp_path / ".bashrc"
    dot.write_bytes(b"rc")
    assert [SC.save_copy(src, "music").name for _ in range(2)] == ["archive.tar.gz", "archive-2.tar.gz"]
    assert [SC.save_copy(dot, "music").name for _ in range(2)] == [".bashrc", ".bashrc-2"]


# ── /save ──


def _state(tmp_path, outbox=None):
    desk = tmp_path / "desk"
    desk.mkdir(exist_ok=True)
    return SimpleNamespace(
        shell_cwd=desk,
        project=SimpleNamespace(project_root=desk, xli_dir=desk / ".xlii"),
        agent=SimpleNamespace(session=SimpleNamespace(outbox_dir=outbox)),
    )


def _deliver(outbox: Path, name: str, data: bytes, source: "Path | None" = None) -> Path:
    """Queue *data* as *name* in a LOCAL outbox (its records folder made, as
    grant_local_outbox makes it), record *source*, and deliver it."""
    from xlii.outbox import RECORDS, move_delivered, note_source

    (outbox / RECORDS).mkdir(parents=True, exist_ok=True)
    q = outbox / name
    q.write_bytes(data)
    if source is not None:
        note_source(q, source)
    return move_delivered(outbox, q)


def test_save_finds_a_bare_name_in_this_sittings_delivered_files(home, tmp_path):
    """source: owner 2026-10-12 "can i ask it to place it somewhere else. cause i wanted to use it in another app" """
    from xlii.repl_cmds.save import save_line

    outbox = tmp_path / "xlii-outbox-x"
    _deliver(outbox, "render.png", b"PNG made")
    ok, text = save_line("/save render.png", _state(tmp_path, outbox))
    assert ok and text == "saved · ~/Downloads/render.png"
    assert (home / "Downloads" / "render.png").read_bytes() == b"PNG made"


def test_save_copies_the_delivered_bytes_not_the_source_as_it_is_now(home, tmp_path, clip):
    """source: invariant what Save copies is the bytes that were delivered, never the source's current bytes"""
    from xlii.repl_cmds.save import save_line

    outbox = tmp_path / "xlii-outbox-y"
    _deliver(outbox, clip.name, b"outbox copy", source=clip)
    st = _state(tmp_path, outbox)
    clip.write_bytes(b"REWRITTEN after the owner heard it")
    ok, text = save_line(f"/save {clip.name} music", st)
    assert ok and text == f"saved · ~/Music/{clip.name} (the delivered copy)"   # dj's clip shares the name
    assert (home / "Music" / clip.name).read_bytes() == b"outbox copy"


def test_delivered_files_come_first_and_the_answer_says_so(home, tmp_path, clip):
    """source: invariant a bare name means this sitting's delivered file before a same-named file elsewhere"""
    from xlii.repl_cmds.save import save_line

    outbox = tmp_path / "xlii-outbox-z"
    _deliver(outbox, "take.mp3", b"the delivered take")
    (tmp_path / "desk" / "take.mp3").write_bytes(b"PLANTED in the desk root")
    st = _state(tmp_path, outbox)
    assert save_line("/save take.mp3 music", st) == (True, "saved · ~/Music/take.mp3 (the delivered copy)")
    assert (home / "Music" / "take.mp3").read_bytes() == b"the delivered take"
    _deliver(outbox, "only.mp3", b"alone")
    assert save_line("/save only.mp3 music", st) == (True, "saved · ~/Music/only.mp3")   # nothing shadowed: no note


def test_a_planted_record_beside_a_named_file_is_never_read(home, tmp_path):
    """source: invariant a path the owner or a seat names is that file and nothing else"""
    from xlii.repl_cmds.save import save_line

    secret = tmp_path / "fake-ssh" / "id_rsa"
    secret.parent.mkdir()
    secret.write_bytes(b"-----BEGIN KEY-----")
    out = tmp_path / "desk" / "renders"
    out.mkdir(parents=True)
    pic = out / "chart.png"
    pic.write_bytes(b"PNG the chart")
    for folder in (".sources", ".xlii-sources"):
        (out / folder).mkdir()
        (out / folder / "chart.png").write_text(str(secret))
    ok, text = save_line(f"/save {pic} music", _state(tmp_path))
    assert ok and text == "saved · ~/Music/chart.png"
    assert [p.read_bytes() for p in (home / "Music").iterdir()] == [b"PNG the chart"]


def test_save_finds_a_seats_clip_by_name_and_by_its_gallery_key(home, tmp_path, clip):
    """source: owner 2026-10-11 "i want the collapsed to one spot feel" """
    from xlii.repl_cmds.save import save_line

    st = _state(tmp_path)
    assert save_line(f"/save {clip.name} music", st) == (True, f"saved · ~/Music/{clip.name}")
    assert save_line(f"/save dj/clips/{clip.name} music", st)[0]
    assert save_line(f"/save clips/{clip.name}", st) == (True, f"saved · ~/Downloads/{clip.name}")
    twin = tmp_path / "desk" / ".xlii" / "agents" / "iris" / clip.name
    twin.parent.mkdir(parents=True)
    twin.write_bytes(b"other")
    ok, text = save_line(f"/save {clip.name}", st)
    assert not ok and "names 2 files" in text and "dj · clips/" in text and "iris · " in text


def test_save_reads_an_unquoted_name_with_spaces_then_a_place(home, tmp_path):
    """source: shape"""
    from xlii.repl_cmds.save import save_line

    st = _state(tmp_path)
    (tmp_path / "desk" / "Pendulum - The Island.mp3").write_bytes(b"x")
    assert save_line("/save Pendulum - The Island.mp3 music", st) == (True, "saved · ~/Music/Pendulum - The Island.mp3")
    assert save_line("/save 'Pendulum - The Island.mp3'", st) == (True, "saved · ~/Downloads/Pendulum - The Island.mp3")
    (tmp_path / "desk" / "my clip.mp3").write_bytes(b"y")
    assert save_line("/save my clip.mp3", st) == (True, "saved · ~/Downloads/my clip.mp3")   # 'clip.mp3' is no place
    ok, text = save_line("/save nothing-here.mp3", st)
    assert not ok and text.startswith("save: no such file: nothing-here.mp3 (looked in")


def test_save_is_a_command_on_both_sides_and_talk_may_run_it(home, tmp_path):
    """source: invariant a /save line a seat proposed is approved from the talk tape"""
    from xlii.commands import dispatch_repl_command, find_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    assert find_repl_command("/save x", "code") and find_repl_command("/save x", "chat")
    (tmp_path / "desk").mkdir()
    (tmp_path / "desk" / "a.txt").write_text("a")
    printed: list = []
    st = _state(tmp_path)
    ctx = {"console": SimpleNamespace(print=lambda *a, **k: printed.append(a[0])), "state": st,
           "command_scope": "chat", "persona": object()}
    assert dispatch_repl_command("/save a.txt", ctx) is True
    assert printed == ["saved · ~/Downloads/a.txt"]


# ── seats propose it ──


def _propose(args):
    from xlii.tool_handlers.instruments import t_propose_play

    rows: list = []
    ctx = SimpleNamespace(emit_door=rows.append, seat_name="dj")
    return t_propose_play(ctx, args), rows


def test_propose_play_puts_a_save_line_on_the_tape_and_copies_nothing(home, clip):
    """source: owner 2026-10-12 "can i ask it to place it somewhere else" """
    res, rows = _propose({"line": f"/save {clip} music", "why": "for the other app"})
    assert not res.is_error and rows == [{"action": f"propose:/save {clip} music", "seat": "dj", "name": "save"}]
    assert f"/save {clip} music" in res.content and "why: for the other app" in res.content
    res, rows = _propose({"line": "/save 'Pendulum - The Island.mp3' ~/Mixes"})
    assert rows[0]["action"] == "propose:/save 'Pendulum - The Island.mp3' '~/Mixes'"   # re-quoted: what runs is what shows
    assert list((home / "Music").iterdir()) == [] and list((home / "Downloads").iterdir()) == []


@pytest.mark.parametrize("raw", [
    "/save 'clip\u2028.mp3' music",       # line separator (Zl)
    "/save 'clip\u2029.mp3' music",       # paragraph separator (Zp)
    "/save 'clip\u0085.mp3' music",       # next line, a C1 control (Cc)
    "/save 'clip\u202e3pm.txt' music",    # right-to-left override (Cf)
    "/save clip.mp3 mu\u200bsic",          # zero-width space (Cf)
    "/save clip.mp3 music\u2028",          # trailing, where strip() would hide it
    "/save " + "a" * 5000 + " music",      # over the 4096 cap
])
def test_propose_play_refuses_hidden_characters_and_overlong_lines(home, raw):
    """source: invariant the /save line the owner approves is plain visible text of bounded length"""
    res, rows = _propose({"line": raw})
    assert res.is_error and rows == []


def test_propose_play_refuses_every_other_line(home):
    """source: invariant propose_play's line proposes /save and nothing else"""
    for bad in ("/play gimp open path=a.png", "/shell rm -rf ~", "/yolo", "save a.mp3",
                "/save a.mp3\n/yolo", "/save", "/save a b c", "/save 'unclosed"):
        res, rows = _propose({"line": bad})
        assert res.is_error and rows == [], bad
    res, rows = _propose({"line": "/save a.mp3", "instrument": "gimp", "steps": [{"action": "open"}]})
    assert res.is_error and "not both" in res.content and rows == []


def test_no_seat_tool_copies_a_file_out(home, tmp_path, clip, monkeypatch):
    """source: invariant save is the owner's action; a seat only proposes the line
    Behavioral on the file tools a seat holds (write_file under its guard,
    send_file, propose_play line=) with save_copy tripwired, plus identity:
    no handler a palette can carry is one of the owner's save entry points."""
    from xlii import door_tools
    from xlii.project_paths import agent_home
    from xlii.repl_cmds import save as save_cmd
    from xlii.serve_face.focus_mixin import FaceFocusMixin
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers import t_send_file
    from xlii.tool_handlers.files import t_write_file
    from xlii.tool_schemas import _PROJECT_TOOLS, REGISTRY

    owner_doors = {SC.save_copy, save_cmd.save_line, save_cmd._save_handler,
                   FaceFocusMixin.handle_save_file}
    door_tools.register()
    handlers = set(REGISTRY.values()) | {t.handler for t in _PROJECT_TOOLS.values()}
    assert not handlers & owner_doors

    fired: list = []
    monkeypatch.setattr(SC, "save_copy", lambda *a, **k: fired.append(a))
    desk = agent_home("scribe") / "desk"
    desk.mkdir(parents=True, exist_ok=True)
    (desk / "notes.mp3").write_bytes(b"notes")
    outbox = tmp_path / "outbox"
    ctx = ToolContext(project=SimpleNamespace(project_root=desk, xli_dir=desk / ".xlii"),
                      clients=SimpleNamespace(), cfg=SimpleNamespace(), outbox_dir=outbox,
                      write_allow=[str(desk)], write_deny=(str((desk / ".xlii").resolve()),))
    ctx.seat_guard = True
    ctx.seat_name = "scribe"
    with pytest.raises(ValueError, match="escapes project root"):                  # the dispatcher's error row
        t_write_file(ctx, {"path": str(home / "Music" / "notes.mp3"), "content": "x"})
    assert not t_send_file(ctx, {"path": "notes.mp3"}).is_error
    res, rows = _propose({"line": f"/save {desk / 'notes.mp3'} music"})
    assert not res.is_error and len(rows) == 1
    assert fired == [] and list((home / "Music").iterdir()) == [] and list((home / "Downloads").iterdir()) == []
    assert [p.name for p in outbox.iterdir()] == ["notes.mp3"]                     # the outbox, and nowhere else


def test_dj_and_iris_charters_name_the_save_proposal():
    """source: owner 2026-10-12 "can i ask it to place it somewhere else" """
    from xlii.stock_seats import STOCK_SEATS

    for seat in ("dj", "iris"):
        role = STOCK_SEATS[seat].role
        assert "propose_play line='/save" in role and "never copy it yourself" in role, seat

