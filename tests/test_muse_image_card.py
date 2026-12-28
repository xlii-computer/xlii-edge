"""Muse, the parts that exist (proposals/productions.md P6): the muse-image
card — Meta's Muse Image on the owner's Meta key, ``generate`` and ``edit``
each the owner's priced line writing a NEW ``.png`` — and scribe on
``gig:meta-muse`` writing scenes the film card accepts on both engines.

Every test talks to a fake Meta on 127.0.0.1 (``XLII_META_BASE``, loopback
only); nothing reaches Meta."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT
from xlii.instrument_scripts import muse_image as mim

# A fake key, shaped like no real Meta key (allowlisted in .gitleaks.toml).
KEY = "mtaFAKEkey0f1e2d3c4b5a69788796a5b4c3d2e1f0"


def _pic(color: str, fmt: str = "PNG", size: tuple[int, int] = (8, 6)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


class FakeMeta:
    """``/v1/images/*`` answers one picture as ``b64_json``;
    ``/v1/chat/completions`` answers ``chat`` as the assistant's words;
    ``answer`` replaces an images answer, ``status`` answers an HTTP error.
    Every request is kept: ``(path, headers by lower-cased name, json body)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict, Any]] = []
        self.picture = _pic("purple", "WEBP", (12, 9))
        self.answer: Any = None
        self.status = 200
        self.chat = ""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if self.path.endswith("/chat/completions"):
                    ans: Any = {"id": "c1", "object": "chat.completion", "created": 1, "model": body.get("model"),
                                "choices": [{"index": 0, "finish_reason": "stop",
                                             "message": {"role": "assistant", "content": fake.chat}}],
                                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}}
                elif fake.status != 200:
                    ans = {"error": {"code": "content_policy_violation", "message": f"refused for {KEY}"}}
                elif fake.answer is not None:
                    ans = fake.answer
                else:
                    ans = {"created": 1, "data": [{"b64_json": base64.b64encode(fake.picture).decode()}],
                           "output_format": "png", "background": "opaque", "usage": {"input_tokens": 9}}
                raw = json.dumps(ans).encode()
                self.send_response(200 if self.path.endswith("/chat/completions") else fake.status)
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
def meta(monkeypatch):
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setenv("META_MUSE_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = FakeMeta()
    monkeypatch.setenv("XLII_META_BASE", fake.base)
    yield fake
    fake.close()
    forget_gig_vault_cache()


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mim.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data)).size


def test_the_card_passes_the_lint_and_both_actions_are_the_owners_priced_line():
    """source: spec proposals/productions.md P6 (the muse-image card passes the same tests as gemini-image) — plan: true, priced, kind dest a new file"""
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest
    from xlii.shellgate import SPENDING_INSTRUMENT_SCRIPTS

    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["muse-image"] == []
    m = parse_manifest(Plugin(id="muse-image").read_raw())
    assert set(m.action_ids) == {"set-key", "generate", "edit"} and m.effect == "external-write"
    for a in (m.get_action("generate"), m.get_action("edit")):
        assert a.risk == "capture" and m.needs_plan(a) and a.params["output"].kind == "dest" and a.untrusted_output
        assert a.params["search"].default == "off"
    assert "xlii.instrument_scripts.muse_image" in SPENDING_INSTRUMENT_SCRIPTS


def test_generate_sends_meta_its_documented_body_with_the_key_as_bearer_and_writes_a_new_png(meta, tmp_path):
    """source: spec https://dev.meta.ai/docs/image-generation (read 2026-10-25: POST /v1/images/generations, model muse-image-1.0, n, size WxH, response_format b64_json, output_format, reasoning_strength, tool_enablement)"""
    out = tmp_path / "bar.png"
    code, said, err = _run(["generate", "--prompt=a bar at dusk, 35mm", "--output", str(out), "--aspect=16:9"])
    assert code == 0, err
    ((path, headers, body),) = meta.requests
    assert path == "/v1/images/generations" and headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in json.dumps(body)
    assert body == {"model": "muse-image-1.0", "prompt": "a bar at dusk, 35mm", "n": 1, "response_format": "b64_json",
                    "output_format": "png", "reasoning_strength": "high", "size": "1792x1024",
                    "tool_enablement": {"enable_image_search": False, "enable_web_search": False, "enable_shell": False}}
    assert _size(out) == (12, 9)                                                  # Meta's WebP, kept as a PNG
    assert said.startswith(f"generate {out} — 12x9 PNG") and "muse-image-1.0 · $0.01" in said
    code, _s, err = _run(["generate", "--prompt=again", "--output", str(out)])
    assert code == 1 and "dest already exists" in err and len(meta.requests) == 1   # never over a file, nothing sent


def test_search_is_the_owners_choice_and_never_the_shell(meta, tmp_path):
    """source: invariant what the model looks up on the web is not on the owner's line, so the card sends Meta the prompt alone unless search=on — and never lets it run code"""
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "a.png"), "--search", "on",
                          "--reasoning", "low"])
    assert code == 0, err
    body = meta.requests[0][2]
    assert body["tool_enablement"] == {"enable_image_search": True, "enable_web_search": True, "enable_shell": False}
    assert body["reasoning_strength"] == "low" and "size" not in body                # no aspect: Meta picks
    assert "may search the web" in mim.preview_line("generate", {"prompt": "x", "output": "a.png", "search": "on"})


def test_edit_reads_the_picture_once_sends_it_redrawn_and_writes_a_new_file(meta, tmp_path):
    """source: spec proposals/productions.md P6 (the same read-once/re-encode/new-file tests as gemini-image) + https://dev.meta.ai/docs/image-generation (edits: images[].image_url a data URL)"""
    src = tmp_path / "sample_cast.jpg"
    src.write_bytes(_pic("orange", "JPEG", (10, 7)) + b"SECRET-TRAILER")
    out = tmp_path / "sample_cast-hat.png"
    code, said, err = _run(["edit", "--file", str(src), "--prompt=give her a red hat", "--output", str(out)])
    assert code == 0, err
    ((path, _h, body),) = meta.requests
    assert path == "/v1/images/edits" and body["prompt"] == "give her a red hat"
    (image,) = body["images"]
    head, _, data = image["image_url"].partition(",")
    sent = base64.b64decode(data)
    assert head == "data:image/png;base64" and sent[:8] == b"\x89PNG\r\n\x1a\n" and b"SECRET-TRAILER" not in sent
    assert Image.open(io.BytesIO(sent)).size == (10, 7)
    assert src.read_bytes().endswith(b"SECRET-TRAILER") and _size(out) == (12, 9) and said.startswith(f"edit {out}")
    meta.requests.clear()
    for argv, why in (
        (["edit", "--file", str(src), "--prompt=x", "--output", str(src)], "output is a NEW .png"),
        (["edit", "--file", str(out), "--prompt=x", "--output", str(out)], "never writes over the input"),
        (["edit", "--file", str(tmp_path / "none.png"), "--prompt=x", "--output", str(tmp_path / "f.png")],
         "no such file"),
        (["edit", "--file", str(src), "--prompt=x", "--output", str(tmp_path / "g.png"), "--aspect=5:1"],
         "aspect is one of"),
    ):
        code, _s, err = _run(argv)
        assert code == 1 and why in err, (argv, err)
    link = tmp_path / "link.png"
    link.symlink_to(out)
    code, _s, err = _run(["edit", "--file", str(link), "--prompt=x", "--output", str(tmp_path / "h.png")])
    assert code == 1 and "symlink" in err
    assert meta.requests == []


def test_a_refusal_is_not_billed_and_no_picture_in_an_answer_may_have_been(meta, tmp_path):
    """source: spec https://dev.meta.ai/docs/pricing-rate-limits (billed only for a picture made; a 400 content_policy_violation) + proposals/spend-grants.md rule 4"""
    meta.status = 400
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "a.png")])
    assert code == 1 and "Meta answered HTTP 400" in err and "content_policy_violation" in err
    assert "nothing was made" in err and KEY not in err
    meta.status, meta.answer = 200, {"created": 1, "data": []}
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "b.png")])
    assert code == 3 and MAY_HAVE_BEEN_SENT in err and not (tmp_path / "b.png").exists()
    meta.answer = {"data": [{"b64_json": base64.b64encode(b"not a picture").decode()}]}
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "c.png")])
    assert code == 3 and "not a picture xlii keeps" in err


def test_the_key_follows_no_host_but_meta_and_a_loopback_fake(monkeypatch):
    """source: invariant the key goes only to Meta's host — an override that is not a bare loopback origin is ignored"""
    monkeypatch.setenv("XLII_META_BASE", "https://evil.example/v1")
    assert mim.api_base() == "https://api.meta.ai/v1"
    monkeypatch.setenv("XLII_META_BASE", "http://127.0.0.1:9@evil.example")
    assert mim.api_base() == "https://api.meta.ai/v1"
    monkeypatch.setenv("XLII_META_BASE", "http://127.0.0.1:8123")
    assert mim.api_base() == "http://127.0.0.1:8123/v1"


def test_the_price_and_the_preview_are_read_from_the_line(tmp_path):
    """source: spec https://dev.meta.ai/docs/pricing-rate-limits ($0.01 a picture, read 2026-10-25) — plan: true shows the price before a cent is spent"""
    from xlii.instrument_run import proposal_preview, proposal_price

    gen = {"prompt": "a fox", "output": str(tmp_path / "f.png")}
    assert mim.price_usd("generate", gen) == pytest.approx(0.01)
    assert mim.price_usd("generate", {**gen, "aspect": "7:3"}) is None
    preview = mim.preview_line("edit", {"prompt": "a hat", "file": str(tmp_path / "a.png"), "output": str(tmp_path / "b.png")})
    assert preview.startswith("edit $0.01 (one picture") and "no search" in preview and 'prompt: "a hat"' in preview
    line = f"/play muse-image generate prompt='a fox' output={tmp_path / 'f.png'}"
    assert proposal_price(line) == pytest.approx(0.01) and proposal_preview(line).startswith("generate $0.01")


def test_iris_has_the_card_and_plays_it_only_as_a_paid_line():
    """source: spec proposals/productions.md P6 (the muse-image card generates and edits stills for canon) — Iris's loadout and charter"""
    from xlii.stock_seats import STOCK_SEATS

    iris = STOCK_SEATS["iris"]
    assert "muse-image" in iris.persona_md and "muse-image:generate" in iris.role and "search=on" in iris.role


def test_scribe_on_muse_writes_scenes_the_film_card_accepts_on_both_engines(meta, tmp_path):
    """source: spec proposals/productions.md P6 gate (scribe on gig:meta-muse writes scenes the film card accepts, on both engines, in tests)"""
    from xlii.chat_backend import resolve_gig_backend
    from xlii.instrument_scripts import film as F
    from xlii.stock_seats import STOCK_SEATS
    from xlii.tasks.store import load_stock_pipeline

    assert STOCK_SEATS["scribe"].brain == "gig:meta-muse"
    cuts = {"segments": [{"start": 0.0, "end": 7.645}, {"start": 7.645, "end": 15.26}]}
    write = next(s for s in load_stock_pipeline("film").steps if s.id == "write")
    for engine, model, d1, d2 in (("grok-video", "", 8, 8), ("gemini-video", "", 8, 8)):
        lim = F.film_limits(engine, model)
        scenes = {"scenes": [
            {"index": 1, "start": 0.0, "end": 7.645, "duration": d1, "prompt": "A fox at the bar door, dusk.",
             "refs": []},
            {"index": 2, "start": 7.645, "end": 15.26, "duration": d2, "prompt": "The fox orders; the barman turns.",
             "refs": []}]}
        meta.chat = "```json\n" + json.dumps(scenes) + "\n```"         # Spark fences its JSON
        cfg = SimpleNamespace(gigwork={"providers": {"meta-muse": {
            "base_url": meta.base + "/v1", "api_key_env": "META_MUSE_API_KEY", "model": "muse-spark-1.3"}}})
        backend = resolve_gig_backend(cfg, "meta-muse")
        resp = backend.create(model=backend.model, messages=[{"role": "user", "content": write.body}])
        reply = resp.choices[0].message.content
        got = F.check_scenes(reply, cuts, lim.model, lim.engine)
        assert [s["index"] for s in got] == [1, 2] and got[0]["prompt"] == "A fox at the bar door, dusk."
        path, headers, body = meta.requests[-1]
        assert path == "/v1/chat/completions" and body["model"] == "muse-spark-1.3"
        assert headers["authorization"] == f"Bearer {KEY}"
        assert "Answer with JSON only" in body["messages"][0]["content"]
