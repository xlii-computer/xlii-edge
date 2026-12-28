"""The tags card's writes — set, batch-set, undo — in place on the owner's
approve, through mutagen (the optional [audio] extra; CI installs it).

Fixtures are built here with mutagen itself (and a hand-built ID3v1 block,
FLAC stream and MP4 skeleton): nothing here needs ffmpeg except the one
test marked for it, which skips where ffmpeg is missing (CI)."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

mutagen = pytest.importorskip("mutagen")

from mutagen import id3  # noqa: E402
from mutagen.flac import FLAC, Picture  # noqa: E402
from mutagen.id3 import ID3  # noqa: E402
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm  # noqa: E402

import xlii.plugin as plugin_mod  # noqa: E402
from xlii import instrument_run as ir  # noqa: E402
from xlii.instrument_scripts import Parser, play  # noqa: E402
from xlii.instrument_scripts import tags as T  # noqa: E402
from xlii.plugin import Plugin  # noqa: E402
from xlii.plugin_manifest import parse_manifest  # noqa: E402
from xlii.stock_seats import STOCK_SEATS  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
as_root = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root writes a 0444 file anyway")


# --- fixtures -------------------------------------------------------------------------------

def _mpeg_frames(n: int = 24) -> bytes:
    """MPEG-1 Layer III frames, 128 kb/s 44.1 kHz (417 bytes each), each with its own payload."""
    return b"".join(b"\xff\xfb\x90\x64" + bytes([(i * 7 + 1) % 256]) * 413 for i in range(n))


def _v1_block(title="V1 Title", artist="V1 Artist", album="V1 Album", year="1996", comment="v1 comment",
              track=7, genre=35) -> bytes:
    def f(s: str, n: int) -> bytes:
        return s.encode("latin-1")[:n].ljust(n, b"\x00")

    return (b"TAG" + f(title, 30) + f(artist, 30) + f(album, 30) + f(year, 4) + f(comment, 28)
            + b"\x00" + bytes([track]) + bytes([genre]))


def make_mp3(path: Path, *, v: int = 3, v1: bool = True) -> Path:
    """An mp3 whose ID3 tag carries what a DJ's library carries: Serato's
    GEOB frames, POPM, UFID, RVA2, two COMMs, USLT, chapters, a picture, TXXX,
    TBPM — and a trailing ID3v1 with a comment, a track and a genre."""
    path.write_bytes(_mpeg_frames())
    enc = 1 if v == 3 else 3
    t = ID3()
    t.add(id3.TIT2(encoding=enc, text=["Old Title"]))
    t.add(id3.TPE1(encoding=enc, text=["Old Artist"]))
    t.add(id3.TALB(encoding=enc, text=["Old Album"]))
    t.add(id3.TPE2(encoding=enc, text=["Old Album Artist"]))
    t.add(id3.TRCK(encoding=enc, text=["3/12"]))
    t.add(id3.TYER(encoding=0, text=["1997"]) if v == 3 else id3.TDRC(encoding=3, text=["1997-05-21"]))
    t.add(id3.TCON(encoding=enc, text=["House"]))
    t.add(id3.TBPM(encoding=enc, text=["124"]))
    t.add(id3.COMM(encoding=enc, lang="eng", desc="", text=["keep me"]))
    t.add(id3.COMM(encoding=enc, lang="eng", desc="iTunNORM", text=[" 00000318 00000317 00001B5E"]))
    t.add(id3.GEOB(encoding=0, mime="application/octet-stream", filename="", desc="Serato Markers2",
                   data=b"\x01\x01" + base64.b64encode(b"CUE\x00" + bytes(range(40)))))
    t.add(id3.GEOB(encoding=0, mime="application/octet-stream", filename="", desc="Serato BeatGrid",
                   data=b"\x01\x00\x00\x00\x00\x01" + struct.pack(">ff", 0.05, 124.0) + b"\x00"))
    t.add(id3.POPM(email="traktor@native-instruments.de", rating=196, count=3))
    t.add(id3.UFID(owner="http://musicbrainz.org", data=b"0f4c5c8a-1111-2222-3333-444455556666"))
    t.add(id3.RVA2(desc="track", channel=1, gain=-3.5, peak=0.9))
    t.add(id3.USLT(encoding=enc, lang="eng", desc="", text="la la la\nla la"))
    t.add(id3.TXXX(encoding=enc, desc="MusicBrainz Album Id", text=["9a8b7c6d"]))
    t.add(id3.APIC(encoding=0, mime="image/png", type=3, desc="cover", data=b"\x89PNG\r\n\x1a\n" + bytes(range(200))))
    t.add(id3.CTOC(element_id="toc", flags=id3.CTOCFlags.TOP_LEVEL | id3.CTOCFlags.ORDERED,
                   child_element_ids=["ch0", "ch1"], sub_frames=[id3.TIT2(encoding=enc, text=["Contents"])]))
    t.add(id3.CHAP(element_id="ch0", start_time=0, end_time=250, sub_frames=[id3.TIT2(encoding=enc, text=["Intro"])]))
    t.add(id3.CHAP(element_id="ch1", start_time=250, end_time=500, sub_frames=[id3.TIT2(encoding=enc, text=["Drop"])]))
    t.save(str(path), v2_version=v, v1=0)
    if v1:
        with path.open("ab") as fh:
            fh.write(_v1_block())
    return path


def _flac_block(code: int, data: bytes, last: bool = False) -> bytes:
    return bytes([code | (0x80 if last else 0)]) + struct.pack(">I", len(data))[1:] + data


def _streaminfo(rate: int = 44100, channels: int = 2, bps: int = 16, total: int = 44100) -> bytes:
    packed = (rate << 44) | ((channels - 1) << 41) | ((bps - 1) << 36) | total
    return struct.pack(">HH", 4096, 4096) + b"\x00\x00\x0e" + b"\x00\x3a\x00" + packed.to_bytes(8, "big") + bytes(range(16))


def _vorbis(vendor: bytes, entries: list[bytes]) -> bytes:
    out = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(entries))
    for e in entries:
        out += struct.pack("<I", len(e)) + e
    return out


def make_flac(path: Path, padding: int = 512) -> Path:
    """STREAMINFO + VORBIS_COMMENT (with BPM and ReplayGain keys) + PICTURE +
    PADDING + frame bytes, by hand."""
    pic = Picture()
    pic.type, pic.mime, pic.desc, pic.width, pic.height, pic.depth = 3, "image/png", "cover", 1, 1, 24
    pic.data = b"\x89PNG\r\n\x1a\n" + bytes(range(120))
    data = b"fLaC" + _flac_block(0, _streaminfo())
    data += _flac_block(4, _vorbis(b"reference libFLAC 1.4.3 20230623", [
        b"TITLE=Old Title", b"ARTIST=Old Artist", b"ALBUM=Old Album", b"ALBUMARTIST=Old Album Artist",
        b"TRACKNUMBER=3", b"TRACKTOTAL=12", b"DATE=1997", b"GENRE=House", b"COMMENT=keep me",
        b"BPM=124", b"REPLAYGAIN_TRACK_GAIN=-6.20 dB", b"REPLAYGAIN_TRACK_PEAK=0.988", b"MUSICBRAINZ_TRACKID=abcd"]))
    data += _flac_block(6, pic.write())
    data += _flac_block(1, b"\x00" * padding, last=True)
    data += b"\xff\xf8\x69\x18" + bytes(range(256)) * 12
    path.write_bytes(data)
    return path


def _atom(name: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + name + payload


def _full(name: bytes, payload: bytes, flags: int = 0) -> bytes:
    return _atom(name, b"\x00" + flags.to_bytes(3, "big") + payload)


def _moov(chunk_offset: int) -> bytes:
    matrix = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    mvhd = _full(b"mvhd", struct.pack(">IIIIIH", 0, 0, 1000, 1000, 0x00010000, 0x0100) + b"\x00" * 10 + matrix
                 + b"\x00" * 24 + struct.pack(">I", 2))
    tkhd = _full(b"tkhd", struct.pack(">IIIII", 0, 0, 1, 0, 1000) + b"\x00" * 8 + struct.pack(">hhhH", 0, 0, 0x0100, 0)
                 + matrix + struct.pack(">II", 0, 0), flags=7)
    mdhd = _full(b"mdhd", struct.pack(">IIIIHH", 0, 0, 44100, 44100, 0x55C4, 0))
    hdlr = _full(b"hdlr", b"\x00" * 4 + b"soun" + b"\x00" * 12 + b"SoundHandler\x00")
    stbl = _atom(b"stbl", _full(b"stsd", struct.pack(">I", 0)) + _full(b"stco", struct.pack(">II", 1, chunk_offset)))
    trak = _atom(b"trak", tkhd + _atom(b"mdia", mdhd + hdlr + _atom(b"minf", stbl)))
    return _atom(b"moov", mvhd + trak)


M4A_AUDIO = bytes(range(256)) * 16


def make_m4a(path: Path, *, moov_last: bool = False, two_mdat: bool = False) -> Path:
    """A hand-built MP4 skeleton (ftyp, moov with one sound trak and its
    stco, mdat) that mutagen.mp4 loads; mutagen then writes the tags —
    tmpo, rtng, cpil, trkn and two freeform ---- atoms among them."""
    ftyp = _atom(b"ftyp", b"M4A " + struct.pack(">I", 512) + b"M4A isommp42")
    mdat = _atom(b"mdat", M4A_AUDIO)
    if moov_last:
        data = ftyp + mdat + _moov(len(ftyp) + 8)
    else:
        size = len(_moov(0))
        data = ftyp + _moov(len(ftyp) + size + 8) + mdat
    if two_mdat:
        data += _atom(b"mdat", b"\x00" * 16)
    path.write_bytes(data)
    f = MP4(str(path))
    f.add_tags()
    t = f.tags
    t["\xa9nam"], t["\xa9ART"], t["\xa9alb"], t["aART"] = ["Old Title"], ["Old Artist"], ["Old Album"], ["Old AA"]
    t["\xa9day"], t["\xa9gen"], t["\xa9cmt"] = ["1997"], ["House"], ["keep me"]
    t["tmpo"], t["rtng"], t["cpil"], t["trkn"] = [124], [1], True, [(3, 12)]
    t["----:com.apple.iTunes:MusicBrainz Track Id"] = [MP4FreeForm(b"abcd", AtomDataType.UTF8)]
    t["----:com.apple.iTunes:iTunNORM"] = [MP4FreeForm(b" 00000318 00000317", AtomDataType.UTF8)]
    f.save()
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _span(path: Path) -> T.Span:
    with path.open("rb") as fh:
        return T._split(T.WRITE_FORMATS[path.suffix], fh, str(path))


def _audio(path: Path) -> bytes:
    s = _span(path)
    return path.read_bytes()[s.start:s.end]


WRITING = "— writing the file"


def _call(*args, capsys) -> tuple[int, str, str]:
    """The verb's answer — without the backup line it prints before it writes."""
    code = T.main([str(a) for a in args])
    out, err = capsys.readouterr()
    return code, "\n".join(ln for ln in out.strip().splitlines() if not ln.endswith(WRITING)), err.strip()


def _undo(song: Path, backup: Path, backups: Path, capsys) -> tuple[int, str, str]:
    return _call("undo", song, backup, "--backups", backups, capsys=capsys)


def _set(path: Path, backups: Path, capsys, **fields) -> tuple[int, str, str]:
    flags = [f"--{k.replace('_', '-')}={v}" for k, v in fields.items()]
    return _call("set", path, "--backups", backups, *flags, capsys=capsys)


def _backup_of(line: str) -> Path:
    assert " · backup " in line, line
    return Path(line.rsplit(" · backup ", 1)[1])


def _id3_frames(path: Path) -> dict[str, str]:
    t = ID3(str(path), translate=False, load_v1=False)
    return {k: repr(f) for k, f in t.items()}


FORMATS = {
    "mp3-v23": lambda d: make_mp3(d / "song.mp3", v=3),
    "mp3-v24": lambda d: make_mp3(d / "song.mp3", v=4),
    "flac": lambda d: make_flac(d / "song.flac"),
    "m4a": lambda d: make_m4a(d / "song.m4a"),
    "m4a-moov-last": lambda d: make_m4a(d / "song.m4a", moov_last=True),
}


# --- what a title edit keeps ----------------------------------------------------------------

@pytest.mark.parametrize("v", [3, 4])
def test_an_mp3_title_edit_keeps_every_other_frame_the_id3_version_and_the_v1_tag(tmp_path, capsys, v):
    """source: live review of feat/dj-engineer 2026-10-12 (an ffmpeg remux dropped Serato GEOB, POPM, UFID, RVA2 and ID3v1, turned COMM/USLT into TXXX and v2.3 into v2.4)"""
    song = make_mp3(tmp_path / "song.mp3", v=v)
    before, audio, raw = _id3_frames(song), _audio(song), song.read_bytes()
    code, out, err = _set(song, tmp_path / "bk", capsys, title="New Title")
    assert (code, err) == (0, ""), err
    assert out.startswith(f"{song}: title 'Old Title' → 'New Title' · backup ")
    after = _id3_frames(song)
    assert set(after) == set(before)
    for key in before:
        if key != "TIT2":
            assert after[key] == before[key], key
    assert after["TIT2"] == repr(id3.TIT2(encoding=0 if v == 3 else 3, text=["New Title"]))
    assert ID3(str(song), translate=False).version == (2, v, 0) and song.read_bytes()[3] == v
    assert _audio(song) == audio
    new = song.read_bytes()
    assert new[-128:] == _v1_block(title="New Title") and raw[-128:] == _v1_block()   # v1 comment, track, genre stay


def test_a_flac_title_edit_keeps_every_block_and_every_vorbis_entry_byte_for_byte(tmp_path, capsys):
    """source: invariant every frame, atom or Vorbis entry an edit does not name is kept"""
    song = make_flac(tmp_path / "song.flac")
    with song.open("rb") as fh:
        start0, blocks0 = T._flac_blocks(fh, song.stat().st_size, "x")
    audio = _audio(song)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New Title")
    assert code == 0, err
    with song.open("rb") as fh:
        start1, blocks1 = T._flac_blocks(fh, song.stat().st_size, "x")
    assert start1 == start0 and _audio(song) == audio                 # the padding took it: nothing moved
    assert [b for b in blocks1 if b[0] not in (1, 4)] == [b for b in blocks0 if b[0] not in (1, 4)]
    vendor0, entries0 = T._vorbis(next(b for k, b in blocks0 if k == 4))
    vendor1, entries1 = T._vorbis(next(b for k, b in blocks1 if k == 4))
    assert vendor1 == vendor0
    assert [e for e in entries1 if not e.startswith(b"TITLE=")] == [e for e in entries0 if not e.startswith(b"TITLE=")]
    assert b"TITLE=New Title" in entries1 and b"TITLE=Old Title" not in entries1
    assert FLAC(str(song)).tags["BPM"] == ["124"] and FLAC(str(song)).pictures[0].desc == "cover"


@pytest.mark.parametrize("moov_last", [False, True])
def test_an_m4a_title_edit_keeps_bpm_rating_compilation_and_freeform_atoms(tmp_path, capsys, moov_last):
    """source: live review of feat/dj-engineer 2026-10-12 (an ffmpeg remux dropped the M4A tmpo, rtng and freeform ---- atoms)"""
    song = make_m4a(tmp_path / "song.m4a", moov_last=moov_last)
    before = {k: repr(v) for k, v in MP4(str(song)).tags.items()}
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New Title")
    assert code == 0, err
    after = {k: repr(v) for k, v in MP4(str(song)).tags.items()}
    assert set(after) == set(before)
    assert {k: v for k, v in after.items() if k != "\xa9nam"} == {k: v for k, v in before.items() if k != "\xa9nam"}
    assert MP4(str(song)).tags["\xa9nam"] == ["New Title"] and _audio(song) == M4A_AUDIO


def test_a_tag_that_outgrows_its_padding_moves_the_audio_whole_and_the_chunk_offsets_with_it(tmp_path, capsys):
    """source: invariant the audio span is identical after an edit, wherever it lands"""
    for song in (make_mp3(tmp_path / "a.mp3"), make_flac(tmp_path / "b.flac", padding=16), make_m4a(tmp_path / "c.m4a")):
        start, audio = _span(song).start, _audio(song)
        big = "Ü" * 900
        code, _out, err = _set(song, tmp_path / "bk", capsys, title=big, comment=big, album=big)
        assert code == 0, err
        assert _span(song).start > start and _audio(song) == audio, song.name
    song = tmp_path / "c.m4a"
    with song.open("rb") as fh:
        offsets = T._chunk_offsets(fh, song.stat().st_size, "x")
    assert offsets == [_span(song).start]                               # the player still finds the audio


def test_set_edits_the_same_inode_so_a_hard_link_sees_it_mode_stays_and_mtime_moves(tmp_path, capsys):
    """source: owner 2026-10-12 "mtime moving is fine" (a tag edit updates the mtime, as Mp3tag and Picard do, so rsync -a and DJ rescans see it); live review of feat/dj-engineer 2026-10-12 (os.replace split hard links)"""
    song = make_mp3(tmp_path / "song.mp3")
    twin = tmp_path / "twin.mp3"
    os.link(song, twin)
    os.chmod(song, 0o640)
    os.utime(song, ns=(1_600_000_000_000_000_000, 1_500_000_000_123_456_789))
    st0 = song.stat()
    code, out, err = _set(song, tmp_path / "bk", capsys, genre="Techno")
    assert code == 0, err
    st1 = song.stat()
    assert st1.st_ino == st0.st_ino and st1.st_nlink == 2
    assert twin.read_bytes() == song.read_bytes() and ID3(str(twin))["TCON"].text == ["Techno"]
    assert st1.st_mode == st0.st_mode and st1.st_mtime_ns > st0.st_mtime_ns
    assert " · 2 names (hard links) see this change · backup " in out


def test_comment_edits_replace_only_the_plain_comment_and_keep_its_language(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (COMM frames whose desc is "" are the comment; the rest stay)"""
    song = make_mp3(tmp_path / "song.mp3")
    t = ID3(str(song), translate=False)
    t.delall("COMM")
    t.add(id3.COMM(encoding=1, lang="deu", desc="", text=["alt"]))
    t.add(id3.COMM(encoding=1, lang="eng", desc="iTunNORM", text=["norm"]))
    t.save(str(song), v2_version=3, v1=1)
    code, _out, err = _set(song, tmp_path / "bk", capsys, comment="neu")
    assert code == 0, err
    t = ID3(str(song), translate=False)
    assert repr(t["COMM::deu"]) == repr(id3.COMM(encoding=0, lang="deu", desc="", text=["neu"]))
    assert t["COMM:iTunNORM:eng"].text == ["norm"]
    code, _out, err = _call("set", song, "--backups", tmp_path / "bk", "--clear=comment", capsys=capsys)
    assert code == 0, err
    t = ID3(str(song), translate=False)
    assert "COMM::deu" not in t and t["COMM:iTunNORM:eng"].text == ["norm"]


def test_dates_are_tyer_on_v23_and_tdrc_on_v24_and_track_takes_a_total(tmp_path, capsys):
    """source: spec ID3v2.3 / ID3v2.4 frame lists (TYER + TDAT in 2.3, TDRC in 2.4)"""
    for v in (3, 4):
        song = make_mp3(tmp_path / f"s{v}.mp3", v=v)
        code, _out, err = _set(song, tmp_path / "bk", capsys, date="2001-02-03", track="5/9")
        assert code == 0, err
        t = ID3(str(song), translate=False)
        if v == 3:
            assert t["TYER"].text == ["2001"] and t["TDAT"].text == ["0302"] and "TDRC" not in t
        else:
            assert [str(x) for x in t["TDRC"].text] == ["2001-02-03"] and "TYER" not in t
        assert t["TRCK"].text == ["5/9"] and t.version == (2, v, 0)
    song = make_flac(tmp_path / "s.flac")
    code, _out, err = _set(song, tmp_path / "bk", capsys, track="5")
    assert code == 0, err
    assert FLAC(str(song)).tags["TRACKNUMBER"] == ["5"] and FLAC(str(song)).tags["TRACKTOTAL"] == ["12"]
    song = make_m4a(tmp_path / "s.m4a")
    code, _out, err = _set(song, tmp_path / "bk", capsys, track="5/9", genre="Techno")
    assert code == 0, err
    assert MP4(str(song)).tags["trkn"] == [(5, 9)] and MP4(str(song)).tags["\xa9gen"] == ["Techno"]


def test_an_mp3_with_no_id3v2_tag_gets_a_v23_one_and_its_audio_stays(tmp_path, capsys):
    """source: invariant an mp3 with no ID3v2 tag gets v2.3, read by every player and DJ program"""
    song = tmp_path / "bare.mp3"
    song.write_bytes(_mpeg_frames())
    code, out, err = _set(song, tmp_path / "bk", capsys, title="Fresh")
    assert code == 0, err
    assert song.read_bytes()[:4] == b"ID3\x03" and _audio(song) == _mpeg_frames()
    assert ID3(str(song))["TIT2"].text == ["Fresh"] and " · backup " in out


def test_an_edit_that_is_already_so_writes_nothing_and_no_backup(tmp_path, capsys):
    """source: shape"""
    song = make_mp3(tmp_path / "song.mp3")
    raw = song.read_bytes()
    code, out, err = _set(song, tmp_path / "bk", capsys, title="Old Title")
    assert (code, err) == (0, "")
    assert out == f"{song}: already title 'Old Title' — nothing written" and song.read_bytes() == raw
    assert not (tmp_path / "bk").exists()


# --- undo -----------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", sorted(FORMATS))
def test_undo_puts_the_file_back_byte_for_byte_and_writes_its_own_backup(tmp_path, capsys, kind):
    """source: owner 2026-10-12 "in place with approval" (an edit is only safe when it can be taken back)"""
    song = FORMATS[kind](tmp_path)
    original = _sha(song)
    ino = song.stat().st_ino
    backups = tmp_path / "bk"
    code, out, err = _set(song, backups, capsys, title="Ü" * 700, genre="Techno", comment="fresh", clear="album")
    assert code == 0, err
    backup = _backup_of(out)
    edited = _sha(song)
    assert backup.parent == backups and edited != original
    rec = json.loads(backup.read_text())
    assert rec["schema"] == T.BACKUP_SCHEMA and rec["sha256"] == original and rec["ino"] == ino
    assert rec["sha256_after"] == edited and not (backups / rec["full"]).exists()
    assert rec["fields_before"]["album"] == "Old Album" and rec["fields_after"]["album"] == ""
    code, out, err = _undo(song, backup, backups, capsys)
    assert code == 0, err
    assert _sha(song) == original and song.stat().st_ino == ino
    second = _backup_of(out)
    assert out.startswith(f"{song}: put back as {backup.name} held — ") and second != backup
    assert json.loads(second.read_text())["verb"] == "undo"
    code, _out, err = _undo(song, second, backups, capsys)                          # undo of the undo: the edit again
    assert code == 0 and _sha(song) == edited, err


def test_backups_land_in_a_private_folder_made_by_the_script(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (the backups folder: parents made, mode 0o700)"""
    song = make_flac(tmp_path / "song.flac")
    backups = tmp_path / "desk" / ".xlii" / "agents" / "owner" / "tag-backups"
    code, out, err = _set(song, backups, capsys, artist="New")
    assert code == 0, err
    assert backups.is_dir() and (backups.stat().st_mode & 0o777) == 0o700
    assert _backup_of(out).parent == backups and (_backup_of(out).stat().st_mode & 0o777) == 0o600
    assert [p.name for p in backups.iterdir() if p.name.startswith(".")] == []     # the rehearsal copy is gone


# --- refusals -------------------------------------------------------------------------------

@as_root
def test_a_read_only_file_is_refused(tmp_path, capsys):
    """source: live review of feat/dj-engineer 2026-10-12 (a 444 file was overwritten through os.replace)"""
    song = make_mp3(tmp_path / "song.mp3")
    os.chmod(song, 0o444)
    raw = song.read_bytes()
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="x")
    assert code == 1 and err == f"{song}: the file is read-only — not written"
    assert song.read_bytes() == raw and not (tmp_path / "bk").exists()


@pytest.mark.parametrize("ext", ["ogg", "wav", "opus"])
def test_ogg_wav_and_opus_are_read_but_never_written(tmp_path, capsys, ext):
    """source: spec the tags card build brief 2026-10-12 (formats written: mp3, flac, m4a)"""
    f = tmp_path / f"song.{ext}"
    f.write_bytes(b"OggS" + bytes(60))
    code, _out, err = _set(f, tmp_path / "bk", capsys, title="x")
    assert code == 1 and err == f"{f}: {ext} tags are read, not written — tags are written on mp3, flac and m4a"


def test_an_id3v22_tag_and_an_m4a_with_two_mdat_are_refused(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (ID3v2.2 and a second mdat are not written)"""
    v22 = tmp_path / "old.mp3"
    frame = b"TT2" + (5).to_bytes(3, "big") + b"\x00Old!"
    v22.write_bytes(b"ID3\x02\x00\x00" + bytes([0, 0, 0, len(frame)]) + frame + _mpeg_frames())
    raw = v22.read_bytes()
    code, _out, err = _set(v22, tmp_path / "bk", capsys, title="x")
    assert code == 1 and "an ID3v2.2 tag — not written" in err and v22.read_bytes() == raw
    two = make_m4a(tmp_path / "two.m4a", two_mdat=True)
    raw = two.read_bytes()
    code, _out, err = _set(two, tmp_path / "bk", capsys, title="x")
    assert code == 1 and "an m4a with 2 mdat atoms — only one is written" in err and two.read_bytes() == raw


def test_a_bad_value_is_refused_before_anything_is_read(tmp_path, capsys):
    """source: shape"""
    song = make_mp3(tmp_path / "song.mp3")
    for flags, why in ((["--track=three"], "track is a number"), (["--date=97"], "date is a year or a date"),
                       (["--clear=mood"], "clear names no field 'mood'"), (["--title=a", "--clear=title"], "both set and cleared"),
                       ([], "nothing to change"), (["--title=  "], "title is empty — clear=title")):
        code, _out, err = _call("set", song, "--backups", tmp_path / "bk", *flags, capsys=capsys)
        assert code == 1 and why in err, (flags, err)
    assert not (tmp_path / "bk").exists()


def _edited(tmp_path: Path, capsys) -> tuple[Path, Path, Path]:
    song = make_mp3(tmp_path / "song.mp3")
    backups = tmp_path / "bk"
    code, out, err = _set(song, backups, capsys, title="New")
    assert code == 0, err
    return song, backups, _backup_of(out)


def test_undo_refuses_a_backup_outside_the_folder_a_link_and_anything_not_a_backup(tmp_path, capsys):
    """source: live review of feat/dj-engineer 2026-10-12 (undo took any JSON anywhere)"""
    song, backups, backup = _edited(tmp_path, capsys)
    after = song.read_bytes()
    outside = tmp_path / "elsewhere" / "x.json"
    outside.parent.mkdir()
    shutil.copy(backup, outside)
    link = backups / "link.json"
    link.symlink_to(outside)
    (backups / "notjson.json").write_text("this is not json")
    (backups / "partial.json").write_text(json.dumps({"schema": T.BACKUP_SCHEMA, "file": str(song)}))
    bad = json.loads(backup.read_text())
    bad["audio"]["length"] += 1
    (backups / "sizes.json").write_text(json.dumps(bad))
    (backups / "note.txt").write_text("{}")
    cases = ((outside, "not in the backups folder"), (link, "a link — a backup is a plain file"),
             (backups / "notjson.json", "not a tag backup (not JSON)"), (backups / "partial.json", "not a tag backup (no format)"),
             (backups / "sizes.json", "not a tag backup (sizes that do not add up)"), (backups / "note.txt", "not a backup (.json)"),
             (backups / "gone.json", "No such file"))
    for path, why in cases:
        code, _out, err = _undo(song, path, backups, capsys)
        assert code == 1 and why in err and "not undone" in err, (path.name, err)
    assert song.read_bytes() == after


def test_undo_refuses_a_file_replaced_since_and_a_sound_changed_since(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (undo needs the same inode and the recorded audio hash)"""
    song, backups, backup = _edited(tmp_path, capsys)
    fresh = tmp_path / "fresh.mp3"
    shutil.copy(song, fresh)
    os.replace(fresh, song)                                             # same bytes, another inode
    code, _out, err = _undo(song, backup, backups, capsys)
    assert code == 1 and err == f"{song}: the file was replaced since — not undone"
    (tmp_path / "two").mkdir()
    song, backups, backup = _edited(tmp_path / "two", capsys)
    start = _span(song).start
    with song.open("r+b") as fh:
        fh.seek(start + 100)
        fh.write(b"\x42")
    after = song.read_bytes()
    code, _out, err = _undo(song, backup, backups, capsys)
    assert code == 1 and err == f"{song}: the sound changed since — not undone"
    assert song.read_bytes() == after


def test_a_failed_rehearsal_leaves_the_file_untouched_and_writes_no_backup(tmp_path, capsys):
    """source: invariant a refusal leaves the file as it was; no backup is written for an edit that never happened"""
    # an empty text frame (TPE3, one byte: the encoding) — mutagen drops it on save, so the
    # rehearsal sees a frame go that nobody named, and the file is never touched
    frames = (b"TIT2" + struct.pack(">I", 4) + b"\x00\x00" + b"\x00Old" + b"TPE3" + struct.pack(">I", 1) + b"\x00\x00" + b"\x00")
    tag = frames + b"\x00" * 64
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3\x03\x00\x00" + bytes([0, 0, len(tag) >> 7, len(tag) & 0x7F]) + tag + _mpeg_frames())
    os.utime(song, ns=(1_600_000_000_000_000_000, 1_500_000_000_000_000_000))
    raw, st0 = song.read_bytes(), song.stat()
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New")
    assert code == 1 and err == f"{song}: not written — the rehearsal changed TPE3 (a frame mutagen does not read back), which it was not asked to"
    assert song.read_bytes() == raw and song.stat().st_mtime_ns == st0.st_mtime_ns and song.stat().st_ino == st0.st_ino
    assert list((tmp_path / "bk").glob("*.json")) == [] and list((tmp_path / "bk").iterdir()) == []


def test_a_write_that_does_not_match_its_rehearsal_is_put_back_from_the_backup(tmp_path, capsys, monkeypatch):
    """source: invariant the file is the rehearsal byte for byte, or put back from the backup at once"""
    song = make_mp3(tmp_path / "song.mp3")
    raw = song.read_bytes()
    real_commit, calls = T.commit, []

    def commit(rw, *a, **k):
        real_commit(rw, *a, **k)
        calls.append(1)
        if len(calls) == 1:                                            # the write, not the put-back after it
            rw.seek(40)
            rw.write(b"X")                                             # the file is not what was rehearsed
            rw.flush()

    monkeypatch.setattr(T, "commit", commit)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New")
    monkeypatch.setattr(T, "commit", real_commit)
    assert code == 1 and err == f"{song}: the write did not match the rehearsal — put back as it was; not written"
    assert song.read_bytes() == raw
    backups = sorted((tmp_path / "bk").glob("*.json"))
    assert len(backups) == 2                                           # the edit's, and what was there before the put-back
    assert sorted(json.loads(b.read_text())["verb"] for b in backups) == ["before put-back", "set"]
    assert list((tmp_path / "bk").glob("*.full.*")) == []


# --- batch-set ------------------------------------------------------------------------------

def test_batch_set_takes_the_folder_s_own_files_skips_links_out_and_unwritten_formats(tmp_path, capsys):
    """source: owner 2026-10-12 "i want to be able to edit tags and do batch things also" """
    album = tmp_path / "Album"
    (album / "sub").mkdir(parents=True)
    a, b, c = make_mp3(album / "01 a.mp3"), make_flac(album / "02 b.flac"), make_m4a(album / "03 c.m4a")
    deep = make_mp3(album / "sub" / "04 deep.mp3")
    away = make_mp3(tmp_path / "away.mp3")
    (album / "05 link.mp3").symlink_to(away)
    (album / "06 e.ogg").write_bytes(b"OggS" + bytes(60))
    (album / "cover.jpg").write_bytes(b"\xff\xd8\xff")
    untouched = {p: p.read_bytes() for p in (deep, away, album / "06 e.ogg")}
    backups = tmp_path / "bk"
    code, out, err = _call("batch-set", album, "--backups", backups, "--album=New Album", capsys=capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == f"{album}: 3 files done"                       # the backup lines printed before each write are not the answer
    assert [ln.split(":")[0] for ln in lines[1:4]] == ["01 a.mp3", "02 b.flac", "03 c.m4a"]
    assert lines[4] == ("skipped: 05 link.mp3 (a link out of the folder); "
                        "06 e.ogg (ogg — tags are written on mp3, flac and m4a)")
    assert ID3(str(a))["TALB"].text == ["New Album"] and FLAC(str(b)).tags["ALBUM"] == ["New Album"]
    assert MP4(str(c)).tags["\xa9alb"] == ["New Album"]
    assert all(p.read_bytes() == raw for p, raw in untouched.items())
    assert len(list(backups.glob("*.json"))) == 3 and len({_backup_of(ln) for ln in lines[1:4]}) == 3


def test_batch_set_stops_at_the_first_failure_and_names_what_was_done(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (stop at the first failure; say which files were done)"""
    album = tmp_path / "Album"
    album.mkdir()
    a = make_mp3(album / "a.mp3")
    b = album / "b.mp3"
    frame = b"TT2" + (5).to_bytes(3, "big") + b"\x00Old!"
    b.write_bytes(b"ID3\x02\x00\x00" + bytes([0, 0, 0, len(frame)]) + frame + _mpeg_frames())
    c = make_mp3(album / "c.mp3")
    c_raw = c.read_bytes()
    code, _out, err = _call("batch-set", album, "--backups", tmp_path / "bk", "--genre=Disco", capsys=capsys)
    assert code == 1
    backup = next((tmp_path / "bk").glob("*.json"))
    assert err == (f"{album}: stopped at b.mp3 — b.mp3: an ID3v2.2 tag — not written (it would be rewritten as "
                   f"v2.3/v2.4); done before it: a.mp3 (backup {backup}); not reached: 1")
    assert ID3(str(a))["TCON"].text == ["Disco"] and c.read_bytes() == c_raw


def test_batch_set_refuses_more_than_200_files_before_writing_any(tmp_path, capsys):
    """source: spec the tags card build brief 2026-10-12 (batch-set: at most 200 files)"""
    album = tmp_path / "Big"
    album.mkdir()
    one = make_mp3(tmp_path / "one.mp3")
    for i in range(201):
        shutil.copy(one, album / f"{i:03d}.mp3")
    code, _out, err = _call("batch-set", album, "--backups", tmp_path / "bk", "--genre=x", capsys=capsys)
    assert code == 1 and err == f"{album}: 201 files — batch-set takes at most 200; nothing written"
    assert T.BATCH_MAX == 200 and not (tmp_path / "bk").exists()
    assert (album / "000.mp3").read_bytes() == one.read_bytes()


# --- mutagen is optional --------------------------------------------------------------------

def test_without_mutagen_every_write_verb_says_the_one_install_line(tmp_path, capsys, monkeypatch):
    """source: owner 2026-10-12 "mutagen as optional extra is fine" """
    song = make_mp3(tmp_path / "song.mp3")
    raw = song.read_bytes()
    monkeypatch.setitem(sys.modules, "mutagen", None)
    for args in (["set", song, "--backups", tmp_path / "bk", "--title=x"],
                 ["batch-set", tmp_path, "--backups", tmp_path / "bk", "--title=x"],
                 ["undo", song, tmp_path / "bk" / "x.json", "--backups", tmp_path / "bk"]):
        code, _out, err = _call(*args, capsys=capsys)
        assert (code, err) == (1, T.MUTAGEN_MISSING), args
    assert "pip install 'xlii[audio]'" in T.MUTAGEN_MISSING and song.read_bytes() == raw


def test_an_import_error_names_the_install_line_only_when_the_library_is_missing(capsys, monkeypatch):
    """source: invariant a missing optional library is the install line; a broken import of an installed one says what broke"""
    p = Parser(prog="x")
    sub = p.add_subparsers(dest="verb", required=True)

    def boom(_args):
        raise ImportError("cannot import name 'find_id3v1' from 'mutagen.id3._id3v1'", name="mutagen.id3._id3v1")

    sub.add_parser("go").set_defaults(verb_fn=boom)
    assert play(p, ["go"]) == 1
    err = capsys.readouterr().err.strip()
    assert err.startswith("mutagen.id3._id3v1 is not importable in this interpreter") and "cannot import name" in err
    monkeypatch.setitem(sys.modules, "mutagen", None)
    assert play(p, ["go"]) == 1
    assert capsys.readouterr().err.strip() == "mutagen is not installed — pip install 'xlii[audio]' (Doctor offers the line)"


def test_importing_xlii_and_the_tags_script_never_imports_mutagen():
    """source: invariant mutagen is GPL and xlii is MIT: it is only ever imported inside a write verb"""
    code = ("import sys, xlii, xlii.instruments, xlii.plugin, xlii.instrument_scripts.tags as t; "
            "t.build_parser(); print('mutagen' in sys.modules)")
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    assert cp.stdout.strip() == "False", cp.stderr


def test_the_audio_extra_is_mutagen_and_optional():
    """source: owner 2026-10-12 "mutagen as optional extra is fine" """
    import tomllib

    import xlii
    from xlii.instruments import EXTRAS

    pyproject = tomllib.loads((Path(xlii.__file__).resolve().parents[1] / "pyproject.toml").read_text())
    assert [s.split("#")[0].strip() for s in pyproject["project"]["optional-dependencies"]["audio"]] == ["mutagen>=1.47"]
    assert not any("mutagen" in d for d in pyproject["project"]["dependencies"])
    assert next(e for e in EXTRAS if e[0] == "audio")[:3] == ("audio", "mutagen", ("mutagen>=1.47",))


# --- the card and the door ------------------------------------------------------------------

def _card():
    return parse_manifest(Plugin(id="tags").read_raw())


def test_the_card_reads_freely_and_every_write_is_a_plan_with_its_own_wait():
    """source: owner 2026-10-12 "in place with approval" """
    m = _card()
    assert m.action_ids == ["read", "set", "batch-set", "undo"]
    assert {a.id: m.needs_plan(a) for a in m.actions} == {"read": False, "set": True, "batch-set": True, "undo": True}
    assert {a.id: (a.risk, a.output, a.timeout) for a in m.actions} == {
        "read": ("observe", "interpret", 0.0), "set": ("act", "interpret", 120.0),
        "batch-set": ("act", "interpret", 1800.0), "undo": ("act", "interpret", 120.0)}
    for a in m.actions[1:]:                                           # the script knows the door's wait
        assert a.argv[a.argv.index("--budget") + 1] == str(int(a.timeout)), a.id
    assert m.get_action("undo").argv[4:6] == ["${file}", "${backup}"]
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["tags"] == []
    raw = Plugin(id="tags").read_raw()
    for phrase in ("GEOB", "POPM", "UFID", "tmpo", "rtng", "mutagen is GPL", "xlii[audio]", "same inode", "undo"):
        assert phrase in raw, phrase


def test_the_lint_holds_an_action_timeout_to_seconds_and_off_a_detached_program():
    """source: invariant the door reads the fields the lint passes"""
    import yaml

    from xlii.instruments import _frontmatter
    from xlii.plugin import _lint_style

    meta = _frontmatter(Plugin(id="tags").read_raw())
    meta["actions"][1]["timeout"] = 0
    assert any("timeout is seconds" in p for p in _lint_style(meta, None))
    meta["actions"][1]["timeout"] = "long"
    assert any("timeout is seconds" in p for p in _lint_style(meta, None))
    meta = _frontmatter(Plugin(id="xwax").read_raw())
    meta["actions"][0]["timeout"] = 60
    assert any("timeout beside detach" in p for p in _lint_style(meta, None))
    meta = _frontmatter(Plugin(id="tags").read_raw())
    meta["actions"][2]["timeout"] = 9999
    assert parse_manifest("---\n" + yaml.safe_dump(meta) + "---\n").get_action("batch-set").timeout == 0.0


def test_the_door_waits_the_card_s_own_timeout(monkeypatch, tmp_path):
    """source: invariant a folder of tag edits outlasts the door's default 30 s"""
    seen = []

    def run(argv, **kw):
        seen.append((argv, kw["timeout"]))
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    monkeypatch.setattr(ir.subprocess, "run", run)
    m = _card()
    album = tmp_path / "Album"
    album.mkdir()
    code, _b, err = ir.run_instrument_action(m, m.get_action("batch-set"), {"folder": str(album), "genre": "Disco"},
                                             desk=str(tmp_path), seat="owner", owner_approved=True)
    assert (code, err) == (0, "")
    argv, timeout = seen[-1]
    assert timeout == 1800.0
    assert argv[1:] == ["-P", "-m", "xlii.instrument_scripts.tags", "batch-set", str(album), "--budget", "1800",
                        "--backups", f"{tmp_path}/.xlii/agents/owner/tag-backups", "--genre=Disco"]
    (album / "x.mp3").write_bytes(b"x")
    ir.run_instrument_action(m, m.get_action("set"), {"file": str(album / "x.mp3"), "title": "x"}, desk=str(tmp_path),
                             seat="owner", timeout=3000, owner_approved=True)
    assert seen[-1][1] == 3000                                         # a longer caller's wait is never shortened


def test_an_approved_play_line_edits_through_the_door_and_the_backup_lands_on_the_desk(tmp_path):
    """source: owner 2026-10-12 "in place with approval" """
    (tmp_path / "music").mkdir()
    song = make_mp3(tmp_path / "music" / "song.mp3")
    m = _card()
    here = {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}    # this tree's xlii, not an installed one
    code, body, err = ir.run_instrument_action(m, m.get_action("set"), {"file": str(song), "title": "Approved"},
                                               desk=str(tmp_path), seat="owner", timeout=120, env=here, owner_approved=True)
    assert (code, err) == (0, ""), body
    backups = tmp_path / ".xlii" / "agents" / "owner" / "tag-backups"
    backup = _backup_of(body.strip())
    assert backup.parent == backups and ID3(str(song))["TIT2"].text == ["Approved"]
    assert body.splitlines()[0] == f"{song}: backup {backup} — writing the file"
    code, body, err = ir.run_instrument_action(m, m.get_action("undo"), {"file": str(song), "backup": str(backup)},
                                               desk=str(tmp_path), seat="owner", timeout=120, env=here, owner_approved=True)
    assert (code, err) == (0, ""), body
    assert ID3(str(song))["TIT2"].text == ["Old Title"]
    code, _b, err = ir.run_instrument_action(m, m.get_action("undo"), {"file": str(song), "backup": str(song)},
                                             desk=str(tmp_path), seat="owner", env=here, owner_approved=True)
    assert code == 1 and "is not a file this card opens (.json)" in err


def test_the_dj_proposes_tag_edits_and_its_limits_name_the_one_exception():
    """source: owner 2026-10-12 "in place with approval" """
    role = STOCK_SEATS["dj"].role
    for phrase in ("plugin_call tags read", "propose_play", "tags set file=", "batch-set folder=",
                   "Only the named fields change", "names a backup", "undo file=<track> backup=<that path>",
                   "never move, delete or overwrite a file",
                   "the one exception is a tag edit the owner approved, which changes tags and never the sound"):
        assert phrase in role, phrase
    assert "not built yet" not in role


# --- a real encoder's mp3 -------------------------------------------------------------------

def _decoded_md5(path: Path) -> str:
    cp = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-f", "md5", "-"],
                        capture_output=True, text=True, check=True)
    return cp.stdout.strip()


@needs_ffmpeg
def test_an_ffmpeg_made_mp3_keeps_its_decoded_audio_after_a_set(tmp_path, capsys):
    """source: live ffmpeg -map 0:a -f md5 on this desk 2026-10-12 (the decoded audio is the sound)"""
    probe = subprocess.run(["ffmpeg", "-hide_banner", "-h", "encoder=libmp3lame"], capture_output=True, text=True)
    if "Encoder libmp3lame" not in probe.stdout:
        pytest.skip("this ffmpeg has no libmp3lame")
    wav = tmp_path / "tone.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * 440 * i / 22050))) for i in range(22050)))
    song = tmp_path / "song.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-n", "-i", str(wav), "-c:a", "libmp3lame", "-id3v2_version", "3",
                    "-write_id3v1", "1", "-metadata", "title=Old", "-metadata", "comment=keep me",
                    "-metadata", "TBPM=124", str(song)], check=True)
    md5, audio = _decoded_md5(song), _audio(song)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New", genre="Techno")
    assert code == 0, err
    assert _decoded_md5(song) == md5 and _audio(song) == audio
    tags = T.read_tags(song)
    assert tags["title"] == "New" and tags["genre"] == "Techno" and tags["comment"] == "keep me"
    assert song.read_bytes()[3] == 3


# --- a write cut off, a file changed since, a crafted backup ---------------------------------

def _tight_mp3(path: Path) -> Path:
    """No padding at all (as ffmpeg and yt-dlp leave ~10 bytes): any longer field moves the audio."""
    path.write_bytes(_mpeg_frames(60))
    t = ID3()
    t.add(id3.TIT2(encoding=0, text=["Old"]))
    t.add(id3.GEOB(encoding=0, mime="application/octet-stream", filename="", desc="Serato Markers2", data=b"cues"))
    t.save(str(path), v2_version=3, v1=0, padding=lambda info: 0)
    return path


_CUT = '''
import os, sys
from xlii.instrument_scripts import tags as T
real, calls = T._copy_range, []
def cut(src, start, length, dst, at):          # the Nth audio copy: half written, then a SIGKILL-like stop
    calls.append(1)
    if len(calls) < int(os.environ["CUT_AT"]):
        return real(src, start, length, dst, at)
    src.seek(start); dst.seek(at); dst.write(src.read(length // 2)); dst.flush(); os.fsync(dst.fileno())
    os._exit(9)
T._copy_range = cut
sys.exit(T.main(sys.argv[1:]))
'''


def _cut_off(*args, at: int = 1) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "CUT_AT": str(at)}
    return subprocess.run([sys.executable, "-c", _CUT, *map(str, args)], capture_output=True, text=True,
                          timeout=120, env=env)


def test_a_write_cut_off_mid_move_is_rolled_back_by_undo_and_blocks_another_set(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (kill -9 during the audio move left the audio damaged and undo refused)"""
    song = _tight_mp3(tmp_path / "song.mp3")
    original = _sha(song)
    backups = tmp_path / "bk"
    cp = _cut_off("set", song, "--backups", backups, "--title=" + "X" * 900)
    assert cp.returncode == 9
    backup = Path(cp.stdout.strip().split(": backup ", 1)[1].split(" — ")[0])
    rec = json.loads(backup.read_text())
    full = backups / rec["full"]
    assert full.is_file() and _sha(full) == rec["sha256_after"]          # the verified copy outlived the kill
    assert _sha(song) not in (original, rec["sha256_after"])             # the file itself is damaged
    code, _out, err = _set(song, backups, capsys, artist="Other")
    assert code == 1 and err == (f"{song}: a previous edit was interrupted — undo file={song} backup={backup} "
                                 "finishes it; not written")
    code, out, err = _undo(song, backup, backups, capsys)
    assert (code, err) == (0, "")
    assert out == f"{song}: the interrupted set is rolled back — the file is as {backup.name} held"
    assert _sha(song) == original and not full.exists()
    code, _out, err = _set(song, backups, capsys, title="Y" * 900)       # and the next edit runs
    assert code == 0, err


def test_an_undo_cut_off_mid_write_is_rolled_back_and_the_edit_can_be_undone_again(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (an interrupt mid-move in undo left the file damaged)"""
    song = _tight_mp3(tmp_path / "song.mp3")
    original = _sha(song)
    backups = tmp_path / "bk"
    code, out, err = _set(song, backups, capsys, title="X" * 900)
    assert code == 0, err
    first, edited = _backup_of(out), _sha(song)
    cp = _cut_off("undo", song, first, "--backups", backups, at=2)      # 1: the restored copy is built; 2: the file
    assert cp.returncode == 9 and _sha(song) not in (original, edited)
    second = Path(cp.stdout.strip().split(": backup ", 1)[1].split(" — ")[0])
    code, _out, err = _undo(song, first, backups, capsys)
    assert code == 1 and f"a previous edit was interrupted — undo file={song} backup={second} finishes it" in err
    code, out, err = _undo(song, second, backups, capsys)
    assert code == 0 and "the interrupted undo is rolled back" in out and _sha(song) == edited
    code, _out, err = _undo(song, first, backups, capsys)
    assert code == 0 and _sha(song) == original, err


def test_the_write_holds_sigint_sigterm_and_sighup_until_it_is_done(tmp_path, capsys, monkeypatch):
    """source: live review of feat/tags-mutagen 2026-10-12 (SIGINT mid-move in undo left the file damaged)"""
    import signal

    song = make_mp3(tmp_path / "song.mp3")
    events = []
    real_mask, real_commit = signal.pthread_sigmask, T.commit

    def mask(how, sigs):
        events.append(("mask", how, frozenset(sigs)))
        return real_mask(how, sigs)

    def commit(*a, **k):
        events.append(("commit",))
        return real_commit(*a, **k)

    monkeypatch.setattr(T.signal, "pthread_sigmask", mask)
    monkeypatch.setattr(T, "commit", commit)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New")
    assert code == 0, err
    i = events.index(("commit",))
    assert events[i - 1] == ("mask", signal.SIG_BLOCK, frozenset({signal.SIGINT, signal.SIGTERM, signal.SIGHUP}))
    assert events[i + 1][:2] == ("mask", signal.SIG_SETMASK)


def test_undo_refuses_when_another_program_changed_the_file_since_the_edit(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (undo erased a cue Serato added after the edit)"""
    song = make_mp3(tmp_path / "song.mp3")
    backups = tmp_path / "bk"
    code, out, err = _set(song, backups, capsys, title="Retitled")
    assert code == 0, err
    t = ID3(str(song), translate=False)
    t.add(id3.GEOB(encoding=0, mime="application/octet-stream", filename="", desc="Serato Markers_", data=b"NEW-CUES"))
    t.save(str(song), v2_version=3, v1=1, padding=lambda i: i.padding if i.padding >= 0 else 1024)
    after = song.read_bytes()
    code, _out, err = _undo(song, _backup_of(out), backups, capsys)
    assert code == 1 and err == f"{song}: the file changed since this edit — not undone; its current tags are kept"
    assert song.read_bytes() == after


def test_a_write_refuses_when_another_program_wrote_the_tags_after_they_were_read(tmp_path, capsys, monkeypatch):
    """source: live review of feat/tags-mutagen 2026-10-12 (a writer that keeps size and mtime had its cues erased)"""
    song = make_mp3(tmp_path / "song.mp3")
    real_wb = T.write_backup

    def other_writer(folder, real, rec, **k):
        path = real_wb(folder, real, rec, **k)
        with open(real, "r+b") as fh:                                   # same size, same mtime, other cues
            data = fh.read()
            i = data.index(b"CUE\x00") if b"CUE\x00" in data else data.index(b"Serato Markers2") + 20
            fh.seek(i)
            fh.write(b"NEW!")
        return path

    monkeypatch.setattr(T, "write_backup", other_writer)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New")
    assert code == 1 and err == f"{song}: another program wrote it while it was being edited — not written"
    assert b"NEW!" in song.read_bytes() and ID3(str(song))["TIT2"].text == ["Old Title"]
    assert list((tmp_path / "bk").iterdir()) == []                      # no backup, no copy: nothing was written


def test_undo_names_the_file_and_refuses_a_backup_of_another_file(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (the /play undo line never showed the file it rewrote)"""
    a, b = make_mp3(tmp_path / "a.mp3"), make_mp3(tmp_path / "b.mp3")
    backups = tmp_path / "bk"
    code, out, err = _set(a, backups, capsys, title="New")
    assert code == 0, err
    raw = b.read_bytes()
    code, _out, err = _undo(b, _backup_of(out), backups, capsys)
    assert code == 1 and err == f"{b}: {_backup_of(out).name} is a backup of {a} — not undone"
    assert b.read_bytes() == raw


def test_a_crafted_backup_whose_head_is_not_a_tag_is_refused(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (a crafted backup JSON wrote arbitrary bytes over a file)"""
    victim = make_mp3(tmp_path / "victim.mp3")
    backups = tmp_path / "bk"
    backups.mkdir()
    raw = victim.read_bytes()
    s = _span(victim)
    st = victim.stat()
    for head, tail, why in ((b"ANY BYTES AT ALL " * 10, b"", "a head that is not an ID3v2.3/2.4 tag"),
                            (raw[:s.start], b"\x00" * 128, "a tail that is not an ID3v1 tag")):
        audio = raw[s.start:s.end]
        rec = {"schema": T.BACKUP_SCHEMA, "verb": "set", "made": "x", "file": str(victim), "format": "mp3",
               "dev": st.st_dev, "ino": st.st_ino, "size": len(head) + len(audio) + len(tail), "mtime_ns": 0,
               "sha256": hashlib.sha256(head + audio + tail).hexdigest(), "sha256_after": _sha(victim),
               "audio": {"offset": len(head), "length": len(audio), "sha256": hashlib.sha256(audio).hexdigest()},
               "head": base64.b64encode(head).decode(), "tail": base64.b64encode(tail).decode(),
               "fields_before": {}, "fields_after": {}}
        (backups / "crafted.json").write_text(json.dumps(rec))
        code, _out, err = _undo(victim, backups / "crafted.json", backups, capsys)
        assert code == 1 and f"not a tag backup ({why})" in err, err
    assert victim.read_bytes() == raw
    assert T.head_problem("flac", b"ID3\x03\x00\x00\x00\x00\x00\x00fLaC", b"") == ""
    assert T.head_problem("m4a", _ftyp() + struct.pack(">I", 108) + b"mdat", b"") == ""
    assert T.head_problem("m4a", b"\x00\x00\x00\x10junkjunkjunkjunk", b"") != ""


def _ftyp() -> bytes:
    return _atom(b"ftyp", b"M4A " + struct.pack(">I", 512) + b"M4A isommp42")


def test_a_stale_rehearsal_copy_is_swept_and_a_named_full_copy_is_kept(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (a kill left a full-size .rehearsal-* behind)"""
    backups = tmp_path / "bk"
    backups.mkdir()
    old, fresh = backups / ".rehearsal-old.mp3", backups / ".rehearsal-new.mp3"
    for p in (old, fresh):
        p.write_bytes(b"x" * 100)
    hours_ago = os.path.getmtime(old) - 2 * 3600
    os.utime(old, (hours_ago, hours_ago))
    song = make_mp3(tmp_path / "song.mp3")
    code, _out, err = _set(song, backups, capsys, title="New")
    assert code == 0, err
    assert not old.exists() and fresh.exists()


def test_comment_edits_still_count_described_comments_by_id(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (a comment edit merged two described COMMs and dropped a junk one)"""
    def frame(fid: bytes, data: bytes) -> bytes:
        return fid + struct.pack(">IH", len(data), 0) + data

    for extra in (frame(b"COMM", b"\x00engCustom1\x00first") + frame(b"COMM", b"\x00engCustom1\x00second"),
                  frame(b"COMM", b"\x09engSerato\x00data")):
        body = frame(b"TIT2", b"\x00Old") + frame(b"COMM", b"\x00eng\x00plain") + extra + b"\x00" * 64
        song = tmp_path / "c.mp3"
        song.write_bytes(b"ID3\x03\x00\x00" + bytes([0, 0, len(body) >> 7, len(body) & 0x7F]) + body + _mpeg_frames())
        raw = song.read_bytes()
        code, _out, err = _set(song, tmp_path / "bk", capsys, comment="new")
        assert code == 1 and "(a frame mutagen does not read back), which it was not asked to" in err and "COMM" in err, err
        assert song.read_bytes() == raw


def test_a_tight_budget_writes_nothing_and_leaves_no_backup(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (the door's SIGKILL at its timeout lands mid-write)"""
    song = make_mp3(tmp_path / "song.mp3")
    raw = song.read_bytes()
    code, _out, err = _call("set", song, "--backups", tmp_path / "bk", "--budget", "1", "--title=New", capsys=capsys)
    assert code == 1 and err.startswith(f"{song}: not written — 0 s left of the card's wait, the write needs about ")
    assert song.read_bytes() == raw and list((tmp_path / "bk").iterdir()) == []


def test_a_backup_over_the_cap_is_refused_before_the_file_is_touched(tmp_path, capsys, monkeypatch):
    """source: live review of feat/tags-mutagen 2026-10-12 (a 200 MB tail made a backup undo could never read)"""
    song = make_m4a(tmp_path / "song.m4a")
    raw = song.read_bytes()
    monkeypatch.setattr(T, "BACKUP_MAX_BYTES", 2048)
    code, _out, err = _set(song, tmp_path / "bk", capsys, title="New")
    assert code == 1 and "bytes as a backup, over the 2,048 a backup may be — not written" in err
    assert song.read_bytes() == raw and list((tmp_path / "bk").iterdir()) == []


def test_a_riff_wrapped_mp3_is_refused_by_name(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (a RIFF/WAVE .mp3)"""
    f = tmp_path / "wrapped.mp3"
    mp = _mpeg_frames(20)
    fmt = struct.pack("<HHIIHH", 0x55, 2, 44100, 16000, 1, 0) + b"\x00\x00"
    riff = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(mp)) + mp
    f.write_bytes(b"RIFF" + struct.pack("<I", len(riff)) + riff)
    raw = f.read_bytes()
    code, _out, err = _set(f, tmp_path / "bk", capsys, title="New")
    assert code == 1 and "an mp3 wrapped in RIFF/WAVE — not written" in err and f.read_bytes() == raw


def test_the_answer_names_the_real_file_behind_a_link(tmp_path, capsys):
    """source: live review of feat/tags-mutagen 2026-10-12 (the answer named only the link)"""
    real = make_mp3(tmp_path / "real.mp3")
    link = tmp_path / "link.mp3"
    link.symlink_to(real)
    code, out, err = _set(link, tmp_path / "bk", capsys, title="New")
    assert code == 0, err
    assert out.startswith(f"{link} → {real}: title 'Old Title' → 'New'")
    assert link.is_symlink() and ID3(str(real))["TIT2"].text == ["New"]


def test_the_door_says_what_a_killed_program_had_said(monkeypatch, tmp_path):
    """source: live review of feat/tags-mutagen 2026-10-12 (a timeout read as a false 'timed out' with the backup unnamed)"""
    def run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"], output=b"song.mp3: backup /bk/x.json \xe2\x80\x94 writing the file\n")

    monkeypatch.setattr(ir.subprocess, "run", run)
    m = _card()
    song = make_mp3(tmp_path / "song.mp3")
    code, _b, err = ir.run_instrument_action(m, m.get_action("set"), {"file": str(song), "title": "x"},
                                             desk=str(tmp_path), seat="owner", owner_approved=True)
    assert code == 1 and err == ("tags.set: timed out after 120s — before that it said: "
                                 "song.mp3: backup /bk/x.json — writing the file")
