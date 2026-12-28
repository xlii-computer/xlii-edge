"""project scan — discover .xlii trees and adopt into the registry."""

from __future__ import annotations

import json

from xlii.project_scan import (
    discover_unregistered_projects,
    register_existing_project,
)
from xlii.registry import Registry, RegistryEntry


def _write_project(root, name: str, *, collection_id: str = ""):
    (root / ".xlii").mkdir(parents=True)
    (root / ".xlii" / "project.json").write_text(json.dumps({
        "name": name,
        "root": str(root.resolve()),
        "collection_id": collection_id,
        "created_at": "2026-01-01T00:00:00Z",
        "conversation_id": f"{name}-conv",
        "local_only": not collection_id,
    }))


def test_discover_skips_registered(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    api = tmp_path / "api"
    _write_project(api, "api")
    reg = Registry()
    reg.upsert(RegistryEntry(
        path=str(api.resolve()),
        collection_id="",
        name="api",
        created_at="2026-01-01T00:00:00Z",
    ))
    found = discover_unregistered_projects([tmp_path], registry=reg)
    assert found == []


def test_discover_finds_unregistered(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    api = tmp_path / "api"
    _write_project(api, "api")
    found = discover_unregistered_projects([tmp_path], registry=Registry())
    assert len(found) == 1
    assert found[0].name == "api"
    assert found[0].root.resolve() == api.resolve()


def test_register_existing_upserts_registry(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    api = tmp_path / "api"
    _write_project(api, "api", collection_id="c-1")
    entry = register_existing_project(api)
    assert entry.name == "api"
    assert entry.collection_id == "c-1"
    reg = Registry.load()
    assert reg.find_by_path(api) is not None


def test_skips_chat_persona_islands_by_default(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    chat_root = tmp_path / ".xlii" / "chat" / "mojo"
    _write_project(chat_root, "mojo")
    found = discover_unregistered_projects([tmp_path / ".xlii"], registry=Registry())
    assert found == []
