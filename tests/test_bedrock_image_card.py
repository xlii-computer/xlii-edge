"""Tests for the bedrock-image (Amazon Nova Canvas) stock card (proposals/bedrock-ecosphere.md B3)."""

from __future__ import annotations

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from PIL import Image

from xlii.instrument_scripts import bedrock_image as bi


def _png_bytes(w: int = 16, h: int = 16, color=(30, 120, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color=color).save(buf, format="PNG")
    return buf.getvalue()


class _LoopbackBedrock:
    """Minimal local HTTP server speaking Nova Canvas /model/.../invoke."""

    def __init__(self, handler_fn):
        self.requests: list[dict] = []
        outer = self

        class _H(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                rec = {
                    "path": self.path,
                    "auth": self.headers.get("authorization") or "",
                    "body": json.loads(raw.decode("utf-8")) if raw else {},
                }
                outer.requests.append(rec)
                status, payload = handler_fn(rec)
                out = json.dumps(payload).encode("utf-8") if isinstance(payload, dict) else str(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, _fmt, *_args):
                pass

        self._srv = HTTPServer(("127.0.0.1", 0), _H)
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self._srv.shutdown()
        self._srv.server_close()


def test_bedrock_image_manifest_and_shellgate_registration():
    """source: spec proposals/bedrock-ecosphere.md B3"""
    import xlii.plugin as plugin_mod
    from xlii.plugin_manifest import parse_manifest
    from xlii.shellgate import SPENDING_INSTRUMENT_SCRIPTS

    assert bi.MODEL_TRAFFIC is True
    assert "xlii.instrument_scripts.bedrock_image" in SPENDING_INSTRUMENT_SCRIPTS

    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["bedrock-image"] == []

    p = plugin_mod.Plugin(id="bedrock-image")
    assert p.auth_vault() == "gig"
    assert p.auth_env_vars() == ["AWS_BEARER_TOKEN_BEDROCK"]
    manifest = parse_manifest(p.read_raw())
    assert manifest is not None
    assert set(manifest.action_ids) == {"set-key", "generate", "remove-bg"}
    assert manifest.needs_plan(manifest.get_action("generate")) is True
    assert manifest.needs_plan(manifest.get_action("remove-bg")) is True


def test_bedrock_image_validation_pricing_and_previews():
    """source: spec proposals/bedrock-ecosphere.md B3"""
    assert bi.price_usd("generate", {"prompt": "a cedar desk", "output": "a.png", "quality": "standard"}) == 0.04
    assert bi.price_usd("generate", {"prompt": "a cedar desk", "output": "a.png", "quality": "premium"}) == 0.06
    assert bi.price_usd("remove-bg", {"file": "in.png", "output": "out.png"}) == 0.04

    assert bi.price_usd("generate", {"prompt": "", "output": "a.png"}) is None
    assert bi.price_usd("generate", {"prompt": "ok", "output": "a.jpg"}) is None
    assert bi.price_usd("generate", {"prompt": "ok", "output": "a.png", "aspect": "99:1"}) is None
    assert bi.price_usd("generate", {"prompt": "ok", "output": "a.png", "region": "BAD"}) is None

    prev = bi.preview_line("generate", {"prompt": "mountain dawn", "output": "out.png", "quality": "premium"})
    assert "$0.06" in prev and "amazon.nova-canvas-v1:0" in prev and "mountain dawn" in prev

    prev_bg = bi.preview_line("remove-bg", {"file": "src.png", "output": "cut.png"})
    assert "$0.04" in prev_bg and "src.png" in prev_bg and "cut.png" in prev_bg


def test_bedrock_image_generate_and_remove_bg_loopback(tmp_path, monkeypatch, capsys):
    """source: spec proposals/bedrock-ecosphere.md B3"""
    key = "bedrock-nova-canvas-key-SECRET12345"
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", key)
    out_png = _png_bytes(32, 32, (200, 50, 50))
    b64_png = base64.b64encode(out_png).decode("ascii")

    with _LoopbackBedrock(lambda _rec: (200, {"images": [b64_png]})) as srv:
        monkeypatch.setenv("XLII_BEDROCK_BASE", srv.base_url)

        dest = tmp_path / "gen.png"
        code = bi.main([
            "generate",
            "--prompt", "a workshop lantern",
            "--output", str(dest),
            "--aspect", "16:9",
            "--quality", "premium",
            "--negative", "blurry",
        ])
        assert code == 0
        assert dest.is_file()
        assert srv.requests[0]["path"] == "/model/amazon.nova-canvas-v1%3A0/invoke"
        assert srv.requests[0]["auth"] == f"Bearer {key}"
        assert srv.requests[0]["body"]["taskType"] == "TEXT_IMAGE"
        assert srv.requests[0]["body"]["imageGenerationConfig"]["width"] == 1280
        assert srv.requests[0]["body"]["imageGenerationConfig"]["quality"] == "premium"
        assert srv.requests[0]["body"]["textToImageParams"]["negativeText"] == "blurry"
        stdout = capsys.readouterr().out
        assert "$0.06" in stdout and key not in stdout

        # Refuses overwriting an existing file
        code_dup = bi.main(["generate", "--prompt", "again", "--output", str(dest)])
        assert code_dup != 0

        # remove-bg reads source and writes a NEW png
        cut = tmp_path / "cut.png"
        code_bg = bi.main(["remove-bg", "--file", str(dest), "--output", str(cut)])
        assert code_bg == 0
        assert cut.is_file()
        assert srv.requests[1]["body"]["taskType"] == "BACKGROUND_REMOVAL"
        assert srv.requests[1]["body"]["backgroundRemovalParams"]["image"]


def test_bedrock_image_dark_scrub_and_billed_refusal(tmp_path, monkeypatch, capsys):
    """source: invariant bedrock-image honors DARK, scrubs keys on errors, and exits 3 when billed without image"""
    key = "bedrock-secret-998877665544"
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", key)

    # DARK house refuses before any request
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    code = bi.main(["generate", "--prompt", "lantern", "--output", str(tmp_path / "dark.png")])
    assert code != 0
    assert "dark" in (capsys.readouterr().err + capsys.readouterr().out).lower() or code == 1
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)

    # HTTP 500 echoing key -> key scrubbed, exits 1 (not billed)
    with _LoopbackBedrock(lambda _rec: (500, f"failed for {key}")) as srv:
        monkeypatch.setenv("XLII_BEDROCK_BASE", srv.base_url)
        code = bi.main(["generate", "--prompt", "lantern", "--output", str(tmp_path / "e500.png")])
        assert code == 1
        out_err = capsys.readouterr()
        assert key not in out_err.out and key not in out_err.err

    # HTTP 200 with filtered/empty answer -> exits 3 (may have been billed)
    with _LoopbackBedrock(lambda _rec: (200, {"images": [], "error": "content filtered"})) as srv:
        monkeypatch.setenv("XLII_BEDROCK_BASE", srv.base_url)
        code = bi.main(["generate", "--prompt", "lantern", "--output", str(tmp_path / "filt.png")])
        assert code == 3
        assert not (tmp_path / "filt.png").exists()


def test_bedrock_image_seat_area_enforcement(tmp_path, monkeypatch, capsys):
    """source: invariant a seat can write Nova Canvas pictures only inside its own area"""
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "bedrock-seat-key-12345")
    outside = tmp_path / "escaped.png"
    code = bi.main([
        "generate",
        "--prompt", "sketch",
        "--output", str(outside),
        "--by", "iris",
    ])
    assert code == 1
    out_err = capsys.readouterr()
    assert "iris" in (out_err.out + out_err.err)
    assert not outside.exists()

