"""check_docs validates slash words inside PLAIN fences (banners, menus) —
2026-09-24: the README banner named `/lint` (a tool, not a command) and the
checker only looked at inline code spans and `xlii <sub>` example lines."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("check_docs", ROOT / "scripts" / "check_docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from xlii.repl_cmds import register_all

    register_all()
    return mod


def test_a_fake_command_in_a_banner_is_caught():
    """source: spec proposals/done/howto-help-corpus.md (check_docs and plain fences)"""
    cd = _load()
    text = "```\n   check /lint · /promote\n```\n"
    errs = cd._fenced_slash_errors(text, "README.md")
    assert errs == ["README.md: `/lint` (in a plain block) — not a registered slash command"]


def test_real_commands_in_a_banner_pass():
    """source: spec proposals/done/howto-help-corpus.md (check_docs and plain fences)"""
    cd = _load()
    assert cd._fenced_slash_errors("```\n  /plan · /rail · /help\n```\n", "R.md") == []


def test_shell_fences_are_left_alone():
    """source: shape"""
    cd = _load()
    text = "```bash\ncd /tmp\nls /frobnicate\n```\n"
    assert cd._fenced_slash_errors(text, "R.md") == []


def test_placeholders_and_daemon_verbs_pass():
    """source: shape"""
    cd = _load()
    text = "```\n/tasks run 'a |> ?b |> /slash'\n/webcode → mints the code\n```\n"
    assert cd._fenced_slash_errors(text, "R.md") == []


def test_prose_outside_fences_is_not_this_checks_job():
    """source: spec proposals/done/howto-help-corpus.md (check_docs and plain fences)"""
    cd = _load()
    assert cd._fenced_slash_errors("the /lint word in prose\n", "R.md") == []


def test_the_live_docs_are_clean():
    """source: spec proposals/done/howto-help-corpus.md (check_docs and plain fences)"""
    cd = _load()
    for rel in cd.CHECKED_DOCS:
        assert cd.check_doc(rel) == [], rel
