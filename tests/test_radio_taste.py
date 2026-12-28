"""The radio's taste (proposals/radio.md R3): a play ledger code writes, and
``like=`` building a setlist from it and the tags — shown, never played."""

from __future__ import annotations

import io
import contextlib
import sys
import threading
import time
from pathlib import Path

import pytest

from xlii import radio
from xlii.instrument_scripts import radio as card

NOW = 1_800_000_000.0


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Five tracks with tags read from their names (no mutagen needed):
    ``Artist - Title.mp3``."""
    music = tmp_path / "music"
    music.mkdir()
    names = ["Nina - Feeling Good", "Nina - Sinnerman", "Nina - Wild Is the Wind", "Bill - Lovely Day",
             "Bill - Ain't No Sunshine"]
    for n in names:
        (music / f"{n}.mp3").write_bytes(b"ID3")

    def tags(path: Path):
        artist, _, title = path.stem.partition(" - ")
        return (artist, title) if title else ("", path.stem)

    monkeypatch.setattr(radio, "track_tags", tags)
    return {n.split(" - ", 1)[1]: music / f"{n}.mp3" for n in names}


def _row(path, how, played_s, at=NOW - 3600):
    a, t = radio.track_tags(path)
    return {"at": at, "track": str(path), "artist": a, "title": t, "played_s": played_s, "how": how,
            "by_hand": False, "source": "test"}


def test_a_track_skipped_early_three_times_this_week_is_not_picked_for_its_artist(library, tmp_path):
    """source: spec proposals/radio.md R3 gate (a track skipped three times in its first 30 s across a week is not picked by station like= for that artist)"""
    rows = [_row(library["Sinnerman"], "skipped", 12.0) for _ in range(3)]
    rows += [_row(library["Feeling Good"], "played", 230.0), _row(library["Wild Is the Wind"], "played", 300.0),
             _row(library["Lovely Day"], "played", 250.0)]
    got = radio.like("Nina", str(tmp_path), rows=rows, now=NOW)
    assert library["Sinnerman"] not in got.tracks and got.left_out == [(library["Sinnerman"], 3)]
    assert set(got.tracks) == {library["Feeling Good"], library["Wild Is the Wind"]}       # Nina only
    # a skip late in the track, or last week's, says nothing
    late = [_row(library["Sinnerman"], "skipped", 95.0) for _ in range(3)]
    old = [_row(library["Sinnerman"], "skipped", 5.0, at=NOW - 8 * 86400) for _ in range(3)]
    assert library["Sinnerman"] in radio.like("Nina", str(tmp_path), rows=late + old + rows[3:], now=NOW).tracks


def test_like_a_track_or_a_setlist_takes_its_artists_most_played_first(library, tmp_path):
    """source: spec proposals/radio.md decision 5 ("a station like this record" is dj reading that ledger and the tags)"""
    rows = [_row(library["Wild Is the Wind"], "played", 300.0)] * 3 + [_row(library["Feeling Good"], "played", 1.0)]
    got = radio.like(str(library["Sinnerman"]), str(tmp_path), folder=str(library["Sinnerman"].parent), rows=rows, now=NOW)
    assert got.tracks[0] == library["Sinnerman"]                          # the record asked for, first
    assert got.tracks[1] == library["Wild Is the Wind"] and got.artists == ["Nina"]
    lists = tmp_path / ".xlii" / "agents" / "dj" / "setlist"
    lists.mkdir(parents=True)
    (lists / "sunday.m3u").write_text(f"#EXTM3U\n{library['Lovely Day']}\n")
    got = radio.like("sunday", str(tmp_path), folder=str(library["Lovely Day"].parent), rows=[], now=NOW)
    assert got.seed == "the setlist sunday" and set(got.tracks) == {library["Lovely Day"], library["Ain't No Sunshine"]}


def _card(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = card.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_the_proposed_setlist_is_shown_and_kept_and_nothing_plays(library, tmp_path, monkeypatch):
    """source: spec proposals/radio.md R3 gate (the proposed setlist is shown before a note plays)"""
    monkeypatch.setattr(radio, "read_ledger", lambda path=None: [])
    monkeypatch.setattr(card, "_control", lambda *a, **k: pytest.fail("like touched the station"))
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("like started something"))
    code, out, err = _card(["like", "--desk", str(tmp_path), "--item=Nina", f"--folder={library['Sinnerman'].parent}"])
    assert code == 0, err
    assert out.startswith("like the artist Nina: 3 tracks by Nina") and "NOT playing" in out
    assert "1. Nina — Feeling Good" in out and "start list=like-nina" in out and "on the owner's word" in out
    m3u = tmp_path / ".xlii" / "agents" / "dj" / "setlist" / "like-nina.m3u"
    assert m3u.read_text().splitlines()[1:] == [str(library[t]) for t in ("Feeling Good", "Sinnerman", "Wild Is the Wind")]
    code, _o, err = _card(["like", "--desk", str(tmp_path), "--item=Nobody"])
    assert code == 1 and "nothing like the artist Nobody" in err


def test_the_ledger_is_the_station_processes_and_no_seat_can_write_it(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R3 gate (the ledger is written by the card only — a seat cannot write it)"""
    from xlii.seat_caps import refuse_path

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    assert radio.ledger_path().is_relative_to(tmp_path / "cfg")
    assert refuse_path(radio.ledger_path()) is not None
    radio.ledger_append({"at": NOW, "track": "/m/a.mp3", "how": "played", "played_s": 200.0})
    assert radio.read_ledger() == [{"at": NOW, "track": "/m/a.mp3", "how": "played", "played_s": 200.0}]
    assert (radio.ledger_path().stat().st_mode & 0o777) == 0o600


def test_the_station_writes_a_row_for_each_track_played_skipped_or_queued(tmp_path):
    """source: spec proposals/radio.md decision 5 (records what played, what was skipped and how far in, what the owner queued by hand)"""
    script = tmp_path / "enc.py"
    script.write_text("import sys, time\nfor i in range(30):\n    sys.stdout.buffer.write(b'x' * 256)\n"
                      "    sys.stdout.flush()\n    time.sleep(0.01)\n")
    tracks = []
    for n in ("a", "b", "q"):
        (tmp_path / f"{n}.mp3").write_bytes(b"ID3")
        tracks.append(tmp_path / f"{n}.mp3")
    rows: list[dict] = []
    st = radio.Station(tracks[:2], radio.Settings(port=0), source="t", encoder=lambda t: [sys.executable, str(script)],
                       status=lambda: None, binds=["127.0.0.1"], ledger=rows.append)
    st.open()
    threading.Thread(target=st.run, daemon=True).start()
    deadline = time.time() + 5
    while st.current is None and time.time() < deadline:
        time.sleep(0.01)
    st.queue([tracks[2]])
    st.next()                                   # a: skipped at once
    while len(rows) < 3 and time.time() < deadline + 5:
        time.sleep(0.02)
    st.stop()
    assert rows[0]["track"] == str(tracks[0]) and rows[0]["how"] == "skipped" and rows[0]["played_s"] < 30
    assert rows[1]["track"] == str(tracks[2]) and rows[1]["by_hand"] is True and rows[1]["how"] == "played"
    assert rows[2]["track"] == str(tracks[1]) and rows[2]["how"] == "played" and rows[2]["by_hand"] is False


def test_dj_builds_a_station_like_this_from_the_ledger_and_plays_it_only_on_the_owners_word():
    """source: spec proposals/radio.md R3 (dj builds a setlist from the ledger and tags, shows it, and plays it on the owner's word)"""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["dj"].role
    assert "plugin_call radio like" in role and "only when they say so" in role
    assert "Taste is the ledger's, never your memory; you cannot write it." in role


def test_like_opens_no_ledger_track_for_its_tags_and_asks_only_the_picked_ones_whether_they_are_there(
        library, tmp_path, monkeypatch):
    """source: measured 2026-12-11 on the owner's share (a like of the playing track took 20.7 s: every one of 1,301 ledger tracks was asked whether it is a file, and the 84 with no artist tag were opened again for it; the phone's remote waits 20 s for a button)"""
    untagged = tmp_path / "music" / "no tags here.mp3"
    untagged.write_bytes(b"ID3")
    gone = tmp_path / "music" / "Nina - Gone From The Share.mp3"       # in the ledger, no longer a file
    rows = [_row(library["Feeling Good"], "played", 230.0), _row(library["Lovely Day"], "played", 200.0),
            _row(untagged, "played", 100.0), _row(gone, "played", 100.0)]
    assert rows[2]["artist"] == ""
    opened, asked = [], []
    real_tags = radio.track_tags

    def tags(path):
        opened.append(Path(path).name)
        return real_tags(path)

    real_is_file = Path.is_file

    def is_file(self, *a, **kw):
        if self.suffix == ".mp3":
            asked.append(self.name)
        return real_is_file(self, *a, **kw)

    monkeypatch.setattr(radio, "track_tags", tags)
    monkeypatch.setattr(Path, "is_file", is_file)
    got = radio.like("Nina", str(tmp_path), rows=rows, now=NOW)
    assert got.tracks == [library["Feeling Good"]]            # the one that is gone is not kept
    assert opened == []                                        # the ledger's rows carry the tags, '' too
    assert sorted(asked) == ["Nina - Feeling Good.mp3", "Nina - Gone From The Share.mp3"]
