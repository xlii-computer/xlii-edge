"""One-approval whole-pass background scan for the collection library (speak-easy #49):
detached, niced, sliced, owner-approved per pass, resumable across stop/reboot/offline
share, status reporting without holding a seat turn, and clean SIGTERM stop."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import library as lib
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import library as card
from xlii.plugin import Plugin


@pytest.fixture
def isolated_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    return cfg


def _make_tree(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def test_scan_start_and_scan_stop_require_owner_approval_while_status_is_observe(
    tmp_path: Path, isolated_cfg: Path
):
    """source: owner 2026-12-15 speak-easy #49 ('yes': one start on one owner approval covers one whole pass of one collection; dj cannot start or stop it by itself, while scan-status is observe-only)"""
    from xlii import instrument_run as ir
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers.plugins import t_plugin_call

    desk = tmp_path / "desk"
    desk.mkdir()
    col_root = tmp_path / "music"
    _make_tree(col_root, {"A/Artist/Album/01 Song.mp3": b"x"})
    lib.add_collection("music", col_root, on_air=True)

    manifest = Plugin(id="library").manifest()
    for gated in ("add", "scan", "scan-start", "scan-stop"):
        assert manifest.needs_plan(manifest.get_action(gated)) is True, gated
    assert manifest.needs_plan(manifest.get_action("scan-status")) is False

    dj_ctx = ToolContext(
        console=None,
        project=SimpleNamespace(project_root=str(desk), root=str(desk), name="desk"),
        cfg=None,
        clients=None,
        subscribed_plugins=["library"],
        seat_name="dj",
    )
    # At t_plugin_call as dj: scan-start and scan-stop are refused (must propose_play); scan-status works
    res_start = t_plugin_call(dj_ctx, {"plugin": "library", "action": "scan-start", "params": {"collection": "music"}})
    assert res_start.is_error is True and "propose_play" in res_start.content
    res_stop = t_plugin_call(dj_ctx, {"plugin": "library", "action": "scan-stop", "params": {}})
    assert res_stop.is_error is True and "propose_play" in res_stop.content
    res_status = t_plugin_call(dj_ctx, {"plugin": "library", "action": "scan-status", "params": {}})
    assert res_status.is_error is False and "no background scan pass has run yet" in res_status.content

    # At run_instrument_action without owner_approved: refused as the owner's line
    for action, params in (("scan-start", {"collection": "music"}), ("scan-stop", {})):
        rc, _o, err = ir.run_instrument_action(
            manifest, manifest.get_action(action), params,
            desk=str(desk), seat="dj", owner_approved=False, timeout=30,
        )
        assert rc != 0 and "the owner's line" in err

    # One approval covers ONE collection: empty collection name is refused
    with pytest.raises(Refusal, match="collection is required"):
        card.v_scan_start(SimpleNamespace(collection="", mode="both", slice_s="60", allow_prune=""))


def test_whole_pass_runs_across_multiple_slices_and_reports_progress_until_done(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec speak-easy #49 (dispatch 2026-12-15 19:34 CST: one pass goes on in slices until the walk and every pending tag read finish, updating progress and saying plainly when finished)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/{i:02d} Song.mp3": b"data" for i in range(10)})
    lib.add_collection("music", col_root, on_air=True)

    seen_calls: list[str] = []

    def _reader(path: Path) -> lib.AudioTags:
        seen_calls.append(path.name)
        if path.name == "04 Song.mp3":
            raise ValueError("corrupt frame")
        return lib.AudioTags(artist="Artist", album="Album", title=path.stem, genre="Rock", year=1999, reader="mutagen")

    # Force 4 slices (3 + 3 + 3 + 1) inside one pass
    st = lib.run_scan_pass(
        "music",
        mode="both",
        slice_s=60.0,
        slice_limit=3,
        batch_size=2,
        reader=_reader,
        lower_priority=False,
    )
    assert st["state"] == "done" and st["phase"] == "done"
    assert st["slices_done"] == 4
    assert (st["files_seen"], st["present"], st["read"], st["tagged"], st["pending"], st["failed"]) == (
        10, 10, 10, 9, 0, 1
    )
    assert st["started_at"] and st["finished_at"] and st["finished_at"] >= st["started_at"]
    assert len(seen_calls) == 10
    assert (lib.scan_state_path().stat().st_mode & 0o777) == 0o600

    # Status reports finished plainly with all required counters
    status_out = card.v_scan_status(SimpleNamespace())
    assert "scan pass finished for music" in status_out
    assert "files seen: 10" in status_out
    assert "read this pass: 10" in status_out
    assert "pending: 0" in status_out
    assert "failed: 1" in status_out
    assert "slices: 4" in status_out

    # Both locks released cleanly after the pass exits
    assert lib.scan_busy_reason() == ""
    assert len(lib.find_items(genre="Rock")) == 9
    assert [h["extract_state"] for h in lib.find_items(query="04 Song")] == ["error"]


def test_scan_pass_resumes_cleanly_after_stop_offline_share_and_reboot(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec speak-easy #49 (dispatch 2026-12-15 19:34 CST: resumable after a stop, a reboot, or the share going away, leaving the catalog whole with nothing lost and nothing marked missing)"""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Band/Album/{i:02d} Track.mp3": b"x" for i in range(8)})
    lib.add_collection("music", col_root, on_air=True)

    # 1. Stop mid-pass after 3 files: commits cleanly, leaves 5 pending
    stop_ev = threading.Event()
    read_log: list[str] = []

    def _stopping_reader(path: Path) -> lib.AudioTags:
        read_log.append(path.name)
        if len(read_log) >= 3:
            stop_ev.set()
        return lib.AudioTags(artist="Band", title=path.stem, reader="mutagen")

    stopped = lib.run_scan_pass(
        "music", mode="both", slice_s=60.0, slice_limit=2, batch_size=2,
        reader=_stopping_reader, stop_event=stop_ev, lower_priority=False,
    )
    assert stopped["state"] == "stopped"
    assert (stopped["read"], stopped["pending"], stopped["failed"]) == (3, 5, 0)
    assert "catalog is whole" in stopped["note"]
    assert lib.get_collection("music")["pending_extract"] == 5

    # Resume with mode=extract reads ONLY the remaining 5 files (no duplicates!)
    resumed_reads: list[str] = []

    def _normal_reader(path: Path) -> lib.AudioTags:
        if not path.exists():
            raise OSError(2, "No such file or directory")
        resumed_reads.append(path.name)
        return lib.AudioTags(artist="Band", title=path.stem, reader="mutagen")

    resumed = lib.run_scan_pass(
        "music", mode="extract", slice_s=60.0, slice_limit=2, batch_size=2,
        reader=_normal_reader, lower_priority=False,
    )
    assert resumed["state"] == "done" and resumed["slices_done"] == 3
    assert (resumed["read"], resumed["pending"], resumed["failed"]) == (5, 0, 0)
    assert len(resumed_reads) == 5 and set(read_log).isdisjoint(set(resumed_reads))

    # 2. Share goes away before extraction: stops offline, closes nothing, marks nothing missing
    _make_tree(col_root, {f"B/Other/Album/{i:02d} Extra.mp3": b"y" for i in range(6)})
    assert lib.take_snapshot("music").added == 6
    away = tmp_path / "share-away"
    col_root.rename(away)
    off = lib.run_scan_pass(
        "music", mode="extract", slice_s=60.0, slice_limit=3,
        reader=_normal_reader, lower_priority=False,
    )
    assert off["state"] == "offline"
    assert (off["read"], off["pending"], off["failed"]) == (0, 6, 0)
    assert lib.get_collection("music")["missing"] == 0

    # Share returns -> resume finishes all 6
    away.rename(col_root)
    back = lib.run_scan_pass(
        "music", mode="extract", slice_s=60.0, slice_limit=3,
        reader=_normal_reader, lower_priority=False,
    )
    assert back["state"] == "done" and (back["read"], back["pending"]) == (6, 0)

    # 3. Simulated reboot / dead worker PID: scan-status detects it cleanly and keeps live DB counts
    lib._write_scan_state({
        "pass_id": "dead0001", "collection": "music", "mode": "both", "pid": 99999999,
        "state": "running", "phase": "extract", "started_at": time.time() - 600,
        "updated_at": time.time() - 500, "finished_at": None, "slice_s": 600.0,
        "slices_done": 2, "files_seen": 14, "read": 8, "pending": 6, "failed": 0,
    })
    st_dead = lib.read_scan_state()
    assert st_dead is not None and st_dead["live"] is False and st_dead["state"] == "interrupted"
    assert st_dead["pending"] == 0  # refreshed from live SQLite truth
    assert "interrupted" in card.v_scan_status(SimpleNamespace())


def test_scan_pass_never_overlaps_another_scan_or_foreground_extract(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant one reader at a time on the share: a background scan pass never runs beside another scan pass or a foreground library scan"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {"A/Artist/Album/01 Song.mp3": b"x"})
    lib.add_collection("music", col_root, on_air=True)

    # Holding scan.lock blocks both run_scan_pass and v_scan_start
    scan_lock = lib.scan_lock_path()
    scan_lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(scan_lock), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert lib.run_scan_pass("music", mode="snapshot", lower_priority=False)["state"] == "busy"
        with pytest.raises(Refusal, match="scan lock"):
            card.v_scan_start(SimpleNamespace(collection="music", mode="snapshot", slice_s="60", allow_prune=""))
    finally:
        os.close(fd)

    # Holding extract.lock blocks v_scan_start
    ext_lock = lib.catalog_path().parent / lib.EXTRACT_LOCK
    ext_fd = os.open(str(ext_lock), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(ext_fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(Refusal, match="tag read is currently running"):
            card.v_scan_start(SimpleNamespace(collection="music", mode="both", slice_s="60", allow_prune=""))
    finally:
        os.close(ext_fd)

    # Active background worker blocks foreground v_scan
    monkeypatch.setattr(lib, "scan_worker_running", lambda: {"collection": "music", "pid": 12345, "live": True})
    with pytest.raises(Refusal, match="background scan pass is already running"):
        card.v_scan(SimpleNamespace(collection="music", mode="both", budget="", limit="", allow_prune=""))


def test_detached_scan_start_and_sigterm_scan_stop_real_subprocess(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec speak-easy #49 (v_scan_start spawns a detached worker without holding a turn; _is_scan_worker refuses non-worker PIDs; SIGTERM via v_scan_stop stops a running worker cleanly and leaves the catalog whole)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/{i:02d} Song.mp3": b"x" for i in range(4)})
    lib.add_collection("music", col_root, on_air=True)

    # Current test process is NOT a scan worker: _is_scan_worker must refuse it
    assert lib._is_scan_worker(os.getpid()) is False

    # 1. Real detached snapshot pass via v_scan_start completes and updates scan_state.json
    said = card.v_scan_start(SimpleNamespace(collection="music", mode="snapshot", slice_s="10", allow_prune=""))
    assert "music" in said
    deadline = time.monotonic() + 10.0
    st = lib.read_scan_state()
    while time.monotonic() < deadline and (st is None or st.get("live")):
        time.sleep(0.05)
        st = lib.read_scan_state()
    assert st is not None and st["state"] == "done" and st["files_seen"] == 4
    assert lib.get_collection("music")["present"] == 4

    # 2. Real subprocess holding scan.lock & state as xlii.library run-pass stopped via v_scan_stop (SIGTERM)
    # Build a small helper script that runs xlii.library run-pass on a collection whose walk takes a moment
    # by spawning python -m xlii.library run-pass against a tree with a FIFO/slow dir? Even cleaner:
    # test SIGTERM directly on a real `python -m xlii.library run-pass` worker with a tiny synthetic wrapper
    # that injects a slow reader in-process so we exercise the REAL signal handler & /proc cmdline check!
    script = (
        "import sys, time; from pathlib import Path; from xlii import library as lib\n"
        "def slow_reader(p):\n"
        "    time.sleep(0.15)\n"
        "    return lib.AudioTags(artist='Slow', title=p.stem, reader='mutagen')\n"
        "lib.extract_pending.__defaults__ = lib.extract_pending.__defaults__\n"
        "lib.read_audio_tags = slow_reader\n"
        "lib.tag_reader_available = lambda: True\n"
        "sys.exit(lib.main(['run-pass', '--collection', 'music', '--mode', 'extract', '--slice-s', '30']))\n"
    )
    # Include 'xlii.library' and 'run-pass' in argv so /proc/<pid>/cmdline matches _is_scan_worker
    env = dict(os.environ)
    env["XLII_CONFIG_DIR"] = str(isolated_cfg)
    proc = subprocess.Popen(
        [sys.executable, "-c", script, "xlii.library", "run-pass"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    )
    try:
        # Wait until worker writes state with pid == proc.pid and is running
        deadline = time.monotonic() + 8.0
        st2 = None
        while time.monotonic() < deadline:
            st2 = lib.read_scan_state()
            if st2 is not None and int(st2.get("pid") or 0) == proc.pid and st2.get("live"):
                break
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert st2 is not None and st2.get("live") is True and lib._is_scan_worker(proc.pid) is True

        # Stop cleanly via v_scan_stop (the owner's face/phone verb)
        stop_out = card.v_scan_stop(SimpleNamespace())
        assert "stopped scan pass for music" in stop_out and "catalog is whole" in stop_out
        proc.wait(timeout=5)
        assert proc.returncode == 0
        final = lib.read_scan_state()
        assert final is not None and final["state"] == "stopped" and final["live"] is False
        assert lib.scan_busy_reason() == ""
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def _dead_pass(mode: str, phase: str) -> dict:
    return {"pass_id": "dead0002", "collection": "music", "mode": mode, "pid": 99999999, "state": "running",
            "phase": phase, "started_at": time.time() - 600, "updated_at": time.time() - 500, "finished_at": None,
            "slice_s": 600.0, "slices_done": 0, "files_seen": 0, "read": 0, "pending": 0, "failed": 0}


def test_a_pass_that_died_in_its_walk_is_sent_to_walk_again_and_one_that_died_reading_tags_to_the_tags(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec speak-easy #49 (dispatch 2026-12-15 19:34 CST: resumable after a stop, a reboot or the share going away, with nothing lost). A walk starts again from the root, so the line a dead pass leaves must send a pass that died in its walk through the walk again."""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"{d}/Band/Album/{i:02d} Track.mp3": b"x" for d in "ABCD" for i in range(3)})
    lib.add_collection("music", col_root, on_air=True)

    lib._write_scan_state(_dead_pass("both", "snapshot"))            # the worker died before its walk ended
    note = lib.read_scan_state()["note"]
    assert note.endswith("resume with /play library scan-start collection=music") and "mode=" not in note
    assert "during the walk" in card.v_scan_status(SimpleNamespace())

    lib._write_scan_state(_dead_pass("snapshot", "snapshot"))        # a walk-only pass stays a walk-only pass
    assert lib.read_scan_state()["note"].endswith("collection=music mode=snapshot")

    lib._write_scan_state(_dead_pass("both", "extract"))             # the walk was whole: the tags alone are left
    assert lib.read_scan_state()["note"].endswith("collection=music mode=extract")


def test_a_folder_the_walk_could_not_read_is_still_named_when_the_pass_says_it_is_complete(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a failure is never read as a success: a pass whose walk could not read a folder does not end on a bare "pass complete"."""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"{d}/Band/Album/{i:02d} Track.mp3": b"x" for d in "ABC" for i in range(3)})
    lib.add_collection("music", col_root, on_air=True)
    real_scandir = os.scandir

    def scandir(path):
        if Path(path).name == "B":
            raise OSError(112, "Host is down")                        # one folder does not answer
        return real_scandir(path)

    monkeypatch.setattr(lib.os, "scandir", scandir)
    noted_meanwhile: list[str] = []

    def _reader(path: Path) -> lib.AudioTags:
        # the worker's own note while the tags are being read. Read from its state file: this test
        # runs the pass in its own process, which scan-status would take for a worker that is gone.
        noted_meanwhile.append(json.loads(lib.scan_state_path().read_text(encoding="utf-8"))["note"])
        return lib.AudioTags(artist="Band", title=path.stem, reader="mutagen")

    st = lib.run_scan_pass("music", mode="both", slice_s=60.0, reader=_reader, lower_priority=False)
    assert st["state"] == "done" and st["files_seen"] == 6           # six of the nine: B was never listed
    assert len(noted_meanwhile) == 6 and all("could not be read" in s for s in noted_meanwhile)
    assert st["note"].startswith("pass complete") and "could not be read" in st["note"]
    said = card.v_scan_status(SimpleNamespace())
    assert "scan pass finished for music" in said and "could not be read" in said


def test_files_that_are_not_there_to_read_are_counted_once_however_many_slices_meet_them(
    tmp_path: Path, isolated_cfg: Path
):
    """source: invariant the count the owner reads is the count of files: a file that is not there to read is one file, in every slice that meets it"""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Band/Album/{i:02d} Track.mp3": b"x" for i in range(8)})
    lib.add_collection("music", col_root, on_air=True)
    assert lib.take_snapshot("music").added == 8
    for i in (0, 1):
        (col_root / f"A/Band/Album/{i:02d} Track.mp3").unlink()      # two files gone since the walk

    def _reader(path: Path) -> lib.AudioTags:
        if not path.exists():
            raise OSError(2, "No such file or directory")
        return lib.AudioTags(artist="Band", title=path.stem, reader="mutagen")

    st = lib.run_scan_pass(
        "music", mode="extract", slice_s=60.0, slice_limit=2, batch_size=2, reader=_reader, lower_priority=False,
    )
    assert st["state"] == "done" and st["slices_done"] == 3          # three slices met the two files
    assert (st["read"], st["pending"], st["unreachable"]) == (6, 2, 2)
    assert "2 file(s) not there to read" in st["note"]
    assert "unreachable: 2 " in card.v_scan_status(SimpleNamespace())


def test_a_pass_is_refused_while_a_foreground_scan_runs_and_the_lock_is_free_when_it_ends(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant one reader at a time on the share: a background scan pass never runs beside a foreground library scan, whichever of the two started first"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"{d}/Artist/Album/{i:02d} Song.mp3": b"x" for d in "AB" for i in range(3)})
    lib.add_collection("music", col_root, on_air=True)
    seen: dict = {}
    real_walk = lib.take_snapshot

    def walk_and_try_a_pass(*a, **k):
        if not seen:                                                 # the foreground scan is in its walk
            seen["busy"] = lib.scan_busy_reason()
            with pytest.raises(Refusal, match="scan lock"):
                card.v_scan_start(SimpleNamespace(collection="music", mode="both", slice_s="60", allow_prune=""))
            seen["pass"] = lib.run_scan_pass("music", mode="snapshot", lower_priority=False)["state"]
            with pytest.raises(Refusal, match="scan lock"):       # nor a second foreground scan
                card.v_scan(SimpleNamespace(collection="music", mode="snapshot", budget="", limit="", allow_prune=""))
        return real_walk(*a, **k)

    monkeypatch.setattr(lib, "take_snapshot", walk_and_try_a_pass)
    said = card.v_scan(SimpleNamespace(collection="music", mode="snapshot", budget="", limit="", allow_prune=""))
    assert "scan lock" in seen["busy"] and seen["pass"] == "busy"
    assert "snapshot music: done" in said and "6 files" in said     # the foreground scan itself went through
    assert lib.scan_busy_reason() == ""                              # and gave the lock back
