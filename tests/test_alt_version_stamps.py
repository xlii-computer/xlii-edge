"""alt-version V2 — a mutated install self-describes in the artifacts users
paste into bug reports (journal entries, turn receipts); stock stays
byte-identical to today."""

from __future__ import annotations

import pytest

import xlii.alt_version as av
from xlii.journal import JournalEntry
from xlii.turn_receipt import TurnReceipt


@pytest.fixture
def install(monkeypatch):
    def set_state(div):
        monkeypatch.setattr(av, "_CACHED", div)
    yield set_state
    monkeypatch.setattr(av, "_CACHED", None)


_ALT = av.Divergence(av.ALT, (av.Drift("xlii/agent.py", "changed"),), "9c3e2f")


def _entry():
    return JournalEntry(ts="2026-09-25T10:00:00", goal="g", files=["a.py"],
                        tool_calls=1, cwd="/w", uid="u1")


def test_mutated_journal_carries_alt_hash(install):
    """source: spec proposals/done/alt-version.md V2 (a mutated install self-describes)"""
    install(_ALT)
    md = _entry().to_markdown()
    assert "**xlii:** " in md and "+alt.9c3e2f" in md


@pytest.mark.parametrize("state", [av.STOCK, av.DEV, av.UNKNOWN])
def test_non_alt_journal_is_byte_identical(install, state):
    """source: shape"""
    install(av.Divergence(state))
    assert _entry().to_markdown() == (
        "# 2026-09-25T10:00:00\n\n**goal:** g\n**cwd:** /w\n**tool calls:** 1\n"
        "\n**files touched:**\n- a.py\n"
    )


def test_mutated_receipt_ledger_carries_build(install):
    """source: spec proposals/done/alt-version.md V2 (a mutated install self-describes)"""
    install(_ALT)
    d = TurnReceipt(ts=1.0).to_dict()
    assert d["build"].endswith("+alt.9c3e2f")


def test_stock_receipt_ledger_has_no_build_key(install):
    """source: spec proposals/done/alt-version.md V2 (a mutated install self-describes)"""
    install(av.Divergence(av.STOCK))
    assert "build" not in TurnReceipt(ts=1.0).to_dict()
