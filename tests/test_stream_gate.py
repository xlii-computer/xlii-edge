"""The live stream between trace lines (owner 2026-10-24: the streaming text
"got goofy" — every round's narration ran together in one bubble)."""

from __future__ import annotations

from rich.console import Console

from xlii.serve_face.wire import StreamGate, _WireFile


def _console():
    sent: list[dict] = []
    gate = StreamGate(sent.append)
    con = Console(file=_WireFile(sent.append, gate), force_terminal=False, no_color=True, width=100)
    return con, gate, sent


def test_a_trace_line_closes_the_stream_so_rounds_never_run_together():
    """source: owner 2026-10-24 "the streaming txt stuff got goofy on us … that actually isnt a new bug" (screenshot: "…the last folder I started.The station answered off-screen…" in one bubble)"""
    con, gate, sent = _console()
    gate.chunk("Checking the station, not the last folder I started.")
    con.print("  → plugin_call")
    gate.chunk("The station answered off-screen.")
    con.print("  ✓ plugin_call")
    kinds = [e["type"] for e in sent]
    assert kinds == ["assistant_chunk", "stream_break", "meta_message",
                     "assistant_chunk", "stream_break", "meta_message"]


def test_a_print_with_nothing_streaming_sends_no_break():
    """source: invariant a stream_break is sent only when text streamed since the last trace line"""
    con, gate, sent = _console()
    con.print("a status line")
    con.print("another")
    gate.chunk("")
    con.print("after an empty chunk")
    assert [e["type"] for e in sent] == ["meta_message", "meta_message", "assistant_chunk", "meta_message"]
