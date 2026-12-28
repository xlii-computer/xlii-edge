"""Drivers and scene kinds (proposals/productions.md P4): a script and the
owner's clips make the timeline; a scene is rendered, a clip, a still or a
title, and only a rendered one spends."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii import film_cuts as fc
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import cuts as cuts_script
from xlii.instrument_scripts import film as F

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


def test_a_script_is_cut_at_sentence_ends_at_a_narrators_pace():
    """source: spec proposals/productions.md P4 (scribe's narration script → sentences → segments by speaking rate)"""
    text = "# A heading says nothing\n\nOne two three four five. " + "Six seven eight nine ten eleven twelve. " * 6
    sentences = fc.script_sentences(text)
    assert sentences[0] == "One two three four five." and len(sentences) == 7
    doc = fc.scripted_cut_list(text)
    ends = []
    at = 0
    for s in sentences:
        at += round(fc.spoken_seconds(s) * 1000)
        ends.append(at / 1000)
    assert doc["mode"] == "scripted" and doc["source"] == "script" and doc["duration"] == ends[-1]
    for seg in doc["segments"]:
        assert fc.MIN_S <= seg["end"] - seg["start"] <= fc.MAX_S
        assert seg["end"] in ends                                   # every cut at a sentence end
    assert doc["segments"][0]["label"].startswith("One two three four five.")
    with pytest.raises(ValueError, match="holds no sentence"):
        fc.scripted_cut_list("# only a heading\n\n...")


def test_footage_is_one_segment_per_clip_as_long_as_the_clip():
    """source: spec proposals/productions.md P4 (a footage driver beside music/speech/even, the same cuts.json)"""
    doc = fc.footage_cut_list([("a.mp4", 12.5), ("b.mov", 31.25)])
    assert [(s["start"], s["end"], s["label"]) for s in doc["segments"]] == [
        (0.0, 12.5, "footage/a.mp4"), (12.5, 43.75, "footage/b.mov")]
    assert doc["mode"] == "footage" and fc.read_cut_list(doc)[0] == 43.75
    with pytest.raises(ValueError, match="no length"):
        fc.footage_cut_list([("a.mp4", 0)])


def test_the_cut_list_program_takes_one_source_and_reads_a_script_with_no_program(tmp_path, monkeypatch, capsys):
    """source: invariant a film's timeline has one source — its track, a length, a script or its clips — and a script runs no program"""
    monkeypatch.setattr(cuts_script, "_run", lambda argv: pytest.fail(f"a program ran: {argv}"))
    script = tmp_path / "s.txt"
    script.write_text("This is the first thing we say today. " * 4)
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(dest), f"--script={script}"]) == 0
    assert "scripted" in capsys.readouterr().out
    assert json.loads(dest.read_text())["mode"] == "scripted"
    assert cuts_script.main(["cuts", str(tmp_path / "b.json"), f"--script={script}", "--length", "30"]) != 0
    assert "not --length and --script" in capsys.readouterr().err


def test_footage_lengths_are_read_by_ffprobe_in_name_order(tmp_path, monkeypatch, capsys):
    """source: spec proposals/productions.md P4 (footage driver, same cuts.json)"""
    clips = tmp_path / "clips"
    clips.mkdir()
    for name in ("b roll.mov", "a.MP4", "notes.txt"):
        (clips / name).write_bytes(MP4)
    monkeypatch.setattr(cuts_script, "_tool", lambda name, why: name)
    monkeypatch.setattr(cuts_script, "probe_length",
                        lambda ffprobe, src: ({"a.MP4": 8.0, "b roll.mov": 20.5}[src.name], "mov"))
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(dest), f"--footage={clips}"]) == 0
    segs = json.loads(dest.read_text())["segments"]
    assert [(s["label"], s["end"]) for s in segs] == [("footage/a.mp4", 8.0), ("footage/b-roll.mov", 28.5)]


def _cuts(*lengths):
    segs, at = [], 0.0
    for n in lengths:
        segs.append({"start": at, "end": at + n, "label": "", "why": ""})
        at += n
    return {"version": 1, "mode": "even", "segments": segs}


def test_only_a_generated_scene_is_rendered_and_each_kind_is_checked_by_name():
    """source: spec proposals/productions.md decision 5 (scenes have kinds: generated · footage · still · title; only generated scenes spend)"""
    cuts = _cuts(10.0, 10.0, 10.0, 10.0)
    reply = json.dumps({"scenes": [
        {"index": 1, "start": 0.0, "end": 10.0, "kind": "title", "text": "Part one"},
        {"index": 2, "start": 10.0, "end": 20.0, "kind": "footage", "source": "footage/a.mp4"},
        {"index": 3, "start": 20.0, "end": 30.0, "kind": "still", "source": "refs/x.png"},
        {"index": 4, "start": 30.0, "end": 40.0, "duration": 10, "prompt": "a shot", "refs": []}]})
    out = F.check_scenes(reply, cuts, "", "grok-video")
    assert [s["kind"] for s in out] == ["title", "footage", "still", "generated"]
    assert [s["duration"] for s in out] == [0, 0, 0, 10]
    bad = [({"kind": "song"}, "not one of generated"), ({"kind": "footage", "source": "/etc/passwd"}, "footage/<name>"),
           ({"kind": "still", "source": "renders/x.png"}, "refs/<name> or footage/<name>"),
           ({"kind": "title", "text": ""}, "needs its text"), ({"kind": "title", "text": "x" * 201}, "at most 200")]
    for extra, why in bad:
        one = json.dumps({"scenes": [{"index": 1, "start": 0.0, "end": 10.0, **extra}]})
        with pytest.raises(Refusal, match=why):
            F.check_scenes(one, _cuts(10.0), "", "grok-video")


def test_a_rendered_scene_longer_than_the_engine_renders_is_refused_by_name():
    """source: invariant a generated scene is never longer than its engine renders — a footage-driven list's long clip stays footage"""
    reply = json.dumps({"scenes": [{"index": 1, "start": 0.0, "end": 20.0, "duration": 15, "prompt": "p", "refs": []}]})
    with pytest.raises(Refusal, match="make it footage, a still or a title"):
        F.check_scenes(reply, {"version": 1, "mode": "footage", "segments": [
            {"start": 0.0, "end": 20.0, "label": "footage/a.mp4", "why": ""}]}, "", "grok-video")


def test_canon_takes_clips_into_footage_by_their_bytes(tmp_path):
    """source: spec proposals/productions.md P4 (owner's file copied in as a new file, hash-pinned like everything else in the folder)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    canon = tmp_path / "material"
    canon.mkdir()
    (canon / "Street Corner.MP4").write_bytes(MP4)
    (canon / "fake.mp4").write_text("not a clip")
    F.production(str(desk), "one", make=True)
    line = F.v_canon(SimpleNamespace(desk=str(desk), name="one", canon=str(canon), footage=""))
    assert line.startswith("canon: footage/Street-Corner.mp4 (skipped") and "fake.mp4" in line
    assert (F.production(str(desk), "one") / "footage" / "Street-Corner.mp4").read_bytes() == MP4


def test_stage_puts_each_take_in_its_scenes_place(tmp_path, monkeypatch):
    """source: spec proposals/productions.md decision 4 (every driver writes the same cuts.json; scribe, the render loop and the stitch do not learn which driver ran)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    folder = F.production(str(desk), "one", make=True)
    home = F.house(str(desk), "one", make=True)
    (home / "cuts.json").write_text(json.dumps(_cuts(10.0, 10.0, 10.0)))
    for sub, name in (("renders", "r1.mp4"), ("takes", "scene-1.mp4"), ("takes", "scene-3.mov")):
        (folder / sub).mkdir(exist_ok=True)
        (folder / sub / name).write_bytes(MP4)
    scenes = [{"index": 1, "kind": "footage"}, {"index": 2, "kind": "generated"}, {"index": 3, "kind": "footage"}]
    monkeypatch.setattr(F, "pinned_cuts", lambda h, p: {})
    monkeypatch.setattr(F, "pinned_track", lambda h, p: None)
    monkeypatch.setattr(F, "pinned_scenes", lambda h, s: {"scenes": scenes})
    a = SimpleNamespace(desk=str(desk), name="one", pin="x", takes='["r1"]', scenes="s")
    F.v_stage(a)
    assert json.loads((home / "takes.json").read_text()) == {
        "clips": ["takes/scene-1.mp4", "renders/r1.mp4", "takes/scene-3.mov"]}
    with pytest.raises(Refusal, match="2 renders for 1 rendered scene"):
        F.v_stage(SimpleNamespace(**{**a.__dict__, "takes": '["r1", "r2"]'}))
