"""Bare ``xlii`` launch dispatch."""

from __future__ import annotations

import argparse
from unittest.mock import patch

import xlii.config as config_mod
from xlii.launch import (
    DEFAULT_LAUNCH,
    cmd_default_launch,
    launch_argv,
    launch_spec,
    normalize_launch,
    should_dispatch_bare,
)

GlobalConfig = config_mod.GlobalConfig


def test_should_dispatch_bare():
    """source: shape"""
    assert should_dispatch_bare([]) is True
    assert should_dispatch_bare(["onboard"]) is False


def test_launch_argv_scratch_tauri():
    """source: shape"""
    spec = normalize_launch({"session": "scratch", "face": "tauri", "scratch_target": "home"})
    assert launch_argv(spec) == ["xlii", "scratch", "--tauri"]


def test_launch_spec_defaults():
    """source: shape"""
    cfg = GlobalConfig()
    spec = launch_spec(cfg)
    assert spec["session"] == DEFAULT_LAUNCH["session"]
    assert spec["face"] == DEFAULT_LAUNCH["face"]


def test_launch_spec_from_onboard_block():
    """source: shape"""
    cfg = GlobalConfig()
    cfg.onboard = {"launch": {"session": "chat", "face": "repl", "chat_persona": "mojo"}}
    spec = launch_spec(cfg)
    assert spec["session"] == "chat"
    assert spec["face"] == "repl"
    assert spec["chat_persona"] == "mojo"


def test_cmd_default_launch_not_onboarded(monkeypatch, tmp_path, capsys):
    """source: shape"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    rc = cmd_default_launch()
    assert rc == 1
    assert "not onboarded" in capsys.readouterr().out.lower()


def test_cmd_default_launch_runs_scratch(monkeypatch, tmp_path):
    """source: shape"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        '{"onboard": {"completed_at": "2026-01-01T00:00:00+00:00", '
        '"launch": {"session": "scratch", "face": "repl"}}}'
    )
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    with patch("xlii.cmds.project.scratch.cmd_scratch", return_value=0) as mock:
        rc = cmd_default_launch()
    assert rc == 0
    mock.assert_called_once()
    ns = mock.call_args[0][0]
    assert isinstance(ns, argparse.Namespace)
    assert ns.tauri is False
    assert ns.tui is False
