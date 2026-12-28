"""Tailnet-glass base_url derivation for daemon webcode mint."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

pytest.importorskip("omemo")
pytest.importorskip("slixmpp_omemo")

from xlii.daemon import (
    _serve_public_settings,
    _sync_base_url_port_with_live_face,
    _tailnet_glass_base_url,
)


@dataclass
class _FakeSelf:
    up: bool = True
    ipv4: str = "100.64.0.59"
    dns_name: str = "deskbox.example.ts.net"
    node_name: str = "deskbox"


@dataclass
class _FakeRec:
    port: int = 33593
    host: str = "127.0.0.1"
    pid: int = 1
    token: str = "tok"


def test_tailnet_glass_base_url_from_live_face(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.tailnet.self_status", _FakeSelf)
    monkeypatch.setattr("xlii.face_instance.discover_live", _FakeRec)

    assert _tailnet_glass_base_url() == "http://deskbox.example.ts.net:33593"


def test_sync_base_url_port_with_live_face_rewrites_stale_port(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.tailnet.self_status", _FakeSelf)
    monkeypatch.setattr("xlii.face_instance.discover_live", _FakeRec)

    url = _sync_base_url_port_with_live_face("http://deskbox.example.ts.net:8042")
    assert url == "http://deskbox.example.ts.net:33593"


def test_sync_base_url_leaves_public_spine_alone(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.tailnet.self_status", _FakeSelf)
    monkeypatch.setattr("xlii.face_instance.discover_live", _FakeRec)

    url = _sync_base_url_port_with_live_face("https://xlii-code.dev")
    assert url == "https://xlii-code.dev"


def test_serve_public_settings_falls_back_without_config(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.tailnet.self_status", _FakeSelf)
    monkeypatch.setattr("xlii.face_instance.discover_live", _FakeRec)

    class _Cfg:
        serve_public_base_url = None
        serve_public_code_ttl_s = 300

    monkeypatch.setattr("xlii.config.GlobalConfig.load", lambda: _Cfg())

    base, ttl = _serve_public_settings()
    assert base == "http://deskbox.example.ts.net:33593"
    assert ttl == 300
