"""Tests for the Collection Library Phase L0 (proposals/collection-library.md).

All tests run exclusively on synthetic ``tmp_path`` folders and an isolated
``XLII_CONFIG_DIR`` — never touching any live share, station, or user config.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sqlite3
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import library as lib
from xlii import radio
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


def _fake_reader_factory(tags_by_name: dict[str, lib.AudioTags], calls: list[Path], fail_on: set[str] | None = None):
    fail_set = fail_on or set()

    def _read(path: Path) -> lib.AudioTags:
        calls.append(path)
        if path.name in fail_set:
            raise ValueError(f"corrupt audio header in {path.name}")
        return tags_by_name.get(path.name, lib.AudioTags())

    return _read


# --------------------------------------------------------------------------- #
#  1. Catalog location, permissions, read-only collection guarantee
# --------------------------------------------------------------------------- #

def test_catalog_lives_under_config_dir_with_0600_and_never_writes_collection_root(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.2 (catalog on local config disk (0600 WAL), zero writes inside collection root)"""
    col_root = tmp_path / "share_music"
    _make_tree(col_root, {"T/Tom Petty/Wildflowers/01 Wildflowers.mp3": b"fake-mp3"})

    before_entries = sorted(p.relative_to(col_root).as_posix() for p in col_root.rglob("*"))
    before_stat = (col_root / "T/Tom Petty/Wildflowers/01 Wildflowers.mp3").stat()

    col = lib.add_collection("music", col_root, kind="audio")
    assert col["name"] == "music"
    assert col["root"] == str(col_root.resolve())

    db_file = lib.catalog_path()
    assert db_file == isolated_cfg / "library" / "catalog.sqlite"
    assert db_file.is_file()
    mode = stat.S_IMODE(db_file.stat().st_mode)
    assert mode == 0o600

    snap = lib.take_snapshot("music")
    assert snap.status == "done"
    assert snap.added == 1

    calls: list[Path] = []
    ext = lib.extract_pending(
        "music",
        reader=_fake_reader_factory(
            {"01 Wildflowers.mp3": lib.AudioTags(artist="Tom Petty", album="Wildflowers", title="Wildflowers", year=1994, genre="Rock", duration_s=191.0)},
            calls,
        ),
    )
    assert ext.processed == 1
    assert ext.errors == 0

    # Collection folder and audio file are untouched (no sidecar files, no mtime change)
    after_entries = sorted(p.relative_to(col_root).as_posix() for p in col_root.rglob("*"))
    after_stat = (col_root / "T/Tom Petty/Wildflowers/01 Wildflowers.mp3").stat()
    assert after_entries == before_entries
    assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
    assert after_stat.st_size == before_stat.st_size


# --------------------------------------------------------------------------- #
#  2. Incremental snapshot diff, zero opens on unchanged, soft-missing
# --------------------------------------------------------------------------- #

def test_snapshot_in_loop_stat_skips_unchanged_and_requeues_modified_and_soft_marks_missing(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.3 items 1-2, §4 Gate L0 (unchanged files skipped with zero opens; modified requeued; removed soft-marked missing preserving metadata/notes)"""
    col_root = tmp_path / "audio"
    _make_tree(col_root, {
        "B/Beatles/Abbey Road/01 Come Together.mp3": b"aaaa",
        "B/Beatles/Abbey Road/02 Something.flac": b"bbbb",
        "M/Miles Davis/Kind of Blue/01 So What.mp3": b"cccc",
    })
    lib.add_collection("music", col_root)
    s1 = lib.take_snapshot("music")
    assert (s1.status, s1.added, s1.unchanged, s1.missing) == ("done", 3, 0, 0)

    calls: list[Path] = []
    reader = _fake_reader_factory(
        {
            "01 Come Together.mp3": lib.AudioTags(artist="The Beatles", album="Abbey Road", title="Come Together", year=1969, genre="Rock", duration_s=259.0),
            "02 Something.flac": lib.AudioTags(artist="The Beatles", album="Abbey Road", title="Something", year=1969, genre="Rock", duration_s=182.0),
            "01 So What.mp3": lib.AudioTags(artist="Miles Davis", album="Kind of Blue", title="So What", year=1959, genre="Jazz", duration_s=562.0),
        },
        calls,
    )
    e1 = lib.extract_pending("music", reader=reader)
    assert e1.processed == 3
    assert len(calls) == 3

    # Add a tidbit and classify an item before deleting/modifying
    lib.add_tidbit("artist", "Miles Davis", "Recorded at Columbia 30th Street Studio in 1959.", source="musicbrainz")
    lib.tag_class("music", media_class="spoken", path_prefix="M/Miles Davis")

    # Second snapshot with no disk changes: 3 unchanged, 0 pending, 0 reader opens
    calls.clear()
    s2 = lib.take_snapshot("music")
    assert (s2.status, s2.added, s2.modified, s2.unchanged, s2.missing) == ("done", 0, 0, 3, 0)
    e2 = lib.extract_pending("music", reader=reader)
    assert e2.processed == 0
    assert calls == []

    # Modify 1 file (size + mtime change) and delete 1 file (1 of 3 = 33% < 50% vanish threshold)
    mod_file = col_root / "B/Beatles/Abbey Road/01 Come Together.mp3"
    mod_file.write_bytes(b"aaaa-updated-bytes")
    os.utime(mod_file, ns=(time.time_ns() + 2_000_000_000, time.time_ns() + 2_000_000_000))
    (col_root / "M/Miles Davis/Kind of Blue/01 So What.mp3").unlink()

    s3 = lib.take_snapshot("music")
    assert (s3.status, s3.added, s3.modified, s3.unchanged, s3.missing) == ("done", 0, 1, 1, 1)

    # Only the 1 modified file is re-extracted
    calls.clear()
    e3 = lib.extract_pending("music", reader=reader)
    assert e3.processed == 1
    assert [p.name for p in calls] == ["01 Come Together.mp3"]

    # Missing file is hidden from default find, but preserved in DB and tidbits remain intact
    assert len(lib.find_items(query="So What")) == 0
    assert len(lib.find_items(query="So What", include_missing=True)) == 1
    assert lib.find_items(query="So What", include_missing=True)[0]["media_class"] == "spoken"
    assert len(lib.get_tidbits(scope="artist", scope_key="Miles Davis")) == 1


# --------------------------------------------------------------------------- #
#  3. Mount-away & >50% mass-vanish guards + offline searchability
# --------------------------------------------------------------------------- #

def test_snapshot_mount_away_and_mass_vanish_guard_protect_catalog_and_keep_search_working_offline(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.3 item 4 (missing root, empty mountpoint, and >50% vanish never wipe catalog; local search keeps working offline)"""
    col_root = tmp_path / "nas_share"
    files = {f"A/Artist{i}/Album/track{i:02d}.mp3": b"data" for i in range(12)}
    _make_tree(col_root, files)

    lib.add_collection("nas", col_root)
    assert lib.take_snapshot("nas").added == 12

    # 1. Missing root -> offline, 0 items marked missing
    moved_root = tmp_path / "nas_share_unmounted"
    col_root.rename(moved_root)
    s_off = lib.take_snapshot("nas")
    assert s_off.status == "offline"
    assert s_off.missing == 0
    assert len(lib.find_items(query="Artist5")) == 1  # local search works offline!

    # 2. Empty mountpoint directory -> offline, 0 items marked missing
    col_root.mkdir()
    s_empty = lib.take_snapshot("nas")
    assert s_empty.status == "offline"
    assert s_empty.missing == 0
    assert len(lib.find_items(query="Artist5")) == 1

    # 3. >50% vanished (only 2 of 12 files present) -> aborted_vanish unless allow_prune=True
    for i in range(2):
        _make_tree(col_root, {f"A/Artist{i}/Album/track{i:02d}.mp3": b"data"})
    s_vanish = lib.take_snapshot("nas")
    assert s_vanish.status == "aborted_vanish"
    assert s_vanish.missing == 0
    assert len(lib.find_items(query="Artist9")) == 1

    # Explicit allow_prune=True permits intentional bulk deletion
    s_prune = lib.take_snapshot("nas", allow_prune=True)
    assert s_prune.status == "done"
    assert s_prune.missing == 10
    assert len(lib.find_items(query="Artist9")) == 0
    assert len(lib.find_items(query="Artist0")) == 1


# --------------------------------------------------------------------------- #
#  4. Include/exclude, symlinks, dotfiles, and all 14 AUDIO_SUFFIXES
# --------------------------------------------------------------------------- #

def test_snapshot_respects_include_exclude_symlinks_dotfiles_and_all_14_audio_suffixes(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.1, §3.3 item 1 (all 14 radio.AUDIO_SUFFIXES indexed; non-audio, dotfiles, symlinks, and excluded subtrees skipped)"""
    col_root = tmp_path / "archive"
    audio_files = {f"M/Mix/AllFormats/track_{idx}{ext}": b"audio" for idx, ext in enumerate(sorted(radio.AUDIO_SUFFIXES))}
    extra_files = {
        "M/Mix/AllFormats/cover.jpg": b"jpg",
        "M/Mix/AllFormats/track_0.mp3.asd": b"ableton",
        "M/Mix/AllFormats/.hidden.mp3": b"dot",
        ".dotdir/secret.mp3": b"dotdir",
        "TBS/broadcast.mp3": b"excluded-tbs",
        "trashbox/old.mp3": b"excluded-trash",
        "Ableton/project.wav": b"excluded-ableton",
    }
    _make_tree(col_root, {**audio_files, **extra_files})

    # Add a symlinked audio file and symlinked dir — both must be ignored
    sym_target = tmp_path / "outside.mp3"
    sym_target.write_bytes(b"outside")
    (col_root / "M/Mix/AllFormats/linked.mp3").symlink_to(sym_target)

    lib.add_collection("archive", col_root, exclude=["TBS", "trashbox", "Ableton"])
    snap = lib.take_snapshot("archive")
    assert snap.status == "done"
    assert snap.added == len(radio.AUDIO_SUFFIXES)
    assert snap.files_seen == len(radio.AUDIO_SUFFIXES)

    # Verify include filter on a second collection
    lib.add_collection("only_tbs", col_root, include=["TBS"])
    snap_inc = lib.take_snapshot("only_tbs")
    assert snap_inc.status == "done"
    assert snap_inc.added == 1
    hits = lib.find_items(collection="only_tbs")
    assert len(hits) == 1 and hits[0]["rel_path"] == "TBS/broadcast.mp3"


# --------------------------------------------------------------------------- #
#  5. Resumable, budgeted extraction, corrupt-file resilience, path hints
# --------------------------------------------------------------------------- #

def test_extract_pending_is_resumable_budgeted_and_handles_corrupt_files_and_path_hints(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.3 item 3, §3.1, §4 Gate L0 (resumable batches, corrupt file recorded as error without aborting, untagged files searchable via path hints)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {
        "P/Pink Floyd/Dark Side of the Moon/01 Time.mp3": b"1",
        "P/Pink Floyd/Dark Side of the Moon/02 Money.mp3": b"2",
        "P/Pink Floyd/Dark Side of the Moon/03 Corrupt.mp3": b"3",
        "N/Neil Young/Harvest/01 Heart of Gold.mp3": b"4",
        "N/Neil Young/Harvest/02 Old Man.aif": b"5",
    })
    lib.add_collection("music", col_root)
    assert lib.take_snapshot("music").added == 5

    # Verify infer_path_hints directly on <letter>/<artist>/<album>/<track>
    assert lib.infer_path_hints("P/Pink Floyd/Dark Side of the Moon/01 Time.mp3") == ("Pink Floyd", "Dark Side of the Moon", "01 Time")
    assert lib.infer_path_hints("Music/Neil Young/Harvest/01 Heart of Gold.mp3") == ("Neil Young", "Harvest", "01 Heart of Gold")

    calls: list[Path] = []
    reader = _fake_reader_factory(
        {
            "01 Time.mp3": lib.AudioTags(artist="Pink Floyd", album="Dark Side of the Moon", title="Time", year=1973, genre="Progressive Rock", duration_s=413.0),
            # 02 Money.mp3 intentionally has empty tags to verify path-hint fallback!
            "01 Heart of Gold.mp3": lib.AudioTags(artist="Neil Young", album="Harvest", title="Heart of Gold", year=1972, genre="Folk Rock", duration_s=187.0),
            "02 Old Man.aif": lib.AudioTags(artist="Neil Young", album="Harvest", title="Old Man", year=1972, genre="Folk Rock", duration_s=202.0),
        },
        calls,
        fail_on={"03 Corrupt.mp3"},
    )

    # First batch: limit=2 -> stops cleanly with 3 remaining
    e1 = lib.extract_pending("music", limit=2, batch_size=1, reader=reader)
    assert e1.processed == 2
    assert e1.remaining == 3
    assert e1.stopped_by == "limit"

    # Second batch: finishes remaining 3, marks 03 Corrupt.mp3 as error without aborting
    e2 = lib.extract_pending("music", batch_size=2, reader=reader)
    assert e2.processed == 3
    assert e2.errors == 1
    assert e2.remaining == 0
    assert e2.stopped_by == "complete"

    # Third run: 0 pending left
    calls.clear()
    e3 = lib.extract_pending("music", reader=reader)
    assert e3.processed == 0
    assert calls == []

    # Untagged 02 Money.mp3 is still searchable by path artist/album hints
    money = lib.find_items(query="Pink Floyd Money")
    assert len(money) == 1
    assert money[0]["artist"] == "Pink Floyd"
    assert money[0]["album"] == "Dark Side of the Moon"
    assert money[0]["extract_state"] == "done"
    # And audit_tags flags its missing embedded artist tag with the path-hint suggestion
    audit = lib.audit_tags(collection="music")
    money_audit = next(a for a in audit if a["rel_path"].endswith("02 Money.mp3"))
    assert "artist" in money_audit["missing"]
    assert money_audit["suggestions"]["artist"] == "Pink Floyd"


# --------------------------------------------------------------------------- #
#  6. Search, browse, media_class, playlist export, tidbits LRU, audit-tags
# --------------------------------------------------------------------------- #

def test_find_browse_media_class_playlist_tidbits_and_propose_only_audit_tags(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.5, Owner decisions 1 (FTS5 + structured filters, browse counts, media_class, .m3u export, LRU tidbits, propose-only audit-tags)"""
    col_root = tmp_path / "audio"
    _make_tree(col_root, {
        "S/Sample Duo/Aja/01 Black Cow.mp3": b"a",
        "S/Sample Duo/Aja/02 Deacon Blues.mp3": b"b",
        "Comedy/George Carlin/Class Clown/01 Seven Words.mp3": b"c",
        "Commercials/Retro/01 Classic Ad.mp3": b"d",
    })
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")

    calls: list[Path] = []
    lib.extract_pending(
        "music",
        reader=_fake_reader_factory(
            {
                "01 Black Cow.mp3": lib.AudioTags(artist="Sample Duo", album="Aja", title="Black Cow", year=1977, genre="Jazz Rock", duration_s=310.0),
                "02 Deacon Blues.mp3": lib.AudioTags(artist="Sample Duo", album="Aja", title="Deacon Blues", year=1977, genre="Jazz Rock", duration_s=457.0),
                "01 Seven Words.mp3": lib.AudioTags(artist="George Carlin", album="Class Clown", title="Seven Words", year=1972, genre="Comedy", duration_s=425.0),
                # Classic Ad intentionally missing tags to show up in audit_tags
            },
            calls,
        ),
    )

    # Tag media_class on comedy & commercials folders (catalog-only)
    assert lib.tag_class("music", media_class="comedy", path_prefix="Comedy") == 1
    assert lib.tag_class("music", media_class="commercial", path_prefix="Commercials") == 1

    # Structured + FTS5 queries
    assert len(lib.find_items(artist="Sample Duo", year=1977)) == 2
    assert len(lib.find_items(artist="Sample Duo", max_duration_s=350.0)) == 1
    assert len(lib.find_items(media_class="comedy")) == 1
    assert lib.find_items(media_class="comedy")[0]["title"] == "Seven Words"
    assert len(lib.find_items(query="Deacon")) == 1

    # Browse counts
    artists = dict(lib.browse("artists"))
    assert artists["Sample Duo"] == 2
    assert artists["George Carlin"] == 1
    classes = dict(lib.browse("media_classes"))
    assert classes["music"] == 2
    assert classes["comedy"] == 1
    assert classes["commercial"] == 1
    missing_counts = dict(lib.browse("missing_tags"))
    assert missing_counts["missing_artist"] >= 1

    # Export .m3u playlist
    out_m3u = tmp_path / "desk" / ".xlii" / "agents" / "dj" / "setlist" / "duo.m3u"
    duo_items = lib.find_items(artist="Sample Duo")
    written = lib.export_playlist(duo_items, out_m3u)
    assert written == out_m3u
    m3u_text = out_m3u.read_text(encoding="utf-8")
    assert m3u_text.startswith("#EXTM3U\n")
    assert "#EXTINF:310,Sample Duo - Black Cow" in m3u_text
    assert "01 Black Cow.mp3" in m3u_text

    # Tidbits LRU anti-repetition
    t1 = lib.add_tidbit("artist", "Sample Duo", "Aja won the 1978 Grammy for Best Engineered Non-Classical Recording.", source="wikipedia")
    t2 = lib.add_tidbit("artist", "Sample Duo", "Bernard Purdie and Steve Gadd both played drums on Aja.", source="musicbrainz")
    first_pick = lib.get_tidbits(scope="artist", scope_key="Sample Duo", limit=1, mark_used=True)
    assert len(first_pick) == 1
    assert first_pick[0]["id"] == t1["id"]
    second_pick = lib.get_tidbits(scope="artist", scope_key="Sample Duo", limit=1, mark_used=True)
    assert len(second_pick) == 1
    assert second_pick[0]["id"] == t2["id"]  # least recently used comes next!

    # audit-tags proposes fixes without touching the audio file
    ad_path = col_root / "Commercials/Retro/01 Classic Ad.mp3"
    ad_before = ad_path.read_bytes()
    proposals = lib.audit_tags(collection="music")
    assert any(p["rel_path"] == "Commercials/Retro/01 Classic Ad.mp3" for p in proposals)
    ad_prop = next(p for p in proposals if p["rel_path"] == "Commercials/Retro/01 Classic Ad.mp3")
    assert "artist" in ad_prop["missing"]
    assert ad_path.read_bytes() == ad_before


# --------------------------------------------------------------------------- #
#  7. Read-only radio.py bridge (find & like) + fallback when no catalog
# --------------------------------------------------------------------------- #

def test_radio_find_and_like_bridge_uses_local_catalog_and_falls_back_when_absent(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/collection-library.md §3.6 item 1 (radio.find and radio.like read local catalog when present and fall back cleanly when absent)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "find_folders", lambda query: [])
    monkeypatch.setattr(radio, "read_ledger", lambda: [])

    # Before any catalog exists, radio_find_hits and radio_like_tracks return None (pure fallback)
    assert lib.radio_find_hits("Fleetwood") is None
    assert lib.radio_like_tracks(["Fleetwood Mac"]) is None
    assert radio.find("Fleetwood", str(desk)) == []

    # Now build a local catalog with 2 Fleetwood Mac tracks (never played in ledger)
    col_root = tmp_path / "music"
    _make_tree(col_root, {
        "F/Fleetwood Mac/Rumours/01 Dreams.mp3": b"dreams",
        "F/Fleetwood Mac/Rumours/02 The Chain.mp3": b"chain",
        "B/Beck/Odelay/01 Devils Haircut.mp3": b"beck",
    })
    lib.add_collection("music", col_root, on_air=True)
    lib.take_snapshot("music")
    lib.extract_pending(
        "music",
        reader=_fake_reader_factory(
            {
                "01 Dreams.mp3": lib.AudioTags(artist="Fleetwood Mac", album="Rumours", title="Dreams", year=1977),
                "02 The Chain.mp3": lib.AudioTags(artist="Fleetwood Mac", album="Rumours", title="The Chain", year=1977),
                "01 Devils Haircut.mp3": lib.AudioTags(artist="Beck", album="Odelay", title="Devils Haircut", year=1996),
            },
            [],
        ),
    )

    # radio.find finds catalog tracks without needing ledger entries or SMB opens
    found = radio.find("Fleetwood Dreams", str(desk))
    assert len(found) == 1
    assert found[0][0].name == "01 Dreams.mp3"
    assert "Fleetwood Mac" in found[0][1]

    # radio.like finds all Fleetwood Mac tracks from catalog, respecting early_skips from ledger
    dreams_p = (col_root / "F/Fleetwood Mac/Rumours/01 Dreams.mp3").resolve()
    now = time.time()
    skip_rows = [
        {"track": str(dreams_p), "artist": "Fleetwood Mac", "how": "skipped", "played_s": 5.0, "at": now - 60},
        {"track": str(dreams_p), "artist": "Fleetwood Mac", "how": "skipped", "played_s": 5.0, "at": now - 50},
        {"track": str(dreams_p), "artist": "Fleetwood Mac", "how": "skipped", "played_s": 5.0, "at": now - 40},
    ]
    liked = radio.like("Fleetwood Mac", str(desk), now=now, rows=skip_rows)
    assert [p.name for p in liked.tracks] == ["02 The Chain.mp3"]
    assert len(liked.left_out) == 1 and liked.left_out[0][0].name == "01 Dreams.mp3"


# --------------------------------------------------------------------------- #
#  8. Stock card manifest fencing & CLI instrument script end-to-end
# --------------------------------------------------------------------------- #

def test_library_card_cli_and_untrusted_output_fencing(tmp_path: Path, isolated_cfg: Path):
    """source: spec proposals/collection-library.md §3.2, §3.5 (library stock card marks all untrusted read/search outputs as untrusted_output and CLI verbs work end-to-end)"""
    plugin = Plugin(id="library").manifest()
    assert plugin.is_instrument is True
    assert plugin.probe == {"module": "_sqlite3"}
    by_id = {a.id: a for a in plugin.actions}
    for action_id in ("find", "browse", "playlist", "tidbits", "audit-tags"):
        assert by_id[action_id].untrusted_output is True, action_id

    desk = tmp_path / "desk"
    desk.mkdir()
    col_root = tmp_path / "music"
    willie = col_root / "W/Willie Nelson/Red Headed Stranger/01 Blue Eyes Crying in the Rain.wav"
    hedberg = col_root / "Comedy/Mitch Hedberg/Strategic Grill Locations/01 Escalator.wav"
    for p in (willie, hedberg):
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\0\0" * 800)

    env = {**os.environ, "XLII_CONFIG_DIR": str(isolated_cfg)}

    def _run(*args: str) -> str:
        r = subprocess.run(
            [sys.executable, "-m", "xlii.instrument_scripts.library", *args, "--desk", str(desk), "--seat", "dj"],
            capture_output=True, text=True, env=env, timeout=30,
        )
        assert r.returncode == 0, f"cmd={args} rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr!r}"
        return r.stdout

    # marked for the air: the playlist below is dj's, and dj's setlists are the station's
    assert "saved" in _run("add", "--name=music", f"--root={col_root}", "--on-air=yes")
    assert "1 collection" in _run("collections")
    scan_out = _run("scan", "--collection=music", "--mode=snapshot")
    assert "+2 added" in scan_out
    assert "Willie Nelson" in _run("find", "--query=Willie")
    assert "Willie Nelson" in _run("browse", "--what=artists")
    assert "marked 1" in _run("tag-class", "--path-prefix=Comedy", "--media-class=comedy", "--collection=music")
    assert "Escalator" in _run("find", "--media-class=comedy")
    pl_out = _run("playlist", "--name=country", "--query=Willie")
    assert "1 track" in pl_out
    assert (desk / ".xlii" / "agents" / "dj" / "setlist" / "country.m3u").is_file()
    add_tb_out = _run(
        "tidbits", "--scope=artist", "--key=Willie Nelson",
        "--text=Red Headed Stranger was recorded in Garland, Texas in 1975.", "--source=wikipedia",
    )
    assert "tidbit" in add_tb_out.lower()
    assert "Garland, Texas" in _run("tidbits", "--scope=artist", "--key=Willie Nelson")
    # Extract succeeds on real WAV files (both with mutagen/ffprobe and extras-blind)
    extract_out = _run("scan", "--collection=music", "--mode=extract")
    audit_out = _run("audit-tags", "--collection=music")
    if "no tag reader on this box" in extract_out:
        # the gate's blind run (no mutagen, no ffprobe): nothing was read, so nothing is closed
        # and no tag is proposed for a file nobody opened (review, speak-easy #49)
        assert "2 left waiting" in extract_out
        assert "/play tags set" not in audit_out
    else:
        assert "2 tagged" in extract_out
        assert "/play tags set" in audit_out


# --------------------------------------------------------------------------- #
#  review (speak-easy #49): faults found reading L0, each with the run that showed it
# --------------------------------------------------------------------------- #

def _scan_args(**kw: str) -> SimpleNamespace:
    base = {"collection": "", "mode": "both", "budget": "", "limit": "", "allow_prune": ""}
    return SimpleNamespace(**{**base, **kw})


def test_an_unknown_collection_is_refused_by_name_in_every_scan_mode(tmp_path: Path, isolated_cfg: Path):
    """source: invariant a collection that is not registered is refused by its name, whichever half of the scan was asked for"""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import library as card

    col_root = tmp_path / "music"
    _make_tree(col_root, {"A/Artist/Album/01 Song.mp3": b"x"})
    lib.add_collection("music", col_root)

    with pytest.raises(LookupError, match="unknown collection 'nope'"):
        lib.extract_pending("nope")
    for mode in ("extract", "snapshot", "both"):
        with pytest.raises(Refusal, match="unknown collection 'nope'"):
            card.v_scan(_scan_args(collection="nope", mode=mode))


def test_a_folder_the_walk_cannot_read_is_not_taken_for_gone(tmp_path: Path, isolated_cfg: Path):
    """source: spec proposals/collection-library.md §3.3 (4. Mount-away: "Before marking anything missing, verify the collection root exists, is non-empty"; a listing that fails is an error, not an empty folder)"""
    if os.geteuid() == 0:
        pytest.skip("root lists a folder whatever its mode")
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Artist{i:02d}/Album/t{i:02d}.mp3": b"data" for i in range(12)})
    lib.add_collection("nas", col_root)
    assert lib.take_snapshot("nas").added == 12

    # four artists' folders stop listing: 4 of 12, under the 50% guard
    locked = [col_root / "A" / f"Artist{i:02d}" for i in range(4)]
    for folder in locked:
        os.chmod(folder, 0)
    try:
        snap = lib.take_snapshot("nas")
    finally:
        for folder in locked:
            os.chmod(folder, 0o755)
    assert (snap.status, snap.missing) == ("done", 0)
    assert len(lib.find_items(collection="nas", limit=50)) == 12
    assert snap.unread == 4
    assert "could not be read" in snap.note

    # a track that is really gone from a folder that WAS read is still marked, beside one unread folder
    (col_root / "A/Artist11/Album/t11.mp3").unlink()
    os.chmod(locked[0], 0)
    try:
        snap2 = lib.take_snapshot("nas")
    finally:
        os.chmod(locked[0], 0o755)
    assert (snap2.missing, snap2.unread) == (1, 1)
    assert [h["rel_path"] for h in lib.find_items(query="t11", include_missing=True)] == ["A/Artist11/Album/t11.mp3"]
    assert lib.find_items(query="t11") == []
    assert len(lib.find_items(query="t00")) == 1


def test_a_listing_that_breaks_off_and_an_entry_that_will_not_answer_mark_nothing_missing(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant what the walk could not read is unknown, not absent: a share that stops answering in mid-listing gives errors, and none of them may hide a track"""
    col_root = tmp_path / "share"
    files = {f"A/Artist{i:02d}/Album/t{i:02d}.mp3": b"data" for i in range(10)}
    files.update({"B/Band0/Album/b0.mp3": b"data", "B/Band1/Album/b1.mp3": b"data"})
    _make_tree(col_root, files)
    lib.add_collection("nas", col_root)
    assert lib.take_snapshot("nas").added == 12
    real_scandir = os.scandir

    class _Deaf:                                  # an entry whose stat gets no answer
        def __init__(self, entry):
            self._entry = entry

        def __getattr__(self, name):
            return getattr(self._entry, name)

        def stat(self, **_kw):
            raise OSError(5, "Input/output error")

    class _Listing:
        def __init__(self, path):
            self._path = Path(path)
            self._it = real_scandir(path)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._it.close()
            return False

        def __iter__(self):
            for n, entry in enumerate(sorted(self._it, key=lambda e: e.name)):
                if self._path.name == "A" and n >= 6:
                    raise OSError(112, "Host is down")       # the listing of A breaks off part way
                yield _Deaf(entry) if entry.name == "b1.mp3" else entry

    with monkeypatch.context() as m:
        m.setattr(os, "scandir", _Listing)
        snap = lib.take_snapshot("nas")
    # of twelve tracks one was seen (b0); A's ten were never listed to the end and b1 would not answer
    assert (snap.status, snap.files_seen, snap.unchanged, snap.missing) == ("done", 1, 1, 0)
    assert snap.unread == 2                       # the folder A, and the one deaf track
    assert "2 folder(s) or file(s) could not be read" in snap.note
    assert len(lib.find_items(collection="nas", limit=50)) == 12


def test_a_track_that_comes_back_unchanged_is_present_as_it_was_and_is_not_read_again(tmp_path: Path, isolated_cfg: Path):
    """source: spec proposals/collection-library.md §3.3 (2. "Unchanged (`rel_path`, `size`, `mtime_ns` match): skip completely — zero SMB file opens"; missing is soft "so tidbits, play-history links, and `media_class` tags survive temporary renames or reconnects")"""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Artist{i:02d}/Album/t{i:02d}.mp3": b"data" for i in range(12)})
    lib.add_collection("nas", col_root)
    lib.take_snapshot("nas")
    calls: list[Path] = []
    tags = {
        f"t{i:02d}.mp3": lib.AudioTags(artist=f"Tagged {i:02d}", album="Al", title=f"Song {i:02d}", genre="Country", year=1970)
        for i in range(12)
    }
    reader = _fake_reader_factory(tags, calls)
    assert lib.extract_pending("nas", reader=reader).processed == 12
    lib.tag_class("nas", media_class="comedy", path_prefix="A/Artist00")

    # three artists' folders are away for one pass (3 of 12, under the 50% guard), then back untouched
    away = tmp_path / "away"
    away.mkdir()
    for i in range(3):
        (col_root / "A" / f"Artist{i:02d}").rename(away / f"Artist{i:02d}")
    gone = lib.take_snapshot("nas")
    assert (gone.status, gone.missing) == ("done", 3)
    assert len(lib.find_items(query="Country", limit=50)) == 9
    for i in range(3):
        (away / f"Artist{i:02d}").rename(col_root / "A" / f"Artist{i:02d}")

    back = lib.take_snapshot("nas")
    assert (back.status, back.added, back.modified, back.unchanged, back.missing) == ("done", 0, 0, 12, 0)
    calls.clear()
    assert lib.extract_pending("nas", reader=reader).processed == 0
    assert calls == []
    # as they were, with nothing opened: the tags in the search index, and the class
    assert len(lib.find_items(query="Country", limit=50)) == 12
    assert [h["media_class"] for h in lib.find_items(query="Tagged 00")] == ["comedy"]

    # one that comes back a different file (by size) is read again
    (col_root / "A" / "Artist03").rename(away / "Artist03")
    assert lib.take_snapshot("nas").missing == 1
    (away / "Artist03" / "Album" / "t03.mp3").write_bytes(b"a different file now")
    (away / "Artist03").rename(col_root / "A" / "Artist03")
    changed = lib.take_snapshot("nas")
    assert (changed.modified, changed.unchanged) == (1, 11)
    assert [p.name for p in calls] == []
    assert lib.extract_pending("nas", reader=reader).processed == 1
    assert [p.name for p in calls] == ["t03.mp3"]


def test_a_collection_registered_at_a_new_root_answers_with_the_new_paths(tmp_path: Path, isolated_cfg: Path):
    """source: invariant the path the catalog answers with is where the file is now: a share mounted somewhere else is the same collection, and no file is read again for the move"""
    old_root = tmp_path / "mnt1"
    _make_tree(old_root, {f"A/Artist{i}/Album/0{i} Song.mp3": b"data" for i in range(4)})
    lib.add_collection("music", old_root, on_air=True)
    lib.take_snapshot("music")
    calls: list[Path] = []
    reader = _fake_reader_factory({}, calls)
    assert lib.extract_pending("music", reader=reader).processed == 4

    new_root = tmp_path / "mnt2"
    old_root.rename(new_root)
    assert lib.add_collection("music", new_root)["root"] == str(new_root.resolve())
    snap = lib.take_snapshot("music")
    assert (snap.added, snap.modified, snap.unchanged, snap.missing) == (0, 0, 4, 0)

    hits = lib.find_items(collection="music")
    assert len(hits) == 4
    assert all(h["abs_path"].startswith(str(new_root.resolve())) and Path(h["abs_path"]).is_file() for h in hits)
    found = lib.radio_find_hits("Song")
    assert found and all(p.is_file() for p, _label in found)
    calls.clear()
    assert lib.extract_pending("music", reader=reader).processed == 0
    assert calls == []


def test_words_with_nothing_to_search_for_find_nothing(tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch):
    """source: invariant a search that names nothing searchable finds nothing; it is not the same as no search, which lists"""
    from xlii.instrument_scripts import library as card

    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "find_folders", lambda query: [])
    monkeypatch.setattr(radio, "read_ledger", lambda: [])
    col_root = tmp_path / "music"
    _make_tree(col_root, {
        "A/Abba/Gold/01 Waterloo.mp3": b"1",
        "B/Beck/Odelay/01 Devils Haircut.mp3": b"2",
        "C/Cher/Believe/01 Believe.mp3": b"3",
    })
    lib.add_collection("music", col_root, on_air=True)
    lib.take_snapshot("music")
    lib.extract_pending("music", reader=_fake_reader_factory({}, []))

    for words in ("!!!", "?", "___", " - "):
        assert lib.find_items(query=words) == [], words
        assert lib.radio_find_hits(words) == [], words
        assert radio.find(words, str(desk)) == [], words
    assert "no matching items" in card.v_find(SimpleNamespace(query="!!!"))
    # no words at all still lists, and words beside the punctuation still search
    assert len(lib.find_items(query="")) == 3
    assert [h["rel_path"] for h in lib.find_items(query="!!! waterloo")] == ["A/Abba/Gold/01 Waterloo.mp3"]


def test_tag_class_takes_its_folder_prefix_literally(tmp_path: Path, isolated_cfg: Path):
    """source: invariant a folder's name is a name, not a pattern: marking one folder's class never marks the folder beside it"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {
        "Live_1999/a.mp3": b"1", "Live-1999/b.mp3": b"2", "LiveX1999/c.mp3": b"3",
        "100%/d.mp3": b"4", "100 other/e.mp3": b"5",
        "Back\\Slash/f.mp3": b"6",
    })
    lib.add_collection("music", col_root)
    assert lib.take_snapshot("music").added == 6

    assert lib.tag_class("music", media_class="comedy", path_prefix="Live_1999") == 1
    assert [h["rel_path"] for h in lib.find_items(media_class="comedy")] == ["Live_1999/a.mp3"]
    assert lib.tag_class("music", media_class="skit", path_prefix="100%") == 1
    assert [h["rel_path"] for h in lib.find_items(media_class="skit")] == ["100%/d.mp3"]
    # case is still not minded, as before
    assert lib.tag_class("music", media_class="spoken", path_prefix="live-1999") == 1
    assert [h["rel_path"] for h in lib.find_items(media_class="spoken")] == ["Live-1999/b.mp3"]


def test_a_file_name_with_a_line_break_is_left_out_of_the_catalog(tmp_path: Path, isolated_cfg: Path):
    """source: invariant a file's name is a stranger's text: one that would read back as a second line, in a playlist or in a find, never becomes a path the station plays"""
    col_root = tmp_path / "music"
    elsewhere = tmp_path / "elsewhere" / "private.mp3"
    _make_tree(tmp_path / "elsewhere", {"private.mp3": b"p"})
    _make_tree(col_root, {"A/Artist/Album/02 Plain.mp3": b"2"})
    try:
        _make_tree(col_root, {f"A/Artist/Album/01 Song\n{elsewhere}\n#x.mp3": b"1"})
        _make_tree(col_root, {"A/Artist/Bad\tFolder/03 Inside.mp3": b"3"})
    except OSError:
        pytest.skip("this filesystem takes no control character in a name")
    lib.add_collection("music", col_root)
    snap = lib.take_snapshot("music")
    assert (snap.status, snap.added) == ("done", 1)
    assert "2 name(s) with a line break or control character left out" in snap.note

    hits = lib.find_items(collection="music")
    assert [h["rel_path"] for h in hits] == ["A/Artist/Album/02 Plain.mp3"]
    dest = tmp_path / "desk" / ".xlii" / "agents" / "dj" / "setlist" / "all.m3u"
    lib.export_playlist(hits, dest)
    assert radio.tracks_from_m3u(dest) == [col_root.resolve() / "A/Artist/Album/02 Plain.mp3"]


def test_a_walk_cut_short_by_its_budget_marks_nothing_missing_and_says_it_starts_over(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: shape a walk cut short by its budget starts at the root again on the next run, so its note must not promise that a re-run finishes it; it marks nothing missing"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"L{i}/t{i}.mp3": b"x" for i in range(6)})
    lib.add_collection("music", col_root)

    def _walk(budget: float) -> lib.SnapshotResult:
        clock = iter(float(n) for n in range(1, 1000))        # a second passes at each look at the clock
        with monkeypatch.context() as m:
            m.setattr(lib.time, "monotonic", lambda: next(clock))
            return lib.take_snapshot("music", budget_s=budget)

    first = _walk(4.5)
    assert (first.status, first.dirs_seen, first.files_seen, first.added) == ("partial", 4, 3, 3)
    assert "starts again from the root" in first.note and "re-run snapshot to finish" not in first.note

    (col_root / "L0/t0.mp3").unlink()             # gone from a folder the short walk does reach
    second = _walk(4.5)
    assert (second.status, second.dirs_seen, second.files_seen, second.added, second.unchanged, second.missing) == (
        "partial", 4, 2, 0, 2, 0)
    assert lib.get_collection("music")["present"] == 3        # the same three folders again; the rest never reached

    whole = lib.take_snapshot("music")
    assert (whole.status, whole.added, whole.missing) == ("done", 3, 1)


def test_like_asks_the_share_only_about_the_tracks_it_returns(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: live the owner's share 2026-12-11 (the note in radio.like: "is it still there" asked of 1,301 tracks took 20.7 s, past the 20 s the phone's remote waits for a button)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    col_root = (tmp_path / "music").resolve()
    _make_tree(col_root, {f"B/Big Artist/Album {i // 20:02d}/t{i:03d}.mp3": b"x" for i in range(200)})
    lib.add_collection("music", col_root, on_air=True)
    lib.take_snapshot("music")
    lib.extract_pending("music", reader=lambda p: lib.AudioTags(artist="Big Artist", title=p.stem))
    for i in range(3):                             # the first three by name have gone since the snapshot
        (col_root / f"B/Big Artist/Album 00/t{i:03d}.mp3").unlink()
    now = time.time()
    skipped = str(col_root / "B/Big Artist/Album 00/t005.mp3")
    rows = [{"track": skipped, "artist": "Big Artist", "how": "skipped", "played_s": 5.0, "at": now - 60 * n}
            for n in (1, 2, 3)]

    asked: list[Path] = []
    real_is_file = Path.is_file

    def _counting(self: Path) -> bool:
        if str(self).startswith(str(col_root)):
            asked.append(self)
        return real_is_file(self)

    with monkeypatch.context() as m:
        m.setattr(Path, "is_file", _counting)
        liked = radio.like("Big Artist", str(desk), now=now, rows=rows)

    assert liked.pool == 200
    # the same setlist as before: by name, the gone ones passed over, the early-skipped one left out
    assert [p.name for p in liked.tracks] == [f"t{i:03d}.mp3" for i in (3, 4, *range(6, 6 + radio.LIKE_MAX - 2))]
    assert [(p.name, n) for p, n in liked.left_out] == [("t005.mp3", 3)]
    # and the share was asked about those, the three that had gone and the one left out: not about all 200
    assert len(asked) == radio.LIKE_MAX + 3 + 1


def test_the_catalog_takes_another_writer_while_a_batch_is_being_read(tmp_path: Path, isolated_cfg: Path):
    """source: live the owner's share 2026-12-15 (speak-easy #49, the desk's measure: about 0.24 s to read one file's tags cold, so a batch of 50 is 12 s, past the 10 s another writer waits for the catalog)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(5)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    saved: list[int] = []

    def _reader(path: Path) -> lib.AudioTags:
        if path.name == "03 Song.mp3":            # in mid-batch, three files in: someone saves a note
            saved.append(lib.add_tidbit("artist", "Artist", "saved while the tags were being read")["id"])
        return lib.AudioTags(artist="Artist", title=path.stem)

    result = lib.extract_pending("music", reader=_reader, batch_size=5)
    assert (result.processed, result.errors, result.remaining) == (5, 0, 0)
    assert len(saved) == 1
    assert [t["id"] for t in lib.get_tidbits(scope="artist", scope_key="Artist")] == saved
    assert len(lib.find_items(artist="Artist")) == 5


def _states(collection: str) -> dict[str, int]:
    col = lib.get_collection(collection)
    return {"present": col["present"], "pending": col["pending_extract"], "errors": col["extract_errors"]}


@pytest.mark.parametrize("how", ["the reader raises", "the reader finds no reader's answer"])
def test_a_share_that_leaves_during_the_tag_read_closes_nothing(
    tmp_path: Path, isolated_cfg: Path, how: str, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/collection-library.md §3.3 (3. "Re-running picks up at the next `pending` row — survives reboots, manual stops, and overnight runs"; 4. a share that is away never costs the catalog anything)"""
    from xlii.instrument_scripts import library as card

    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Artist{i}/Album/0{i} Song.mp3": b"data" for i in range(6)})
    lib.add_collection("music", col_root)
    assert lib.take_snapshot("music").added == 6

    def _as_the_real_readers_do(path: Path) -> lib.AudioTags:
        if not path.exists():
            if how == "the reader raises":         # mutagen, on a file that is not there
                raise OSError(2, "No such file or directory")
            return lib.AudioTags(reader="none")    # ffprobe alone, which exits 1 on it
        return lib.AudioTags(artist="Artist", title=path.stem)

    away = tmp_path / "share-away"
    col_root.rename(away)                          # the share leaves after the walk, before the tags are read
    gone = lib.extract_pending("music", reader=_as_the_real_readers_do)
    assert (gone.processed, gone.errors, gone.stopped_by, gone.remaining) == (0, 0, "offline", 6)
    assert _states("music") == {"present": 6, "pending": 6, "errors": 0}

    col_root.mkdir()                               # an empty mount point is still a share that is away
    assert lib.extract_pending("music", reader=_as_the_real_readers_do).stopped_by == "offline"
    assert _states("music") == {"present": 6, "pending": 6, "errors": 0}
    col_root.rmdir()

    away.rename(col_root)
    back = lib.extract_pending("music", reader=_as_the_real_readers_do)
    assert (back.processed, back.errors, back.stopped_by, back.remaining) == (6, 0, "complete", 0)
    assert len(lib.find_items(artist="Artist")) == 6

    # the card says it in words (its own reader stood in for: the gate's blind run has none on the box)
    monkeypatch.setattr(lib, "tag_reader_available", lambda: True)
    monkeypatch.setattr(lib, "read_audio_tags", _as_the_real_readers_do)
    _make_tree(col_root, {"A/Artist9/Album/09 Song.mp3": b"data"})
    assert lib.take_snapshot("music").added == 1
    col_root.rename(away)
    said = card.v_scan(_scan_args(collection="music", mode="extract"))
    away.rename(col_root)
    assert "(offline)" in said and "the share stopped answering" in said


def test_a_file_gone_since_the_walk_is_left_for_the_snapshot_to_judge(tmp_path: Path, isolated_cfg: Path):
    """source: invariant a file that was not there to be read is neither corrupt nor untagged: only the snapshot says a file is missing"""
    col_root = tmp_path / "share"
    _make_tree(col_root, {f"A/Artist{i}/Album/0{i} Song.mp3": b"data" for i in range(4)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    (col_root / "A/Artist1/Album/01 Song.mp3").unlink()      # one file goes; the share is there

    def _reader(path: Path) -> lib.AudioTags:
        if not path.exists():
            raise OSError(2, "No such file or directory")
        if path.name == "02 Song.mp3":
            raise ValueError("corrupt audio header")
        return lib.AudioTags(artist="Artist", title=path.stem)

    result = lib.extract_pending("music", reader=_reader)
    # two read, one that is there and will not read is an error as before, the gone one waits
    assert (result.processed, result.errors, result.unreachable, result.remaining, result.stopped_by) == (
        3, 1, 1, 1, "complete")
    assert _states("music") == {"present": 4, "pending": 1, "errors": 1}
    assert lib.take_snapshot("music").missing == 1
    assert lib.extract_pending("music", reader=_reader).remaining == 0


def test_a_box_with_no_tag_reader_closes_nothing_and_says_so(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a file nobody opened is not "tagged": with nothing on the box to read a tag, the queue waits, and no tag is proposed from a folder's name for a file that may carry its own"""
    from xlii.instrument_scripts import library as card

    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist{i}/Album/0{i} Song.mp3": b"data" for i in range(5)})
    papers = tmp_path / "papers"
    _make_tree(papers, {"2026/notes.txt": b"n"})
    lib.add_collection("music", col_root)
    lib.add_collection("papers", papers, kind="generic")
    lib.take_snapshot("music")
    lib.take_snapshot("papers")

    with monkeypatch.context() as m:
        m.setitem(sys.modules, "mutagen", None)               # as a box without the tags extra
        m.setenv("PATH", str(tmp_path / "no-programs-here"))  # and without ffprobe
        assert lib.tag_reader_available() is False
        result = lib.extract_pending("music")
        assert (result.processed, result.errors, result.remaining, result.stopped_by) == (0, 0, 5, "no_reader")
        said = card.v_scan(_scan_args(collection="music", mode="extract"))
        assert "no tag reader on this box" in said and "5 left waiting" in said and "tagged" not in said
        # a kind that needs no reader is closed as before
        assert lib.extract_pending("papers").stopped_by == "complete"
    assert _states("music") == {"present": 5, "pending": 5, "errors": 0}
    assert _states("papers")["pending"] == 0
    assert lib.audit_tags(collection="music") == []
    # by folder and file names the catalog still answers
    assert len(lib.find_items(query="Artist3 Song")) == 1

    # when a reader is there, the same queue is read
    calls: list[Path] = []
    later = lib.extract_pending("music", reader=_fake_reader_factory({}, calls))
    assert (later.processed, later.stopped_by, len(calls)) == (5, "complete", 5)


def test_one_tag_read_at_a_time(tmp_path: Path, isolated_cfg: Path):
    """source: spec proposals/collection-library.md §3.3 (3. the tag read is "single-threaded by default on SMB 1.0"; a second run beside the first is a second reader on the share)"""
    import fcntl

    from xlii.instrument_scripts import library as card

    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(4)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    calls: list[Path] = []
    reader = _fake_reader_factory({}, calls)

    # another run holds the lock beside the catalog
    held = os.open(lib.catalog_path().parent / lib.EXTRACT_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    try:
        busy = lib.extract_pending("music", reader=reader)
        assert (busy.processed, busy.remaining, busy.stopped_by) == (0, 4, "busy")
        assert calls == []
        said = card.v_scan(_scan_args(collection="music", mode="extract"))
        assert "another run is reading the tags" in said and "4 waiting" in said
    finally:
        os.close(held)

    # a run started from inside a running one is refused the same way, and reads nothing
    inner: list[str] = []

    def _reader_that_starts_a_second_run(path: Path) -> lib.AudioTags:
        inner.append(lib.extract_pending("music", reader=reader).stopped_by)
        return lib.AudioTags(artist="Artist", title=path.stem)

    done = lib.extract_pending("music", reader=_reader_that_starts_a_second_run)
    assert (done.processed, done.stopped_by) == (4, "complete")
    assert inner == ["busy"] * 4 and calls == []
    # the lock goes with the run: the next one is not refused
    assert lib.extract_pending("music", reader=reader).stopped_by == "complete"


def test_a_tag_read_under_a_budget_stops_cleanly_and_the_next_run_takes_up_the_rest(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/collection-library.md §3.3 item 3, §4 Gate L0 ("stops cleanly when `--budget` expires. Re-running picks up at the next `pending` row"; the gate names a test of it, and the test named "budgeted" never passed a budget)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/{i:02d} Song.mp3": b"x" for i in range(8)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    calls: list[Path] = []
    reader = _fake_reader_factory({}, calls)

    def _run(budget: float) -> lib.ExtractResult:
        clock = iter(float(n) for n in range(1, 1000))        # a second passes at each look at the clock
        with monkeypatch.context() as m:
            m.setattr(lib.time, "monotonic", lambda: next(clock))
            return lib.extract_pending("music", budget_s=budget, batch_size=2, reader=reader)

    first = _run(2.5)
    assert (first.processed, first.remaining, first.stopped_by) == (3, 5, "budget")
    assert _states("music")["pending"] == 5       # the odd one out of the last batch was written too

    # a budget shorter than one read still reads one file: every run moves the queue on
    second = _run(0.001)
    assert (second.processed, second.remaining, second.stopped_by) == (1, 4, "budget")

    rest = lib.extract_pending("music", reader=reader)
    assert (rest.processed, rest.remaining, rest.stopped_by) == (4, 0, "complete")
    # each file read once, in the queue's order, none of them twice
    assert [p.name for p in calls] == [f"{i:02d} Song.mp3" for i in range(8)]


def test_a_name_that_is_not_valid_utf8_is_left_out_and_the_rest_is_catalogued(tmp_path: Path, isolated_cfg: Path):
    """source: invariant one name the catalog cannot store never costs the rest of the collection its snapshot"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {"A/Artist/Album/01 Fine.mp3": b"1", "A/Artist/Album/03 Fine too.mp3": b"3"})
    try:
        with open(os.fsencode(str(col_root / "A/Artist/Album")) + b"/02 caf\xe9.mp3", "wb") as f:
            f.write(b"2")                          # a name in Latin-1, as an old rip left it
        odd_folder = os.fsencode(str(col_root / "B")) + b"/Bj\xf6rk/Album"
        os.makedirs(odd_folder)
        with open(odd_folder + b"/01 Song.mp3", "wb") as f:
            f.write(b"4")
    except OSError:
        pytest.skip("this filesystem takes only UTF-8 names")
    lib.add_collection("music", col_root)

    snap = lib.take_snapshot("music")
    assert (snap.status, snap.added) == ("done", 2)
    assert "2 name(s) that are not valid UTF-8 left out" in snap.note
    assert sorted(h["rel_path"] for h in lib.find_items(collection="music")) == [
        "A/Artist/Album/01 Fine.mp3", "A/Artist/Album/03 Fine too.mp3"]
    # and the next snapshot is an ordinary one
    again = lib.take_snapshot("music")
    assert (again.status, again.unchanged, again.missing) == ("done", 2, 0)


def test_a_tag_answer_the_catalog_cannot_store_is_that_files_error_and_the_run_goes_on(
    tmp_path: Path, isolated_cfg: Path
):
    """source: invariant one file never aborts a scan: an answer the catalog cannot store is that file's own error, the files around it are read and kept, and the next run is not held up by it"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(6)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")

    def _reader(path: Path) -> lib.AudioTags:
        if path.name == "02 Song.mp3":
            return lib.AudioTags(artist="Artist", title="a number no column holds", bitrate=2 ** 70)
        if path.name == "04 Song.mp3":
            return lib.AudioTags(artist="Artist", title="half a character: \udce9")
        return lib.AudioTags(artist="Artist", title=path.stem)

    result = lib.extract_pending("music", reader=_reader, batch_size=4)
    assert (result.processed, result.errors, result.remaining, result.stopped_by) == (6, 2, 0, "complete")
    assert _states("music") == {"present": 6, "pending": 0, "errors": 2}
    con = lib.open_catalog(readonly=True)
    try:
        kept = [r[0] for r in con.execute(
            "SELECT extract_error FROM items WHERE extract_state = 'error' ORDER BY rel_path")]
    finally:
        con.close()
    assert kept[0].startswith("OverflowError") and kept[1].startswith("UnicodeEncodeError")
    # nothing is left for the next run, and nothing holds it up
    again = lib.extract_pending("music", reader=_reader)
    assert (again.processed, again.stopped_by) == (0, "complete")


def test_a_tag_read_the_database_stops_closes_nothing_and_holds_nothing(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a tag read that fails on the database itself (locked, disk) is no file's error: it is raised, nothing is closed, and the lock beside the catalog is let go for the next run"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(4)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    calls: list[Path] = []
    reader = _fake_reader_factory({}, calls)

    def _locked(*_a: object, **_k: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(lib, "_write_extracted", _locked)
        with pytest.raises(sqlite3.OperationalError):
            lib.extract_pending("music", reader=reader, batch_size=2)
    assert _states("music") == {"present": 4, "pending": 4, "errors": 0}

    again = lib.extract_pending("music", reader=reader)
    assert (again.processed, again.errors, again.stopped_by) == (4, 0, "complete")


def test_a_tag_read_stopped_part_way_keeps_what_it_read_and_the_next_run_takes_up_the_rest(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec proposals/collection-library.md §3.3 item 3 ("survives reboots, manual stops, and overnight runs": a Ctrl-C in mid-batch)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(6)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    calls: list[Path] = []

    def _reader(path: Path) -> lib.AudioTags:
        if path.name == "03 Song.mp3" and not calls:
            calls.append(path)
            raise KeyboardInterrupt                # the owner stops it, three files into a batch of four
        return lib.AudioTags(artist="Artist", title=path.stem)

    with pytest.raises(KeyboardInterrupt):
        lib.extract_pending("music", reader=_reader, batch_size=4)
    assert _states("music") == {"present": 6, "pending": 3, "errors": 0}      # the three read are kept

    rest = lib.extract_pending("music", reader=_reader, batch_size=4)         # not "busy": the lock was let go
    assert (rest.processed, rest.errors, rest.remaining, rest.stopped_by) == (3, 0, 0, "complete")


def test_the_budget_ends_a_run_also_when_what_it_tried_was_not_there_to_read(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/collection-library.md §3.3 item 3 ("stops cleanly when `--budget` expires": also when the files the run came to were not there to read)"""
    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album {i}/01 Song.mp3": b"x" for i in range(8)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")
    for i in range(6):                             # six albums go after the walk; the share itself is there
        (col_root / f"A/Artist/Album {i}/01 Song.mp3").unlink()

    def _reader(path: Path) -> lib.AudioTags:
        if not path.exists():
            raise OSError(2, "No such file or directory")
        return lib.AudioTags(artist="Artist", title=path.stem)

    clock = iter(float(n) for n in range(1, 1000))            # a second passes at each look at the clock
    with monkeypatch.context() as m:
        m.setattr(lib.time, "monotonic", lambda: next(clock))
        result = lib.extract_pending("music", budget_s=2.5, reader=_reader)
    assert (result.processed, result.unreachable, result.remaining, result.stopped_by) == (0, 3, 8, "budget")
    assert _states("music") == {"present": 8, "pending": 8, "errors": 0}


def test_the_cards_line_counts_a_file_that_failed_as_an_error_and_not_as_tagged(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a failure is never counted as a success: the line the owner reads after a scan says how many files were tagged, and a file closed as an error is not one of them"""
    from xlii.instrument_scripts import library as card

    col_root = tmp_path / "music"
    _make_tree(col_root, {f"A/Artist/Album/0{i} Song.mp3": b"x" for i in range(3)})
    lib.add_collection("music", col_root)
    lib.take_snapshot("music")

    def _reader(path: Path) -> lib.AudioTags:
        if path.name != "01 Song.mp3":
            raise ValueError("can't sync to MPEG frame")
        return lib.AudioTags(artist="Artist", title=path.stem, reader="mutagen")

    monkeypatch.setattr(lib, "tag_reader_available", lambda: True)
    monkeypatch.setattr(lib, "read_audio_tags", _reader)
    said = card.v_scan(_scan_args(collection="music", mode="extract"))
    assert "extract music: 1 tagged, 2 errors, 0 remaining (complete)" in said
    assert _states("music") == {"present": 3, "pending": 0, "errors": 2}


# --------------------------------------------------------------------------- #
#  9. Owner approval door (plan: true on add/scan) & on-air collection mark
# --------------------------------------------------------------------------- #

def test_library_add_and_scan_require_owner_approval_at_the_door(tmp_path: Path, isolated_cfg: Path):
    """source: owner 2026-12-15 speak-easy #49 ('yes to both': library add and scan go through the plan door as tags set does; dj may start neither by itself, while find/browse/playlist/tidbits/audit-tags stay callable)"""
    from xlii import instrument_run as ir
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers.plugins import t_plugin_call

    desk = tmp_path / "desk"
    desk.mkdir()
    col_root = tmp_path / "music"
    _make_tree(col_root, {"T/Tom Petty/Wildflowers/01 Wildflowers.wav": b"fake"})

    manifest = Plugin(id="library").manifest()
    assert manifest.needs_plan(manifest.get_action("add")) is True
    assert manifest.needs_plan(manifest.get_action("scan")) is True
    for open_action in ("collections", "find", "browse", "playlist", "tidbits", "audit-tags"):
        assert manifest.needs_plan(manifest.get_action(open_action)) is False, open_action

    # At the door as the seat dj (without the owner): add and scan are BOTH refused
    dj_ctx = ToolContext(
        console=None, project=SimpleNamespace(project_root=str(desk), root=str(desk), name="desk"),
        cfg=None, clients=None, subscribed_plugins=["library"], seat_name="dj",
    )
    refused_add = t_plugin_call(dj_ctx, {
        "plugin": "library", "action": "add",
        "params": {"name": "music", "root": str(col_root), "on_air": "yes"},
    })
    assert refused_add.is_error is True and "propose_play" in refused_add.content
    assert not lib.catalog_path().exists()

    refused_scan = t_plugin_call(dj_ctx, {
        "plugin": "library", "action": "scan",
        "params": {"collection": "music", "mode": "snapshot"},
    })
    assert refused_scan.is_error is True and "propose_play" in refused_scan.content

    # Directly at run_instrument_action as dj without owner_approved: refused as the owner's line
    rc_no_add, _o, err_no_add = ir.run_instrument_action(
        manifest, manifest.get_action("add"),
        {"name": "music", "root": str(col_root), "on_air": "yes"},
        desk=str(desk), seat="dj", owner_approved=False, timeout=30,
    )
    assert rc_no_add != 0 and "the owner's line" in err_no_add
    rc_no_scan, _o, err_no_scan = ir.run_instrument_action(
        manifest, manifest.get_action("scan"),
        {"collection": "music", "mode": "snapshot"},
        desk=str(desk), seat="dj", owner_approved=False, timeout=30,
    )
    assert rc_no_scan != 0 and "the owner's line" in err_no_scan

    # With the owner's approval (owner_approved=True, as /play sets): both add and scan succeed
    rc_add, out_add, err_add = ir.run_instrument_action(
        manifest, manifest.get_action("add"),
        {"name": "music", "root": str(col_root), "on_air": "yes"},
        desk=str(desk), seat="dj", owner_approved=True, timeout=30,
    )
    assert rc_add == 0, err_add
    assert "on-air" in out_add

    rc_scan, out_scan, err_scan = ir.run_instrument_action(
        manifest, manifest.get_action("scan"),
        {"collection": "music", "mode": "snapshot"},
        desk=str(desk), seat="dj", owner_approved=True, timeout=30,
    )
    assert rc_scan == 0, err_scan
    assert "+1 added" in out_scan

    # Read/search/browse/playlist/tidbits/audit-tags remain directly callable by dj at the door
    for action, params in (
        ("collections", {}),
        ("find", {"query": "Wildflowers"}),
        ("browse", {"what": "artists"}),
        ("playlist", {"name": "petty", "query": "Wildflowers"}),
        ("tidbits", {"scope": "artist", "key": "Tom Petty", "text": "Recorded in 1994.", "source": "owner"}),
        ("audit-tags", {"collection": "music"}),
    ):
        res = t_plugin_call(dj_ctx, {"plugin": "library", "action": action, "params": params})
        assert res.is_error is False, (action, res.content)


def test_radio_bridge_reaches_only_collections_marked_on_air(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: owner 2026-12-15 speak-easy #49 ('yes to both': the station's find and like reach only collections the owner marked for the air; unmarked collections stay off-air by default)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "find_folders", lambda query: [])
    monkeypatch.setattr(radio, "read_ledger", lambda: [])

    memos_root = tmp_path / "memos"
    music_root = tmp_path / "music"
    _make_tree(memos_root, {"Voice/Doctor Visit/01 Private Memo.mp3": b"memo"})
    _make_tree(music_root, {
        "T/Tom Petty/Wildflowers/01 Wildflowers.mp3": b"song",
        "T/Tom Petty/Wildflowers/02 Time to Move On.mp3": b"song2",
    })

    # Register memos with default on_air (off-air!)
    memos_col = lib.add_collection("memos", memos_root)
    assert memos_col["on_air"] is False
    lib.take_snapshot("memos")
    lib.extract_pending("memos", reader=_fake_reader_factory(
        {"01 Private Memo.mp3": lib.AudioTags(artist="Tom Petty", title="Private Memo")}, []
    ))

    # Unmarked collection is completely invisible to radio.find and radio.like
    assert lib.has_catalog(on_air_only=False) is True
    assert lib.has_catalog(on_air_only=True) is False
    assert lib.radio_find_hits("Private Memo") is None
    assert lib.radio_like_tracks(["Tom Petty"]) is None
    assert radio.find("Private Memo", str(desk)) == []
    assert radio.like("Tom Petty", str(desk), rows=[]).tracks == []

    # Register music marked on_air=True alongside unmarked memos
    music_col = lib.add_collection("music", music_root, on_air=True)
    assert music_col["on_air"] is True
    lib.take_snapshot("music")
    lib.extract_pending("music", reader=_fake_reader_factory(
        {
            "01 Wildflowers.mp3": lib.AudioTags(artist="Tom Petty", title="Wildflowers"),
            "02 Time to Move On.mp3": lib.AudioTags(artist="Tom Petty", title="Time to Move On"),
        }, []
    ))

    # Station reaches ONLY music, NEVER memos (even for the same artist!)
    assert lib.radio_find_hits("Private Memo") == []
    assert radio.find("Private Memo", str(desk)) == []
    found_music = radio.find("Wildflowers", str(desk))
    assert sorted(p.name for p, _ in found_music) == ["01 Wildflowers.mp3", "02 Time to Move On.mp3"]
    liked = radio.like("Tom Petty", str(desk), rows=[])
    assert sorted(p.name for p in liked.tracks) == ["01 Wildflowers.mp3", "02 Time to Move On.mp3"]
    assert all("Private Memo" not in p.name for p in liked.tracks)

    # Re-adding music without on_air preserves on_air=True; explicit on_air=False takes it off the air
    assert lib.add_collection("music", music_root)["on_air"] is True
    assert lib.add_collection("music", music_root, on_air=False)["on_air"] is False
    assert lib.radio_find_hits("Wildflowers") is None
    assert radio.find("Wildflowers", str(desk)) == []


# --------------------------------------------------------------------------- #
#  10. review of the approval door and the on-air mark (2026-12-15, speak-easy #49)
# --------------------------------------------------------------------------- #

def _dj_at(desk: Path):
    """The seat dj at the door, playing from *desk* (a real project desk, not the Home desk)."""
    from xlii.tool_context import ToolContext

    return ToolContext(
        console=None, project=SimpleNamespace(project_root=str(desk), root=str(desk), name="desk"),
        cfg=None, clients=None, subscribed_plugins=["library"], seat_name="dj",
    )


def _m3u_names(path: Path) -> list[str]:
    return [Path(x).name for x in path.read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]


def test_a_setlist_in_the_stations_folder_takes_only_collections_marked_for_the_air(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #49 (dispatch 2026-12-15 17:12 CST, the owner's "yes to both": "With a catalog, the radio's find and like reach only collections so marked; a collection is not for the air until the owner says so.")"""
    from xlii import instrument_run as ir
    from xlii.tool_handlers.plugins import t_plugin_call

    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "find_folders", lambda query: [])
    monkeypatch.setattr(radio, "read_ledger", lambda: [])
    music_root, memos_root = tmp_path / "music", tmp_path / "memos"
    _make_tree(music_root, {"A/Abba/Arrival/02 Money Money Money.mp3": b"song"})
    _make_tree(memos_root, {"2026/voice memo about the bank and money.mp3": b"memo"})
    lib.add_collection("music", music_root, on_air=True)
    lib.add_collection("memos", memos_root)
    for name in ("music", "memos"):
        lib.take_snapshot(name)
        lib.extract_pending(name, reader=_fake_reader_factory({}, []))
    station_lists = desk / ".xlii" / "agents" / "dj" / "setlist"
    dj = _dj_at(desk)

    # dj asks for a setlist of what is only in the collection that is not for the air: none is written
    only_off = t_plugin_call(dj, {"plugin": "library", "action": "playlist", "params": {"name": "private", "query": "bank"}})
    assert only_off.failed is True and "[library.playlist failed]" in only_off.content
    assert "not marked for the air" in only_off.content and "memos" in only_off.content
    assert not (station_lists / "private.m3u").exists()
    assert radio.find("bank", str(desk)) == []

    # words in both collections: the setlist holds the on-air track alone, and the answer says what it left out
    both = t_plugin_call(dj, {"plugin": "library", "action": "playlist", "params": {"name": "mixed", "query": "money"}})
    assert both.is_error is False, both.content
    assert _m3u_names(station_lists / "mixed.m3u") == ["02 Money Money Money.mp3"]
    assert "left out, not marked for the air: memos" in both.content
    # so the station, which reads that folder as its own, still cannot reach the memo
    assert radio.find("bank", str(desk)) == []
    assert all("memo" not in p.name for p in radio.library(str(desk)))
    assert [p.name for p in radio.tracks_for("mixed", str(desk))] == ["02 Money Money Money.mp3"]

    # a setlist that is not in the station's folder takes any collection: the owner's own line
    manifest = Plugin(id="library").manifest()
    rc, out, err = ir.run_instrument_action(
        manifest, manifest.get_action("playlist"), {"name": "mine", "query": "bank"},
        desk=str(desk), seat="owner", owner_approved=True, timeout=30,
    )
    assert rc == 0, err
    mine = desk / ".xlii" / "agents" / "owner" / "setlist" / "mine.m3u"
    assert _m3u_names(mine) == ["voice memo about the bank and money.mp3"]
    assert "left out" not in out
    assert radio.find("bank", str(desk)) == []

    # once the owner marks the collection for the air, dj's setlist takes it and the station finds it
    lib.add_collection("memos", memos_root, on_air=True)
    marked = t_plugin_call(dj, {"plugin": "library", "action": "playlist", "params": {"name": "private", "query": "bank"}})
    assert marked.is_error is False, marked.content
    assert _m3u_names(station_lists / "private.m3u") == ["voice memo about the bank and money.mp3"]
    assert "left out" not in marked.content
    assert [p.name for p, _label in radio.find("bank", str(desk))] == ["voice memo about the bank and money.mp3"]


def test_the_playlists_radio_line_names_a_list_the_radio_can_start(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant what the card's answer tells the reader to type works as typed: a list=<name> the radio resolves, or the list's path where the radio would not find the name"""
    from xlii import instrument_run as ir

    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "find_folders", lambda query: [])
    monkeypatch.setattr(radio, "read_ledger", lambda: [])
    music_root, memos_root = tmp_path / "music", tmp_path / "memos"
    _make_tree(music_root, {"A/Abba/Arrival/02 Money Money Money.mp3": b"song"})
    _make_tree(memos_root, {"2026/voice memo about the bank.mp3": b"memo"})
    lib.add_collection("music", music_root, on_air=True)
    lib.add_collection("memos", memos_root)
    for name in ("music", "memos"):
        lib.take_snapshot(name)
        lib.extract_pending(name, reader=_fake_reader_factory({}, []))
    manifest = Plugin(id="library").manifest()

    def _playlist(seat: str, name: str, query: str) -> str:
        rc, out, err = ir.run_instrument_action(
            manifest, manifest.get_action("playlist"), {"name": name, "query": query},
            desk=str(desk), seat=seat, owner_approved=seat == "owner", timeout=30,
        )
        assert rc == 0, err
        return out

    def _radio_list(out: str) -> str:
        return out.split("radio start list=", 1)[1].split(" · ", 1)[0]

    # dj's own list is in the folder the radio reads: its bare name starts it
    by_dj = _playlist("dj", "abba", "money")
    assert _radio_list(by_dj) == "abba"
    assert [p.name for p in radio.tracks_for("abba", str(desk))] == ["02 Money Money Money.mp3"]

    # the owner's own line writes to the owner's folder, where the radio does not look for a name
    by_owner = _playlist("owner", "mine", "money")
    assert radio.tracks_for("mine", str(desk)) == []
    named = _radio_list(by_owner)
    assert named == str(desk / ".xlii" / "agents" / "owner" / "setlist" / "mine.m3u")
    assert [p.name for p in radio.tracks_for(named, str(desk))] == ["02 Money Money Money.mp3"]
    assert radio.resolve_list(named, str(desk)).is_file()

    # a list that holds a collection not marked for the air is not offered to the radio at all
    private = _playlist("owner", "private", "bank")
    assert "radio start" not in private
    assert "not for the radio: it holds memos (not marked for the air)" in private
    assert "play on speakers: mpv load-list path=" in private


# --------------------------------------------------------------------------- #
#  11. Station on-air path guard & older-catalog migration (speak-easy #49)
# --------------------------------------------------------------------------- #

def test_older_catalog_migrates_on_air_column_and_find_labels_off_air(
    tmp_path: Path, isolated_cfg: Path
):
    """source: review 2026-12-15 speak-easy #49 (older-catalog ALTER TABLE on_air migration exercised under test, and dj's library find marks off-air items so dj sees the mark)"""
    from xlii.instrument_scripts import library as card

    memos_root = (tmp_path / "memos").resolve()
    music_root = (tmp_path / "music").resolve()
    _make_tree(memos_root, {"Voice/01 Diary.mp3": b"m"})
    _make_tree(music_root, {"A/Artist/Album/01 Song.mp3": b"s"})

    # Build an older-schema catalog.sqlite lacking the on_air column
    db = lib.catalog_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.executescript(
        """
        CREATE TABLE collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            root TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'audio',
            include_json TEXT NOT NULL DEFAULT '[]',
            exclude_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'ready',
            last_snapshot_id INTEGER,
            last_snapshot_at REAL,
            created_at REAL NOT NULL
        );
        """
    )
    con.execute(
        "INSERT INTO collections(name, root, kind, created_at) VALUES (?, ?, 'audio', ?)",
        ("memos", str(memos_root), time.time()),
    )
    con.commit()
    con.close()

    # Even read-only before migration, policy treats the older row as off-air (fail closed)
    ok_pre, why_pre = lib.radio_path_allowed(memos_root / "Voice/01 Diary.mp3")
    assert ok_pre is False and "memos" in why_pre and "not marked for the air" in why_pre

    # Opening read-write runs the ALTER TABLE migration, defaulting existing rows to on_air=0
    con2 = lib.open_catalog()
    try:
        cols = {str(r[1]) for r in con2.execute("PRAGMA table_info(collections)").fetchall()}
        assert "on_air" in cols
    finally:
        con2.close()
    assert lib.get_collection("memos")["on_air"] is False

    # Add an on-air collection beside it, snapshot both, and verify library find labels [off-air]
    lib.add_collection("music", music_root, on_air=True)
    lib.take_snapshot("memos")
    lib.take_snapshot("music")

    find_args = SimpleNamespace(
        query="", artist="", album="", genre="", year="", year_min="", year_max="",
        media_class="", collection="", max_duration="", min_duration="", limit="30",
    )
    out = card.v_find(find_args)
    lines = out.splitlines()
    diary_line = next(ln for ln in lines if "01 Diary.mp3" in ln)
    song_line = next(ln for ln in lines if "01 Song.mp3" in ln)
    assert "[off-air]" in diary_line
    assert "[off-air]" not in song_line


def test_station_on_air_policy_no_catalog_unscanned_nested_excludes_and_symlinks(
    tmp_path: Path, isolated_cfg: Path
):
    """source: spec speak-easy #49 (dispatch 2026-12-15 18:53 CST: no catalog keeps playing as today; unscanned files under an on_air=yes root play immediately; off-air, excluded, nested off-air, symlinked, and unregistered paths are refused)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    share = (tmp_path / "share").resolve()
    music = share / "music"
    memos = share / "memos"
    stray = (tmp_path / "stray").resolve()
    _make_tree(music, {
        "Rock/01 Fresh Unscanned.mp3": b"a",
        "trashbox/02 Excluded.mp3": b"b",
        "Private/03 Nested Off.mp3": b"c",
    })
    _make_tree(memos, {
        "04 Doctor Note.mp3": b"d",
        "PublicClip/05 Nested On.mp3": b"e",
    })
    _make_tree(stray, {"06 Unregistered.mp3": b"f"})

    # 1. No catalog on the box: guard inactive, every playable file allowed
    assert lib.load_air_policy() is None
    for p in (
        music / "Rock/01 Fresh Unscanned.mp3",
        memos / "04 Doctor Note.mp3",
        stray / "06 Unregistered.mp3",
    ):
        assert radio.path_on_air(p) == (True, "")

    # 2. Empty catalog (0 registered collections): still inactive
    con = lib.open_catalog()
    con.close()
    assert lib.load_air_policy() is None
    assert radio.path_on_air(stray / "06 Unregistered.mp3") == (True, "")

    # 3. Register collections WITHOUT running library scan (unscanned!)
    lib.add_collection("music", music, exclude=["trashbox"], on_air=True)
    lib.add_collection("private_sub", music / "Private", on_air=False)
    lib.add_collection("memos", memos, on_air=False)
    lib.add_collection("public_clip", memos / "PublicClip", on_air=True)

    # Unscanned file under on_air=yes root is allowed immediately
    assert radio.path_on_air(music / "Rock/01 Fresh Unscanned.mp3") == (True, "")
    # Excluded subpath of on_air=yes collection is refused
    ok_exc, why_exc = radio.path_on_air(music / "trashbox/02 Excluded.mp3")
    assert ok_exc is False and "excluded" in why_exc and "music" in why_exc
    # Nested off-air collection inside on_air=yes parent is refused (deepest root wins)
    ok_nest_off, why_nest_off = radio.path_on_air(music / "Private/03 Nested Off.mp3")
    assert ok_nest_off is False and "private_sub" in why_nest_off
    # Off-air collection is refused
    ok_memo, why_memo = radio.path_on_air(memos / "04 Doctor Note.mp3")
    assert ok_memo is False and "memos" in why_memo and "not marked for the air" in why_memo
    # Nested on_air=yes inside off-air parent is allowed (deepest root wins)
    assert radio.path_on_air(memos / "PublicClip/05 Nested On.mp3") == (True, "")
    # File outside all registered collections is refused plainly
    ok_stray, why_stray = radio.path_on_air(stray / "06 Unregistered.mp3")
    assert ok_stray is False and "not in any collection marked for the air" in why_stray

    # Symlink placed inside on_air=yes pointing to off-air file is caught via realpath
    link = music / "Rock/99 Sneaky Link.mp3"
    link.symlink_to(memos / "04 Doctor Note.mp3")
    ok_link, why_link = radio.path_on_air(link)
    assert ok_link is False and "memos" in why_link

    # Walking music/ for the station returns ONLY the on-air file (excludes trashbox, Private, and symlink)
    allowed_dir, refused_dir = radio.folder_tracks_for_station(music)
    assert allowed_dir == [music / "Rock/01 Fresh Unscanned.mp3"]
    assert len(refused_dir) >= 1

    # Corrupt catalog fails closed rather than letting off-air audio through
    lib.catalog_path().write_bytes(b"not a sqlite file")
    ok_bad, why_bad = radio.path_on_air(music / "Rock/01 Fresh Unscanned.mp3")
    assert ok_bad is False and "unreadable" in why_bad


def test_station_refuses_off_air_paths_across_every_road(
    tmp_path: Path, isolated_cfg: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """source: owner 2026-12-15 speak-easy #49 ('yes to all three': with a catalog on the box, the station refuses any file outside an on_air collection across start, play, queue, setlists, serve, control HTTP, request line, dj_remote, find, like, and Station._play)"""
    import json
    import threading
    import urllib.error
    import urllib.request

    from xlii import dj_remote, instrument_run as ir
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as rcard
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers import radio_line

    desk = tmp_path / "desk"
    desk.mkdir()
    music = (tmp_path / "music").resolve()
    memos = (tmp_path / "memos").resolve()
    _make_tree(music, {"Rock/01 Good Song.mp3": b"song"})
    _make_tree(memos, {"2026/01 Secret Memo.mp3": b"memo"})
    good = music / "Rock/01 Good Song.mp3"
    secret = memos / "2026/01 Secret Memo.mp3"
    link_in_music = music / "Rock/02 Link To Secret.mp3"
    link_in_music.symlink_to(secret)

    lib.add_collection("music", music, on_air=True)
    lib.add_collection("memos", memos, on_air=False)

    # Hand-crafted setlists: one all-off-air, one mixed, one inside dj's setlist dir
    dj_lists = desk / ".xlii" / "agents" / "dj" / "setlist"
    dj_lists.mkdir(parents=True)
    off_m3u = dj_lists / "secret-list.m3u"
    off_m3u.write_text(f"#EXTM3U\n{secret}\n", encoding="utf-8")
    mixed_m3u = tmp_path / "mixed.m3u"
    mixed_m3u.write_text(f"#EXTM3U\n{good}\n{secret}\n", encoding="utf-8")

    # 1. Card v_start: folder=, list=<name>, and list=<path> all refuse off-air plainly
    def base_ns(**kw: object) -> SimpleNamespace:
        defaults: dict[str, object] = {
            "desk": str(desk), "list": "", "folder": "", "shuffle": "", "port": "", "talk": "", "item": "",
            "live_dj": "", "songs": "", "length": "", "vibe": "", "mode": "", "query": "",
        }
        defaults.update(kw)
        return SimpleNamespace(**defaults)
    with pytest.raises(Refusal, match="memos.*not marked for the air"):
        rcard.v_start(base_ns(folder=str(memos)))
    with pytest.raises(Refusal, match="memos.*not marked for the air"):
        rcard.v_start(base_ns(list="secret-list"))
    with pytest.raises(Refusal, match="memos.*not marked for the air"):
        rcard.v_start(base_ns(list=str(off_m3u)))

    # 2. radio.serve CLI refuses --folder and --list with exit 1 and clear stderr
    assert radio.serve(["--folder", str(memos)]) == 1
    assert "memos" in capsys.readouterr().err
    assert radio.serve(["--list", str(off_m3u)]) == 1
    assert "memos" in capsys.readouterr().err

    # 3. radio.find and radio.like ignore off-air tracks even in plays.jsonl, library.json, or hand-crafted m3u
    monkeypatch.setattr(radio, "read_ledger", lambda: [
        {"track": str(secret), "artist": "Secret Artist", "title": "Secret Memo", "how": "played", "played_s": 100, "at": time.time()},
    ])
    monkeypatch.setattr(radio, "read_index", lambda: {
        "roots": {str(tmp_path): {"built": time.time(), "dirs": ["memos/2026", "music/Rock"]}},
    })
    assert all("memos" not in str(p) and "secret-list" not in str(p) for p, _ in radio.find("secret", str(desk)))
    assert all("memos" not in str(p) for p, _, _ in radio.find_folders("2026"))
    assert radio.like("Secret Artist", str(desk), rows=radio.read_ledger()).tracks == []
    with pytest.raises(ValueError, match="memos.*not marked for the air"):
        radio.like(str(secret), str(desk), rows=[])
    with pytest.raises(ValueError, match="memos.*not marked for the air"):
        radio.like("secret-list", str(desk), rows=[])

    # 4. Request line (radio_line.t_radio_play while radio is OFF) refuses single off-air file or symlink
    #    WITHOUT starting any station on its parent folder!
    started_procs: list[object] = []
    req_ctx = ToolContext(
        console=None, project=SimpleNamespace(project_root=str(desk), root=str(desk), name="desk"),
        cfg=None, clients=None, subscribed_plugins=["radio"], seat_name="dj",
    )
    with monkeypatch.context() as m:
        m.setattr(rcard.subprocess, "Popen", lambda *a, **k: started_procs.append(a))
        res_off = radio_line.t_radio_play(req_ctx, {"item": str(secret)})
        assert res_off.is_error is True and "memos" in res_off.content and "REFUSED" in res_off.content
        res_sym = radio_line.t_radio_play(req_ctx, {"item": str(link_in_music)})
        assert res_sym.is_error is True and "memos" in res_sym.content and "REFUSED" in res_sym.content
        assert started_procs == []

    # 5. dj_remote phone presses refuse off-air setlist/folder/like
    _ack, line_start = dj_remote.run("start", {"item": str(memos)}, who="owner@box")
    assert "memos" in line_start and "not marked for the air" in line_start
    _ack, line_like = dj_remote.run("like", {"item": str(secret)}, who="owner@box")
    assert "memos" in line_like and "not marked for the air" in line_like

    # 6. Running Station (ephemeral loopback port, fake encoder) — test /control/play, /control/queue,
    #    v_play, v_queue, request line while ON, direct Station.switch/queue, and mid-run on_air flip!
    encoded: list[Path] = []
    logs: list[str] = []

    def _fake_enc(track: Path) -> list[str]:
        encoded.append(track)
        return [sys.executable, "-c", "import sys, time; sys.stdout.buffer.write(b'mp3'); sys.stdout.buffer.flush(); time.sleep(0.15)"]

    station = radio.Station(
        [good, secret], radio.Settings(port=0, idle_minutes=5),
        source="test", encoder=_fake_enc, binds=["127.0.0.1"], log=logs.append,
    )
    # Station.__init__ already filtered secret out
    assert station.tracks == [good]
    station.token = "tok-test"
    station.open()
    t = threading.Thread(target=station.run, daemon=True)
    t.start()
    try:
        st_doc = {"pid": os.getpid(), "port": station.port, "token": station.token, "binds": ["127.0.0.1"], "desk": str(desk)}
        monkeypatch.setattr(radio, "read_state", lambda: st_doc)

        # Card v_play and v_queue refuse off-air path, folder, and setlist plainly
        for bad_item in (str(secret), str(memos), "secret-list", str(link_in_music)):
            with pytest.raises(Refusal, match="memos.*not marked for the air"):
                rcard.v_play(base_ns(item=bad_item))
            with pytest.raises(Refusal, match="memos.*not marked for the air"):
                rcard.v_queue(base_ns(item=bad_item))

        # Mixed setlist plays/queues ONLY good and notes 1 off-air left out
        q_said = rcard.v_queue(base_ns(item=str(mixed_m3u)))
        assert "queued 1 track" in q_said and "1 off-air left out" in q_said
        assert list(station.upnext) == [good]
        station.clear()

        # Request line while ON refuses off-air play & queue
        res_on_play = radio_line.t_radio_play(req_ctx, {"item": str(secret)})
        assert res_on_play.is_error is True and "memos" in res_on_play.content
        res_on_q = radio_line.t_radio_queue(req_ctx, {"item": str(secret)})
        assert res_on_q.is_error is True and "memos" in res_on_q.content

        # Direct loopback /control/play and /control/queue bypass attempt -> HTTP 403 Forbidden
        for endpoint in ("play", "queue"):
            req = urllib.request.Request(
                f"http://127.0.0.1:{station.port}/control/{endpoint}",
                data=json.dumps({"paths": [str(secret)], "source": "sneaky"}).encode(),
                method="POST",
                headers={"X-Radio-Token": station.token, "Content-Type": "application/json"},
            )
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=5)  # noqa: S310 — loopback test
            assert exc.value.code == 403
            err_doc = json.loads(exc.value.read().decode())
            assert "memos" in err_doc["error"] and err_doc["refused"] == 1

        # Direct Station.queue / Station.switch filter off-air paths out
        assert station.queue([secret]) == 0
        assert station.switch([secret], source="sneaky") == 0
        assert station.tracks == [good]
        assert secret not in encoded

        # Mid-run flip: owner takes music off-air while station is running -> _play skips & stops cleanly
        lib.add_collection("music", music, on_air=False)
        station.next()
        deadline = time.monotonic() + 5.0
        while not station.stopping.is_set() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert station.stopping.is_set()
        assert any("skipped off-air track" in ln for ln in logs)
    finally:
        station.stop()
        t.join(timeout=3)

    # 7. Home speaker helper (mpv save-list) stays unaffected for off-air collections
    assert ir._m3u_tracks(str(memos)) == [str(secret)]


def test_a_collection_not_for_the_air_keeps_its_whole_folder_off_it(tmp_path: Path, isolated_cfg: Path):
    """source: spec speak-easy #49 (market 2026-12-15 19:11 CST: "Path under an `on_air=no` collection root (scanned or unscanned): refused plainly"; dispatch 18:53 CST: the station takes a file only if it belongs to a collection marked `on_air`)"""
    music = (tmp_path / "share" / "Audio").resolve()
    _make_tree(music, {
        "Rock/01 Song.mp3": b"a",
        "Private/02 Memo.mp3": b"b",
        "Private/old/03 Older Memo.mp3": b"c",
        "Private/voice/04 Voice.mp3": b"d",
    })
    lib.add_collection("music", music, on_air=True)

    # the private folder's own catalog leaves `old` out: that is about what it scans, not about the air
    lib.add_collection("private", music / "Private", exclude=["old"], on_air=False)
    for rel in ("Private/02 Memo.mp3", "Private/old/03 Older Memo.mp3", "Private/voice/04 Voice.mp3"):
        ok, why = radio.path_on_air(music / rel)
        assert ok is False and "'private'" in why and "not marked for the air" in why, (rel, why)
    assert radio.path_on_air(music / "Rock/01 Song.mp3") == (True, "")
    pol = lib.load_air_policy()
    assert pol is not None and not pol.folder_may_hold_on_air(music / "Private" / "old")
    assert radio.folder_tracks_for_station(music)[0] == [music / "Rock/01 Song.mp3"]

    # the same with the private folder's catalog taking one subfolder only
    lib.add_collection("private", music / "Private", include=["voice"], exclude=[], on_air=False)
    for rel in ("Private/02 Memo.mp3", "Private/old/03 Older Memo.mp3", "Private/voice/04 Voice.mp3"):
        assert radio.path_on_air(music / rel)[0] is False, rel
    pol = lib.load_air_policy()
    assert pol is not None and not pol.folder_may_hold_on_air(music / "Private" / "old")
    assert radio.folder_tracks_for_station(music)[0] == [music / "Rock/01 Song.mp3"]

    # an on-air collection's own exclude still takes a subfolder off the air
    lib.add_collection("music", music, exclude=["Rock"], on_air=True)
    ok, why = radio.path_on_air(music / "Rock/01 Song.mp3")
    assert ok is False and "excluded" in why


def test_a_folder_of_links_into_an_on_air_collection_plays_all_of_them(tmp_path: Path, isolated_cfg: Path):
    """source: spec speak-easy #49 (dispatch 2026-12-15 18:53 CST: "Do not break a station that works now"; a link is judged by the file it leads to, in a folder as in a setlist)"""
    music = (tmp_path / "music").resolve()
    _make_tree(music, {f"Rock/0{i} Song.mp3": b"a" for i in range(1, 5)})
    memos = (tmp_path / "memos").resolve()
    _make_tree(memos, {"01 Memo.mp3": b"m"})
    fav = (tmp_path / "favourites").resolve()
    (fav / "more").mkdir(parents=True)
    for i in (1, 2, 3):
        (fav / f"0{i} Song.mp3").symlink_to(music / f"Rock/0{i} Song.mp3")
    (fav / "more" / "04 Song.mp3").symlink_to(music / "Rock/04 Song.mp3")
    (fav / "more" / "09 Memo.mp3").symlink_to(memos / "01 Memo.mp3")
    assert len(radio.folder_tracks_for_station(fav)[0]) == 5          # no catalog: as today

    lib.add_collection("music", music, on_air=True)
    lib.add_collection("memos", memos, on_air=False)
    allowed, refused = radio.folder_tracks_for_station(fav)
    assert allowed == [fav / "01 Song.mp3", fav / "02 Song.mp3", fav / "03 Song.mp3", fav / "more" / "04 Song.mp3"]
    assert [p for p, _why in refused] == [fav / "more" / "09 Memo.mp3"]
    assert radio.folder_tracks_for_station(fav, limit=1)[0] == [fav / "01 Song.mp3"]
    # the same links as a setlist were whole already
    assert radio.filter_on_air([fav / "01 Song.mp3", fav / "more" / "04 Song.mp3"])[0] == [
        fav / "01 Song.mp3", fav / "more" / "04 Song.mp3",
    ]


def test_the_line_a_refusal_says_to_type_marks_the_collection_and_changes_nothing_else(tmp_path: Path, isolated_cfg: Path):
    """source: invariant what a refusal tells the reader to type works as typed: `library add` replaces a collection's kind, include and exclude with what the line names, so the line that marks a collection for the air names them (speak-easy #49)"""
    from argparse import Namespace

    from xlii import instrument_run as ir
    from xlii.instrument_scripts import library as card

    music = (tmp_path / "My Share" / "Audio").resolve()          # a root with a space in it
    _make_tree(music, {"Rock/01 Song.mp3": b"a", "TBS/02 Kept Back.mp3": b"b", "Old Tapes/03 Tape.mp3": b"c"})
    lib.add_collection("music", music, kind="generic", exclude=["TBS", "Old Tapes"], on_air=False)

    ok, why = radio.path_on_air(music / "Rock/01 Song.mp3")
    assert ok is False and "mark it with: " in why
    line = why.split("mark it with: ", 1)[1].rsplit(")", 1)[0]
    instrument, steps = ir.parse_play_line(line.removeprefix("/play "))
    assert instrument == "library" and [action for action, _ in steps] == ["add"]
    params = steps[0][1]
    card.v_add(Namespace(**{"name": "", "root": "", "kind": "", "include": "", "exclude": "", "on_air": "", **params}))

    col = lib.get_collection("music")
    assert col["on_air"] is True
    assert col["exclude"] == ["TBS", "Old Tapes"] and col["include"] == [] and col["kind"] == "generic"
    assert radio.path_on_air(music / "Rock/01 Song.mp3") == (True, "")
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3")[0] is False
    assert radio.path_on_air(music / "Old Tapes/03 Tape.mp3")[0] is False

    # the same for a collection that takes named folders only
    lib.add_collection("music", music, kind="generic", include=["Rock"], on_air=False)
    line = radio.path_on_air(music / "Rock/01 Song.mp3")[1].split("mark it with: ", 1)[1].rsplit(")", 1)[0]
    params = ir.parse_play_line(line.removeprefix("/play "))[1][0][1]
    card.v_add(Namespace(**{"name": "", "root": "", "kind": "", "include": "", "exclude": "", "on_air": "", **params}))
    assert lib.get_collection("music")["include"] == ["Rock"]
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3")[0] is False

    # a folder in no collection: the line names its folder in a way the door can read
    stray = (tmp_path / "Loose Files").resolve()
    _make_tree(stray, {"09 Loose.mp3": b"z"})
    why = radio.path_on_air(stray / "09 Loose.mp3")[1]
    line = why.split("mark its folder with: ", 1)[1].rsplit(")", 1)[0]
    assert ir.parse_play_line(line.removeprefix("/play "))[1][0][1]["root"] == str(stray)


def test_a_second_add_keeps_what_the_collection_leaves_out_until_the_line_names_it(tmp_path: Path, isolated_cfg: Path):
    """source: owner 2026-12-15 "i agree on the exclusions being upheld on multiple library adds" (speak-easy #49)"""
    from argparse import Namespace

    from xlii.instrument_scripts import library as card

    music = (tmp_path / "Audio").resolve()
    _make_tree(music, {"Rock/01 Song.mp3": b"a", "TBS/02 Kept Back.mp3": b"b", "Old Tapes/03 Tape.mp3": b"c"})

    def add(**params: str) -> str:
        """`library add` through the card's own door; a parameter left out arrives empty, as the card sends it."""
        return card.v_add(Namespace(**{"name": "music", "root": str(music), "kind": "audio",
                                       "include": "", "exclude": "", "on_air": "", **params}))

    add(exclude="TBS,Old Tapes")
    # the short line typed from memory: it marks the collection and names no exclude
    said = add(on_air="yes")
    col = lib.get_collection("music")
    assert col["on_air"] is True and col["exclude"] == ["TBS", "Old Tapes"]
    assert "exclude=TBS,Old Tapes" in said                  # the answer shows what the collection still keeps back
    assert radio.path_on_air(music / "Rock/01 Song.mp3") == (True, "")
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3")[0] is False
    assert radio.path_on_air(music / "Old Tapes/03 Tape.mp3")[0] is False
    # any number of adds later, and a scan takes in none of it
    add()
    add(on_air="yes")
    assert lib.get_collection("music")["exclude"] == ["TBS", "Old Tapes"]
    lib.take_snapshot("music")
    assert [hit["rel_path"] for hit in lib.find_items(collection="music")] == ["Rock/01 Song.mp3"]

    # the owner's line names them: they change to what it names
    add(exclude="TBS")
    assert lib.get_collection("music")["exclude"] == ["TBS"]
    assert radio.path_on_air(music / "Old Tapes/03 Tape.mp3") == (True, "")
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3")[0] is False
    # and the one word `none` is how the line says there are none any more
    said = add(exclude="none")
    assert lib.get_collection("music")["exclude"] == [] and "exclude=" not in said
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3") == (True, "")

    # the named folders a collection takes are kept the same way: dropping them would widen it to its whole root
    add(include="Rock")
    said = add(on_air="yes")
    assert lib.get_collection("music")["include"] == ["Rock"] and "include=Rock" in said
    assert radio.path_on_air(music / "TBS/02 Kept Back.mp3")[0] is False
    add(include="none")
    assert lib.get_collection("music")["include"] == []

    # the catalog's own call: nothing named keeps, a list replaces, an empty list clears
    lib.add_collection("music", music, exclude=["TBS"])
    assert lib.add_collection("music", music)["exclude"] == ["TBS"]
    assert lib.add_collection("music", music, exclude=["Old Tapes"])["exclude"] == ["Old Tapes"]
    assert lib.add_collection("music", music, exclude=[])["exclude"] == []
    # a folder really named none is written with its slash
    assert card._opt_csv_list("none/") == ["none/"] and card._opt_csv_list(" NONE ") == [] and card._opt_csv_list("") is None
