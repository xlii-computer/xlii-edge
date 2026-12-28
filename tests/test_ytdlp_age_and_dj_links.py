"""2026-10-31: the owner asked for a YouTube video's audio. dj spent six
minutes listing the NAS shares for it, and the desk's yt-dlp (apt 2025.04.30)
could not have streamed it anyway. dj now plays a named link with mpv, and
Doctor names a yt-dlp too old for YouTube."""

from __future__ import annotations

import os
import sys
from datetime import date

from xlii import doctor
from xlii.instrument_scripts import ytdlp


def _fake_ytdlp(tmp_path, monkeypatch, version: str) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "yt-dlp"
    exe.write_text(f"#!{sys.executable} -I\nprint({version!r})\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(ytdlp, "_VERSIONS", {})


def _findings(today: date):
    oks, warns = [], []
    doctor._ytdlp_age_finding(lambda m, *a, **k: oks.append(m), lambda m, fix="", *a, **k: warns.append((m, fix)),
                              today=today)
    return oks, warns


def test_doctor_names_a_ytdlp_too_old_for_youtube_and_how_to_upgrade(tmp_path, monkeypatch):
    """source: live 2026-10-31 — yt-dlp 2025.04.30 answered "The page needs to be reloaded" on a Fr. Mike Schmitz video"""
    _fake_ytdlp(tmp_path, monkeypatch, "2025.04.30")
    oks, warns = _findings(date(2026, 10, 31))
    ((msg, fix),) = warns
    assert "yt-dlp 2025.04.30" in msg and "549 days old" in msg and oks == []
    assert fix.startswith("uv tool install --upgrade yt-dlp")


def test_a_fresh_ytdlp_is_ok_and_none_on_path_says_nothing(tmp_path, monkeypatch):
    """source: invariant the age check speaks only about a yt-dlp that is there"""
    _fake_ytdlp(tmp_path, monkeypatch, "2026.10.26")
    oks, warns = _findings(date(2026, 10, 31))
    assert warns == [] and oks == ["yt-dlp 2026.10.26 (5 days old)"]
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert _findings(date(2026, 10, 31)) == ([], [])


def test_dj_plays_a_named_link_with_mpv_and_never_searches_the_shares_for_it():
    """source: owner 2026-10-31 "i was messing with xlii trying to get it to stream a youtube audio for me … it took a while for nothing" """
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["dj"].role
    assert "plugin_call mpv play path=<that link>" in role
    assert "do not search them for it" in role
