"""Hosted specialized models by kind — NVIDIA's build catalog and Cloudflare
Workers AI behind the hosted-* cards (xlii/instrument_scripts/hosted_ai.py)."""

from __future__ import annotations

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xlii.instrument_scripts import hosted_ai as H

NV_KEY = "nvapi-FAKE-hosted-0001"
CF_TOKEN = "cf-FAKE-token-0002"
CF_ACCOUNT = "0123456789abcdef0123456789abcdef"
HF_TOKEN = "hf_FAKEhostedtoken0003"


class _Server:
    """A loopback vendor: answers by path from ``routes``, keeps every request."""

    def __init__(self):
        self.seen: list[dict] = []
        self.routes: dict[tuple[str, str], tuple[int, dict, bytes]] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.seen.append({"method": self.command, "path": self.path,
                                   "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                got = outer.routes.get((self.command, self.path), (404, {}, b'{"error":"no route"}'))
                if isinstance(got, list):                           # answers in turn, the last one stays
                    got = got.pop(0) if len(got) > 1 else got[0]
                status, hdrs, out = got
                self.send_response(status)
                for k, v in hdrs.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = do_PUT = _do

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def route(self, method, path, body, status=200, headers=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.routes[(method, path)] = (status, headers or {}, raw)

    def route_seq(self, method, path, answers):
        self.routes[(method, path)] = [(st, {}, b if isinstance(b, bytes) else json.dumps(b).encode())
                                       for st, b in answers]

    def json_of(self, i):
        return json.loads(self.seen[i]["body"])


@pytest.fixture
def vendor(monkeypatch):
    srv = _Server()
    monkeypatch.setenv("XLII_NVIDIA_BASE", srv.base)
    monkeypatch.setenv("XLII_CLOUDFLARE_BASE", srv.base)
    monkeypatch.setenv("XLII_HF_BASE", srv.base)
    monkeypatch.setenv("HF_TOKEN", HF_TOKEN)
    monkeypatch.setenv("NVIDIA_API_KEY", NV_KEY)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", CF_TOKEN)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", CF_ACCOUNT)
    monkeypatch.setattr(H, "POLL_S", 0.0)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    yield srv
    srv.httpd.shutdown()


def _png(w=4, h=4) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _cf(path_model: str) -> str:
    return f"/client/v4/accounts/{CF_ACCOUNT}/ai/run/{path_model}"


def _run(capsys, *argv):
    code = H.main(list(argv))
    out = capsys.readouterr()
    return code, out.out.strip(), out.err.strip()


def test_ocr_on_nvidia_sends_the_picture_inline_and_writes_the_text(vendor, tmp_path, capsys):
    """source: spec NVIDIA docs (nemotron-ocr-v2: input[{type:image_url,url:data URI}], merge_levels; data[].text_detections[].text_prediction.text), read 2026-10-27"""
    pic = tmp_path / "page.png"
    pic.write_bytes(_png())
    vendor.route("POST", "/v1/cv/nvidia/nemotron-ocr-v2", {"data": [{"text_detections": [
        {"text_prediction": {"text": "Invoice 42", "confidence": 0.9}},
        {"text_prediction": {"text": "Total $10", "confidence": 0.8}}]}]})
    code, out, err = _run(capsys, "ocr", "--provider", "nvidia", "--file", str(pic), "--output", str(tmp_path / "page.txt"))
    assert code == 0, err
    req = vendor.json_of(0)
    assert req["input"][0]["url"].startswith("data:image/png;base64,") and req["merge_levels"] == ["paragraph"]
    assert vendor.seen[0]["headers"]["authorization"] == f"Bearer {NV_KEY}"
    assert (tmp_path / "page.txt").read_text() == "Invoice 42\nTotal $10\n" and "2 paragraphs read" in out


def test_a_large_picture_goes_up_as_an_nvcf_asset_and_a_202_is_polled(vendor, tmp_path, capsys, monkeypatch):
    """source: spec NVIDIA docs (inline images over ~180 KB use the NVCF asset upload: POST /v2/nvcf/assets → uploadUrl + assetId, PUT, NVCF-INPUT-ASSET-REFERENCES; a 202 carries NVCF-REQID and is polled at /v2/nvcf/pexec/status/<id>)"""
    monkeypatch.setattr(H, "INLINE_MAX", 10)
    pic = tmp_path / "scan.png"
    pic.write_bytes(_png(64, 64))
    vendor.route("POST", "/v2/nvcf/assets", {"uploadUrl": vendor.base + "/upload/a1", "assetId": "a1"})
    vendor.route("PUT", "/upload/a1", b"")
    vendor.route("POST", "/v1/cv/nvidia/nemotron-ocr-v2", b"", status=202, headers={"NVCF-REQID": "r9"})
    vendor.route("GET", "/v2/nvcf/pexec/status/r9", {"data": [{"text_detections": [{"text_prediction": {"text": "ok"}}]}]})
    code, out, err = _run(capsys, "ocr", "--provider", "nvidia", "--file", str(pic))
    assert code == 0, err
    assert [s["method"] + " " + s["path"] for s in vendor.seen] == [
        "POST /v2/nvcf/assets", "PUT /upload/a1", "POST /v1/cv/nvidia/nemotron-ocr-v2", "GET /v2/nvcf/pexec/status/r9"]
    assert vendor.seen[1]["body"] == pic.read_bytes()
    assert vendor.seen[2]["headers"]["nvcf-input-asset-references"] == "a1"
    assert vendor.json_of(2)["input"][0]["url"] == "data:image/png;asset_id,a1"
    assert out == "ok"


def test_flux_on_cloudflare_writes_the_named_format_whatever_the_host_sent(vendor, tmp_path, capsys):
    """source: live research 2026-10-27 (Cloudflare's FLUX docs disagree, JPEG in examples, PNG in the API spec) — the bytes are sniffed and re-encoded to the file's own format"""
    vendor.route("POST", _cf("@cf/black-forest-labs/flux-1-schnell"),
                 {"success": True, "errors": [], "result": {"image": base64.b64encode(_png()).decode()}})
    dest = tmp_path / "fox.jpg"
    code, out, err = _run(capsys, "image", "--provider", "cloudflare", "--prompt", "a red fox", "--output", str(dest))
    assert code == 0, err
    assert vendor.json_of(0) == {"prompt": "a red fox", "steps": 4}
    assert vendor.seen[0]["headers"]["authorization"] == f"Bearer {CF_TOKEN}"
    assert dest.read_bytes()[:3] == b"\xff\xd8\xff" and "cloudflare" in out


def test_flux_on_nvidia_reads_the_artifact_and_checks_the_size(vendor, tmp_path, capsys):
    """source: spec NVIDIA docs (flux.1-schnell: {prompt,width,height,seed,steps≤4,cfg_scale:0,mode:base} → artifacts[].base64, finishReason; sizes 768–1344)"""
    vendor.route("POST", "/v1/genai/black-forest-labs/flux.1-schnell",
                 {"artifacts": [{"base64": base64.b64encode(_png()).decode(), "finishReason": "SUCCESS", "seed": 0}]})
    code, _out, err = _run(capsys, "image", "--prompt", "fox", "--output", str(tmp_path / "f.png"), "--steps", "9")
    assert code == 0, err
    assert vendor.json_of(0)["steps"] == 4 and (tmp_path / "f.png").read_bytes()[:4] == b"\x89PNG"
    code, _o, err = _run(capsys, "image", "--prompt", "fox", "--output", str(tmp_path / "g.png"), "--width", "500")
    assert code == 1 and "768 to 1344" in err and len(vendor.seen) == 1                 # refused before any send


def test_embed_and_rerank_speak_each_vendors_shape(vendor, tmp_path, capsys):
    """source: spec NVIDIA docs (/v1/embeddings + input_type, truncate; /v1/retrieval/…/reranking query/passages → rankings[index,logit]) and Cloudflare schemas (bge {text:[…]} → {data}; bge-reranker {query,contexts,top_k} → response[{id,score}])"""
    lines = tmp_path / "docs.txt"
    lines.write_text("the cat sat\n\nthe dog ran\n")
    vendor.route("POST", "/v1/embeddings", {"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3, 0.4]}]})
    code, out, err = _run(capsys, "embed", "--file", str(lines), "--output", str(tmp_path / "v.json"))
    assert code == 0, err
    assert vendor.json_of(0)["input"] == ["the cat sat", "the dog ran"] and vendor.json_of(0)["input_type"] == "passage"
    doc = json.loads((tmp_path / "v.json").read_text())
    assert doc["dims"] == 2 and doc["items"][1] == {"text": "the dog ran", "vector": [0.3, 0.4]}
    vendor.route("POST", _cf("@cf/baai/bge-base-en-v1.5"),
                 {"success": True, "result": {"shape": [2, 2], "data": [[1.0, 0.0], [0.0, 1.0]]}})
    code, _o, err = _run(capsys, "embed", "--provider", "cloudflare", "--file", str(lines), "--output", str(tmp_path / "w.json"))
    assert code == 0, err
    assert vendor.json_of(1) == {"text": ["the cat sat", "the dog ran"]}
    vendor.route("POST", "/v1/retrieval/nvidia/llama-3_2-nv-rerankqa-1b-v2/reranking",
                 {"rankings": [{"index": 1, "logit": 2.5}, {"index": 0, "logit": -1.0}]})
    code, out, err = _run(capsys, "rerank", "--query", "dogs", "--file", str(lines))
    assert code == 0, err
    assert out.splitlines()[0] == "1. (2.500) the dog ran"
    req = vendor.json_of(2)
    assert req["query"] == {"text": "dogs"} and req["passages"] == [{"text": "the cat sat"}, {"text": "the dog ran"}]
    vendor.route("POST", _cf("@cf/baai/bge-reranker-base"),
                 {"success": True, "result": {"response": [{"id": 0, "score": 0.2}, {"id": 1, "score": 0.9}]}})
    code, out, err = _run(capsys, "rerank", "--provider", "cloudflare", "--query", "dogs", "--file", str(lines), "--top", "1")
    assert code == 0, err
    assert out == "1. (0.900) the dog ran"


def test_whisper_on_cloudflare_writes_text_or_timed_captions(vendor, tmp_path, capsys):
    """source: spec Cloudflare schema (whisper-large-v3-turbo: audio base64, task, language → text, word_count, vtt)"""
    clip = tmp_path / "memo.mp3"
    clip.write_bytes(b"ID3fakeaudio")
    vendor.route("POST", _cf("@cf/openai/whisper-large-v3-turbo"), {"success": True, "result": {
        "text": " Buy milk.", "word_count": 2, "vtt": "WEBVTT\n\n00:00.000 --> 00:01.000\nBuy milk."}})
    code, out, err = _run(capsys, "transcribe", "--file", str(clip), "--language", "en")
    assert code == 0, err
    assert out == "Buy milk."
    sent = vendor.json_of(0)
    assert base64.b64decode(sent["audio"]) == b"ID3fakeaudio" and sent["task"] == "transcribe" and sent["language"] == "en"
    code, out, err = _run(capsys, "transcribe", "--file", str(clip), "--output", str(tmp_path / "memo.vtt"))
    assert code == 0 and (tmp_path / "memo.vtt").read_text().startswith("WEBVTT") and "2 words" in out


def test_refusals_send_nothing(vendor, tmp_path, capsys, monkeypatch):
    """source: invariant a hosted card refuses before sending when it has no key, the output is not new, the pairing does not exist, or the house is DARK — the vendor sees nothing"""
    pic = tmp_path / "p.png"
    pic.write_bytes(_png())
    (tmp_path / "taken.txt").write_text("mine")
    code, _o, err = _run(capsys, "ocr", "--file", str(pic), "--output", str(tmp_path / "taken.txt"))
    assert code == 1 and "already exists" in err
    code, _o, err = _run(capsys, "transcribe", "--provider", "nvidia", "--file", str(pic))
    assert code == 1 and "gRPC only" in err
    code, _o, err = _run(capsys, "ocr", "--provider", "cloudflare", "--file", str(pic))
    assert code == 1 and "not on cloudflare" in err
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    code, _o, err = _run(capsys, "ocr", "--file", str(pic))
    assert code == 1 and "nothing was sent" in err.lower()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.delenv("NVIDIA_API_KEY")
    monkeypatch.setattr("xlii.chat_backend._gig_vault_keys", lambda: {})
    code, _o, err = _run(capsys, "ocr", "--file", str(pic))
    assert code == 1 and "no NVIDIA key" in err and "xlii auth set gig NVIDIA_API_KEY" in err
    assert vendor.seen == []


def test_a_429_is_named_and_a_key_never_shows_in_an_error(vendor, tmp_path, capsys):
    """source: live research 2026-10-27 (Cloudflare Free answers 429 code 3036 past 10,000 neurons; NVIDIA rate limits answer 429) — the reason is said, the key never is"""
    clip = tmp_path / "a.mp3"
    clip.write_bytes(b"x")
    vendor.route("POST", _cf("@cf/openai/whisper-large-v3-turbo"),
                 {"success": False, "errors": [{"code": 3036, "message": f"daily allocation used; token {CF_TOKEN}"}]},
                 status=429)
    code, _o, err = _run(capsys, "transcribe", "--file", str(clip))
    assert code == 1 and "429" in err and CF_TOKEN not in err and "[key]" in err


def test_a_host_override_is_loopback_only():
    """source: invariant a key follows no host but the vendor's own or a loopback test server — XLII_NVIDIA_BASE / XLII_CLOUDFLARE_BASE pointing anywhere else are ignored"""
    import os

    for bad in ("http://evil.example", "http://127.0.0.1:8080/path", "http://user@127.0.0.1:1"):
        os.environ["XLII_NVIDIA_BASE"] = bad
        try:
            assert H.nvidia_host("ai") == H.NVIDIA_AI
        finally:
            del os.environ["XLII_NVIDIA_BASE"]


# --------------------------------------------------------------------------- #
#  Hugging Face — Inference Providers, its own hf-inference provider
# --------------------------------------------------------------------------- #

HF = "/hf-inference/models/"


def test_hugging_face_draws_embeds_and_reranks_in_its_own_shapes(vendor, tmp_path, capsys):
    """source: live research 2026-10-27 (huggingface.co/docs/inference-providers: text-to-image {inputs, parameters} → raw image bytes; feature-extraction at /pipeline/feature-extraction {inputs, normalize} → [[float]]; text-ranking {inputs:{query, texts}} → [{index, score}])"""
    vendor.route("POST", HF + "stabilityai/stable-diffusion-3-medium-diffusers", _png())
    code, out, err = _run(capsys, "image", "--provider", "huggingface", "--prompt", "a red fox",
                          "--output", str(tmp_path / "fox.png"))
    assert code == 0, err
    sent = vendor.json_of(0)
    assert sent["inputs"] == "a red fox" and sent["parameters"]["num_inference_steps"] == 20
    assert vendor.seen[0]["headers"]["authorization"] == f"Bearer {HF_TOKEN}"
    assert (tmp_path / "fox.png").read_bytes()[:4] == b"\x89PNG" and "Stable Diffusion 3 medium" in out
    lines = tmp_path / "docs.txt"
    lines.write_text("the cat sat\nthe dog ran\n")
    vendor.route("POST", HF + "sentence-transformers/all-MiniLM-L6-v2/pipeline/feature-extraction",
                 [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]])
    code, out, err = _run(capsys, "embed", "--provider", "huggingface", "--file", str(lines),
                          "--output", str(tmp_path / "v.json"))
    assert code == 0, err
    assert vendor.json_of(1) == {"inputs": ["the cat sat", "the dog ran"], "normalize": True}
    assert json.loads((tmp_path / "v.json").read_text())["dims"] == 3
    vendor.route("POST", HF + "cross-encoder/ms-marco-MiniLM-L6-v2",
                 [{"index": 1, "score": 4.2}, {"index": 0, "score": -3.1}])
    code, out, err = _run(capsys, "rerank", "--provider", "huggingface", "--query", "dogs", "--file", str(lines))
    assert code == 0, err
    assert vendor.json_of(2) == {"inputs": {"query": "dogs", "texts": ["the cat sat", "the dog ran"]}}
    assert out.splitlines()[0] == "1. (4.200) the dog ran"


def test_hugging_face_whisper_takes_the_raw_recording_and_waits_once_for_a_loading_model(vendor, tmp_path, capsys, monkeypatch):
    """source: live research 2026-10-27 (ASR: the audio bytes with their own Content-Type → {"text"}; a 503 "model is currently loading" carries estimated_time, the client waits)"""
    slept = []
    monkeypatch.setattr(H.time, "sleep", lambda s: slept.append(s))
    clip = tmp_path / "memo.flac"
    clip.write_bytes(b"fLaCfakeaudio")
    vendor.route_seq("POST", HF + "openai/whisper-large-v3-turbo",
                     [(503, {"error": "Model is currently loading", "estimated_time": 12.5}),
                      (200, {"text": " Buy milk."})])
    code, out, err = _run(capsys, "transcribe", "--provider", "huggingface", "--file", str(clip))
    assert code == 0, err
    assert out == "Buy milk." and slept == [12.5]
    assert vendor.seen[0]["body"] == b"fLaCfakeaudio" and vendor.seen[0]["headers"]["content-type"] == "audio/flac"
    assert len(vendor.seen) == 2
    code, _o, err = _run(capsys, "transcribe", "--provider", "huggingface", "--file", str(clip),
                         "--output", str(tmp_path / "memo.vtt"))
    assert code == 1 and "timed captions" in err and len(vendor.seen) == 2      # refused before any send


def test_hugging_face_says_out_of_credits_and_has_no_ocr(vendor, tmp_path, capsys):
    """source: live research 2026-10-27 (402 past the included credits — a Free account has none; no image-to-text model is served by any provider)"""
    lines = tmp_path / "docs.txt"
    lines.write_text("one\n")
    vendor.route("POST", HF + "sentence-transformers/all-MiniLM-L6-v2/pipeline/feature-extraction",
                 {"error": f"You have exceeded your monthly included credits ({HF_TOKEN})"}, status=402)
    code, _o, err = _run(capsys, "embed", "--provider", "huggingface", "--file", str(lines),
                         "--output", str(tmp_path / "v.json"))
    assert code == 1 and "402" in err and "a Free account has none" in err and HF_TOKEN not in err
    pic = tmp_path / "p.png"
    pic.write_bytes(_png())
    code, _o, err = _run(capsys, "ocr", "--provider", "huggingface", "--file", str(pic))
    assert code == 1 and "no Hugging Face provider serves an OCR model now" in err
    assert not (tmp_path / "v.json").exists()


def test_a_reference_picture_draws_on_flux2_klein_as_cloudflares_multipart(vendor, tmp_path, capsys):
    """source: owner 2026-11-08 "one image, two text references of the two zodiacs" — spec blog.cloudflare.com/flux-2-workers-ai (multipart: prompt, input_image_0 at most 512×512, width, height, steps)"""
    from PIL import Image

    vendor.route("POST", _cf("@cf/black-forest-labs/flux-2-klein-4b"),
                 {"success": True, "errors": [], "result": {"image": base64.b64encode(_png(8, 12)).decode()}})
    mark = tmp_path / "mark.png"
    Image.new("RGBA", (1145, 1213), (180, 0, 0, 255)).save(mark)
    dest = tmp_path / "splash.png"
    code, out, err = _run(capsys, "image", "--provider", "cloudflare", f"--reference={mark}",
                          "--prompt=Scorpio, year of the Horse", "--output", str(dest),
                          "--width", "768", "--height", "1152")
    assert code == 0, err
    req = vendor.seen[0]
    ctype = req["headers"]["content-type"]
    assert ctype.startswith("multipart/form-data; boundary=")
    from email.parser import BytesParser
    from email.policy import default

    msg = BytesParser(policy=default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + req["body"])
    parts = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
    assert parts["prompt"].get_content() == "Scorpio, year of the Horse"
    assert (parts["width"].get_content(), parts["height"].get_content(), parts["steps"].get_content()) == ("768", "1152", "4")
    sent = Image.open(io.BytesIO(parts["input_image_0"].get_content()))
    assert sent.format == "PNG" and max(sent.size) <= 512 and sent.size == (483, 512)   # shrunk, its shape kept
    assert dest.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and "FLUX.2 klein" in out
    nv = tmp_path / "nv.png"
    code, _o, err = _run(capsys, "image", "--provider", "nvidia", f"--reference={mark}", "--prompt=x", "--output", str(nv))
    assert code == 1 and "Cloudflare (FLUX.2 klein) only" in err and len(vendor.seen) == 1   # nothing sent

