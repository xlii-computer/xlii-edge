"""Attribution ratchet: adapted third-party work keeps its MIT credit.

The irreversible-command corpus in shellgate is adapted from agent-harness
(MIT). This asserts the attribution the license requires stays present, so a
future refactor can't silently strip it.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_shellgate_names_agent_harness():
    """source: shape"""
    src = (ROOT / "xlii" / "shellgate.py").read_text()
    assert "agent-harness" in src, "shellgate must credit the adapted corpus source"


def test_third_party_notices_covers_agent_harness():
    """source: shape"""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    assert "agent-harness" in notices
    assert "Jake Selby" in notices
    assert "MIT" in notices
