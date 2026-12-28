"""housekeep kernel — registry prune and persona forget."""

from __future__ import annotations

import json

from xlii.housekeep import forget_persona_tapes, prune_dead_registry
from xlii.registry import Registry, RegistryEntry


def _write_project(root, name: str):
    (root / ".xlii").mkdir(parents=True)
    (root / ".xlii" / "project.json").write_text(json.dumps({
        "name": name,
        "root": str(root.resolve()),
        "collection_id": "",
        "created_at": "2026-01-01T00:00:00Z",
        "conversation_id": f"{name}-conv",
        "local_only": True,
    }))


def test_prune_dead_registry(tmp_path, monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (the housekeep kernel: registry prune and persona forget)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    dead_path = tmp_path / "gone"
    reg = Registry(entries=[
        RegistryEntry(
            path=str(dead_path.resolve()),
            collection_id="",
            name="gone",
            created_at="2026-01-01T00:00:00Z",
        )
    ])
    dead = reg.prune_dead()
    assert len(dead) == 1
    reg.save()
    assert prune_dead_registry(dry_run=True) == []


def test_forget_persona_tapes(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    name = "orphantape"
    chat = tmp_path / ".xlii" / "chat" / name / "turns"
    chat.mkdir(parents=True)
    (chat / "20260101T000000Z-0001.md").write_text(
        "# turn\n\n## user\nhi\n\n## assistant\nhey\n"
    )
    monkeypatch.setattr("xlii.housekeep.CHAT_STATE_DIR", tmp_path / ".xlii" / "chat")
    monkeypatch.setattr("xlii.housekeep.list_personas", lambda: [])
    removed = forget_persona_tapes([name])
    assert removed == 1
    assert not list(chat.glob("*.md"))
