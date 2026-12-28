"""Text on picture (proposals/productions.md P5): captions shown word for
word, the owner's yes, exactly that text laid on the film as a text track —
the picture copied, never re-encoded."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from test_film_task import SCRIPT as MILL
from test_film_task import Film
from xlii import film_cuts as fc
from xlii import job_runs as R
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import film as F

@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    return d


SCRIPT = ("Welcome to the shop. Today we square a block of aluminum on the mill, the way every machinist "
          "learns it in the first week, with the vise trammed and the parallels clean. Then we check it.\n")


def _desk(tmp_path, monkeypatch, cuts: dict, *, film: bool = True):
    desk = tmp_path / "desk"
    desk.mkdir()
    folder = F.production(str(desk), "one", make=True)
    F.house(str(desk), "one", make=True)
    if film:
        (folder / "film.mp4").write_bytes(b"the stitched film")
    monkeypatch.setattr(F, "pinned_cuts", lambda h, p: cuts)
    return desk, folder


def _ask(desk, **kw):
    return NS(desk=str(desk), name="one", pin="x", captions=kw.get("captions", ""),
              subtitles=kw.get("subtitles", ""), script=kw.get("script", ""))


def test_script_captions_say_each_sentence_while_it_is_said(tmp_path):
    """source: spec proposals/productions.md P5 (captions from the narration script) — timed as the scripted cut list times it, a long sentence in pieces of two lines"""
    cues = F.script_cues(SCRIPT)
    cuts = fc.scripted_cut_list(SCRIPT)
    assert cues[-1][1] + round(fc.SENTENCE_GAP_S * 1000) == round(cuts["duration"] * 1000)
    assert cues[0] == (0, cues[0][1], "Welcome to the shop.")
    assert all(len(F._wrap(t)) <= F.CAPTION_LINES for _a, _b, t in cues)
    assert " ".join(t for _a, _b, t in cues) == " ".join(fc.script_sentences(SCRIPT))   # every word, once, in order
    assert all(a < b for a, b, _t in cues) and all(cues[i][1] <= cues[i + 1][0] for i in range(len(cues) - 1))
    assert F.parse_srt(F.render_srt(cues)) == cues


def test_captions_off_by_default_and_shown_word_for_word_when_asked(tmp_path, monkeypatch):
    """source: spec proposals/productions.md P5 ("off by default; the production asks for it at intake" · "owner-approved as one line with the text shown verbatim before it runs")"""
    desk, folder = _desk(tmp_path, monkeypatch, fc.scripted_cut_list(SCRIPT))
    assert F.v_captions(_ask(desk)).startswith("none — no captions asked")
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT)
    shown = F.v_captions(_ask(desk, captions="script", script=str(script)))
    head, _, srt = shown.partition("\n\n")
    assert head.startswith(f"ready — {len(F.script_cues(SCRIPT))} captions over") and "from the script" in head
    assert srt == F.render_srt(F.script_cues(SCRIPT)) and F._sha(srt.encode()) in head
    assert not (folder / "stitch").exists()                                     # it writes nothing


def test_captions_refuse_what_does_not_belong_to_the_film(tmp_path, monkeypatch):
    """source: invariant captions are the film's own words in its own time — a script it was not cut from, a cue past its end, or two sources are refused by name"""
    desk, _ = _desk(tmp_path, monkeypatch, fc.scripted_cut_list(SCRIPT))
    other = tmp_path / "other.txt"
    other.write_text(SCRIPT + "And one more sentence that was never read.\n")
    with pytest.raises(Refusal, match="changed since the film was cut"):
        F.v_captions(_ask(desk, captions="script", script=str(other)))
    srt = tmp_path / "owner.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello.\n\n2\n00:00:59,000 --> 00:01:30,000\nToo late.\n")
    with pytest.raises(Refusal, match="caption 2 runs past the film's end"):
        F.v_captions(_ask(desk, subtitles=str(srt)))
    with pytest.raises(Refusal, match="not both"):
        F.v_captions(_ask(desk, captions="script", subtitles=str(srt)))
    music = tmp_path / "m"
    music.mkdir()
    desk2, _ = _desk(music, monkeypatch, {"mode": "music", "segments": [{"start": 0, "end": 30.0}]})
    with pytest.raises(Refusal, match="needs a film cut from a narration script"):
        F.v_captions(_ask(desk2, captions="script", script=str(other)))


def test_the_owners_subtitle_file_is_read_as_its_cues(tmp_path, monkeypatch):
    """source: spec proposals/productions.md P5 ("or the owner's subtitle file")"""
    desk, _ = _desk(tmp_path, monkeypatch, {"mode": "even", "segments": [{"start": 0, "end": 30.0}]})
    srt = tmp_path / "owner.vtt"
    srt.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:03.500\nThe fox\nat the door.\n\n00:00:04.000 --> 00:00:06.000\nIt orders.\n")
    shown = F.v_captions(_ask(desk, subtitles=str(srt)))
    assert "from owner.vtt" in shown
    assert F.parse_srt(shown.partition("\n\n")[2]) == [(1000, 3500, "The fox at the door."), (4000, 6000, "It orders.")]


class _Ffmpeg:
    """ffmpeg at the subprocess boundary: the mux copies the film and keeps
    the text it was given as the file's text track; the read-back prints it."""

    def __init__(self, monkeypatch, *, track_says: str = ""):
        self.argvs: list[list[str]] = []
        self.tracks: dict[str, str] = {}
        self.track_says = track_says
        import subprocess

        self.prev = subprocess.run
        monkeypatch.setattr(F, "_ffmpeg", lambda: "ffmpeg")
        monkeypatch.setattr("subprocess.run", self.run)

    def run(self, argv, **kw):
        import subprocess

        if not isinstance(argv, list) or not ("mov_text" in argv or argv[-3:] == ["-f", "srt", "-"]):
            return self.prev(argv, **kw)             # not the captions' ffmpeg (a last frame, the stitch)
        self.argvs.append(list(argv))
        if argv[-1] == "-":
            return subprocess.CompletedProcess(argv, 0, self.tracks[argv[argv.index("-i") + 1]], "")
        film, srt = (argv[i + 1] for i, a in enumerate(argv) if a == "-i")
        shutil.copyfile(film, argv[-1])
        self.tracks[argv[-1]] = self.track_says or Path(srt).read_text()
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_only_the_approved_text_goes_on_and_the_picture_is_copied(tmp_path, monkeypatch):
    """source: spec proposals/productions.md P5 gate (captions on and off produce identical picture lengths; the captioned file's text track matches the approved script by test probe)"""
    desk, folder = _desk(tmp_path, monkeypatch, fc.scripted_cut_list(SCRIPT))
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT)
    shown = F.v_captions(_ask(desk, captions="script", script=str(script)))
    ff = _Ffmpeg(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(shown))
    line = F.v_caption(NS(desk=str(desk), name="one", pin="x"))
    assert line.endswith("→ .xlii/agents/iris/film/one/film-captioned.mp4")
    mux = ff.argvs[0]
    assert mux[mux.index("-c") + 1] == "copy" and "-vf" not in mux and "-c:v" not in mux   # never re-encoded
    assert (folder / "film-captioned.mp4").read_bytes() == (folder / "film.mp4").read_bytes()
    assert (folder / "stitch" / "captions.srt").read_text() == shown.partition("\n\n")[2]
    assert (folder / "film.mp4").read_bytes() == b"the stitched film"                     # the plain film stays


def test_no_caption_is_made_from_text_the_owner_did_not_approve(tmp_path, monkeypatch):
    """source: spec proposals/productions.md P5 gate (no caption is generated from text the owner did not approve)"""
    desk, folder = _desk(tmp_path, monkeypatch, fc.scripted_cut_list(SCRIPT))
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT)
    shown = F.v_captions(_ask(desk, captions="script", script=str(script)))
    ff = _Ffmpeg(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(shown.replace("Welcome to the shop.", "Welcome to my shop.")))
    with pytest.raises(Refusal, match="not the ones shown for approval"):
        F.v_caption(NS(desk=str(desk), name="one", pin="x"))
    assert ff.argvs == [] and not (folder / "film-captioned.mp4").exists()
    # a text track that does not read back as approved: the file is set aside
    ff = _Ffmpeg(monkeypatch, track_says="1\n00:00:00,000 --> 00:00:01,000\nSomething else.\n")
    monkeypatch.setattr("sys.stdin", io.StringIO(shown))
    with pytest.raises(Refusal, match="does not say what was approved"):
        F.v_caption(NS(desk=str(desk), name="one", pin="x"))
    assert not (folder / "film-captioned.mp4").exists()


def test_a_narrated_film_asks_for_its_captions_and_names_the_captioned_file(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P5 (a post-stitch step, owner-approved with the text shown verbatim) — end to end on the film task"""
    script = tmp_path / "squaring.txt"
    script.write_text(MILL)
    cuts = fc.scripted_cut_list(MILL)
    scenes = {"scenes": [{"index": n, "start": s["start"], "end": s["end"],
                          "duration": max(6, -(-round((s["end"] - s["start"]) * 1000) // 1000)),
                          "prompt": f"The mill, step {n}", "refs": []} for n, s in enumerate(cuts["segments"], 1)]}
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=scenes, source=f"script={script}", extra=("captions=script",))
    ff = _Ffmpeg(monkeypatch)
    out = f.step()
    out = f.approve()
    out = f.approve()
    ids = [f"req-{n}" for n in range(1, len(cuts["segments"]) + 1)]
    for rid in ids:
        out = f.render(rid)
        out = f.approve()
    assert out["state"] == R.WAITING and out["ask"]["step"] == "captions-ok", out.get("error")
    srt = F.render_srt(F.script_cues(MILL))
    assert out["ask"]["show"].endswith(srt.strip()) and "Welcome to the shop." in out["ask"]["show"]
    done = f.approve()
    assert done["state"] == R.DONE, done.get("error")
    assert done["last"].endswith("· captioned: .xlii/agents/iris/film/one/film-captioned.mp4")
    assert (f.folder / "stitch" / "captions.srt").read_text() == srt
    assert [a for a in ff.argvs if a[-1] != "-"][0][-1] == str(f.folder / "film-captioned.mp4")
    f.api.close()
