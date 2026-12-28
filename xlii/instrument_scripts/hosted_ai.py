"""Hosted specialized models, by kind — the ``hosted-*`` stock cards (owner,
2026-10-27: "lots of these models are specialized. not really llms… this
*free* type thing will probably be around for a while.. whether its their
endpoints or other vendors").

``python -m xlii.instrument_scripts.hosted_ai <verb> --provider <p> …``:

* ``ocr`` — the words in a picture (NVIDIA ``nemotron-ocr-v2``).
* ``layout`` — where a page's tables, charts and titles are (NVIDIA
  ``nemotron-page-elements-v3``).
* ``image`` — a NEW picture from a prompt (FLUX.1 schnell on NVIDIA or
  Cloudflare Workers AI), written as a new file. With ``--reference <file>``,
  FLUX.2 [klein] 4B on Cloudflare draws from that picture too (the zodiac
  splash: the XLII mark plus the sign and animal in words).
* ``embed`` — vectors for lines of text (NVIDIA ``nv-embedqa-e5-v5``,
  Cloudflare ``bge-base-en-v1.5``), written as a new .json.
* ``rerank`` — passages in order of fit to a query (NVIDIA
  ``llama-3.2-nv-rerankqa-1b-v2``, Cloudflare ``bge-reranker-base``).
* ``transcribe`` — speech to text (Cloudflare or Hugging Face
  ``whisper-large-v3-turbo``; NVIDIA's hosted speech is gRPC only).

Hugging Face (Inference Providers, its own ``hf-inference``) also serves
``image`` (Stable Diffusion 3 medium), ``embed`` (all-MiniLM-L6-v2) and
``rerank`` (ms-marco-MiniLM-L6-v2), on the gigwork ``huggingface`` preset's
token (``gig`` · ``HF_TOKEN``). No provider there serves an OCR model now.
Its terms carry no evaluation-only clause: paid use (PRO's $2 a month, then
pay-as-you-go; a Free account has no credits) is the clean route for market
work, each model's own license still applying.

The keys are read from the vault first, the environment second, never from
argv: NVIDIA's ``gig`` · ``NVIDIA_API_KEY`` (the gigwork ``nvidia`` preset's,
one key for its chat models and these cards); Cloudflare's ``cloudflare`` ·
``CLOUDFLARE_API_TOKEN`` and ``CLOUDFLARE_ACCOUNT_ID`` (the slots Clef reads).

Both vendors' free tiers are rate limits, not money: NVIDIA's build catalog is
for trial and evaluation (about 40 requests a minute, no production use);
Cloudflare gives 10,000 neurons a day and answers 429 past them on the Free
plan. What a verb sends (a picture, a recording, the text) goes to that
vendor. The house going DARK stops every send.

Shapes read from the vendors' docs 2026-10-27 (no live call on this build):
NVIDIA docs.api.nvidia.com/nim/reference, Cloudflare
developers.cloudflare.com/workers-ai/models/<model>/ (schema-input.json).
A host can be pointed at a loopback test server with ``XLII_NVIDIA_BASE`` /
``XLII_CLOUDFLARE_BASE`` — never anywhere else.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, SentUnknown, dest_file, input_file, play, write_new

NVIDIA_CHAT = "https://integrate.api.nvidia.com"
NVIDIA_AI = "https://ai.api.nvidia.com"
CLOUDFLARE = "https://api.cloudflare.com"
HUGGINGFACE = "https://router.huggingface.co"

PROVIDERS = ("nvidia", "cloudflare", "huggingface")
HF_LOADING_WAIT_MAX_S = 30.0      # one wait for a model Hugging Face is still loading
INLINE_MAX = 180_000              # base64 bytes NVIDIA takes inline; larger pictures go up as an asset
PICTURE_MAX = 10 << 20            # a picture read for OCR or layout
AUDIO_MAX = 4 << 20               # a recording sent to Whisper (cut longer ones with the ffmpeg card)
TEXT_LINES_MAX = 100              # lines embedded or reranked in one call
ANSWER_MAX = 64 << 20
POLL_S = 1.0
POLL_MAX_S = 120.0
TIMEOUT_S = 90

MODELS = {
    ("ocr", "nvidia"): "nvidia/nemotron-ocr-v2",
    ("layout", "nvidia"): "nvidia/nemotron-page-elements-v3",
    ("image", "nvidia"): "black-forest-labs/flux.1-schnell",
    ("image", "cloudflare"): "@cf/black-forest-labs/flux-1-schnell",
    # with a reference picture (owner 2026-11-08, the zodiac splash): FLUX.2
    # [klein] 4B — Apache 2.0, generation and editing in one model; Cloudflare
    # takes it as multipart: prompt, input_image_0 (at most 512×512), width,
    # height, steps (blog.cloudflare.com/flux-2-workers-ai)
    ("image-ref", "cloudflare"): "@cf/black-forest-labs/flux-2-klein-4b",
    ("embed", "nvidia"): "nvidia/nv-embedqa-e5-v5",
    ("embed", "cloudflare"): "@cf/baai/bge-base-en-v1.5",
    ("rerank", "nvidia"): "nvidia/llama-3.2-nv-rerankqa-1b-v2",
    ("rerank", "cloudflare"): "@cf/baai/bge-reranker-base",
    ("transcribe", "cloudflare"): "@cf/openai/whisper-large-v3-turbo",
    # Hugging Face Inference Providers, its own hf-inference provider (read 2026-10-27):
    # no image-to-text model is served by any provider, so OCR is not here
    ("image", "huggingface"): "stabilityai/stable-diffusion-3-medium-diffusers",
    ("embed", "huggingface"): "sentence-transformers/all-MiniLM-L6-v2",
    ("rerank", "huggingface"): "cross-encoder/ms-marco-MiniLM-L6-v2",
    ("transcribe", "huggingface"): "openai/whisper-large-v3-turbo",
}

_LOOPBACK = ("127.0.0.1", "localhost", "::1")
_SECRETS: list[str] = []


# --------------------------------------------------------------------------- #
#  hosts and keys
# --------------------------------------------------------------------------- #

# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def _override(var: str) -> str:
    """A loopback test host from *var*, or "" — http(s), a loopback host, a
    port, and nothing else; a key never follows any other override."""
    raw = os.environ.get(var, "").strip()
    if not raw:
        return ""
    try:
        u = urllib.parse.urlsplit(raw)
        host, port = u.hostname, u.port
    except ValueError:
        return ""
    plain = (u.scheme in ("http", "https") and host in _LOOPBACK and "@" not in u.netloc
             and u.path in ("", "/") and not u.query and not u.fragment and (port is None or 0 < port < 65536))
    return raw.rstrip("/") if plain else ""


def nvidia_host(kind: str) -> str:
    """``chat`` (integrate.api — OpenAI-shaped), ``ai`` (ai.api — CV, genai,
    retrieval) or ``nvcf`` (status and assets)."""
    test = _override("XLII_NVIDIA_BASE")
    if test:
        return test
    return {"chat": NVIDIA_CHAT, "ai": NVIDIA_AI, "nvcf": "https://api.nvcf.nvidia.com"}[kind]


def _vault_value(ns: str, env: str) -> str:
    try:
        from xlii.vault import Vault

        value = (Vault.unlock(create_if_missing=False).get(ns) or {}).get(env)
        if value and str(value).strip():
            return str(value).strip()
    except Exception:  # noqa: BLE001 — no vault: the environment is next
        pass
    return (os.environ.get(env) or "").strip()


def nvidia_key() -> str:
    """The gigwork ``nvidia`` preset's key (vault ``gig`` first, the
    environment second): one key for NVIDIA's chat models and these cards."""
    try:
        from xlii.chat_backend import resolve_gig_key

        key = str(resolve_gig_key("nvidia", "NVIDIA_API_KEY") or "").strip()
    except Exception:  # noqa: BLE001 — an unreadable vault reads as no key
        key = ""
    if not key:
        raise Refusal("no NVIDIA key — get one at https://build.nvidia.com (free, rate-limited), then "
                      "`xlii auth set gig NVIDIA_API_KEY` or a hosted card's set-key form. Nothing was sent.")
    _SECRETS.append(key)
    return key


def cloudflare_creds() -> tuple[str, str]:
    token = _vault_value("cloudflare", "CLOUDFLARE_API_TOKEN")
    account = _vault_value("cloudflare", "CLOUDFLARE_ACCOUNT_ID")
    if not token or not account:
        raise Refusal("no Cloudflare token and account id — the slots Clef reads: `xlii auth set cloudflare "
                      "CLOUDFLARE_API_TOKEN` and `… CLOUDFLARE_ACCOUNT_ID` (a token with Workers AI read). "
                      "Nothing was sent.")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
        raise Refusal("the stored Cloudflare account id is not one (32 hex characters). Nothing was sent.")
    _SECRETS.append(token)
    return token, account


def hf_token() -> str:
    """The gigwork ``huggingface`` preset's token (vault ``gig`` first, the
    environment second): one token for Hugging Face's chat and these cards."""
    try:
        from xlii.chat_backend import resolve_gig_key

        token = str(resolve_gig_key("huggingface", "HF_TOKEN") or "").strip()
    except Exception:  # noqa: BLE001 — an unreadable vault reads as no token
        token = ""
    if not token:
        raise Refusal("no Hugging Face token — a fine-grained token with \"Make calls to Inference Providers\" "
                      "(huggingface.co/settings/tokens), then `xlii auth set gig HF_TOKEN`. Nothing was sent.")
    _SECRETS.append(token)
    return token


def _scrub(text: str) -> str:
    for s in _SECRETS:
        if s:
            text = text.replace(s, "[key]")
    return text


def _assert_live() -> None:
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what="a hosted model call")
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


# --------------------------------------------------------------------------- #
#  HTTP
# --------------------------------------------------------------------------- #

class _Hold(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def _opener(url: str) -> Any:
    handlers: list[Any] = [_Hold()]
    if (urllib.parse.urlsplit(url).hostname or "") in _LOOPBACK:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _send(url: str, *, data: Optional[bytes], headers: dict[str, str], method: str = "POST",
          timeout: float = TIMEOUT_S) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "xlii-hosted-ai", **headers}, method=method)
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(ANSWER_MAX)
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read(8192) or b""
        except Exception:  # noqa: BLE001
            pass
        words = _scrub(" ".join(body.decode("utf-8", "replace").split()))[:300]
        if e.code == 429:
            raise Refusal(f"the vendor's free limit answered 429 (rate or daily allowance): {words}") from None
        raise Refusal(f"HTTP {e.code} from the vendor: {words or e.reason}") from None
    except TimeoutError:
        raise SentUnknown(f"no answer in {timeout:g} s") from None
    except urllib.error.URLError as e:
        raise Refusal(f"could not reach the vendor: {_scrub(str(e.reason))}") from None


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise SentUnknown("the vendor answered something that is not JSON") from None


def nvidia_post(path: str, body: dict, *, host: str = "ai", extra: Optional[dict] = None) -> Any:
    """POST to NVIDIA and read the JSON — following a 202 by its NVCF-REQID
    status until 200 (at most POLL_MAX_S)."""
    key = nvidia_key()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json",
               **(extra or {})}
    _assert_live()
    status, hdrs, raw = _send(nvidia_host(host) + path, data=json.dumps(body).encode(), headers=headers)
    waited = 0.0
    while status == 202:
        reqid = hdrs.get("nvcf-reqid", "")
        if not reqid or waited > POLL_MAX_S:
            raise SentUnknown(f"NVIDIA kept the request running past {POLL_MAX_S:g} s")
        time.sleep(POLL_S)
        waited += POLL_S
        url = (nvidia_host("nvcf") + f"/v2/nvcf/pexec/status/{urllib.parse.quote(reqid, safe='')}")
        status, hdrs, raw = _send(url, data=None, headers={"Authorization": f"Bearer {key}",
                                                         "Accept": "application/json"}, method="GET")
    return _json(raw)


def nvidia_image_ref(data: bytes, mime: str) -> tuple[str, dict]:
    """A picture as NVIDIA takes it: inline base64 when small, else uploaded
    as an NVCF asset and referenced by id. Returns (url, extra headers)."""
    b64 = base64.b64encode(data).decode()
    if len(b64) <= INLINE_MAX:
        return f"data:{mime};base64,{b64}", {}
    key = nvidia_key()
    _assert_live()
    _status, _h, raw = _send(nvidia_host("nvcf") + "/v2/nvcf/assets",
                             data=json.dumps({"contentType": mime, "description": "xlii hosted-ocr"}).encode(),
                             headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                      "Accept": "application/json"})
    made = _json(raw)
    upload, asset = str(made.get("uploadUrl") or ""), str(made.get("assetId") or "")
    if not upload.startswith("https://") and not _override("XLII_NVIDIA_BASE"):
        raise Refusal("NVIDIA gave no upload address for the picture. Nothing was sent.")
    if not asset:
        raise Refusal("NVIDIA gave no asset id for the picture. Nothing was sent.")
    _send(upload, data=data, method="PUT",
          headers={"Content-Type": mime, "x-amz-meta-nvcf-asset-description": "xlii hosted-ocr"})
    return f"data:{mime};asset_id,{asset}", {"NVCF-INPUT-ASSET-REFERENCES": asset}


def cloudflare_run(model: str, body: dict) -> Any:
    """``POST /accounts/{id}/ai/run/{model}`` and read ``result`` out of the
    envelope; a failure says Cloudflare's own words."""
    token, account = cloudflare_creds()
    _assert_live()
    base = _override("XLII_CLOUDFLARE_BASE") or CLOUDFLARE
    _s, _h, raw = _send(f"{base}/client/v4/accounts/{account}/ai/run/{model}", data=json.dumps(body).encode(),
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    out = _json(raw)
    if isinstance(out, dict) and "success" in out:
        if not out.get("success"):
            errs = out.get("errors") or []
            said = "; ".join(str(e.get("message") if isinstance(e, dict) else e) for e in errs) or "no reason given"
            raise Refusal(f"Cloudflare refused: {_scrub(said)[:300]}")
        return out.get("result")
    return out


def cloudflare_run_form(model: str, fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> Any:
    """The same call as :func:`cloudflare_run`, sent as multipart/form-data:
    *fields* as text parts, *files* as ``{name: (filename, bytes, mime)}``
    (FLUX.2's reference pictures)."""
    token, account = cloudflare_creds()
    _assert_live()
    boundary = "xlii" + os.urandom(12).hex()
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, (filename, data, mime) in files.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f"Content-Type: {mime}\r\n\r\n".encode() + data + b"\r\n")
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()
    base = _override("XLII_CLOUDFLARE_BASE") or CLOUDFLARE
    _s, _h, raw = _send(f"{base}/client/v4/accounts/{account}/ai/run/{model}", data=body,
                        headers={"Authorization": f"Bearer {token}",
                                 "Content-Type": f"multipart/form-data; boundary={boundary}"})
    out = _json(raw)
    if isinstance(out, dict) and "success" in out:
        if not out.get("success"):
            errs = out.get("errors") or []
            said = "; ".join(str(e.get("message") if isinstance(e, dict) else e) for e in errs) or "no reason given"
            raise Refusal(f"Cloudflare refused: {_scrub(said)[:300]}")
        return out.get("result")
    return out


REFERENCE_MAX = 512          # Cloudflare's FLUX.2: input pictures at most 512×512


def reference_png(path: Path) -> bytes:
    """A reference picture as FLUX.2 takes it: a PNG that fits 512×512
    (shrunk keeping its shape; transparency kept)."""
    from PIL import Image

    try:
        img = Image.open(path)
        img.load()
    except Exception as e:  # noqa: BLE001 — not a picture Pillow reads
        raise Refusal(f"reference: not a picture ({type(e).__name__}). Nothing was sent.") from None
    img.thumbnail((REFERENCE_MAX, REFERENCE_MAX))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def hf_post(model: str, *, data: bytes, content_type: str, pipeline: str = "") -> bytes:
    """POST to Hugging Face's own provider (``/hf-inference/models/<model>``,
    or ``/pipeline/<task>`` for the embedding pipelines) and return the body.
    A model still loading (503 with ``estimated_time``) is waited for once; out
    of credits (402) and the rest are said in Hugging Face's words."""
    token = hf_token()
    _assert_live()
    base = _override("XLII_HF_BASE") or HUGGINGFACE
    url = f"{base}/hf-inference/models/{model}" + (f"/pipeline/{pipeline}" if pipeline else "")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": content_type, "User-Agent": "xlii-hosted-ai"}
    for attempt in (1, 2):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with _opener(url).open(req, timeout=TIMEOUT_S) as resp:
                return resp.read(ANSWER_MAX)
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read(8192) or b""
            except Exception:  # noqa: BLE001
                pass
            words = _scrub(" ".join(body.decode("utf-8", "replace").split()))[:300]
            if e.code == 503 and attempt == 1:
                try:
                    wait = float(json.loads(body.decode("utf-8", "replace")).get("estimated_time") or 0)
                except (ValueError, AttributeError):
                    wait = 0.0
                if 0 < wait <= HF_LOADING_WAIT_MAX_S:
                    time.sleep(wait)
                    continue
            if e.code == 402:
                raise Refusal("Hugging Face answered 402: out of Inference Providers credits (a Free account has "
                              f"none; PRO has $2 a month): {words}") from None
            if e.code == 429:
                raise Refusal(f"Hugging Face's rate limit answered 429: {words}") from None
            if e.code == 403:
                raise Refusal("Hugging Face answered 403: the token needs \"Make calls to Inference Providers\"") from None
            raise Refusal(f"HTTP {e.code} from Hugging Face: {words or e.reason}") from None
        except TimeoutError:
            raise SentUnknown(f"no answer from Hugging Face in {TIMEOUT_S} s") from None
        except urllib.error.URLError as e:
            raise Refusal(f"could not reach Hugging Face: {_scrub(str(e.reason))}") from None
    raise SentUnknown("Hugging Face kept loading the model")


def hf_json(model: str, body: Any, *, pipeline: str = "") -> Any:
    return _json(hf_post(model, data=json.dumps(body).encode(), content_type="application/json", pipeline=pipeline))


# --------------------------------------------------------------------------- #
#  helpers
# --------------------------------------------------------------------------- #

_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
_AUDIO_MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac",
               ".m4a": "audio/mp4", ".webm": "audio/webm"}


def _picture(raw: str) -> tuple[bytes, str]:
    path = input_file(raw)
    mime = _MIME.get(path.suffix.lower())
    if mime is None:
        raise Refusal(f"{path.name}: a PNG or JPEG picture (a PDF page: the poppler card's page-png first)")
    data = path.read_bytes()
    if len(data) > PICTURE_MAX:
        raise Refusal(f"{path.name} is over {PICTURE_MAX >> 20} MiB")
    return data, mime


def _lines(raw_file: str, raw_text: str) -> list[str]:
    if raw_file:
        text = input_file(raw_file).read_text(encoding="utf-8", errors="replace")
    else:
        text = raw_text
    lines = [" ".join(t.split()) for t in text.splitlines() if t.strip()]
    if not lines:
        raise Refusal("no text: give --file with one passage per line, or --text")
    if len(lines) > TEXT_LINES_MAX:
        raise Refusal(f"{len(lines)} lines is over {TEXT_LINES_MAX} for one call — split the file")
    return lines


def _provider(raw: str, verb: str) -> str:
    p = (raw or "").strip().lower()
    if p not in PROVIDERS:
        raise Refusal(f"provider: {' or '.join(PROVIDERS)}")
    if (verb, p) not in MODELS:
        have = [q for v, q in MODELS if v == verb]
        raise Refusal(f"{verb} is not on {p} here — {' or '.join(have)}"
                      + (" (NVIDIA's hosted speech is gRPC only)" if verb == "transcribe" and p == "nvidia" else "")
                      + (" (no Hugging Face provider serves an OCR model now)" if verb in ("ocr", "layout")
                         and p == "huggingface" else ""))
    return p


def _dest(raw: str, *inputs: Path) -> Optional[Path]:
    """The output file, checked BEFORE anything is sent (a bad name never
    spends a request): new, not an input, its folder there."""
    return dest_file(raw, *inputs) if raw else None


def _write_text(dest: Path, text: str) -> str:
    write_new(dest, lambda fh: fh.write(text.encode("utf-8")))
    return str(dest)


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def v_ocr(a: Any) -> str:
    _provider(a.provider, "ocr")
    data, mime = _picture(a.file)
    dest = _dest(a.output, Path(a.file))
    url, extra = nvidia_image_ref(data, mime)
    out = nvidia_post("/v1/cv/" + MODELS[("ocr", "nvidia")],
                      {"input": [{"type": "image_url", "url": url}], "merge_levels": [a.level]}, extra=extra)
    lines: list[str] = []
    for page in (out.get("data") or []) if isinstance(out, dict) else []:
        for d in page.get("text_detections") or []:
            t = str(((d.get("text_prediction") or {}).get("text")) or "").strip()
            if t:
                lines.append(t)
    text = "\n".join(lines)
    if dest is not None:
        where = _write_text(dest, text + "\n")
        return f"{len(lines)} {a.level}s read from {Path(a.file).name} (NVIDIA) → {where}"
    return text or "(no text found)"


def v_layout(a: Any) -> str:
    _provider(a.provider, "layout")
    data, mime = _picture(a.file)
    dest = _dest(a.output, Path(a.file))
    url, extra = nvidia_image_ref(data, mime)
    out = nvidia_post("/v1/cv/" + MODELS[("layout", "nvidia")], {"input": [{"type": "image_url", "url": url}]},
                      extra=extra)
    found: dict[str, int] = {}
    for page in (out.get("data") or []) if isinstance(out, dict) else []:
        for label, boxes in (page.get("bounding_boxes") or {}).items():
            found[str(label)] = found.get(str(label), 0) + len(boxes or [])
    if dest is not None:
        where = _write_text(dest, json.dumps(out, indent=2) + "\n")
        return f"{Path(a.file).name}: " + (", ".join(f"{n} {k}" for k, n in sorted(found.items())) or "nothing") + f" → {where}"
    return f"{Path(a.file).name}: " + (", ".join(f"{n} {k}" for k, n in sorted(found.items())) or "nothing found")


def _sniff(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    raise SentUnknown("the vendor's picture is neither PNG nor JPEG")


def v_image(a: Any) -> str:
    p = _provider(a.provider, "image")
    prompt = " ".join(str(a.prompt or "").split())
    if not 1 <= len(prompt) <= 2048:
        raise Refusal("prompt: 1 to 2048 characters")
    dest = dest_file(a.output)
    if dest.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise Refusal("output: a NEW .png or .jpg")
    if p == "nvidia" and not (768 <= a.width <= 1344 and 768 <= a.height <= 1344):
        raise Refusal("width and height: 768 to 1344 on NVIDIA's FLUX")
    reference = str(getattr(a, "reference", "") or "").strip()
    if reference and p != "cloudflare":
        raise Refusal("reference: a reference picture is drawn on Cloudflare (FLUX.2 klein) only. Nothing was sent.")
    if reference:
        ref = reference_png(input_file(reference))
        if not (256 <= a.width <= 2048 and 256 <= a.height <= 2048 and a.width * a.height <= 4_000_000):
            raise Refusal("width and height: 256 to 2048, at most 4 megapixels, on FLUX.2 klein")
        out = cloudflare_run_form(MODELS[("image-ref", "cloudflare")],
                                  {"prompt": prompt, "width": str(a.width), "height": str(a.height),
                                   "steps": str(max(1, min(a.steps, 50)))},
                                  {"input_image_0": ("reference.png", ref, "image/png")})
        b64 = str((out or {}).get("image") or "") if isinstance(out, dict) else ""
    elif p == "nvidia":
        body = {"prompt": prompt, "width": a.width, "height": a.height, "steps": min(a.steps, 4), "cfg_scale": 0,
                "mode": "base", "seed": a.seed}
        out = nvidia_post("/v1/genai/" + MODELS[("image", "nvidia")], body)
        art = (out.get("artifacts") or [{}])[0] if isinstance(out, dict) else {}
        if str(art.get("finishReason") or "SUCCESS") != "SUCCESS":
            raise SentUnknown(f"NVIDIA made no picture: {art.get('finishReason')}")
        b64 = str(art.get("base64") or "")
    elif p == "cloudflare":
        out = cloudflare_run(MODELS[("image", "cloudflare")], {"prompt": prompt, "steps": min(a.steps, 8)})
        b64 = str((out or {}).get("image") or "") if isinstance(out, dict) else ""
    else:
        b64 = ""
        data = hf_post(MODELS[("image", "huggingface")], content_type="application/json", data=json.dumps(
            {"inputs": prompt, "parameters": {"width": a.width, "height": a.height,
                                              "num_inference_steps": max(a.steps, 20)}}).encode())
    if p != "huggingface":
        try:
            data = base64.b64decode(b64, validate=True)
        except ValueError:
            raise SentUnknown("the vendor's picture was not base64") from None
    fmt = _sniff(data)
    want = "png" if dest.suffix.lower() == ".png" else "jpeg"
    if fmt != want:
        from PIL import Image

        buf = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGB").save(buf, format=want.upper())
        data = buf.getvalue()
    write_new(dest, lambda fh: fh.write(data))
    made = ("FLUX.2 klein, from your reference" if reference else
            "Stable Diffusion 3 medium" if p == "huggingface" else "FLUX.1 schnell")
    return f"picture from {p} ({made}) → {dest}"


def v_embed(a: Any) -> str:
    p = _provider(a.provider, "embed")
    lines = _lines(a.file, a.text)
    dest = _dest(a.output, *([Path(a.file)] if a.file else []))
    if p == "nvidia":
        out = nvidia_post("/v1/embeddings", {"model": MODELS[("embed", "nvidia")], "input": lines,
                                             "input_type": a.input_type, "truncate": "END",
                                             "encoding_format": "float"}, host="chat")
        vectors = [d.get("embedding") for d in (out.get("data") or [])] if isinstance(out, dict) else []
    elif p == "cloudflare":
        out = cloudflare_run(MODELS[("embed", "cloudflare")], {"text": lines})
        vectors = list((out or {}).get("data") or []) if isinstance(out, dict) else []
    else:
        out = hf_json(MODELS[("embed", "huggingface")], {"inputs": lines, "normalize": True},
                      pipeline="feature-extraction")
        vectors = list(out) if isinstance(out, list) else []
    if len(vectors) != len(lines) or not all(isinstance(v, list) and v for v in vectors):
        raise SentUnknown(f"{len(vectors)} vectors came back for {len(lines)} lines")
    doc = {"provider": p, "model": MODELS[("embed", p)], "dims": len(vectors[0]),
           "items": [{"text": t, "vector": v} for t, v in zip(lines, vectors)]}
    where = _write_text(dest, json.dumps(doc) + "\n")
    return f"{len(lines)} vectors of {doc['dims']} from {p} → {where}"


def v_rerank(a: Any) -> str:
    p = _provider(a.provider, "rerank")
    query = " ".join(str(a.query or "").split())
    if not query:
        raise Refusal("query: what the passages should fit")
    lines = _lines(a.file, a.text)
    if p == "nvidia":
        model = MODELS[("rerank", "nvidia")]
        out = nvidia_post(f"/v1/retrieval/{model.replace('llama-3.2', 'llama-3_2')}/reranking",
                          {"model": model, "query": {"text": query}, "passages": [{"text": t} for t in lines],
                           "truncate": "END"})
        ranked = [(int(r.get("index")), float(r.get("logit"))) for r in (out.get("rankings") or [])]
    elif p == "cloudflare":
        out = cloudflare_run(MODELS[("rerank", "cloudflare")],
                             {"query": query, "contexts": [{"text": t} for t in lines], "top_k": len(lines)})
        ranked = [(int(r.get("id")), float(r.get("score"))) for r in ((out or {}).get("response") or [])]
    else:
        out = hf_json(MODELS[("rerank", "huggingface")], {"inputs": {"query": query, "texts": lines}})
        ranked = [(int(r.get("index")), float(r.get("score"))) for r in (out if isinstance(out, list) else [])
                  if isinstance(r, dict)]
    ranked = [(i, s) for i, s in ranked if 0 <= i < len(lines)]
    ranked.sort(key=lambda r: r[1], reverse=True)
    top = ranked[: a.top] if a.top else ranked
    return "\n".join(f"{n}. ({s:.3f}) {lines[i]}" for n, (i, s) in enumerate(top, 1)) or "(nothing ranked)"


def v_transcribe(a: Any) -> str:
    p = _provider(a.provider, "transcribe")
    path = input_file(a.file)
    dest = _dest(a.output, path)
    data = path.read_bytes()
    if len(data) > AUDIO_MAX:
        raise Refusal(f"{path.name} is over {AUDIO_MAX >> 20} MiB — cut it first (the ffmpeg card), then send the parts")
    if p == "huggingface":
        if dest is not None and dest.suffix.lower() == ".vtt":
            raise Refusal("timed captions (.vtt) come from Cloudflare's Whisper; Hugging Face answers plain text (.txt)")
        out = _json(hf_post(MODELS[("transcribe", "huggingface")], data=data,
                            content_type=_AUDIO_MIME.get(path.suffix.lower(), "application/octet-stream")))
    else:
        body: dict[str, Any] = {"audio": base64.b64encode(data).decode(),
                                "task": "translate" if a.translate else "transcribe"}
        if a.language:
            body["language"] = a.language
        out = cloudflare_run(MODELS[("transcribe", "cloudflare")], body)
    if not isinstance(out, dict) or "text" not in out:
        raise SentUnknown(f"{p} answered with no text")
    text = str(out.get("vtt") or "") if dest is not None and dest.suffix.lower() == ".vtt" else str(out.get("text") or "")
    if dest is not None:
        where = _write_text(dest, text.rstrip() + "\n")
        return f"{path.name}: {out.get('word_count') or len(text.split())} words ({p} Whisper) → {where}"
    return text.strip() or "(no speech found)"


# --------------------------------------------------------------------------- #
#  argv
# --------------------------------------------------------------------------- #

def _parser() -> Parser:
    p = Parser(prog="hosted_ai")
    sub = p.add_subparsers(dest="verb", required=True)

    s = sub.add_parser("ocr")
    s.add_argument("--provider", default="nvidia")
    s.add_argument("--file", required=True)
    s.add_argument("--level", default="paragraph", choices=["word", "sentence", "paragraph"])
    s.add_argument("--output", default="")
    s.set_defaults(verb_fn=v_ocr)

    s = sub.add_parser("layout")
    s.add_argument("--provider", default="nvidia")
    s.add_argument("--file", required=True)
    s.add_argument("--output", default="")
    s.set_defaults(verb_fn=v_layout)

    s = sub.add_parser("image")
    s.add_argument("--provider", default="nvidia")
    s.add_argument("--prompt", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--width", type=int, default=1024)
    s.add_argument("--height", type=int, default=1024)
    s.add_argument("--steps", type=int, default=4)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--reference", default="")
    s.set_defaults(verb_fn=v_image)

    s = sub.add_parser("embed")
    s.add_argument("--provider", default="nvidia")
    s.add_argument("--file", default="")
    s.add_argument("--text", default="")
    s.add_argument("--input-type", dest="input_type", default="passage", choices=["passage", "query"])
    s.add_argument("--output", required=True)
    s.set_defaults(verb_fn=v_embed)

    s = sub.add_parser("rerank")
    s.add_argument("--provider", default="nvidia")
    s.add_argument("--query", required=True)
    s.add_argument("--file", default="")
    s.add_argument("--text", default="")
    s.add_argument("--top", type=int, default=0)
    s.set_defaults(verb_fn=v_rerank)

    s = sub.add_parser("transcribe")
    s.add_argument("--provider", default="cloudflare")
    s.add_argument("--file", required=True)
    s.add_argument("--language", default="")
    s.add_argument("--translate", action="store_true")
    s.add_argument("--output", default="")
    s.set_defaults(verb_fn=v_transcribe)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    try:
        return play(_parser(), argv)
    finally:
        _SECRETS.clear()


if __name__ == "__main__":
    raise SystemExit(main())
