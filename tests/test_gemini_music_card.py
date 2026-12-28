"""The gemini-music card (proposals/antigravity-google-parity.md §4.1, gate
A3; google-ecosphere.md §3.4): Lyria on the owner's Gemini key — a 30-second
clip (Lyria 3 Clip) or a full song (Lyria 3.5), from a prompt and optionally
one picture to score, written as a NEW ``.mp3``; both the owner's line with a
price, or a spend grant's.

Every test talks to a fake Google on 127.0.0.1 (``XLII_GEMINI_BASE``,
loopback only); nothing reaches Google."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT
from xlii.instrument_scripts import gemini_music as gmu

# A fake key, shaped like no real Google key.
KEY = "gemini-FAKE-music-key-1a2b3c4d5e6f70811203f4e5"
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64" + b"\x00" * 400


def _pic(color: str, fmt: str = "PNG", size: tuple[int, int] = (8, 6)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _interaction(audio: bytes = MP3, words: str = "[Verse] hello", status: str = "completed") -> dict:
    """An Interaction as the Interactions API reference shows one: steps, a
    model_output step with a text block and an audio block."""
    return {"id": "v1_fake", "model": "lyria-3-clip-preview", "object": "interaction", "status": status,
            "steps": [{"type": "model_output", "content": [
                {"type": "text", "text": words},
                {"type": "audio", "data": _b64(audio), "mime_type": "audio/mp3"}]}]}


class FakeLyria:
    """``POST /v1beta/interactions`` answers :func:`_interaction`; ``answer``
    replaces it, ``status`` answers an HTTP error. Every request is kept:
    ``(path, headers by lower-cased name, json body)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict, Any]] = []
        self.answer: Any = None
        self.status = 200
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if fake.status != 200:
                    ans: Any = {"error": {"code": fake.status, "status": "FAILED_PRECONDITION",
                                          "message": f"billing is not enabled for {KEY}"}}
                else:
                    ans = fake.answer if fake.answer is not None else _interaction()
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
def google(monkeypatch):
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = FakeLyria()
    monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
    yield fake
    fake.close()
    forget_gig_vault_cache()


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gmu.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _manifest():
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    return parse_manifest(Plugin(id="gemini-music").read_raw())


def test_the_card_passes_the_lint_and_both_actions_are_the_owners_priced_line():
    """source: spec proposals/antigravity-google-parity.md gate A3 (xlii plugin --lint passes; gemini-music is plan: true with a price preview)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["gemini-music"] == []
    m = _manifest()
    assert set(m.action_ids) == {"set-key", "generate-clip", "generate-track"} and m.effect == "external-write"
    clip, track = m.get_action("generate-clip"), m.get_action("generate-track")
    for a in (clip, track):
        assert a.risk == "capture" and m.needs_plan(a) and a.untrusted_output
        assert a.params["output"].kind == "dest" and a.params["image"].kind == "file"
    assert clip.params["model"].default == "lyria-3-clip-preview" and track.params["model"].default == "lyria-3.5"
    assert gmu.DEFAULT_MODEL == {"clip": "lyria-3-clip-preview", "track": "lyria-3.5"}


def test_a_clip_posts_one_interaction_with_the_key_in_the_header_and_writes_a_new_mp3(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/music-generation (read 2026-10-28: POST /v1beta/interactions {model, input}; steps[model_output].content[] audio data base64, text the lyrics)"""
    out = tmp_path / "loop.mp3"
    code, said, err = _run(["clip", "--prompt=a bright chiptune loop, instrumental only", "--output", str(out)])
    assert code == 0, err
    ((path, headers, body),) = google.requests
    assert path == "/v1beta/interactions" and "key=" not in path
    assert headers["x-goog-api-key"] == KEY and KEY not in json.dumps(body)
    assert body == {"model": "lyria-3-clip-preview", "input": "a bright chiptune loop, instrumental only"}
    assert out.read_bytes() == MP3
    assert said.startswith(f"clip {out} — MP3, {len(MP3):,} bytes · lyria-3-clip-preview (a 30-second clip)")
    assert "≈ $0.04" in said and "SynthID" in said and "[Verse] hello" in said
    code, _s, err = _run(["clip", "--prompt=again", "--output", str(out)])
    assert code == 1 and "dest already exists" in err and len(google.requests) == 1   # never over a file, nothing sent


def test_a_track_scored_to_a_picture_sends_it_once_redrawn_as_a_png(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/music-generation (read 2026-10-28: input as [{type: text}, {type: image, mime_type, data}])"""
    src = tmp_path / "set.jpg"
    src.write_bytes(_pic("orange", "JPEG", (10, 7)) + b"SECRET-TRAILER")
    out = tmp_path / "score.mp3"
    code, said, err = _run(["track", "--prompt=score this: tense, low strings", "--output", str(out),
                            "--image", str(src)])
    assert code == 0, err
    ((_path, _h, body),) = google.requests
    assert body["model"] == "lyria-3.5"
    text, image = body["input"]
    assert text == {"type": "text", "text": "score this: tense, low strings"}
    assert image["type"] == "image" and image["mime_type"] == "image/png"
    sent = base64.b64decode(image["data"])
    assert sent[:8] == b"\x89PNG\r\n\x1a\n" and b"SECRET-TRAILER" not in sent and Image.open(io.BytesIO(sent)).size == (10, 7)
    assert out.read_bytes() == MP3 and "lyria-3.5 (a full song" in said and "≈ $0.08" in said
    google.requests.clear()
    link = tmp_path / "link.png"
    link.symlink_to(src)
    code, _s, err = _run(["track", "--prompt=x", "--output", str(tmp_path / "b.mp3"), "--image", str(link)])
    assert code == 1 and "symlink" in err and google.requests == []


def test_every_check_runs_before_anything_is_sent(google, tmp_path):
    """source: invariant a refused line sends nothing and spends nothing"""
    for argv, why in (
        (["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3"), "--model", "lyria-3.5"],
         "model for clip is one of lyria-3-clip-preview"),
        (["track", "--prompt=x", "--output", str(tmp_path / "a.mp3"), "--model", "lyria-3-clip-preview"],
         "model for track is one of lyria-3.5, lyria-3-pro-preview"),
        (["clip", "--prompt=x", "--output", str(tmp_path / "a.wav")], "output is a NEW .mp3"),
        (["clip", "--prompt= ", "--output", str(tmp_path / "a.mp3")], "prompt is the music to make"),
        (["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3"), "--image", str(tmp_path / "a.gif")],
         "image is a picture"),
        (["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3"), "--image", str(tmp_path / "none.png")],
         "no such file"),
        (["clip", "--prompt=x", "--output", str(tmp_path / "no" / "a.mp3")], "no such folder"),
    ):
        code, _s, err = _run(argv)
        assert code == 1 and why in err, (argv, err)
    assert google.requests == []


def test_no_key_and_a_dark_house_send_nothing(google, tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (three-projects test: every call gated by power.assert_live() on the owner's own key)"""
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    code, _s, err = _run(["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3")])
    assert code == 1 and "nothing was sent" in err
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_key", lambda *a, **k: "")
    code, _s, err = _run(["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3")])
    assert code == 1 and "GEMINI_API_KEY" in err
    assert google.requests == [] and not (tmp_path / "a.mp3").exists()


def test_an_answer_with_no_mp3_exits_3_as_billed_and_an_http_error_exits_1(google, tmp_path):
    """source: spec proposals/spend-grants.md rule 4 (settle unless provably not charged; release on an HTTP error)"""
    google.answer = {"status": "failed", "steps": [], "errors": [{"message": "blocked: a named artist's voice"}]}
    code, _s, err = _run(["clip", "--prompt=x", "--output", str(tmp_path / "a.mp3")])
    assert code == 3 and MAY_HAVE_BEEN_SENT in err and "a named artist's voice" in err
    google.answer = _interaction(audio=b"RIFF\x00\x00\x00\x00WAVEfmt ")
    code, _s, err = _run(["clip", "--prompt=x", "--output", str(tmp_path / "b.mp3")])
    assert code == 3 and "not an MP3" in err and not (tmp_path / "b.mp3").exists()
    google.answer = {"status": "completed", "steps": [{"type": "model_output", "content": [{"type": "text", "text": "hm"}]}]}
    code, _s, err = _run(["clip", "--prompt=x", "--output", str(tmp_path / "c.mp3")])
    assert code == 3 and "no audio came back" in err
    google.answer, google.status = None, 400
    code, _s, err = _run(["track", "--prompt=x", "--output", str(tmp_path / "d.mp3")])
    assert code == 1 and "Gemini answered HTTP 400" in err and "nothing was made" in err and KEY not in err


def test_the_price_and_the_preview_are_read_from_the_line(tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/pricing (read 2026-10-28: Lyria 3 Clip $0.04, Lyria 3.5 $0.08, Lyria 3 Pro $0.08 per song, paid tier)"""
    from xlii.instrument_run import proposal_preview, proposal_price

    clip = {"prompt": "a loop", "output": str(tmp_path / "a.mp3")}
    assert gmu.price_usd("generate-clip", clip) == pytest.approx(0.04)
    assert gmu.price_usd("generate-track", clip) == pytest.approx(0.08)
    assert gmu.price_usd("generate-track", {**clip, "model": "lyria-3-pro-preview"}) == pytest.approx(0.08)
    assert gmu.price_usd("generate-clip", {**clip, "model": "lyria-3.5"}) is None
    assert gmu.price_usd("generate-clip", {**clip, "output": str(tmp_path / "a.wav")}) is None
    preview = gmu.preview_line("generate-track", {**clip, "image": str(tmp_path / "set.png")})
    assert preview.startswith("generate-track ≈ $0.08 (one song") and "lyria-3.5: a full song" in preview
    assert f"scored to {tmp_path / 'set.png'}" in preview and f"into NEW {tmp_path / 'a.mp3'}" in preview
    assert 'prompt: "a loop"' in preview
    line = f"/play gemini-music generate-clip prompt='a loop' output={tmp_path / 'a.mp3'}"
    assert proposal_price(line) == pytest.approx(0.04) and proposal_preview(line).startswith("generate-clip ≈ $0.04")


def _ctx(desk: Path, g=None, *, owner_absent: str = ""):
    return SimpleNamespace(subscribed_plugins=["gemini-music"], plan_mode=False, open_plugin_form=None,
                           seat_name="dj", owner_absent=owner_absent, console=None, yolo=False,
                           spend_grant=g.id if g is not None else "", spend_ticket="t-m",
                           project=SimpleNamespace(project_root=str(desk), xli_dir=str(desk / ".xlii")),
                           cfg=SimpleNamespace(), sitting=None)


def test_a_seat_never_plays_it_itself_only_the_owners_line_or_a_grant(google, tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md gate A3 (gemini-music refuses without /play or a spend grant and previews price)"""
    import xlii.instrument_run as ir
    from xlii import spend_grants as sg
    from xlii.plugin import install_stock_cards
    from xlii.tool_handlers.plugins import t_plugin_call

    desk = tmp_path / "desk"
    own = desk / ".xlii" / "agents" / "dj" / "music"
    own.mkdir(parents=True)
    install_stock_cards(["gemini-music"])
    real = subprocess.run

    def run(argv, **kw):
        if list(argv[1:4]) == ["-P", "-m", "xlii.instrument_scripts.gemini_music"]:
            code, out, err = _run(list(argv[4:]))
            return subprocess.CompletedProcess(argv, code, out, err)
        return real(argv, **kw)

    monkeypatch.setattr(ir.subprocess, "run", run)
    monkeypatch.setattr("xlii.instruments.instrument_desk_root", lambda project: str(desk))
    sg.reset()
    try:
        params = {"prompt": "a lo-fi loop", "output": ".xlii/agents/dj/music/loop.mp3"}
        res = t_plugin_call(_ctx(desk), {"plugin": "gemini-music", "action": "generate-clip", "params": params})
        assert res.is_error and "propose it instead" in res.content and "/play gemini-music generate-clip" in res.content
        res = t_plugin_call(_ctx(desk, owner_absent="a background seat ticket"),
                            {"plugin": "gemini-music", "action": "generate-clip", "params": params})
        assert res.is_error and google.requests == []
        g = sg.mint(sg.GrantRequest(seat="dj", scope=["gemini-music:generate-clip"], cap_usd=0.10,
                                    task_line="the morning loop"), "t-m", "approved by the owner (test)")
        res = t_plugin_call(_ctx(desk, g, owner_absent="a background seat ticket"),
                            {"plugin": "gemini-music", "action": "generate-clip", "params": params})
        assert not res.is_error, res.content
        assert (own / "loop.mp3").read_bytes() == MP3 and sg.load(g.id).spent_usd == pytest.approx(0.04)
        res = t_plugin_call(_ctx(desk, g, owner_absent="a background seat ticket"),
                            {"plugin": "gemini-music", "action": "generate-track",
                             "params": {"prompt": "a song", "output": ".xlii/agents/dj/music/song.mp3"}})
        assert res.is_error and "does not cover gemini-music generate-track" in res.content
        assert len(google.requests) == 1
    finally:
        sg.reset()


def test_shellgate_reads_the_music_script_as_the_network():
    """source: spec grok-film G1 review L5 (python -m xlii.instrument_scripts.<card> for a spending card is NETWORK)"""
    from xlii.shellgate import NETWORK, SPENDING_INSTRUMENT_SCRIPTS, classify_command

    assert "xlii.instrument_scripts.gemini_music" in SPENDING_INSTRUMENT_SCRIPTS
    assert classify_command("python -P -m xlii.instrument_scripts.gemini_music clip --prompt=x --output a.mp3") == NETWORK
