"""edit_image — the paid return from a GIMP export to Imagine."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import xlii.tools as tools_mod
from xlii.tool_context import ToolContext
from xlii.tool_handlers.media import t_edit_image


def _ctx(tmp_path, *, yolo=False, console="c"):
    return ToolContext(
        project=SimpleNamespace(project_root=Path(tmp_path)),
        clients=SimpleNamespace(chat=SimpleNamespace(api_key="k-test")),
        cfg=SimpleNamespace(),
        pool=None,
        yolo=yolo,
        console=console,
    )


def _fake_image():
    from xlii.media_client import GeneratedImage
    return GeneratedImage(data=b"\x89PNG-fake", mime_type="image/png", model="img-m")


def test_flags_match_generate_image():
    """source: shape"""
    from xlii.tool_schemas import (
        IMAGE_SEAT_TOOLS,
        PARALLEL_SAFE,
        PLAN_MODE_TOOLS,
        WORKER_REGISTRY,
        tool_schemas,
    )

    names = {s["function"]["name"] for s in tool_schemas()}
    assert "edit_image" in names
    assert "edit_image" in IMAGE_SEAT_TOOLS
    assert "edit_image" not in PARALLEL_SAFE
    assert "edit_image" not in PLAN_MODE_TOOLS
    assert "edit_image" not in WORKER_REGISTRY


def test_a_gig_brain_does_not_see_it_and_home_does():
    """source: shape"""
    from xlii.chat_backend import ChatBackend, HomeBackend

    assert not ChatBackend().allows_tool("edit_image")
    assert HomeBackend(SimpleNamespace(label="primary")).allows_tool("edit_image")


def test_edit_writes_a_new_file_and_leaves_the_reference(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P2 (edit_image, the paid return from a GIMP export)"""
    ref = tmp_path / "sitting.png"
    ref.write_bytes(b"original-png")
    seen = {}

    def _edit(prompt, refs, **kw):
        seen["prompt"] = prompt
        seen["refs"] = list(refs)
        return [_fake_image()]

    monkeypatch.setattr("xlii.artifacts.edit_image", _edit)
    res = t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "warmer light", "refs": [str(ref)]})
    assert not res.is_error
    assert ref.read_bytes() == b"original-png"
    assert seen["prompt"] == "warmer light"
    assert seen["refs"] == [ref.resolve()]
    assert ".xlii/artifacts/" in res.content
    assert "PNG-fake" not in res.content
    assert "references were not changed" in res.content
    rel = next(line.strip() for line in res.content.splitlines() if ".xlii/artifacts/" in line)
    assert (tmp_path / rel).read_bytes() == b"\x89PNG-fake"
    assert (tmp_path / rel).resolve() != ref.resolve()


def test_a_relative_path_is_inside_the_project(tmp_path, monkeypatch):
    """source: shape"""
    (tmp_path / "shot.png").write_bytes(b"shot")
    monkeypatch.setattr("xlii.artifacts.edit_image", lambda *a, **k: [_fake_image()])
    res = t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "crop tighter", "refs": ["shot.png"]})
    assert not res.is_error
    assert (tmp_path / "shot.png").read_bytes() == b"shot"


def test_an_outside_export_can_be_a_reference(tmp_path, monkeypatch):
    """source: shape"""
    outside = tmp_path / "elsewhere"
    # the project root is a subfolder; the export sits beside it
    project = tmp_path / "desk"
    project.mkdir()
    outside.mkdir()
    export = outside / "region.png"
    export.write_bytes(b"region")
    monkeypatch.setattr("xlii.artifacts.edit_image", lambda *a, **k: [_fake_image()])
    res = t_edit_image(_ctx(project, yolo=True), {"prompt": "keep the mark", "refs": [str(export)]})
    assert not res.is_error
    assert export.read_bytes() == b"region"


def test_too_many_refs_never_calls_the_api(tmp_path, monkeypatch):
    """source: invariant too many refs never calls the api"""
    called = []
    monkeypatch.setattr("xlii.artifacts.edit_image", lambda *a, **k: called.append(1) or [_fake_image()])
    paths = []
    for i in range(4):
        p = tmp_path / f"{i}.png"
        p.write_bytes(b"x")
        paths.append(str(p))
    res = t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "more", "refs": paths})
    assert res.is_error and "max 3" in res.content and called == []


def test_a_missing_file_and_a_non_image_are_refused(tmp_path, monkeypatch):
    """source: invariant a missing file and a non image are refused"""
    called = []
    monkeypatch.setattr("xlii.artifacts.edit_image", lambda *a, **k: called.append(1) or [_fake_image()])
    res = t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "x", "refs": [str(tmp_path / "nope.png")]})
    assert res.is_error and "not found" in res.content
    note = tmp_path / "notes.txt"
    note.write_text("no")
    res = t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "x", "refs": [str(note)]})
    assert res.is_error and "not a png" in res.content
    assert called == []


def test_empty_prompt_and_a_denied_gate_never_call_the_api(tmp_path, monkeypatch):
    """source: invariant empty prompt and a denied gate never call the api"""
    called = []
    monkeypatch.setattr("xlii.artifacts.edit_image", lambda *a, **k: called.append(1) or [_fake_image()])
    ref = tmp_path / "a.png"
    ref.write_bytes(b"a")
    assert t_edit_image(_ctx(tmp_path, yolo=True), {"prompt": "  ", "refs": [str(ref)]}).is_error
    monkeypatch.setattr(tools_mod, "_confirm", lambda prompt: "n")
    res = t_edit_image(_ctx(tmp_path), {"prompt": "warmer", "refs": [str(ref)]})
    assert res.is_error and "denied" in res.content and called == []


def test_headless_refuses(tmp_path):
    """source: shape"""
    ref = tmp_path / "a.png"
    ref.write_bytes(b"a")
    res = t_edit_image(_ctx(tmp_path, console=None), {"prompt": "warmer", "refs": [str(ref)]})
    assert res.is_error and "headless" in res.content
