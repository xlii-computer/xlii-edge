"""Muse Video, stubbed (proposals/productions.md P7): one entry in the engine
registry, listed as unavailable, refused by its preview reason wherever it
can be named — nothing spent, nothing written, no model id invented."""

from __future__ import annotations

import io
from types import SimpleNamespace as NS

import pytest

from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import cuts as cuts_script
from xlii.instrument_scripts import film as F
from xlii.instrument_scripts import film_engines as FE

REASON = "Meta Muse Video, preview; no public API"


def test_naming_the_stub_anywhere_refuses_by_its_preview_reason():
    """source: spec proposals/productions.md P7 gate (selecting the stub anywhere it can be named fails with the preview reason, spends nothing, writes nothing)"""
    for call in (lambda: FE.limits("muse-video"), lambda: FE.engine_module("muse-video"),
                 lambda: FE.default_model("muse-video"), lambda: F.film_limits("muse-video", "")):
        with pytest.raises(Refusal, match=REASON):
            call()
    assert "dev.meta.ai/docs/overview, checked 2026-10-25" in FE.PREVIEW["muse-video"]


def test_the_film_card_and_the_cutlist_refuse_it_before_reading_or_writing(tmp_path, monkeypatch, capsys):
    """source: spec proposals/productions.md P7 gate (fails with the preview reason, spends nothing, writes nothing)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    home = F.house(str(desk), "one", make=True)
    with pytest.raises(Refusal, match=REASON):
        F.v_cuts(NS(desk=str(desk), name="one", pin="cuts:" + "0" * 64 + ",track:none", engine="muse-video", model=""))
    monkeypatch.setattr(F, "pinned_cuts", lambda h, p: {"segments": [{"start": 0.0, "end": 8.0}]})
    monkeypatch.setattr("sys.stdin", io.StringIO('{"scenes": []}'))
    with pytest.raises(Refusal, match=REASON):
        F.v_scenes(NS(desk=str(desk), name="one", pin="x", engine="muse-video", model=""))
    assert list(home.iterdir()) == []
    script = tmp_path / "s.txt"
    script.write_text("This is the first thing we say today. " * 4)
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(dest), f"--script={script}", "--engine", "muse-video"]) != 0
    assert REASON in capsys.readouterr().err and not dest.exists()


def test_the_listing_shows_the_slot_as_unavailable_and_the_task_never_offers_it():
    """source: spec proposals/productions.md P7 (film engine listings show it as unavailable rather than omitting it; not in the task's engine enum; no card file; no model id invented)"""
    from xlii.plugin import Plugin
    from xlii.tasks.store import load_stock_pipeline

    rows = FE.listing()
    assert rows[0].startswith("grok-video — renders") and rows[1].startswith("gemini-video — renders")
    assert rows[-1].startswith("muse-video — unavailable · " + REASON)
    assert F.v_engines(NS()).splitlines()[1:] == rows
    film = load_stock_pipeline("film")
    engine = next(p for p in film.params if p.name == "engine")
    assert engine.enum and "muse-video" not in engine.enum and "muse-video" not in FE.ENGINES
    assert not Plugin(id="muse-video").exists()
