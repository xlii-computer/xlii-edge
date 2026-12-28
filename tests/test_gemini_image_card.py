"""The gemini-image card (proposals/google-ecosphere.md §3.3, G1): Iris's
pictures on Google's image models, on the owner's Gemini key — ``generate``
(Imagen's ``predict``, or a Gemini image model's ``generateContent``) and
``edit`` (Gemini's native editing of a picture the owner has), both the
owner's line with a price, each writing a NEW ``.png``.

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
from xlii.instrument_scripts import gemini_image as gim

# A fake key, shaped like no real Google key (allowlisted in .gitleaks.toml).
KEY = "gemini-FAKE-image-key-9a8b7c6d5e4f30211203f4e5"


def _pic(color: str, fmt: str = "PNG", size: tuple[int, int] = (8, 6)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class FakeGoogleImages:
    """``:predict`` answers Imagen's ``predictions``, ``:generateContent`` a
    Gemini candidate with a text part and an image part; ``answer`` replaces
    either, ``status`` answers an HTTP error. Every request is kept:
    ``(path, headers by lower-cased name, json body)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict, Any]] = []
        self.picture = _pic("purple", "JPEG", (12, 9))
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
                    ans: Any = {"error": {"code": fake.status, "status": "INVALID_ARGUMENT", "message": f"no {KEY}"}}
                elif fake.answer is not None:
                    ans = fake.answer
                elif self.path.endswith(":predict"):
                    ans = {"predictions": [{"bytesBase64Encoded": _b64(fake.picture), "mimeType": "image/jpeg"}]}
                else:
                    ans = {"candidates": [{"content": {"role": "model", "parts": [
                        {"text": "Here is the bar at dusk."},
                        {"inlineData": {"mimeType": "image/png", "data": _b64(fake.picture)}}]},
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
def google(monkeypatch):
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = FakeGoogleImages()
    monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
    yield fake
    fake.close()
    forget_gig_vault_cache()


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gim.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data)).size


def _manifest():
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    return parse_manifest(Plugin(id="gemini-image").read_raw())


def test_the_card_passes_the_lint_and_both_actions_are_the_owners_priced_line():
    """source: spec proposals/google-ecosphere.md §3.3 (generate and edit: plan: true, priced, kind dest a new file)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["gemini-image"] == []
    m = _manifest()
    assert set(m.action_ids) == {"set-key", "generate", "edit"} and m.effect == "external-write"
    gen, edit = m.get_action("generate"), m.get_action("edit")
    for a in (gen, edit):
        assert a.risk == "capture" and m.needs_plan(a) and a.params["output"].kind == "dest" and a.untrusted_output
    assert edit.params["file"].kind == "file"
    assert gen.params["model"].default == gim.DEFAULT_MODEL and edit.params["model"].default == gim.DEFAULT_EDIT_MODEL
    assert gen.params["aspect"].default == gim.DEFAULT_ASPECT


def test_generate_on_imagen_sends_predict_with_the_key_in_the_header_and_writes_a_new_png(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/imagen (predict: instances/prompt, parameters sampleCount, aspectRatio) disputed: field names unverified live"""
    out = tmp_path / "bar.png"
    code, said, err = _run(["generate", "--prompt=a bar at dusk, 35mm", "--output", str(out), "--aspect", "16:9"])
    assert code == 0, err
    ((path, headers, body),) = google.requests
    assert path == "/v1beta/models/imagen-4.0-generate-001:predict" and "key=" not in path
    assert headers["x-goog-api-key"] == KEY and KEY not in json.dumps(body)
    assert body == {"instances": [{"prompt": "a bar at dusk, 35mm"}], "parameters": {"sampleCount": 1, "aspectRatio": "16:9"}}
    assert _size(out) == (12, 9)                                                  # Imagen's JPEG, kept as a PNG
    assert said.startswith(f"generate {out} — 12x9 PNG") and "imagen-4.0-generate-001 · ≈ $0.040" in said
    code, _s, err = _run(["generate", "--prompt=again", "--output", str(out)])
    assert code == 1 and "dest already exists" in err and len(google.requests) == 1   # never over a file, nothing sent


def test_generate_on_a_gemini_model_asks_for_text_and_image_and_shows_its_words_quoted(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/image-generation (generateContent, responseModalities TEXT+IMAGE) disputed: imageConfig unverified live"""
    out = tmp_path / "g.png"
    code, said, err = _run(["generate", "--prompt=a fox", "--output", str(out), "--model", "gemini-2.5-flash-image",
                            "--aspect", "21:9"])
    assert code == 0, err
    ((path, _h, body),) = google.requests
    assert path == "/v1beta/models/gemini-2.5-flash-image:generateContent"
    assert body["generationConfig"] == {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": "21:9"}}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "a fox"}]}]
    assert 'the model said "Here is the bar at dusk."' in said and _size(out) == (12, 9)
    code, _s, err = _run(["generate", "--prompt=a fox", "--output", str(tmp_path / "x.png"), "--aspect", "21:9"])
    assert code == 1 and "aspect on imagen-4.0-generate-001 is one of" in err and len(google.requests) == 1


def test_edit_reads_the_picture_once_sends_it_redrawn_and_writes_a_new_file(google, tmp_path):
    """source: spec proposals/google-ecosphere.md §3.3 (edit: Gemini native editing, a local file + prompt, a new dest; inputs read once and re-encoded)"""
    src = tmp_path / "sample_cast.jpg"
    src.write_bytes(_pic("orange", "JPEG", (10, 7)) + b"SECRET-TRAILER")
    out = tmp_path / "sample_cast-hat.png"
    code, said, err = _run(["edit", "--file", str(src), "--prompt=give her a red hat", "--output", str(out)])
    assert code == 0, err
    ((path, _h, body),) = google.requests
    assert path == "/v1beta/models/gemini-2.5-flash-image:generateContent"
    text, inline = body["contents"][0]["parts"]
    assert text == {"text": "give her a red hat"} and inline["inlineData"]["mimeType"] == "image/png"
    sent = base64.b64decode(inline["inlineData"]["data"])
    assert sent[:8] == b"\x89PNG\r\n\x1a\n" and b"SECRET-TRAILER" not in sent    # only the pixels left
    assert Image.open(io.BytesIO(sent)).size == (10, 7)
    assert "imageConfig" not in body["generationConfig"]                         # the picture keeps its shape
    assert src.read_bytes().endswith(b"SECRET-TRAILER") and _size(out) == (12, 9) and said.startswith(f"edit {out}")
    google.requests.clear()
    for argv, why in (
        (["edit", "--file", str(src), "--prompt=x", "--output", str(tmp_path / "e.png"), "--model",
          "imagen-4.0-generate-001"], "does not edit a picture on the Gemini API"),
        (["edit", "--file", str(src), "--prompt=x", "--output", str(src)], "output is a NEW .png"),
        (["edit", "--file", str(out), "--prompt=x", "--output", str(out)], "never writes over the input"),
        (["edit", "--file", str(tmp_path / "none.png"), "--prompt=x", "--output", str(tmp_path / "f.png")],
         "no such file"),
    ):
        code, _s, err = _run(argv)
        assert code == 1 and why in err, (argv, err)
    link = tmp_path / "link.png"
    link.symlink_to(out)
    code, _s, err = _run(["edit", "--file", str(link), "--prompt=x", "--output", str(tmp_path / "g.png")])
    assert code == 1 and "symlink" in err
    assert google.requests == []


def test_no_picture_back_exits_3_as_billed_and_an_http_error_exits_1(google, tmp_path):
    """source: spec proposals/spend-grants.md rule 4 (#866: settle unless provably not charged; release on an HTTP error)"""
    google.answer = {"candidates": [{"content": {"parts": [{"text": "I can't draw that."}]}, "finishReason": "STOP"}]}
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "a.png"), "--model",
                          "gemini-2.5-flash-image"])
    assert code == 3 and MAY_HAVE_BEEN_SENT in err and '"I can\'t draw that."' in err
    assert not (tmp_path / "a.png").exists()
    google.answer = {"predictions": [{"raiFilteredReason": "filtered for safety"}]}
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "b.png")])
    assert code == 3 and "filtered for safety" in err
    google.answer = {"predictions": [{"bytesBase64Encoded": _b64(b"not a picture"), "mimeType": "image/png"}]}
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "c.png")])
    assert code == 3 and "not a picture xlii keeps" in err and not (tmp_path / "c.png").exists()
    google.answer, google.status = None, 400
    code, _s, err = _run(["generate", "--prompt=x", "--output", str(tmp_path / "d.png")])
    assert code == 1 and "Gemini answered HTTP 400" in err and "nothing was made" in err and KEY not in err


def test_the_price_and_the_preview_are_read_from_the_line(tmp_path):
    """source: spec proposals/google-ecosphere.md §3.3 (plan: true gives the owner a cost preview before a cent is spent)"""
    from xlii.instrument_run import proposal_preview, proposal_price

    gen = {"prompt": "a fox", "output": str(tmp_path / "f.png")}
    assert gim.price_usd("generate", gen) == pytest.approx(0.04)
    assert gim.price_usd("generate", {**gen, "model": "imagen-4.0-fast-generate-001"}) == pytest.approx(0.02)
    edit = {"prompt": "a hat", "file": str(tmp_path / "a.png"), "output": str(tmp_path / "b.png")}
    assert 0.039 < gim.price_usd("edit", edit) < 0.0405
    assert gim.price_usd("edit", {**edit, "model": "imagen-4.0-generate-001"}) is None
    preview = gim.preview_line("edit", edit)
    assert preview.startswith("edit ≈ $0.039 (one picture") and f"edits {tmp_path / 'a.png'}" in preview
    assert f"into NEW {tmp_path / 'b.png'}" in preview and 'prompt: "a hat"' in preview
    line = f"/play gemini-image generate prompt='a fox' output={tmp_path / 'f.png'}"
    assert proposal_price(line) == pytest.approx(0.04) and proposal_preview(line).startswith("generate ≈ $0.040")


def _ctx(desk: Path, g=None, *, owner_absent: str = "a background seat ticket"):
    return SimpleNamespace(subscribed_plugins=["gemini-image"], plan_mode=False, open_plugin_form=None,
                           seat_name="iris", owner_absent=owner_absent, console=None, yolo=False,
                           spend_grant=g.id if g is not None else "", spend_ticket="t-i",
                           project=SimpleNamespace(project_root=str(desk), xli_dir=str(desk / ".xlii")),
                           cfg=SimpleNamespace(), sitting=None)


def test_with_no_owner_present_a_picture_spends_only_under_a_grant(google, tmp_path, monkeypatch):
    """source: spec proposals/spend-grants.md (#864/#870: a paid picture is the owner's line or a grant's, at the card's price)"""
    import xlii.instrument_run as ir
    from xlii import spend_grants as sg
    from xlii.stock_seats import install_stock_seat
    from xlii.tool_handlers.plugins import t_plugin_call

    desk = tmp_path / "desk"
    own = desk / ".xlii" / "agents" / "iris" / "sketches"
    own.mkdir(parents=True)
    assert install_stock_seat("iris")[0]
    real = subprocess.run

    def run(argv, **kw):
        if list(argv[1:4]) == ["-P", "-m", "xlii.instrument_scripts.gemini_image"]:
            code, out, err = _run(list(argv[4:]))
            return subprocess.CompletedProcess(argv, code, out, err)
        return real(argv, **kw)

    monkeypatch.setattr(ir.subprocess, "run", run)
    monkeypatch.setattr("xlii.instruments.instrument_desk_root", lambda project: str(desk))
    sg.reset()
    try:
        params = {"prompt": "the fox's portrait", "output": ".xlii/agents/iris/sketches/fox.png"}
        res = t_plugin_call(_ctx(desk), {"plugin": "gemini-image", "action": "generate", "params": params})
        assert res.is_error and "propose it instead" in res.content and google.requests == []
        g = sg.mint(sg.GrantRequest(seat="iris", scope=["gemini-image:generate"], cap_usd=0.10, task_line="the portrait"),
                    "t-i", "approved by the owner (test)")
        res = t_plugin_call(_ctx(desk, g), {"plugin": "gemini-image", "action": "generate", "params": params})
        assert not res.is_error, res.content
        assert (own / "fox.png").is_file() and sg.load(g.id).spent_usd == pytest.approx(0.04)
        res = t_plugin_call(_ctx(desk, g), {"plugin": "gemini-image", "action": "edit",
                                            "params": {"file": str(own / "fox.png"), "prompt": "a hat",
                                                       "output": ".xlii/agents/iris/sketches/hat.png"}})
        assert res.is_error and "does not cover gemini-image edit" in res.content and len(google.requests) == 1
    finally:
        sg.reset()


def _noise_png(w: int, h: int) -> bytes:
    import random

    im = Image.frombytes("RGB", (w, h), random.Random(1).randbytes(w * h * 3))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_h1_a_real_sized_picture_is_kept_for_generate_and_edit(google, tmp_path):
    """source: live review 2026-10-19 probe_image (H1: a 1024² answer, 1.6–2.7 MB of base64, hit a 1 MiB cap — paid, exit 3, no file)"""
    google.picture = _noise_png(800, 800)
    assert len(json.dumps({"b": _b64(google.picture)})) > 1_500_000
    out = tmp_path / "big.png"
    code, said, err = _run(["generate", "--prompt=a bar", "--output", str(out)])
    assert code == 0 and _size(out) == (800, 800), err
    src = tmp_path / "src.png"
    src.write_bytes(_pic("orange"))
    out2 = tmp_path / "big-edit.png"
    code, said, err = _run(["edit", "--file", str(src), "--prompt=noise", "--output", str(out2)])
    assert code == 0 and _size(out2) == (800, 800), err
    assert gim.ANSWER_MAX == 64 << 20
