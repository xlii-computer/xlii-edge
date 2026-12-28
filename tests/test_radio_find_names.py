"""The request line finds an artist however the name is said, and plays what
it found (proposals/radio.md R4): the owner's library files artists last name
first ("Nelson, Willie", "Beatles, The"), and a request says "Willie Nelson",
"the Beatles"."""

from __future__ import annotations

import urllib.request
from types import SimpleNamespace as NS

import pytest

from xlii import radio
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import radio as card


def _library(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    root = tmp_path / "share"
    for rel in ("Music -- A-Z/N/Nelson, Willie/(1975) Red Headed Stranger",
                "Music -- A-Z/B/Beastie Boys/Check Your Head",
                "Music -- A-Z/B/Beastie Boys/The In Sound From Way Out",
                "Music -- A-Z/B/Beatles, The/Revolver",
                "Music -- A-Z/G/Guns 'N' Roses/Lies",
                "Music -- A-Z/W/Who, The/Tommy",
                "Music -- A-Z/T/The The/Dusk",
                "Music -- A-Z/Y/Young, Neil/(2003) - Willie Nelson's Annual Picnic",
                "Music -- Soundtracks/Austin Powers - The Spy Who Shagged Me"):
        (root / rel).mkdir(parents=True)
    for name in ("01 - Time Of The Preacher.mp3", "02 - Blue Eyes Crying In The Rain.mp3"):
        (root / "Music -- A-Z/N/Nelson, Willie/(1975) Red Headed Stranger" / name).write_bytes(b"ID3")
    radio.build_index([root])
    monkeypatch.setattr(radio, "read_ledger", lambda path=None: [])
    return root


def _first(query: str) -> str:
    hits = radio.find_folders(query)
    return hits[0][1] if hits else ""


def test_an_artist_is_found_first_name_first_or_last_name_first(tmp_path, monkeypatch):
    """source: owner 2026-12-08 "I can say 'Willie nelson' and it cant find it. I can say 'Nelson, willie' and it finds it fine cause ive sorted all artist names by last name first\""""
    _library(tmp_path, monkeypatch)
    assert _first("Willie Nelson") == "Music -- A-Z/N/Nelson, Willie"
    assert _first("Nelson, willie") == "Music -- A-Z/N/Nelson, Willie"


def test_the_and_and_in_a_request_do_not_hide_the_artist(tmp_path, monkeypatch):
    """source: owner 2026-12-08 "or.. 'beastie boys, the' type stuff. so it gets lost on those\""""
    _library(tmp_path, monkeypatch)
    assert _first("the beastie boys") == "Music -- A-Z/B/Beastie Boys"      # was its albums with "the" in their names
    assert _first("beastie boys, the") == "Music -- A-Z/B/Beastie Boys"
    assert _first("The Beatles") == "Music -- A-Z/B/Beatles, The"
    assert _first("guns and roses") == "Music -- A-Z/G/Guns 'N' Roses"      # was nothing
    assert _first("the the") == "Music -- A-Z/T/The The"                    # a name of fillers only keeps them


def test_the_folder_named_what_was_asked_comes_before_one_that_holds_the_words(tmp_path, monkeypatch):
    """source: live 2026-12-08 (on the owner's library "the who" answered a soundtrack, "The Spy Who Shagged Me", before the artist's folder)"""
    _library(tmp_path, monkeypatch)
    assert [rel for _p, rel, _k in radio.find_folders("the who")] == [
        "Music -- A-Z/W/Who, The", "Music -- Soundtracks/Austin Powers - The Spy Who Shagged Me"]
    assert _first("willie nelson") == "Music -- A-Z/N/Nelson, Willie"       # not Neil Young's "Willie Nelson's Annual Picnic"


def test_find_starts_each_line_with_the_path_play_takes(tmp_path, monkeypatch):
    """source: live 2026-12-08 (25 dj runs: find answered "folder Music -- A-Z/N/Nelson, Willie … · /mnt/…", dj passed the first of the two paths to play, and the first play was refused in 19 of them)"""
    root = _library(tmp_path, monkeypatch)
    monkeypatch.setattr(radio, "read_state", lambda: None)
    said = card.v_find(NS(query="willie nelson", desk=str(tmp_path)))
    head, first = said.splitlines()[:2]
    assert "each line starts with its path" in head
    assert first.startswith(str(root / "Music -- A-Z/N/Nelson, Willie") + " · folder ")


def test_play_takes_a_folder_by_its_path_below_the_music_root(tmp_path, monkeypatch):
    """source: live 2026-12-08 (radio_play item='Music -- A-Z/N/Nelson, Willie' → "REFUSED: nothing playable": the path was read against dj's desk, where there is no such folder)"""
    root = _library(tmp_path, monkeypatch)
    desk = tmp_path / "desk"
    desk.mkdir()
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1, "token": "t", "desk": str(desk)})
    sent: list = []
    monkeypatch.setattr(card, "_control", lambda st, verb, payload=None: sent.append((verb, payload)) or
                        {"playing": 2, "queued": 2, "upnext": 2})
    album = root / "Music -- A-Z/N/Nelson, Willie/(1975) Red Headed Stranger"
    said = card.v_play(NS(item="Music -- A-Z/N/Nelson, Willie", desk=str(desk), shuffle="yes"))
    assert said.startswith("now playing folder Nelson, Willie — 2 tracks, shuffled")
    verb, payload = sent[0]
    assert verb == "play" and payload["from"] == str(root / "Music -- A-Z/N/Nelson, Willie")
    assert payload["paths"] == [str(album / "01 - Time Of The Preacher.mp3"),
                                str(album / "02 - Blue Eyes Crying In The Rain.mp3")]
    assert card.v_queue(NS(item="Music -- A-Z/N/Nelson, Willie", desk=str(desk))).startswith("queued 2 tracks")


def test_a_path_below_the_music_root_never_climbs_out_of_it(tmp_path, monkeypatch):
    """source: invariant an item that is not an absolute path is looked for under the desk and the music roots, never above them"""
    root = _library(tmp_path, monkeypatch)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "a.mp3").write_bytes(b"ID3")
    desk = tmp_path / "desk"
    desk.mkdir()
    assert radio.item_path("Music -- A-Z/B/Beastie Boys", str(desk)) == root / "Music -- A-Z/B/Beastie Boys"
    assert radio.tracks_for("../elsewhere", str(desk / "nowhere")) == []      # from the desk it is not there …
    assert radio.item_path("../elsewhere", str(desk / "nowhere")) == desk / "nowhere" / ".." / "elsewhere"   # … and no root is tried
    (desk / "Music -- A-Z" / "B" / "Beastie Boys").mkdir(parents=True)
    assert radio.item_path("Music -- A-Z/B/Beastie Boys", str(desk)) == desk / "Music -- A-Z/B/Beastie Boys"   # the desk's own comes first


class _Answer:
    def __init__(self, doc: bytes):
        self.doc = doc

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self.doc


def _station_that_takes(seconds: float, monkeypatch) -> list:
    """A station that answers a control verb only after *seconds*: a wait
    shorter than that times out, as urllib's does."""
    waits: list = []

    def urlopen(req, timeout=None):
        waits.append((req.full_url.rsplit("/", 1)[-1], timeout))
        if timeout is not None and timeout < seconds:
            raise TimeoutError("timed out")
        return _Answer(b'{"playing": 2, "queued": 2, "upnext": 2, "skipped": "a track"}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return waits


def test_play_waits_for_a_station_checking_a_big_folder(tmp_path, monkeypatch):
    """source: live 2026-12-09 (00:17 "Pearl Jam", 3,846 tracks: the station took 6.8 s to look at them, the card gave up at 5 s and dj said "timed out — nothing changed"; Pearl Jam came on 28 s later. The same at 14:56 with Grateful Dead)"""
    root = _library(tmp_path, monkeypatch)
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1, "token": "t", "desk": str(tmp_path)})
    _station_that_takes(7, monkeypatch)
    item = str(root / "Music -- A-Z/N/Nelson, Willie")
    assert card.v_play(NS(item=item, desk=str(tmp_path), shuffle="")).startswith("now playing folder Nelson, Willie")
    assert card.v_queue(NS(item=item, desk=str(tmp_path))).startswith("queued 2 tracks")


def test_a_station_that_has_not_answered_is_not_said_to_have_done_nothing(tmp_path, monkeypatch):
    """source: live 2026-12-09 (the station switched to Pearl Jam after the card stopped waiting: no answer in time is not "nothing changed")"""
    root = _library(tmp_path, monkeypatch)
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1, "token": "t", "desk": str(tmp_path)})
    waits = _station_that_takes(600, monkeypatch)
    with pytest.raises(Refusal) as e:
        card.v_play(NS(item=str(root / "Music -- A-Z/N/Nelson, Willie"), desk=str(tmp_path), shuffle=""))
    assert "has not answered play in 60 s" in str(e.value) and "it may still do it" in str(e.value)
    with pytest.raises(Refusal):
        card.v_next(NS(desk=str(tmp_path)))
    assert waits == [("play", 60), ("next", 5)]      # a skip has nothing to look at: it still answers at once or not at all
