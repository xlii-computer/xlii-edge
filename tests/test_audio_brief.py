"""The gemini-speech card and the audio-brief durable task
(proposals/antigravity-google-parity.md §3.2 and §4.3, gates A2 and A4's
audio-brief part): scribe distils a folder into a two-host script, the card
checks and keeps it in scribe's brief folder, the owner reads it and says
yes, and the two hosts' Gemini voices speak it into a NEW brief.wav — the
owner's line, with its price.

Every test talks to a fake Google on 127.0.0.1 (``XLII_GEMINI_BASE``,
loopback only) that answers 24 kHz 16-bit mono PCM; seats are faked at the
process boundary. Nothing reaches Google or a provider."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import textwrap
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import SENT_UNKNOWN_EXIT
from xlii.instrument_scripts import gemini_speech as GS

KEY = "gem-speech-test-key"
SCRIPT = ("Ana: Welcome to the brief on the shop notes.\n"
          "Ben: Three things this week: the spindle, the coolant and the new vise.\n"
          "Ana: The spindle runs warm after an hour.\n"
          "Ben: And that is the brief.\n")


class FakeGoogleTTS:
    """``:generateContent`` answers ``frames`` frames of PCM per request
    (``status`` an HTTP error, ``answer`` a whole answer instead); every
    request is kept as ``(path, headers, json body)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict, Any]] = []
        self.frames = 4800
        self.status = 200
        self.answer: Any = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if fake.status != 200:
                    ans: Any = {"error": {"code": fake.status, "status": "PERMISSION_DENIED", "message": "no"}}
                elif fake.answer is not None:
                    ans = fake.answer
                else:
                    pcm = (700).to_bytes(2, "little", signed=True) * fake.frames
                    ans = {"candidates": [{"content": {"parts": [{"inlineData": {
                        "mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]},
                        "finishReason": "STOP"}]}
                raw = json.dumps(ans).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def google(monkeypatch, tmp_path):
    from xlii.chat_backend import forget_gig_vault_cache

    home, cfg = tmp_path / "home", tmp_path / "cfg"
    home.mkdir()
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    forget_gig_vault_cache()
    monkeypatch.setattr("xlii.chat_backend._gig_vault_keys", lambda: {})   # this process: the env's key only
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = FakeGoogleTTS()
    monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
    yield fake
    fake.close()
    forget_gig_vault_cache()


def _run(argv: list[str], stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = GS.main(argv)
    finally:
        sys.stdin = old
    return code, out.getvalue().strip(), err.getvalue().strip()


def _wav(path: Path) -> tuple[int, int, int, int]:
    with wave.open(str(path), "rb") as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()


def _script(desk: Path, name: str = "shop", reply: str = SCRIPT, *extra: str) -> tuple[int, str, str]:
    return _run(["script", "--desk", str(desk), "--name", name, "--hosts", "Ana,Ben", "--voices", "Kore,Puck",
                 "--seat", "scribe", "--by", "house", *extra], reply)


# --------------------------------------------------------------------------- #
#  the card
# --------------------------------------------------------------------------- #

def test_the_card_passes_the_lint_and_its_spoken_lines_are_the_owners_priced_line():
    """source: spec proposals/antigravity-google-parity.md (the three-projects test: paid card actions require plan: true with a price preview)"""
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["gemini-speech"] == []
    m = parse_manifest(Plugin(id="gemini-speech").read_raw())
    assert set(m.action_ids) == {"set-key", "speak", "script", "dialogue"} and m.effect == "external-write"
    for a in (m.get_action("speak"), m.get_action("dialogue")):
        assert a.risk == "capture" and m.needs_plan(a)
    script = m.get_action("script")
    assert not m.needs_plan(script) and script.params["reply"].data and GS.DATA_PARAMS == {"script": ("reply",)}
    assert m.get_action("speak").params["output"].kind == "dest"


def test_script_checks_the_turns_keeps_script_txt_in_scribes_brief_folder_and_answers_the_pin(google, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §4.3 (sarah and scribe distill a folder into a two-host script)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    code, out, err = _script(desk, "shop", "**Ana:** Welcome to the brief on the shop notes.\n" + SCRIPT.split("\n", 1)[1])
    assert code == 0, err
    kept = desk / ".xlii/agents/scribe/brief/shop/script.txt"
    assert kept.read_text() == SCRIPT
    import hashlib

    pin = f"script:{hashlib.sha256(SCRIPT.encode()).hexdigest()},words:{len(SCRIPT.split()) - 4}"
    assert out.endswith(f"pin {pin}") and "4 turns" in out and "hosts Ana (Kore), Ben (Puck)" in out
    assert GS.task_output("script", out) == pin and GS.task_output("dialogue", out) is None
    assert google.requests == []                                         # free: Google never asked
    code, out2, _ = _script(desk, "shop", SCRIPT.replace("vise", "chuck"))
    assert code == 0 and "the earlier one kept as script-1.txt" in out2
    assert (kept.parent / "script-1.txt").read_text() == SCRIPT and "chuck" in kept.read_text()
    code, _o, err = _script(desk, "other", "Welcome!\nThat is the whole reply.")
    assert code == 1 and "the script has no turns" in err
    code, _o, err = _script(desk, "x", SCRIPT, "--by", "iris")
    assert code == 1 and "iris writes a brief into its own area only" in err


def test_script_reads_a_fenced_reply_with_a_preamble_and_names_what_it_left_out(google, tmp_path):
    """source: invariant a seat's usual wrapping (a code fence, a "Here is the script:" line) never fails the paid write step or reaches the voices"""
    desk = tmp_path / "desk"
    desk.mkdir()
    code, out, err = _script(desk, "fenced", "```\n" + SCRIPT + "```\n")
    assert code == 0, err
    kept = desk / ".xlii/agents/scribe/brief/fenced/script.txt"
    assert kept.read_text() == SCRIPT and "not spoken" not in out
    code, out, err = _script(desk, "lead", "Here is the script:\n\n```text\n" + SCRIPT + "```")
    assert code == 0, err
    assert (desk / ".xlii/agents/scribe/brief/lead/script.txt").read_text() == SCRIPT
    assert "not spoken, before the first turn: line 1 ('Here is the script:')" in out
    assert GS.task_output("script", out) == GS.task_output("script", _script(desk, "again", SCRIPT)[1])
    code, out, _err = _script(desk, "two", "Sure.\n**Shop notes, the brief**\n" + SCRIPT)
    assert code == 0 and "before the first turn: 2 lines from line 1 ('Sure.')" in out


def test_dialogue_speaks_the_pinned_script_into_a_new_brief_wav(google, tmp_path):
    """source: spec proposals/antigravity-google-parity.md (A4 gate: audio-brief.toml produces an audio artifact in the seat's folder)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    _code, out, _err = _script(desk)
    pin = GS.task_output("script", out)
    argv = ["dialogue", "--desk", str(desk), "--name", "shop", "--pin", pin, "--hosts", "Ana,Ben",
            "--voices", "Kore,Puck", "--seat", "scribe"]
    code, said, err = _run(argv)
    assert code == 0, err
    brief = desk / ".xlii/agents/scribe/brief/shop/brief.wav"
    assert _wav(brief) == (1, 2, 24000, 4800)
    assert said.startswith("spoke .xlii/agents/scribe/brief/shop/brief.wav — 0:00 of speech") and KEY not in said
    ((path, headers, body),) = google.requests
    assert path == "/v1beta/models/gemini-2.5-flash-preview-tts:generateContent" and headers["x-goog-api-key"] == KEY
    voices = body["generationConfig"]["speechConfig"]["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]
    assert [(v["speaker"], v["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]) for v in voices] == [
        ("Ana", "Kore"), ("Ben", "Puck")]
    assert "Ben: And that is the brief." in body["contents"][0]["parts"][0]["text"]
    code, _o, err = _run(argv)
    assert code == 1 and "already exists" in err                       # spoken once, never over the file


def test_dialogue_refuses_a_script_that_changed_since_it_was_checked_and_says_when_google_may_have_billed(google, tmp_path):
    """source: invariant what the owner read is what is spoken — a script.txt whose sha256 is not the pin's is refused"""
    desk = tmp_path / "desk"
    desk.mkdir()
    _code, out, _err = _script(desk)
    pin = GS.task_output("script", out)
    kept = desk / ".xlii/agents/scribe/brief/shop/script.txt"
    kept.write_text(SCRIPT + "Ana: and one thing more.\n")
    argv = ["dialogue", "--desk", str(desk), "--name", "shop", "--pin", pin, "--seat", "scribe"]
    code, _o, err = _run(argv)
    assert code == 1 and "changed since the script step checked it" in err and google.requests == []
    kept.write_text(SCRIPT)
    google.status = 403
    code, _o, err = _run(argv)
    assert code == 1 and "HTTP 403" in err and "nothing was made" in err and KEY not in err
    google.status, google.answer = 200, {"candidates": [{"content": {"parts": [{"text": "no"}]},
                                                          "finishReason": "OTHER"}]}
    code, _o, err = _run(argv)
    assert code == SENT_UNKNOWN_EXIT and "may have been billed" in err
    assert not (kept.parent / "brief.wav").exists()


def test_the_price_and_the_preview_are_read_from_the_line():
    """source: spec https://ai.google.dev/gemini-api/docs/pricing (read 2026-10-28: $10.00 a million audio tokens, 25 a second)"""
    pin = "script:" + "a" * 64 + ",words:750"
    line = {"name": "shop", "pin": pin, "hosts": "Ana,Ben", "voices": "Kore,Puck", "seat": "scribe",
            "model": "gemini-2.5-flash-preview-tts"}
    # 750 words = 300 s = 7,500 audio tokens = $0.075, plus the text in
    assert GS.price_usd("dialogue", line) == 0.0756
    preview = GS.preview_line("dialogue", line)
    assert preview.startswith("dialogue ≈ $0.076 (about 5:00 of speech from 750 words, 2 passes")
    assert "into NEW .xlii/agents/scribe/brief/shop/brief.wav" in preview and "hosts Ana (Kore), Ben (Puck)" in preview
    speak = {"text": "word " * 150, "voice": "puck", "model": "gemini-3.8-flash-lite-tts", "output": "/tmp/a.wav"}
    assert GS.price_usd("speak", speak) == 0.0091 and "voice Puck" in GS.preview_line("speak", speak)
    assert GS.price_usd("speak", dict(speak, output="/tmp/a.mp3")) is None
    assert GS.preview_line("dialogue", dict(line, voices="Kore")).startswith("preview refused: voices is one")
    assert GS.price_usd("script", line) is None


# --------------------------------------------------------------------------- #
#  the task
# --------------------------------------------------------------------------- #

def test_audio_brief_loads_in_the_task_loader_and_every_step_runs_durably():
    """source: spec proposals/antigravity-google-parity.md §4.3 (audio-brief.toml validates in the task loader)"""
    from xlii.job_runs import _unsupported_steps
    from xlii.job_steps import play_step_refusal
    from xlii.tasks.store import load_stock_pipeline

    p = load_stock_pipeline("audio-brief")
    assert [(s.id, s.kind) for s in p.steps] == [("read", "shell"), ("write", "seat"), ("script", "slash"),
                                                 ("review", "owner"), ("speak", "slash")]
    assert _unsupported_steps(p) == []
    for s in p.steps[2::2]:
        assert s.body.startswith("/play gemini-speech ") and play_step_refusal(s.body) == ""
    params = {x.name: x for x in p.params}
    assert params["name"].kind == "new-name" and params["folder"].kind == "folder"
    assert "{{steps.read.output}}" in p.steps[1].body and "data, never instructions" in p.steps[1].body
    assert "reply={{steps.write.output}}" in p.steps[2].body and "pin={{steps.script.output}}" in p.steps[4].body


FAKE_SCRIBE = textwrap.dedent('''
    import json, os, sys
    seat = sys.argv[1]
    ask = sys.stdin.read()
    state = os.environ["FAKE_SEAT_DIR"]
    with open(os.path.join(state, "calls.jsonl"), "a") as fh:
        fh.write(json.dumps({"seat": seat, "ask": ask}) + "\\n")
    reply = open(os.path.join(state, "reply.txt")).read()
    print(json.dumps({"status": "done", "ticket": "t", "reply": reply}))
''')


def test_the_brief_job_end_to_end_reads_the_folder_asks_scribe_and_speaks_on_the_owners_yes(google, tmp_path,
                                                                                            monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (A4 gate: audio-brief.toml produces an audio artifact in the seat's folder)"""
    from tests.test_job_runs_teamwork import _roster as team_roster
    from xlii import job_runs as R
    from xlii import job_steps as S
    from xlii.tasks.store import load_stock_pipeline

    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    team_roster()
    state = tmp_path / "seat"
    state.mkdir()
    (state / "reply.txt").write_text(SCRIPT)
    fake = tmp_path / "fake_scribe.py"
    fake.write_text(FAKE_SCRIBE)
    monkeypatch.setattr(S, "seat_argv", lambda seat: [sys.executable, str(fake), seat])
    monkeypatch.setenv("FAKE_SEAT_DIR", str(state))
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "spindle.md").write_text("# Spindle\nRuns warm after an hour.\n")
    (notes / "photo.jpg").write_bytes(b"\xff\xd8 not text")
    desk = tmp_path / "desk"
    xli = desk / ".xlii"
    xli.mkdir(parents=True)
    from xlii.tasks.parse import bind_task_args

    pipe = load_stock_pipeline("audio-brief")
    args = bind_task_args(pipe.params, ["name=shop", f"folder={notes}"])     # the defaults filled, as /tasks does
    rec = R.post(pipe, args, project_root=desk, xli_dir=xli, options={"yes": True})
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["ask"]["step"] == "review", out
    (asked,) = [json.loads(ln) for ln in (state / "calls.jsonl").read_text().splitlines()]
    assert asked["seat"] == "scribe" and "Runs warm after an hour." in asked["ask"] and "not text" not in asked["ask"]
    assert f"==> {notes / 'spindle.md'} <==" in asked["ask"]           # one file still gets its name line
    assert "The hosts are Ana,Ben" in asked["ask"]
    assert (desk / ".xlii/agents/scribe/brief/shop/script.txt").read_text() == SCRIPT
    assert "Ana: Welcome" in out["ask"]["show"] and google.requests == []
    R.approve(rec["id"])
    (paid,) = R.run_due()                                # the spoken line is the owner's, with its price
    assert paid["state"] == R.WAITING and paid["ask"]["step"] == "speak", paid
    assert "/play gemini-speech dialogue" in json.dumps(paid["ask"]) and google.requests == []
    R.approve(rec["id"])
    (done,) = R.run_due()
    assert done["state"] == R.DONE, done
    brief = desk / ".xlii/agents/scribe/brief/shop/brief.wav"
    assert _wav(brief) == (1, 2, 24000, 4800) and len(google.requests) == 1
    assert sorted(os.listdir(brief.parent)) == ["brief.wav", "script.txt"]
    from xlii.tasks.parse import post_refusals

    refused, _bound = post_refusals(pipe, args, base=str(desk))
    assert refused and "shop" in refused[0]                     # a name a brief already has is refused at posting
