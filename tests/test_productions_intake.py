"""Intake (proposals/productions.md P1): the film asks for what the owner
already has — a folder of canon among it — before any line is handed over."""

from __future__ import annotations

from xlii.tasks.parse import bind_task_args, post_refusals
from xlii.tasks.store import load_stock_pipeline


def _canon_check(value: str, base: str):
    pipe = load_stock_pipeline("film")
    bound = bind_task_args(pipe.params, ["name=one", "length=30", "brief=b", f"canon={value}"])
    return post_refusals(pipe, bound, base=base)


def test_canon_is_a_folder_checked_when_the_film_is_posted(tmp_path):
    """source: spec proposals/productions.md decision 1 (reference canon named as files or a folder; the durable task keeps its post-time checks)"""
    (tmp_path / "canon").mkdir()
    (tmp_path / "song.mp3").write_bytes(b"x")
    refused, out = _canon_check("canon", str(tmp_path))
    assert not refused and out["canon"] == str(tmp_path / "canon")
    refused, _ = _canon_check("song.mp3", str(tmp_path))
    assert refused and "is a file, not a folder" in refused[0]
    refused, _ = _canon_check("nowhere", str(tmp_path))
    assert refused and "is not a folder this box can read" in refused[0]
    refused, _ = _canon_check("<your folder>", str(tmp_path))
    assert refused and "placeholder" in refused[0]


def test_a_positional_film_line_binds_as_before(tmp_path):
    """source: invariant a new film param goes last, so a positional run line (name, track, brief) binds as it did"""
    pipe = load_stock_pipeline("film")
    names = [p.name for p in pipe.params]
    assert names[:3] == ["name", "track", "brief"] and names[-6:] == ["engine", "canon", "script", "footage", "captions", "subtitles"]


def test_mojo_and_iris_ask_what_the_owner_has_before_any_line():
    """source: owner 2026-10-22 "sure, let's make a video — do you have a song? Reference canon? A script?" (productions.md Why 1)"""
    from xlii.stock_seats import STOCK_SEATS
    from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM

    house = HOUSE_ASSIGNER_ADDENDUM
    assert "Asked for a video or a film, ask first" in house
    for param in ("track=", "canon=", "brief=", "length="):
        assert param in house.split("Asked for a video or a film", 1)[1].split("\n", 1)[0]
    iris = STOCK_SEATS["iris"].role
    assert "A NEW FILM starts with what the owner has" in iris and "canon=" in iris


def test_the_card_takes_canon_as_a_folder_param():
    """source: shape"""
    from pathlib import Path

    import xlii
    from xlii.plugin_manifest import parse_manifest

    m = parse_manifest((Path(xlii.__file__).parent / "stock_plugins" / "film.md").read_text())
    canon = next(a for a in m.actions if a.id == "canon")
    assert canon.params["canon"].kind == "folder"
