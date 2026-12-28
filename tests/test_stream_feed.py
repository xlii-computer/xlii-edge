"""The stream (xlii/stream_feed.py and the face's drawer): every log line,
merged by time, unfiltered, at the desk only."""
from __future__ import annotations

import json
import os
from pathlib import Path

from xlii import stream_feed as sf


def _sources(tmp_path, monkeypatch):
    tool = tmp_path / "stream.jsonl"
    brain = tmp_path / "ledger.jsonl"
    phone = tmp_path / "daemon-audit.log"
    monkeypatch.setattr(sf, "SOURCES", (
        sf.Source("tool", lambda: [tool], sf._parse_tool),
        sf.Source("brain", lambda: [brain], sf._parse_brain),
        sf.Source("phone", lambda: [phone], sf._parse_phone),
    ))
    monkeypatch.setattr(sf, "_jobs_root", lambda: tmp_path / "jobs")
    return tool, brain, phone


def _w(path: Path, *rows: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_every_source_is_merged_by_time(tmp_path, monkeypatch):
    """source: owner 2026-11-08 — "a tape that just showed 'the stream' .. the matrix of all the requests and streams as the log sees it, unfiltered" """
    tool, brain, phone = _sources(tmp_path, monkeypatch)
    _w(brain, {"ts": 30.0, "agent": "dj", "model": "claude-sonnet-5", "role": "orch", "in": 5, "cached": 1, "out": 2})
    _w(tool, {"ts": 20.0, "src": "tool", "who": "dj", "text": "→ bash mpv --next"})
    _w(phone, {"ts": "1970-01-01T00:00:10+00:00", "from": "me@home", "body": "skip", "status": "received"})
    got = sf.Follower().tail(10)
    assert [e["src"] for e in got] == ["phone", "tool", "brain"]
    assert got[1] == {"ts": 20.0, "src": "tool", "who": "dj", "text": "→ bash mpv --next"}
    assert got[2]["text"] == "claude-sonnet-5 (orch) · in 5 (cached 1) · out 2"


def test_poll_returns_only_what_was_written_since(tmp_path, monkeypatch):
    """source: owner 2026-11-08 — "look on long tasks what may really be happening behind the scenes" (live: new lines only)"""
    tool, _brain, _phone = _sources(tmp_path, monkeypatch)
    _w(tool, {"ts": 1.0, "src": "tool", "who": "x", "text": "old"})
    f = sf.Follower()
    f.tail(10)
    assert f.poll() == []
    _w(tool, {"ts": 2.0, "src": "tool", "who": "x", "text": "new"})
    assert [e["text"] for e in f.poll()] == ["new"]
    os.replace(tool, tool.with_name("gone"))                    # rotated away: start over from the top
    _w(tool, {"ts": 3.0, "src": "tool", "who": "x", "text": "after"})
    assert [e["text"] for e in f.poll()] == ["after"]


def test_a_ticket_shows_when_it_opens_and_again_when_it_moves(tmp_path, monkeypatch):
    """source: spec xlii/stream_feed.py (job board tickets as they open, are claimed, finish)"""
    _sources(tmp_path, monkeypatch)
    (tmp_path / "jobs" / "open").mkdir(parents=True)
    (tmp_path / "jobs" / "done").mkdir(parents=True)
    t = tmp_path / "jobs" / "open" / "abcdef0123.json"
    t.write_text(json.dumps({"task": "play the dead", "assignee": "dj"}))
    f = sf.Follower()
    assert [e["text"] for e in f.tail(10)] == ["open · abcdef01 · play the dead"]
    os.replace(t, tmp_path / "jobs" / "done" / "abcdef0123.json")
    moved = f.poll()
    assert [e["text"] for e in moved] == ["done · abcdef01 · play the dead"] and moved[0]["who"] == "dj"


def test_a_note_is_one_short_line_and_never_raises(tmp_path):
    """source: spec xlii/stream_feed.py note (names and short args only; the stream is never a reason a turn fails)"""
    p = tmp_path / "s" / "stream.jsonl"
    sf.note("tool", "mojo", "✓ read_file " + "x" * 1000, path=p)
    row = json.loads(p.read_text().strip())
    assert row["src"] == "tool" and row["who"] == "mojo" and len(row["text"]) == sf.TEXT_CAP
    sf.note("tool", "mojo", "ok", path=Path("/proc/forbidden/stream.jsonl"))   # unwritable: silently skipped


def test_the_agent_writes_a_line_per_tool_start_and_finish(monkeypatch):
    """source: owner 2026-11-08 — the stream shows what long jobs are doing (every process that runs an agent notes its tools)"""
    from types import SimpleNamespace

    from xlii import agent_dispatch

    seen: list = []
    monkeypatch.setattr("xlii.stream_feed.note", lambda src, who, text, **k: seen.append((src, who, text)))
    agent = SimpleNamespace(session=SimpleNamespace(seat_name="dj", conversational=True), project=None)
    agent_dispatch._stream_tool(agent, "→", "bash", {"command": "mpv --next"})
    agent_dispatch._stream_tool(agent, "✗", "read_file", {"path": "a.txt"})
    assert seen == [("tool", "dj", "→ bash mpv --next"), ("tool", "dj", "✗ read_file a.txt")]


def test_the_face_opens_the_stream_and_keeps_it_off_the_glass(tmp_path, monkeypatch):
    """source: owner 2026-11-08 — "redacted summaries" on the phone, so the raw stream stays at the desk"""
    from tests.test_image_preview import _server
    from xlii.serve_face.glass import glass_verb_allowed

    _sources(tmp_path, monkeypatch)
    server, sent = _server(tmp_path)
    server.handle_stream({"action": "open"}, glass=True)
    assert sent[-1]["type"] == "meta_message" and not glass_verb_allowed("stream")[0]
    monkeypatch.setattr(type(server), "STREAM_POLL_S", 0.01, raising=False)
    server.handle_stream({"action": "open"})
    assert sent[-1] == {"type": "stream_lines", "reset": True, "lines": []}
    server.handle_stream({"action": "close"})
    server._stream_thread.join(timeout=2)
    assert not server._stream_thread.is_alive()
    sent.clear()
    assert server._try_face_stream_command("/stream") is True
    assert sent == [{"type": "stream_view", "open": True}]


def test_the_drawer_and_the_menu_entry_are_on_the_page():
    """source: owner 2026-11-08 — "build the desk stream panel first" """
    root = Path(sf.__file__).parent / "face_assets"
    html = (root / "index.html").read_text(encoding="utf-8")
    app = (root / "js" / "app.js").read_text(encoding="utf-8")
    menu = (root / "js" / "menubar.js").read_text(encoding="utf-8")
    assert 'id="stream"' in html and 'id="stream-body"' in html and 'id="stream-pause"' in html
    assert "./stream.js" in app and 'case "stream_lines"' in app and 'case "stream_view"' in app
    assert '"tools:stream"' in menu
