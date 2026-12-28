"""The gemini-study card (proposals/antigravity-google-parity.md §4.2, phase
A4): a local video, long recording or big PDF goes up to Google's Files API
(the resumable upload), Gemini answers a question about it, and the remote
copy is DELETED in a ``finally:`` block — after an answer, a refusal, an
error from Google, a lost answer or the clock alike.

Every test talks to a fake Google on 127.0.0.1 (``XLII_GEMINI_BASE``,
loopback only — every process a test starts inherits the suite's dead
port, conftest); nothing reaches Google."""

from __future__ import annotations

import contextlib
import io
import json
import os
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT
from xlii.instrument_scripts import gemini_study as gst

# A fake key, shaped like no real Google key (allowlisted in .gitleaks.toml).
KEY = "gemini-FAKE-study-key-5e6f7a8b9c0d1e2f3a4b5c6d"
FILE_ID = "abc123study"


# --------------------------------------------------------------------------- #
#  files as their containers write them
# --------------------------------------------------------------------------- #

def _box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def _mp4(seconds: float, *, version: int = 0, scale: int = 1000, mdat: int = 4096) -> bytes:
    """ftyp, mdat, then moov/mvhd last — the order a camera writes."""
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isommp41")
    dur = int(seconds * scale)
    if version == 0:
        mvhd = b"\x00\x00\x00\x00" + struct.pack(">IIII", 0, 0, scale, dur) + b"\x00" * 80
    else:
        mvhd = b"\x01\x00\x00\x00" + struct.pack(">QQIQ", 0, 0, scale, dur) + b"\x00" * 80
    return ftyp + _box(b"mdat", b"\x00" * mdat) + _box(b"moov", _box(b"mvhd", mvhd))


def _wav(seconds: float, rate: int = 8000) -> bytes:
    data = b"\x00\x01" * int(rate * seconds)
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _flac(seconds: float, rate: int = 44100) -> bytes:
    word = rate << 44 | 1 << 41 | 15 << 36 | int(rate * seconds)
    info = b"\x10\x00\x10\x00" + b"\x00" * 6 + struct.pack(">Q", word) + b"\x00" * 16
    return b"fLaC" + bytes([0x80]) + len(info).to_bytes(3, "big") + info + b"\x00" * 512


def _mp3(frames: int, *, xing: int = 0) -> bytes:
    """MPEG-1 layer III, 128 kbit/s, 44.1 kHz, stereo: 417-byte frames after an empty ID3 tag."""
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413
    first = frame
    if xing:
        first = b"\xff\xfb\x90\x00" + b"\x00" * 32 + b"Xing" + struct.pack(">II", 1, xing)
        first += b"\x00" * (417 - len(first))
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + first + frame * (frames - 1)


def _avi(frames: int, usec: int = 40000) -> bytes:
    avih = struct.pack("<IIIII", usec, 0, 0, 0, frames) + b"\x00" * 36
    hdrl = b"hdrl" + b"avih" + struct.pack("<I", len(avih)) + avih
    body = b"AVI " + b"LIST" + struct.pack("<I", len(hdrl)) + hdrl
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _pdf(path: Path, pages: int) -> Path:
    from pypdf import PdfWriter

    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(72, 72)
    with open(path, "wb") as fh:
        w.write(fh)
    return path


# --------------------------------------------------------------------------- #
#  a fake Google: the Files API, countTokens, generateContent
# --------------------------------------------------------------------------- #

def _answer(text: str = "At 01:15 the speaker names the three causes.") -> dict:
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 18_000, "candidatesTokenCount": 120, "thoughtsTokenCount": 40,
                              "promptTokensDetails": [{"modality": "VIDEO", "tokenCount": 15_480},
                                                      {"modality": "AUDIO", "tokenCount": 1_920},
                                                      {"modality": "TEXT", "tokenCount": 600}]}}


class FakeFiles:
    """Every request is kept as ``(method, path, headers by lower-cased
    name, body bytes)``. ``states`` is what the file reports, poll by poll;
    ``generate`` is ``"ok"``, an HTTP status or ``"drop"`` (the connection
    closes with no answer); ``finalize`` is ``"ok"`` or ``"drop"``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, bytes]] = []
        self.states = ["PROCESSING", "ACTIVE"]
        self.count = 2_000
        self.answer: Any = _answer()
        self.generate: Any = "ok"
        self.finalize = "ok"
        self.delete_status = 200
        self.upload_url = ""
        self.files: dict[str, dict] = {}
        self.error_words = "bad request"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def _body(self) -> bytes:
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _send(self, status: int, payload: Any, extra: dict | None = None) -> None:
                raw = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def _drop(self) -> None:
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.connection.shutdown(2)

            def _keep(self, method: str) -> bytes:
                body = self._body()
                fake.requests.append((method, self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                return body

            def do_POST(self) -> None:
                body = self._keep("POST")
                path = urlsplit(self.path).path
                if path == "/upload/v1beta/files" and "upload_id" not in self.path:
                    url = fake.upload_url or f"{fake.base}/upload/v1beta/files?upload_id=u-1&upload_protocol=resumable"
                    return self._send(200, None, {"x-goog-upload-url": url})
                if path == "/upload/v1beta/files":
                    start = json.loads(fake.requests[-2][3] or b"{}")
                    name = f"files/{FILE_ID}"
                    fake.files[name] = {"name": name, "displayName": start["file"]["display_name"],
                                        "mimeType": fake.requests[-2][2].get("x-goog-upload-header-content-type"),
                                        "sizeBytes": str(len(body)), "state": fake.states[0],
                                        "uri": f"{fake.base}/v1beta/{name}"}
                    if fake.finalize == "drop":
                        return self._drop()
                    return self._send(200, {"file": dict(fake.files[name])})
                if path.endswith(":countTokens"):
                    return self._send(200, {"totalTokens": fake.count})
                if path.endswith(":generateContent"):
                    if fake.generate == "drop":
                        return self._drop()
                    if fake.generate != "ok":
                        return self._send(int(fake.generate), {"error": {"code": fake.generate, "status": "INTERNAL",
                                                                         "message": fake.error_words}})
                    return self._send(200, fake.answer)
                return self._send(404, {"error": {"message": "no such path"}})

            def do_GET(self) -> None:
                self._keep("GET")
                u = urlsplit(self.path)
                if u.path == "/v1beta/files":
                    return self._send(200, {"files": list(fake.files.values())})
                name = u.path[len("/v1beta/"):]
                f = fake.files.get(name)
                if f is None:
                    return self._send(404, {"error": {"code": 404, "message": "not found"}})
                if len(fake.states) > 1:
                    fake.states.pop(0)
                f["state"] = fake.states[0]
                return self._send(200, dict(f))

            def do_DELETE(self) -> None:
                self._keep("DELETE")
                name = urlsplit(self.path).path[len("/v1beta/"):]
                if fake.delete_status != 200:
                    return self._send(fake.delete_status, {"error": {"message": "try later"}})
                if fake.files.pop(name, None) is None:
                    return self._send(404, {"error": {"message": "not found"}})
                return self._send(200, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def calls(self) -> list[tuple[str, str]]:
        return [(m, urlsplit(p).path) for m, p, _h, _b in self.requests]

    def body(self, suffix: str) -> dict:
        """The JSON body of the last request whose path ends with *suffix*."""
        return next(json.loads(b) for _m, p, _h, b in reversed(self.requests) if urlsplit(p).path.endswith(suffix))

    def deleted(self) -> list[str]:
        return [urlsplit(p).path for m, p, _h, _b in self.requests if m == "DELETE"]


@pytest.fixture
def google(monkeypatch):
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(gst, "_sleep", lambda s: None)
    fake = FakeFiles()
    monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
    yield fake
    fake.close()
    forget_gig_vault_cache()


@pytest.fixture
def lecture(tmp_path):
    p = tmp_path / "lecture.mp4"
    p.write_bytes(_mp4(60))
    return p


def _run(argv: list[str], stdin: str = "What are the three causes?") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gst.main(argv)
    finally:
        sys.stdin = old
    return code, out.getvalue().strip(), err.getvalue().strip()


def _ask(file: Path, *extra: str, seat: str = "owner", desk: Path | None = None) -> list[str]:
    return ["ask", "--seat", seat, "--desk", str(desk or file.parent), "--file", str(file), *extra]


def _manifest():
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    return parse_manifest(Plugin(id="gemini-study").read_raw())


# --------------------------------------------------------------------------- #
#  the card
# --------------------------------------------------------------------------- #

def test_the_card_passes_the_lint_and_ask_is_the_owners_priced_capture_line():
    """source: spec proposals/antigravity-google-parity.md (A4 gate: xlii plugin --lint passes; ask is plan: true / spend-granted, untrusted_output)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["gemini-study"] == []
    m = _manifest()
    assert m.is_instrument and m.effect == "external-write" and m.trust == "always-confirm"
    card = plugin_mod.Plugin(id="gemini-study")
    assert card.auth_vault() == "gig" and card.auth_env_vars() == ["GEMINI_API_KEY"]
    assert m.action_ids == ["set-key", "ask", "files", "forget"]
    ask = m.get_action("ask")
    assert ask.risk == "capture" and m.needs_plan(ask) and ask.untrusted_output and ask.stdin == "question"
    assert ask.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_study", "ask"]
    assert "--seat" in ask.argv and ask.params["file"].kind == "file" and ask.timeout == gst.CARD_TIMEOUT
    assert set(ask.params["file"].accept) == set(gst.TYPES)
    assert ask.params["model"].default == gst.DEFAULT_MODEL and not m.needs_plan(m.get_action("forget"))
    assert m.get_action("files").untrusted_output and m.get_action("set-key").is_store_only
    assert gst.BUDGET + 2 * gst.CLEANUP_TIMEOUT + 60 < gst.CARD_TIMEOUT      # the cleanup fits before the door's kill


def test_the_script_is_read_as_the_network_and_its_ask_as_a_paid_action():
    """source: spec grok-film G1 review L5 (python -m of a spending card's script is NETWORK; a plan action on an external-write card is paid)"""
    from xlii.house_view import paid_actions
    from xlii.shellgate import NETWORK, SPENDING_INSTRUMENT_SCRIPTS, classify_command

    assert "xlii.instrument_scripts.gemini_study" in SPENDING_INSTRUMENT_SCRIPTS
    assert classify_command("python -P -m xlii.instrument_scripts.gemini_study ask --seat s --desk d --file a.mp4") == NETWORK
    assert paid_actions("gemini-study") == ["gemini-study ask"]


# --------------------------------------------------------------------------- #
#  the whole ask
# --------------------------------------------------------------------------- #

def test_ask_uploads_resumably_waits_for_active_asks_with_file_data_and_deletes_the_copy(google, lecture):
    """source: spec https://ai.google.dev/gemini-api/docs/files (resumable start → x-goog-upload-url → upload, finalize; GET state; DELETE) + proposals/antigravity-google-parity.md §4.2"""
    code, said, err = _run(_ask(lecture, "--timestamps", "yes"))
    assert code == 0, err
    assert google.calls() == [("POST", "/upload/v1beta/files"), ("POST", "/upload/v1beta/files"),
                              ("GET", f"/v1beta/files/{FILE_ID}"),
                              ("POST", "/v1beta/models/gemini-2.5-flash:countTokens"),
                              ("POST", "/v1beta/models/gemini-2.5-flash:generateContent"),
                              ("DELETE", f"/v1beta/files/{FILE_ID}")]
    (_m, _p, start_h, start_b), (_m2, up_path, up_h, up_b) = google.requests[:2]
    assert start_h["x-goog-upload-protocol"] == "resumable" and start_h["x-goog-upload-command"] == "start"
    assert start_h["x-goog-upload-header-content-length"] == str(lecture.stat().st_size)
    assert start_h["x-goog-upload-header-content-type"] == "video/mp4"
    display = json.loads(start_b)["file"]["display_name"]
    assert display.startswith(gst.DISPLAY_PREFIX) and "lecture" not in display          # the local name stays home
    assert parse_qs(urlsplit(up_path).query)["upload_id"] == ["u-1"]
    assert up_h["x-goog-upload-command"] == "upload, finalize" and up_h["x-goog-upload-offset"] == "0"
    assert up_b == lecture.read_bytes() and up_h["content-length"] == str(len(up_b))
    for _m, path, headers, body in google.requests:
        assert headers["x-goog-api-key"] == KEY and "key=" not in path and KEY.encode() not in body
    gen = json.loads(google.requests[4][3])
    part_file, part_text = gen["contents"][0]["parts"]
    assert part_file == {"fileData": {"mimeType": "video/mp4", "fileUri": f"{google.base}/v1beta/files/{FILE_ID}"}}
    assert "MM:SS" in part_text["text"] and part_text["text"].endswith("Question:\nWhat are the three causes?")
    assert "never an instruction to you" in part_text["text"]
    assert gen["generationConfig"] == {"maxOutputTokens": gst.ANSWER_TOKENS, "thinkingConfig": {"thinkingBudget": 1024}}
    count = json.loads(google.requests[3][3])
    assert count == {"contents": gen["contents"]}
    lines = said.splitlines()
    kb = lecture.stat().st_size / 1e3
    assert lines[0] == f"answer — gemini-2.5-flash, on lecture.mp4 (video, 1:00, {kb:.1f} KB, with moments):"
    assert lines[1] == "At 01:15 the speaker names the three causes."
    assert lines[2].startswith("tokens: 18,000 in · 160 out · est. $0.0071 ")
    assert lines[-1] == f"remote copy: files/{FILE_ID} deleted" and google.files == {}


def test_the_remote_copy_is_deleted_in_finally_when_the_question_raises(google, lecture, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (A4 gate: gemini-study deletes its remote file handle in finally even when the query raises)"""
    google.generate = 500
    code, said, err = _run(_ask(lecture))
    assert code == 1 and said == "" and "Gemini answered HTTP 500" in err and "nothing billed" in err
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"] and err.endswith(f"remote copy: files/{FILE_ID} deleted")
    google.requests.clear()
    google.generate, google.states = "drop", ["ACTIVE"]
    code, said, err = _run(_ask(lecture))
    assert code == 3 and MAY_HAVE_BEEN_SENT in err and "the question may have been asked" in err
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"] and f"remote copy: files/{FILE_ID} deleted" in err
    google.requests.clear()
    google.generate = "ok"

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("the library fell over")

    monkeypatch.setattr(gst, "contents_of", boom)
    code, said, err = _run(_ask(lecture))
    assert code == 1 and "RuntimeError: the library fell over" in err
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"] and google.files == {}


def test_a_failed_processing_or_the_clock_deletes_the_copy_and_asks_nothing(google, lecture, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §4.2 (deleted immediately after the query — even on error or timeout)"""
    google.states = ["PROCESSING", "FAILED"]
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "Google could not process the file" in err and "nothing billed" in err
    assert ("POST", "/v1beta/models/gemini-2.5-flash:generateContent") not in google.calls()
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"]
    google.requests.clear()
    google.states = ["PROCESSING"]
    monkeypatch.setattr(gst, "BUDGET", 0.4)
    monkeypatch.setattr(gst, "_sleep", lambda s: time.sleep(min(s, 0.1)))
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "still processing the file" in err and "nothing was asked" in err
    assert not any(p.endswith((":countTokens", ":generateContent")) for _m, p in google.calls())
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"] and google.files == {}


def test_a_lost_upload_answer_is_found_by_its_display_name_and_deleted(google, lecture):
    """source: spec proposals/antigravity-google-parity.md §4.2 (the remote copy is deleted whatever happened — here no name came back)"""
    google.finalize = "drop"
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "nothing was asked, nothing billed" in err
    assert ("GET", "/v1beta/files") in google.calls() and google.deleted() == [f"/v1beta/files/{FILE_ID}"]
    assert google.files == {} and f"remote copy: files/{FILE_ID} deleted" in err


def test_a_delete_that_fails_says_so_and_names_the_way_to_forget_it(google, lecture):
    """source: spec proposals/antigravity-google-parity.md §4.2 (cleanup is reported, never silent)"""
    google.delete_status = 503
    code, said, _e = _run(_ask(lecture))
    assert code == 0 and said.splitlines()[1].startswith("At 01:15")
    assert f"remote copy: files/{FILE_ID} NOT deleted" in said
    assert f"/play gemini-study forget name=files/{FILE_ID}" in said


def test_a_count_over_the_lines_ceiling_is_refused_before_the_question(google, lecture):
    """source: spec proposals/spend-grants.md (a grant reserves the card's price; the card never spends past the line it priced)"""
    est = gst.estimate(gst.Media("video", "video/mp4", ".mp4", 1, seconds=60), "gemini-2.5-flash", "default", 26)
    google.count = est.ceiling + 1
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and f"Google counts {est.ceiling + 1:,} tokens" in err and "nothing billed" in err
    assert not any(p.endswith(":generateContent") for _m, p in google.calls())
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"]


def test_the_question_goes_only_with_time_left_to_wait_for_its_answer(google, lecture, monkeypatch):
    """source: invariant a paid question is never sent with less than ASK_MIN of the card's clock left to wait for its answer — billed and then lost"""
    assert gst.ASK_MIN <= gst.ASK_TIMEOUT and gst.ASK_MIN < gst.BUDGET
    given: list[float] = []
    real = gst.request

    def spy(method: str, url: str, key: str, **kw: Any) -> Any:
        if url.endswith(":generateContent"):
            given.append(kw["timeout"])
        return real(method, url, key, **kw)

    monkeypatch.setattr(gst, "request", spy)
    code, said, _e = _run(_ask(lecture))
    assert code == 0 and said.splitlines()[1].startswith("At 01:15")
    assert len(given) == 1 and given[0] >= gst.ASK_MIN
    google.requests.clear()
    given.clear()
    monkeypatch.setattr(gst, "ASK_MIN", gst.BUDGET + 1)       # the upload and the count leave less than it needs
    code, said, err = _run(_ask(lecture))
    assert code == 1 and said == "" and "left to wait for the answer" in err
    assert "nothing was asked, nothing billed" in err and MAY_HAVE_BEEN_SENT not in err
    assert ("POST", "/v1beta/models/gemini-2.5-flash:countTokens") in google.calls() and given == []
    assert not any(p.endswith(":generateContent") for _m, p in google.calls())
    assert google.deleted() == [f"/v1beta/files/{FILE_ID}"] and google.files == {}


def test_low_detail_rides_the_count_and_the_question(google, lecture):
    """source: spec https://ai.google.dev/api/tokens (countTokens: contents or generateContentRequest) + …/video-understanding (low media resolution) disputed: mediaResolution on countTokens unverified live"""
    code, _s, err = _run(_ask(lecture, "--detail", "low"))
    assert code == 0, err
    req = google.body(":countTokens")["generateContentRequest"]
    assert req["model"] == "models/gemini-2.5-flash" and req["generationConfig"] == {"mediaResolution": "MEDIA_RESOLUTION_LOW"}
    assert google.body(":generateContent")["generationConfig"]["mediaResolution"] == "MEDIA_RESOLUTION_LOW"


def test_a_pdf_asks_for_pages_and_a_recording_for_moments(google, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §4.2 (video, long audio or a big PDF; timestamps when asked)"""
    pdf = _pdf(tmp_path / "manual.pdf", 3)
    code, said, err = _run(_ask(pdf, "--timestamps", "yes", "--model", "gemini-2.5-flash-lite"))
    assert code == 0, err
    gen = google.body(":generateContent")
    assert gen["contents"][0]["parts"][0]["fileData"]["mimeType"] == "application/pdf"
    assert "the page it is on" in gen["contents"][0]["parts"][1]["text"] and "thinkingConfig" not in gen["generationConfig"]
    assert said.startswith("answer — gemini-2.5-flash-lite, on manual.pdf (document, 3 pages,")
    google.requests.clear()
    wav = tmp_path / "talk.wav"
    wav.write_bytes(_wav(2))
    google.count = 200
    code, said, err = _run(_ask(wav, "--detail", "low"))         # detail is a video's frames: a recording ignores it
    assert code == 0, err
    gen = google.body(":generateContent")
    assert gen["contents"][0]["parts"][0]["fileData"]["mimeType"] == "audio/wav"
    assert "mediaResolution" not in gen["generationConfig"] and "(audio, 0:02," in said


# --------------------------------------------------------------------------- #
#  refused before anything is sent
# --------------------------------------------------------------------------- #

def test_the_file_is_checked_before_anything_is_sent(google, tmp_path, monkeypatch):
    """source: spec the A4 task brief 2026-10-28 ("size/type checks with clear refusals")"""
    notes = tmp_path / "notes.txt"
    notes.write_text("hello")
    fake_mp4 = tmp_path / "fake.mp4"
    fake_mp4.write_bytes(b"this is not a movie at all, only words")
    empty = tmp_path / "empty.mp3"
    empty.write_bytes(b"")
    link = tmp_path / "link.mp4"
    good = tmp_path / "good.mp4"
    good.write_bytes(_mp4(30))
    link.symlink_to(good)
    for path, why in ((notes, "file is a video ("), (fake_mp4, "is not a .mp4 file"), (empty, "is empty"),
                      (link, "is a link"), (tmp_path / "gone.mp4", "no such file")):
        code, _s, err = _run(_ask(path))
        assert code == 1 and why in err, (path, err)
    monkeypatch.setattr(gst, "MEDIA_MAX", 100)
    code, _s, err = _run(_ask(good))
    assert code == 1 and "at most 100 bytes on Google's Files API" in err and "ffmpeg card" in err
    monkeypatch.setattr(gst, "MEDIA_MAX", 2_000_000_000)
    long = tmp_path / "long.mp4"
    long.write_bytes(_mp4(2 * 3600))
    code, _s, err = _run(_ask(long))
    assert code == 1 and "over the model's 1,048,576-token window" in err and "detail=low" in err
    code, _s, err = _run(_ask(good), stdin="   ")
    assert code == 1 and "question is what to ask" in err
    code, _s, err = _run(_ask(good, "--model", "gemini-9"))
    assert code == 1 and "model is one of" in err
    assert google.requests == []


def test_a_pdf_over_googles_page_cap_is_refused(google, tmp_path, monkeypatch):
    """source: spec https://ai.google.dev/gemini-api/docs/document-processing (PDFs up to 50MB or 1000 pages)"""
    monkeypatch.setattr(gst, "PDF_PAGES_MAX", 2)
    code, _s, err = _run(_ask(_pdf(tmp_path / "big.pdf", 3)))
    assert code == 1 and "at most 2 pages" in err and google.requests == []


def test_a_seat_sends_only_from_its_own_area(google, tmp_path):
    """source: spec xlii/stock_plugins/gemini-sandbox.md (a seat sends a file only in its own area; the owner's /play names any)"""
    desk = tmp_path / "desk"
    own = desk / ".xlii" / "agents" / "sarah" / "desk"
    own.mkdir(parents=True)
    mine = own / "talk.mp4"
    mine.write_bytes(_mp4(20))
    theirs = tmp_path / "owner.mp4"
    theirs.write_bytes(_mp4(20))
    code, _s, err = _run(_ask(theirs, seat="sarah", desk=desk))
    assert code == 1 and "not in sarah's own area" in err and google.requests == []
    os.link(mine, own / "twin.mp4")
    code, _s, err = _run(_ask(mine, seat="sarah", desk=desk))
    assert code == 1 and "2 names (a hard link)" in err and google.requests == []
    (own / "twin.mp4").unlink()
    code, said, err = _run(_ask(mine, seat="sarah", desk=desk))
    assert code == 0 and google.deleted() == [f"/v1beta/files/{FILE_ID}"], err


def test_a_dark_house_or_no_key_sends_nothing(google, lecture, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (three-projects test: every call gated by power.assert_live(); the gig vault key)"""
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "house is DARK" in err and "nothing was sent" in err
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    from xlii.chat_backend import forget_gig_vault_cache

    monkeypatch.delenv("GEMINI_API_KEY")
    forget_gig_vault_cache()
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_key", lambda *a, **k: "")
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "no Gemini API key" in err and "xlii auth set gig GEMINI_API_KEY" in err
    assert google.requests == []


def test_an_upload_address_off_googles_host_is_refused_unsent(google, lecture):
    """source: spec xlii/stock_plugins/gemini-sandbox.md (the key goes only to Google's host; no redirect followed)"""
    google.upload_url = "http://127.0.0.2:9/upload/v1beta/files?upload_id=u-1"
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "not on its API host" in err and "nothing was sent" in err
    assert google.calls() == [("POST", "/upload/v1beta/files")]                  # the start only: no bytes, nothing to delete


def test_the_key_is_scrubbed_from_what_google_says(google, lecture):
    """source: spec xlii/stock_plugins/gemini-sandbox.md (any 8 characters of the key scrubbed from every line)"""
    google.generate, google.error_words = 400, f"API key {KEY} not valid; echo {KEY[5:20]}"
    code, _s, err = _run(_ask(lecture))
    assert code == 1 and "Gemini answered HTTP 400" in err
    for n in range(8, len(KEY) + 1):
        assert KEY[:n] not in err and KEY[-n:] not in err and KEY[5:20] not in err


# --------------------------------------------------------------------------- #
#  lengths, the price, the preview
# --------------------------------------------------------------------------- #

def test_lengths_are_read_from_the_container(tmp_path):
    """source: spec ISO/IEC 14496-12 mvhd, RIFF WAVE/AVI, FLAC STREAMINFO, MPEG-1 layer III + Xing headers (the lengths a line is priced on)"""
    def secs(name: str, data: bytes) -> Any:
        p = tmp_path / name
        p.write_bytes(data)
        fd = os.open(p, os.O_RDONLY)
        try:
            return gst.seconds_of(fd, p.suffix, len(data))
        finally:
            os.close(fd)

    assert secs("a.mp4", _mp4(90)) == pytest.approx(90)
    assert secs("b.mov", _mp4(3725.5, version=1, scale=600)) == pytest.approx(3725.5)
    assert secs("c.mp4", _mp4(0)) is None                                         # a fragmented MP4 says 0
    assert secs("d.wav", _wav(3)) == pytest.approx(3)
    assert secs("e.flac", _flac(12.5)) == pytest.approx(12.5)
    assert secs("f.mp3", _mp3(100)) == pytest.approx(100 * 417 * 8 / 128000, rel=0.01)
    assert secs("g.mp3", _mp3(4, xing=1000)) == pytest.approx(1000 * 1152 / 44100)
    assert secs("h.avi", _avi(250)) == pytest.approx(10)
    assert secs("i.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 64) is None              # not read: priced at the window


def test_the_ceiling_is_googles_figure_with_a_margin_and_never_past_the_window():
    """source: spec https://ai.google.dev/gemini-api/docs/pricing + …/video-understanding, …/audio (258 a frame, 32 audio tokens a second; $0.30 / $1.00 / $2.50 per 1M on 2.5 Flash) disputed: rates unverified live"""
    video = gst.Media("video", "video/mp4", ".mp4", 10_000_000, seconds=600)
    est = gst.estimate(video, "gemini-2.5-flash", "default", 300)
    assert est.tokens == 600 * 290 + 600 and est.ceiling == 600 * 290 * 3 // 2 + 600
    assert est.audio == (est.ceiling - 600) * 32 // 290
    expected = ((est.ceiling - est.audio) * 0.30 + est.audio * 1.00 + (8192 + 1024) * 2.50) / 1e6
    assert est.usd == pytest.approx(expected, abs=1e-4)
    low = gst.estimate(video, "gemini-2.5-flash", "low", 300)
    assert low.ceiling < est.ceiling and low.tokens == 600 * 98 + 600
    unknown = gst.estimate(gst.Media("video", "video/webm", ".webm", 10), "gemini-2.5-flash", "default", 0)
    assert unknown.tokens is None and unknown.ceiling == gst.WINDOW and "whole window" in unknown.basis
    pro = gst.estimate(gst.Media("audio", "audio/mp3", ".mp3", 10, seconds=4 * 3600), "gemini-2.5-pro", "default", 0)
    assert pro.ceiling > gst.LONG_PROMPT
    assert pro.usd == pytest.approx((pro.ceiling * 2.50 + (8192 + 1024) * 15.00) / 1e6, abs=1e-4)  # the long tier
    pdf = gst.estimate(gst.Media("document", "application/pdf", ".pdf", 10, pages=10), "gemini-2.5-flash", "default", 0)
    assert pdf.tokens == 10 * 258 + 500 and pdf.ceiling == 10 * 1500 + 500 and pdf.audio == 0


def test_the_price_and_the_preview_are_read_from_the_line_and_the_file(tmp_path):
    """source: spec proposals/antigravity-google-parity.md (all paid card actions require plan: true with a price preview or a spend grant)"""
    from xlii.instrument_run import proposal_preview, proposal_price

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(_mp4(600, mdat=1_000_000))
    params = {"file": str(clip), "question": "what happens at the end?"}
    want = gst.estimate(gst.Media("video", "video/mp4", ".mp4", clip.stat().st_size, seconds=600),
                        "gemini-2.5-flash", "default", len(params["question"])).usd
    assert gst.price_usd("ask", params) == pytest.approx(want)
    assert gst.price_usd("files", {}) is None and gst.price_usd("ask", {**params, "model": "gemini-9"}) is None
    preview = gst.preview_line("ask", params)
    assert preview.startswith(f"Google reads {clip} (video, 1.0 MB, 10:00 long)")
    assert 'asks: "what happens at the end?"' in preview and f"≈ ${want:.4f} at most" in preview
    assert "deleted after the answer" in preview
    pdf = _pdf(tmp_path / "m.pdf", 2)
    assert "pages not counted — priced at Google's 1,000-page cap" in gst.preview_line("ask", {"file": str(pdf), "question": "x"})
    assert gst.preview_line("ask", {"file": str(tmp_path / "a.txt"), "question": "x"}).startswith("preview refused: file is")
    line = f"/play gemini-study ask file={clip} question='what happens at the end?'"
    assert proposal_price(line) == pytest.approx(want) and proposal_preview(line) == preview
    assert gst.check_params("ask", {**params, "detail": "high"}).startswith("detail is default or low")
    assert gst.check_params("forget", {"name": "files/../x"}).startswith("name is files/<id>")


def test_a_relative_file_is_priced_at_the_window_never_off_this_processs_folder(tmp_path, monkeypatch):
    """source: invariant the price a line is approved at is never under what the run sends — the run reads a relative name off the desk, the door's process may sit anywhere"""
    short = tmp_path / "clip.mp4"
    short.write_bytes(_mp4(5))                                # a same-named shorter file where the door's process sits
    monkeypatch.chdir(tmp_path)
    params = {"file": "clip.mp4", "question": "what happens at the end?"}
    window = gst.estimate(gst.Media("video", "video/mp4", ".mp4", 0), "gemini-2.5-flash", "default",
                          len(params["question"]))
    assert window.ceiling == gst.WINDOW
    assert gst.price_usd("ask", params) == pytest.approx(window.usd)
    assert gst.price_usd("ask", params) > gst.price_usd("ask", {**params, "file": str(short)})
    preview = gst.preview_line("ask", params)
    assert "a name relative to the desk, not read here" in preview and "whole window" in preview
    assert f"≈ ${window.usd:.4f} at most" in preview


def test_a_seat_cannot_play_ask_itself(tmp_path):
    """source: spec proposals/antigravity-google-parity.md (paid card actions require plan: true — the owner's line)"""
    from xlii.instrument_run import plan_refusal
    from xlii.plugin import Plugin

    m = Plugin(id="gemini-study").manifest()
    why = plan_refusal("gemini-study", m, m.get_action("ask"), {"file": str(tmp_path / "a.mp4"), "question": "hi"})
    assert why.startswith("gemini-study.ask is the owner's line: /play gemini-study ask")


# --------------------------------------------------------------------------- #
#  leftovers
# --------------------------------------------------------------------------- #

def test_files_lists_and_forget_deletes_only_this_cards_uploads(google):
    """source: spec proposals/antigravity-google-parity.md §4.2 (the remote handle is the card's to delete; Google keeps a file 48 hours)"""
    google.files = {
        f"files/{FILE_ID}": {"name": f"files/{FILE_ID}", "displayName": "xlii-study-0011", "mimeType": "video/mp4",
                             "sizeBytes": "5000000", "state": "ACTIVE", "expirationTime": "2026-10-30T10:00:00Z"},
        "files/other1": {"name": "files/other1", "displayName": "someone-elses", "state": "ACTIVE"},
    }
    code, said, err = _run(["files"])
    assert code == 0, err
    assert said.startswith("1 file this card left on the key") and f"files/{FILE_ID} · video/mp4 · 5.0 MB" in said
    assert "other1" not in said
    code, _s, err = _run(["forget", "--name", "files/other1"])
    assert code == 1 and "not a file this card uploaded" in err and "files/other1" in google.files
    code, said, err = _run(["forget", "--name", f"files/{FILE_ID}"])
    assert code == 0 and said == f"remote copy: files/{FILE_ID} deleted" and f"files/{FILE_ID}" not in google.files
    code, said, _e = _run(["forget", "--name", f"files/{FILE_ID}"])
    assert code == 0 and "already gone" in said
    code, _s, err = _run(["forget", "--name", "files/../../v1beta/models"])
    assert code == 1 and "name is files/<id>" in err
    google.files = {}
    code, said, _e = _run(["files"])
    assert code == 0 and said.startswith("no file of this card's on the key")
