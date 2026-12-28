"""Tests for the /agy slash command (ACP front door for Google Antigravity CLI)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from xlii.commands import find_repl_command
from xlii.repl_cmds.agy import _agy_handler
from xlii.repl_cmds.delegate import _parse, run_delegate_command

FAKE = str(Path(__file__).parent / "acp_fake_server.py")


def _parse_agy(rest: str):
    from xlii.harness.detect import list_harness_names

    if not rest.strip() or rest.strip().split(None, 1)[0].lower() not in list_harness_names():
        rest = f"agy {rest}".strip()
    return _parse(rest)


class Rec:
    def __init__(self):
        self.out: list[str] = []

    def print(self, *a, **k):
        del k
        self.out.append(" ".join(str(x) for x in a))

    @property
    def text(self) -> str:
        return "\n".join(self.out)


@pytest.fixture(autouse=True)
def _fake_acp_argv(monkeypatch):
    monkeypatch.setattr(
        "xlii.harness.acp_session.resolve_acp_argv",
        lambda name: [sys.executable, FAKE],
    )


def test_parse_defaults():
    """source: shape"""
    h, mode, model, perm, ctx, task, err = _parse_agy("do the thing")
    assert err is None
    assert (h, mode, model, perm, ctx, task) == (
        "agy",
        "agent",
        None,
        "allow",
        False,
        "do the thing",
    )


def test_parse_plan_model_context():
    """source: shape"""
    assert _parse_agy("--plan --model claude-sonnet-5-5-high --context wire it")[1:6] == (
        "plan",
        "claude-sonnet-5-5-high",
        "allow",
        True,
        "wire it",
    )


def test_agy_matches_delegate_spelling(tmp_path):
    """source: owner 2026-10-21 "can you make this agy work as an acp, the same way cursor, claude, and grok do, in this program" """
    def run_line(line, handler):
        root = tmp_path / line.replace("/", "_").replace(" ", "_")[:40]
        root.mkdir()
        project = types.SimpleNamespace(project_root=root, xli_dir=root / ".xlii")
        con = Rec()
        handler(line, {"console": con, "project": project, "state": None})
        return con.text

    d = run_line("/delegate agy --plan --context wire it", run_delegate_command)
    a = run_line("/agy --plan --context wire it", _agy_handler)
    assert d == a
    assert ".agents/mcp_config.json" in a


def test_command_registers_on_code_and_chat():
    """source: shape"""
    from xlii.repl_cmds import register_all

    register_all()
    cmd = find_repl_command("/agy", "code")
    assert cmd is not None
    assert cmd.name == "agy"
    assert cmd.conversational is True
    assert find_repl_command("/agy", "chat") is not None
