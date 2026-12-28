"""``repl_history_util`` — kind tags and row formatting for the history panel."""

from __future__ import annotations

from xlii.repl_history_util import (
    abbreviate_history_line,
    clear_repl_history,
    format_history_row,
    history_line_kind,
    is_secret_line,
    load_repl_history_strings,
    secret_safe_history,
)


def test_history_line_kind_tags():
    """source: shape"""
    assert history_line_kind("/tasks list") == "slash"
    assert history_line_kind("  ?what is x") == "ask"
    assert history_line_kind("!ls -la") == "shell"
    assert history_line_kind("plain prompt") == "text"


def test_abbreviate_long_line():
    """source: shape"""
    long = "x" * 100
    out = abbreviate_history_line(long, max_chars=20)
    assert len(out) <= 20
    assert out.endswith("…")


def test_format_history_row_includes_kind():
    """source: shape"""
    assert format_history_row("/help").startswith("[slash]")


def test_load_repl_history_strings_newest_first(tmp_path):
    """source: shape"""
    from prompt_toolkit.history import FileHistory

    xli = tmp_path / ".xlii"
    xli.mkdir()
    hist = FileHistory(str(xli / "repl_history"))
    hist.append_string("/old line")
    hist.append_string("/recent line")
    lines = load_repl_history_strings(xli)
    assert lines[0] == "/recent line"
    assert "/old line" in lines


def test_clear_repl_history_wipes_file(tmp_path):
    """source: spec proposals/done/overnight-slam.md (Track F, the history panel)"""
    from prompt_toolkit.history import FileHistory

    xli = tmp_path / ".xlii"
    xli.mkdir()
    hist = FileHistory(str(xli / "repl_history"))
    hist.append_string("/keep? no")
    assert (xli / "repl_history").exists()
    assert clear_repl_history(xli) is True
    assert not (xli / "repl_history").exists()
    assert load_repl_history_strings(xli) == []
    # missing file is still a successful clear
    assert clear_repl_history(xli) is True


def test_the_shared_history_never_writes_or_offers_back_a_secret_line(tmp_path):
    """source: invariant an /admin secret or code typed at any REPL is never kept in the shared repl_history, and one an older build kept is never offered back"""
    from prompt_toolkit.history import FileHistory

    path = tmp_path / "repl_history"
    FileHistory(str(path)).append_string("/admin unlock old-secret")   # an older build's line
    hist = secret_safe_history(path)
    hist.append_string("/status")
    hist.append_string("/admin unlock hunter2")
    hist.append_string("/admin set-key s3cret")
    hist.append_string("/admin 287082")
    hist.append_string("/admin lock")
    on_disk = path.read_text()
    for secret in ("hunter2", "s3cret", "287082"):
        assert secret not in on_disk
    assert list(hist.get_strings()) == ["/status", "/admin lock"]   # this session's ↑/↓
    fresh = list(secret_safe_history(path).load_history_strings())
    assert fresh == ["/admin lock", "/status"]
    assert "old-secret" not in " ".join(load_repl_history_strings(tmp_path))


def test_is_secret_line_matches_the_tapes_rule():
    """source: shape the lines repl_redact redacts, and no others"""
    assert is_secret_line("/admin unlock x") and is_secret_line("/admin 123456")
    assert not is_secret_line("/admin") and not is_secret_line("/admin lock")
    assert not is_secret_line("") and not is_secret_line("hello")
