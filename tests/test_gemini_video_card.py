"""The gemini-video card and the film's engine (proposals/google-ecosphere.md
§3.2, §4.1, G1): a film scene rendered by Google Veo on the owner's Gemini
key — ``start`` (the owner's line, priced), ``status`` downloading the clip
safely, ``last-frame`` — with grok-video's action names, so the film task
renders on either (``engine=``), the cut list following the engine.

Every test talks to a fake Veo on 127.0.0.1 (``XLII_GEMINI_BASE``, loopback
only) or to no server at all: the suite's dead port stays in place unless a
test serves its own fake. Nothing reaches Google."""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import xlii.plugin as plugin_mod
from film_fakes import MP4, FakeVeoApi, Programs, fake_ffmpeg, fake_seats, png_bytes, seat_asks
from xlii import film_cuts as fc
from xlii import job_runs as R
from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Refusal
from xlii.instrument_scripts import cuts as cuts_script
from xlii.instrument_scripts import film
from xlii.instrument_scripts import film_engines as fe
from xlii.instrument_scripts import gemini_video as gvid

# A fake key, shaped like no real Google key (allowlisted in .gitleaks.toml).
KEY = "gemini-FAKE-veo-key-0f1e2d3c4b5a69788796a5b4"


def _pic(color: str, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def key(monkeypatch):
    """The owner's key where the gigwork gemini preset finds it (the env, second)."""
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    yield KEY
    forget_gig_vault_cache()


@pytest.fixture
def veo(monkeypatch, key):
    """The fake Veo as the loopback base, in this process and every child."""
    fake = FakeVeoApi()
    monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
    yield fake
    fake.close()


@pytest.fixture
def folder(tmp_path):
    """A production folder on a desk, the way Iris lays one out."""
    f = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "one"
    (f / "refs").mkdir(parents=True)
    (f / "refs" / "sample_cast.png").write_bytes(_pic("red"))
    (f / "refs" / "bar.jpg").write_bytes(_pic("blue", "JPEG"))
    (f / "refs" / "first.png").write_bytes(_pic("green"))
    (f / "refs" / "last.png").write_bytes(_pic("white"))
    return f


def _desk(folder: Path) -> Path:
    return folder.parents[4]


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gvid.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _start(folder: Path, *extra: str) -> list[str]:
    return ["start", str(folder), "--desk", str(_desk(folder)), "--prompt=a fox crosses the bar at dusk", *extra]


def _status(folder: Path, rid: str) -> list[str]:
    return ["status", str(folder), "--desk", str(_desk(folder)), "--request", rid]


def _manifest(pid: str = "gemini-video"):
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    return parse_manifest(Plugin(id=pid).read_raw())


def _started(folder: Path, veo: FakeVeoApi, *extra: str) -> str:
    code, out, err = _run(_start(folder, *extra))
    assert code == 0, err
    rid = out.split()[1]
    veo.requests.clear()
    return rid


# --------------------------------------------------------------------------- #
#  the card
# --------------------------------------------------------------------------- #

def test_the_card_passes_the_lint_and_start_is_a_plan_capture():
    """source: spec proposals/google-ecosphere.md §3.2 (start plan:true priced, status observe, last-frame; grok-video's names)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["gemini-video"] == []
    m = _manifest()
    assert m.is_instrument and m.trust == "always-confirm" and m.effect == "external-write"
    assert set(m.action_ids) == {"set-key", "start", "status", "last-frame"}
    assert set(m.action_ids) - {"set-key"} <= set(_manifest("grok-video").action_ids)    # the film swaps them
    start, status, last = (m.get_action(a) for a in ("start", "status", "last-frame"))
    assert start.risk == "capture" and m.needs_plan(start)
    assert status.risk == "observe" and not m.needs_plan(status)
    assert last.risk == "act" and last.params["output"].kind == "dest"
    for a in (start, status, last):
        assert a.argv[:6] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_video", a.id, "${folder}", "--desk"]
    meta = plugin_mod.Plugin(id="gemini-video").metadata()
    assert meta["auth_vault"] == "gig" and meta["auth_env_vars"] == ["GEMINI_API_KEY"]


def test_the_cards_defaults_are_the_scripts_and_the_table_says_verify():
    """source: invariant the preview reads a proposed line with the card's defaults, so the two agree"""
    p = _manifest().get_action("start").params
    assert p["model"].default == gvid.DEFAULT_MODEL and p["duration"].default == str(gvid.DEFAULT_DURATION)
    assert p["aspect"].default == gvid.DEFAULT_ASPECT and p["resolution"].default == gvid.DEFAULT_RESOLUTION
    for name, spec in gvid.MODELS.items():
        assert name.startswith("veo-") and spec.durations and max(spec.durations) <= 8 and spec.usd_per_second > 0
        assert gvid.DEFAULT_DURATION in spec.durations                       # the card's default plays on every model
    text = plugin_mod.Plugin(id="gemini-video").read_raw()
    assert "verify" in text and "xlii models list --provider gemini --all-models" in text
    assert "Verify against live docs" in gvid.__doc__


# --------------------------------------------------------------------------- #
#  start: the request, refused before it, the record
# --------------------------------------------------------------------------- #

def test_start_sends_predict_long_running_with_the_key_in_the_header_only(veo, folder):
    """source: spec https://ai.google.dev/gemini-api/docs/video (predictLongRunning, x-goog-api-key; field names verify live) disputed: field names unverified live"""
    code, out, err = _run(_start(folder, "--model", "veo-3.1-fast-generate-preview", "--duration", "6",
                                 "--refs=refs/sample_cast.png,refs/bar.jpg", "--image=refs/first.png",
                                 "--last-frame=refs/last.png", "--aspect", "9:16"))
    assert code == 0, err
    assert out.startswith("started op-1 — 6 s, 2 ref(s), first frame refs/first.png, last frame refs/last.png, "
                          "veo-3.1-fast-generate-preview, ≈ $0.90 for 6 s")
    ((method, path, headers, body),) = veo.requests
    assert (method, path) == ("POST", "/v1beta/models/veo-3.1-fast-generate-preview:predictLongRunning")
    assert headers["x-goog-api-key"] == KEY and "key=" not in path and KEY not in json.dumps(body)
    (inst,) = body["instances"]
    assert inst["prompt"] == "a fox crosses the bar at dusk"
    assert body["parameters"] == {"aspectRatio": "9:16", "durationSeconds": 6, "sampleCount": 1}   # 720p is never sent
    import base64

    def color(pic: dict) -> tuple:
        assert pic["mimeType"] == "image/png"
        raw = base64.b64decode(pic["bytesBase64Encoded"])
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"                              # re-drawn, never the file's bytes
        return Image.open(io.BytesIO(raw)).convert("RGB").getpixel((0, 0))

    assert color(inst["image"]) == (0, 128, 0) and color(inst["lastFrame"]) == (255, 255, 255)
    assert [r["referenceType"] for r in inst["referenceImages"]] == ["asset", "asset"]
    assert color(inst["referenceImages"][1]["image"])[2] > 200                 # the JPEG, sent as a PNG
    rec = json.loads((folder / "renders" / "op-1.json").read_text())
    assert rec["operation"] == "models/veo-3.1-fast-generate-preview/operations/op-1" and rec["engine"] == "gemini-video"
    assert rec["image"] == "refs/first.png" and rec["status"] == "running" and KEY not in json.dumps(rec)
    assert not list((folder / "renders").glob(".intent-*"))


@pytest.mark.parametrize("extra, why", [
    (("--refs=refs/sample_cast.png",), "veo-3.0-fast-generate-001 takes no reference pictures"),
    (("--duration", "6"), "duration on veo-3.0-fast-generate-001 is 8 seconds, got 6"),
    (("--model", "veo-3.1-generate-preview", "--last-frame=refs/last.png"), "last_frame needs image= too"),
    (("--image=refs/first.png", "--last-frame=refs/last.png"), "takes no last frame"),
    (("--model", "veo-2.0-generate-001", "--resolution", "1080p"), "resolution on veo-2.0-generate-001 is 720p"),
    (("--aspect", "1:1"), "aspect on veo-3.0-fast-generate-001 is 16:9 or 9:16"),
    (("--model", "veo-3.0-generate-preview"), "model is one of"),
    (("--image=../../../../../../secret.png",), "outside the production folder"),
])
def test_a_line_veo_cannot_take_is_refused_before_any_request(veo, folder, extra, why):
    """source: spec proposals/google-ecosphere.md §3.2 (every check before the request; per-model lengths, refs, last frame)"""
    code, _out, err = _run(_start(folder, *extra))
    assert code == 1 and why in err, err
    assert veo.requests == [] and not (folder / "renders").exists()


def test_a_veo_2_render_takes_five_to_eight_seconds_and_a_first_frame(veo, folder):
    """source: spec https://ai.google.dev/gemini-api/docs/video (Veo 2: 5–8 s, image-to-video) disputed: lengths unverified live"""
    for n in (5, 8):
        code, _out, err = _run(_start(folder, "--model", "veo-2.0-generate-001", "--duration", str(n),
                                      "--image=refs/first.png"))
        assert code == 0, err
    assert [p["parameters"]["durationSeconds"] for p in veo.posts()] == [5, 8]
    assert all("image" in p["instances"][0] and "referenceImages" not in p["instances"][0] for p in veo.posts())


def test_the_price_and_the_preview_are_read_from_the_line(folder):
    """source: spec proposals/google-ecosphere.md §3.2 (plan: true with a deterministic price preview)"""
    from xlii.instrument_run import proposal_preview, proposal_price

    params = {"folder": str(folder), "prompt": "a fox", "image": "refs/first.png"}
    assert gvid.price_usd("start", params) == pytest.approx(1.20)                     # 8 s × $0.15
    assert gvid.price_usd("start", {**params, "model": "veo-3.0-generate-001"}) == pytest.approx(3.20)
    assert gvid.price_usd("start", {**params, "duration": "6"}) is None                # a line it refuses
    assert gvid.price_usd("status", params) is None
    preview = gvid.preview_line("start", params)
    assert preview.startswith("render ≈ $1.20 for 8 s (Google list price, read 2025-10")
    assert "veo-3.0-fast-generate-001 (with sound)" in preview and "first frame: refs/first.png" in preview
    assert "refs (0): none" in preview and 'scene: "a fox"' in preview
    line = f"/play gemini-video start folder={folder} prompt='a fox' image=refs/first.png"
    assert proposal_price(line) == pytest.approx(1.20) and proposal_preview(line) == preview


def test_a_lost_answer_exits_3_and_keeps_the_intent_an_http_error_exits_1(folder, key, monkeypatch):
    """source: spec proposals/spend-grants.md rule 4 (#866: a start whose answer was lost may be paid — exit 3; an HTTP error was not)"""
    with socket.socket() as listener:                     # takes the request, then hangs up with no answer
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        monkeypatch.setenv("XLII_GEMINI_BASE", f"http://127.0.0.1:{listener.getsockname()[1]}")

        def hang_up() -> None:
            conn, _a = listener.accept()
            with conn:
                conn.recv(65536)

        t = threading.Thread(target=hang_up, daemon=True)
        t.start()
        code, _out, err = _run(_start(folder))
        t.join(5)
    assert code == 3 and MAY_HAVE_BEEN_SENT in err and "the intent is kept" in err
    (intent,) = (folder / "renders").glob(".intent-*.json")
    assert json.loads(intent.read_text())["status"] == "sending" and KEY not in intent.read_text()
    intent.unlink()
    fake = FakeVeoApi()
    try:
        monkeypatch.setenv("XLII_GEMINI_BASE", fake.base)
        fake.start_answer = (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": f"bad {KEY}"}})
        code, _out, err = _run(_start(folder))
        assert code == 1 and "start failed: Gemini answered HTTP 400" in err and "INVALID_ARGUMENT" in err
        assert KEY not in err and KEY[:12] not in err                                # the echo is scrubbed
        fake.start_answer = (200, {"done": False})                                     # no operation named
        code, _out, err = _run(_start(folder))
        assert code == 3 and "answered no operation name" in err
    finally:
        fake.close()
    assert len(list((folder / "renders").glob(".intent-*.json"))) == 1                 # the 400 left none


def test_with_no_key_or_the_house_dark_nothing_is_sent(veo, folder, monkeypatch):
    """source: invariant no key and a DARK house send nothing; the answer says how to store the key"""
    from xlii.chat_backend import forget_gig_vault_cache

    monkeypatch.delenv("GEMINI_API_KEY")
    forget_gig_vault_cache()
    code, _out, err = _run(_start(folder))
    assert code == 1 and "xlii auth set gig GEMINI_API_KEY" in err
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    forget_gig_vault_cache()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    code, _out, err = _run(_start(folder))
    assert code == 1 and "nothing was sent" in err
    assert veo.requests == []


# --------------------------------------------------------------------------- #
#  status: polling, the download
# --------------------------------------------------------------------------- #

def test_status_polls_the_operation_then_downloads_the_clip_once_as_a_new_file(veo, folder):
    """source: spec proposals/google-ecosphere.md §3.2 (status polls the operation; done downloads the MP4, a new file)"""
    rid = _started(folder, veo)
    code, out, _err = _run(_status(folder, rid))
    assert (code, out) == (0, f"running — {rid}")
    assert veo.requests[0][:2] == ("GET", f"/v1beta/models/veo-3.0-fast-generate-001/operations/{rid}")
    veo.ready.add(rid)
    code, out, err = _run(_status(folder, rid))
    assert (code, out) == (0, f"done renders/{rid}.mp4 (8 s)"), err
    assert (folder / "renders" / f"{rid}.mp4").read_bytes() == MP4
    get_clip = [r for r in veo.requests if r[1].startswith("/v1beta/files/")]
    assert len(get_clip) == 1 and get_clip[0][2]["x-goog-api-key"] == KEY            # the API's own origin
    n = len(veo.requests)
    assert _run(_status(folder, rid))[1] == f"done renders/{rid}.mp4 (8 s)" and len(veo.requests) == n
    assert gvid.task_output("start", f"started {rid} — 8 s, …") == rid


def test_failures_are_final_moderation_is_named_and_a_404_is_not_final(veo, folder):
    """source: spec https://ai.google.dev/gemini-api/docs/video (an operation done with an error, or filtered by RAI) disputed: answer shape unverified live"""
    a = _started(folder, veo)
    veo.failed[a] = {"code": 3, "message": "The prompt is too long"}
    assert _run(_status(folder, a))[1].startswith(f'failed invalid_argument — {a}; Google said "The prompt is too long"')
    n = len(veo.requests)
    assert _run(_status(folder, a))[1].startswith(f"failed invalid_argument — {a} (recorded")
    assert len(veo.requests) == n                                                   # final: asks nothing
    b = _started(folder, veo)
    veo.done_extra[b] = {"done": True, "response": {"generateVideoResponse": {
        "raiMediaFilteredCount": 1, "raiMediaFilteredReasons": ["the video was filtered"]}}}
    assert _run(_status(folder, b))[1].startswith(f'failed moderation — {b}; Google said "the video was filtered"')
    c = _started(folder, veo)
    veo.done_extra[c] = {"__status": 404}
    assert _run(_status(folder, c))[1].startswith(f"failed unknown_request — {c}")
    n = len(veo.requests)
    _run(_status(folder, c))
    assert len(veo.requests) == n + 1                                               # not final: it asks again
    st = gvid.read_operation({"name": "x", "done": True, "error": {"code": 8, "message": "quota"}})
    assert (st.state, st.reason) == ("failed", "resource_exhausted")


def test_a_clip_link_off_the_api_origin_is_https_public_and_never_gets_the_key(veo, folder, monkeypatch):
    """source: invariant the key rides only a request to the API origin; a clip comes over https from a public host, capped"""
    rid = _started(folder, veo)
    veo.ready.add(rid)
    veo.clip_redirect = "http://127.0.0.1:9/elsewhere.mp4"                 # off the origin, not https
    code, _out, err = _run(_status(folder, rid))
    assert code == 1 and "the clip's URL is not https" in err and not (folder / "renders" / f"{rid}.mp4").exists()
    assert not [r for r in veo.requests if "elsewhere" in r[1]]
    assert gvid.clip_url_refusal("https://10.0.0.7/v.mp4") == "the clip's URL is not a public host"
    assert gvid.clip_url_refusal("https://u:p@example.com/v.mp4") == "the clip's URL carries a login"
    assert gvid.clip_url_refusal(veo.base + "/v1beta/files/x:download") == ""
    veo.clip_redirect = f"{veo.base}/v1beta/files/{rid}-again:download"     # the same origin: followed
    calls = []
    real = gvid.fetch_clip

    def spy(url, key, fh, **kw):
        calls.append(url)
        veo.clip_redirect = ""
        return real(url, key, fh, **kw)

    monkeypatch.setattr(gvid, "fetch_clip", spy)
    assert _run(_status(folder, rid))[1] == f"done renders/{rid}.mp4 (8 s)"
    monkeypatch.setattr(gvid, "VIDEO_MAX_BYTES", 10)
    other = _started(folder, veo)
    veo.ready.add(other)
    buf = io.BytesIO()
    with pytest.raises(gvid.ClipTooLarge):
        gvid.fetch_clip(f"{veo.base}/v1beta/files/{other}:download", KEY, buf, max_bytes=10)


def test_a_clip_that_is_not_an_mp4_is_failed_and_never_saved(veo, folder):
    """source: invariant done publishes only an MP4 (its ftyp box) as a NEW file"""
    rid = _started(folder, veo)
    veo.ready.add(rid)
    veo.clip = b"<html>not a clip</html>"
    assert _run(_status(folder, rid))[1] == f"failed not_mp4 — {rid}"
    assert not (folder / "renders" / f"{rid}.mp4").exists()
    assert not [p for p in (folder / "renders").iterdir() if p.name.endswith(".part")]


def test_an_unpatched_child_lands_on_the_dead_port_never_on_google(folder, tmp_path):
    """source: invariant no test process reaches Google: conftest's loopback XLII_GEMINI_BASE every child inherits"""
    import sys

    (folder / "renders").mkdir()
    (folder / "renders" / "op-9.json").write_text(json.dumps(
        {"request_id": "op-9", "status": "running", "operation": "models/veo-2.0-generate-001/operations/op-9"}))
    env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
    env.update(GEMINI_API_KEY=KEY, XLII_CONFIG_DIR=str(tmp_path / "cfg"), XLII_HOUSE_METER="live")
    assert env["XLII_GEMINI_BASE"].startswith("http://127.0.0.1:9")
    cp = subprocess.run([sys.executable, "-P", "-m", "xlii.instrument_scripts.gemini_video", *_status(folder, "op-9")],
                        env=env, capture_output=True, text=True, timeout=60)
    assert cp.returncode == 1 and "status unavailable" in cp.stderr and KEY not in cp.stderr + cp.stdout


# --------------------------------------------------------------------------- #
#  who may spend: the owner's line, or a grant
# --------------------------------------------------------------------------- #

def _ctx(desk: Path, g=None, *, owner_absent: str = "a background seat ticket", seat: str = "iris"):
    return SimpleNamespace(subscribed_plugins=["gemini-video", "gemini-image"], plan_mode=False,
                           open_plugin_form=None, seat_name=seat, owner_absent=owner_absent, console=None,
                           yolo=False, spend_grant=g.id if g is not None else "", spend_ticket="t-v",
                           project=SimpleNamespace(project_root=str(desk), xli_dir=str(desk / ".xlii")),
                           cfg=SimpleNamespace(), sitting=None)


@pytest.fixture
def door(monkeypatch, veo, folder):
    """The card's script played in this process by the real door, Iris on the roster."""
    import xlii.instrument_run as ir
    from xlii import spend_grants as sg
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("iris")[0]
    real = subprocess.run
    seen: list = []

    def run(argv, **kw):
        if list(argv[1:3]) == ["-P", "-m"] and argv[3] == "xlii.instrument_scripts.gemini_video":
            seen.append(list(argv))
            code, out, err = _run(list(argv[4:]))
            return subprocess.CompletedProcess(argv, code, out, err)
        return real(argv, **kw)

    monkeypatch.setattr(ir.subprocess, "run", run)
    monkeypatch.setattr("xlii.instruments.instrument_desk_root", lambda project: str(_desk(folder)))
    sg.reset()
    yield SimpleNamespace(desk=_desk(folder), seen=seen, veo=veo)
    sg.reset()


def test_start_is_the_owners_line_and_a_grant_spends_its_price_with_no_owner_present(door, folder):
    """source: spec proposals/spend-grants.md (#864/#866/#870: a paid plan step is the owner's line, or a grant's at the card's price)"""
    from xlii import spend_grants as sg
    from xlii.tool_handlers.plugins import t_plugin_call

    params = {"folder": str(folder), "prompt": "a fox at the door", "image": "refs/first.png"}
    res = t_plugin_call(_ctx(door.desk), {"plugin": "gemini-video", "action": "start", "params": params})
    assert res.is_error and "propose it instead" in res.content and "/play gemini-video start" in res.content
    assert door.seen == [] and door.veo.requests == []
    g = sg.mint(sg.GrantRequest(seat="iris", scope=["gemini-video:start"], cap_usd=3.0, task_line="scene 1"),
                "t-v", "approved by the owner (test)")
    res = t_plugin_call(_ctx(door.desk, g), {"plugin": "gemini-video", "action": "start", "params": params})
    assert not res.is_error, res.content
    assert "started op-1" in res.content and sg.load(g.id).spent_usd == pytest.approx(1.20)
    assert "iris spent est. $1.20 of $3.00 (gemini-video start" in res.content
    door.veo.start_answer = (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}})
    res = t_plugin_call(_ctx(door.desk, g), {"plugin": "gemini-video", "action": "start", "params": params})
    assert res.failed and sg.load(g.id).spent_usd == pytest.approx(1.20) and sg.load(g.id).reserved == {}


def test_iris_holds_both_google_cards_house_view_prices_them_and_a_grant_may_name_them(monkeypatch):
    """source: owner 2026-10-19 "lets do em" (G1: Iris's loadout, the house view's paid renders, grant scopes)"""
    from xlii import spend_grants as sg
    from xlii.house_view import paid_actions
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    iris = STOCK_SEATS["iris"]
    loadout = "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]"
    assert loadout in iris.persona_md
    for phrase in ("gemini-video is the same road on Google Veo", "the last frame goes in image=",
                   "stitched with grok-video stitch", "gemini-image generate", "gemini-image:edit"):
        assert phrase in iris.role, phrase
    assert paid_actions("gemini-video") == ["gemini-video start"]
    assert paid_actions("gemini-image") == ["gemini-image generate", "gemini-image edit"]
    assert install_stock_seat("iris")[0]
    req, why = sg.parse_request("iris", 5, ["gemini-video:start", "gemini-image:generate", "gemini-image:edit"], "x")
    assert why == "" and req.scope == ["gemini-video:start", "gemini-image:generate", "gemini-image:edit"]
    _req, why = sg.parse_request("iris", 5, ["gemini-video:status"], "x")
    assert "is not a paid line" in why


def test_shellgate_reads_the_google_card_scripts_as_the_network():
    """source: spec grok-film G1 review L5 (a spending card's script run by hand is the network)"""
    from xlii.shellgate import NETWORK, classify_command

    for cmd in ("python -P -m xlii.instrument_scripts.gemini_video start f --desk d --prompt=x",
                "python3 -m xlii.instrument_scripts.gemini_image generate --prompt=x --output o.png"):
        assert classify_command(cmd) == NETWORK, cmd


# --------------------------------------------------------------------------- #
#  the film's engine: limits, the cut list, the task
# --------------------------------------------------------------------------- #

def test_each_engine_declares_its_clip_range_and_a_render_covers_its_scene():
    """source: spec proposals/google-ecosphere.md §4.1 (each video card declares its legal clip range; grok 6–15 s, Veo per model)"""
    grok = fe.limits("grok-video")
    assert (grok.model, grok.cut_min, grok.cut_max, grok.durations[0], grok.scene_refs) == \
        ("grok-imagine-video-1.5", 6.0, 15.0, 6, 13)
    base = fe.limits("grok-video", "grok-imagine-video")
    assert (base.cut_min, base.cut_max, base.scene_refs) == (5.0, 10.0, 6)
    for model, spec in gvid.MODELS.items():
        lim = fe.limits("gemini-video", model)
        assert (lim.cut_min, lim.cut_max) == (4.0, 8.0) and lim.durations == spec.durations
        assert lim.cut_max >= 2 * lim.cut_min                                    # the audio rule holds for Veo
    assert fe.limits("gemini-video").model == "veo-3.0-fast-generate-001"
    assert [fe.limits("gemini-video", m).render_seconds(0, 4.2) for m in
            ("veo-3.0-fast-generate-001", "veo-2.0-generate-001", "veo-3.1-generate-preview")] == [8, 5, 6]
    assert fe.limits("grok-video").render_seconds(0, 4.2) == 6 and grok.render_seconds(0, 14.2) == 15
    assert fe.limits("gemini-video", "veo-3.1-generate-preview").usd(8) == pytest.approx(3.20)
    with pytest.raises(Refusal, match="engine is one of grok-video, gemini-video"):
        fe.limits("sora")
    with pytest.raises(Refusal, match="model is one of"):
        fe.limits("gemini-video", "grok-imagine-video-1.5")


def test_the_cut_list_follows_the_engine_and_a_veo_film_is_legal_for_veo(tmp_path, capsys):
    """source: spec proposals/google-ecosphere.md §4.1 (the cuts step passes the engine's range: a Veo film's cut list in Veo's range)"""
    out = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(out), "--length=30", "--engine", "gemini-video"]) == 0, capsys.readouterr().err
    segs = json.loads(out.read_text())["segments"]
    lengths = [round(s["end"] - s["start"], 3) for s in segs]
    assert lengths == [7.0, 7.0, 8.0, 8.0]
    for model in gvid.MODELS:
        lim = fe.limits("gemini-video", model)
        for s in segs:
            assert lim.render_seconds(s["start"], s["end"]) in gvid.MODELS[model].durations
            assert lim.render_seconds(s["start"], s["end"]) >= s["end"] - s["start"]
    music = fc.music_cut_list("song.mp3", 47.0, [i * 0.5 for i in range(94)], [i * 0.25 for i in range(188)],
                              [(i / 10, -20.0) for i in range(470)], tempo=120.0, min_s=4, max_s=8)
    assert all(4 <= s["end"] - s["start"] <= 8 for s in music["segments"])
    assert cuts_script.main(["cuts", str(tmp_path / "b.json"), "--length=30", "--engine", "gemini-video",
                             "--max", "15"]) == 1
    assert "--max 15 is outside veo-3.0-fast-generate-001's scenes (4 to 8 s)" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(tmp_path / "c.json"), "--length=30", "--model", "veo-2.0-generate-001"]) == 1
    assert "give --engine too" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(tmp_path / "d.json"), "--length=30", "--engine", "grok-video"]) == 0
    assert [round(s["end"] - s["start"]) for s in json.loads((tmp_path / "d.json").read_text())["segments"]] == \
        [10, 10, 10]


def test_the_cutlist_rule_takes_a_tight_range_where_an_even_split_proves_it(tmp_path, capsys):
    """source: spec proposals/google-ecosphere.md §4.1 (checked 2026-10-18: the cutlist refuses max under twice min) — relaxed for an even split only"""
    assert fc.even_lengths(30, 5, 8) == [7000, 7000, 8000, 8000]
    assert fc.even_lengths(10, 5, 8) == [5000, 5000]
    with pytest.raises(ValueError, match=r"a film of 9 s cannot be split into scenes of 5 to 8 s — 8 s or 10 s can"):
        fc.even_lengths(9, 5, 8)
    with pytest.raises(ValueError, match="at least min"):
        fc.even_lengths(30, 8, 5)
    for total in range(10, 200):                                    # every length from 2 × min splits legally
        assert all(5000 <= n <= 8000 for n in fc.even_lengths(total, 5, 8)) and sum(fc.even_lengths(total, 5, 8)) == total * 1000
    with pytest.raises(ValueError, match="at least twice min"):     # audio keeps the rule
        fc.segments(30.0, [9.0], 5, 8)
    assert cuts_script.main(["cuts", str(tmp_path / "a.json"), "--length=30", "--min", "5", "--max", "8"]) == 0
    assert cuts_script.main(["cuts", str(tmp_path / "b.json"), "--length=9", "--min", "5", "--max", "8"]) == 1
    assert "8 s or 10 s can" in capsys.readouterr().err


def _film_house(tmp_path: Path, segs: list[tuple[float, float]]) -> tuple[Path, str]:
    desk = tmp_path / "desk"
    home = desk / ".xlii" / "agents" / "house" / "film" / "one"
    home.mkdir(parents=True)
    doc = {"version": 1, "source": "no track", "duration": segs[-1][1], "mode": "even",
           "segments": [{"start": a, "end": b, "label": "", "why": "x"} for a, b in segs]}
    data = json.dumps(doc).encode()
    (home / "cuts.json").write_bytes(data)
    import hashlib

    return desk, f"cuts:{hashlib.sha256(data).hexdigest()},track:none"


def test_the_film_card_prices_and_checks_a_cut_list_by_its_engine(tmp_path):
    """source: spec proposals/google-ecosphere.md §4.1 (the film task chooses its engine; a cut list made for another engine is refused)"""
    desk, pin = _film_house(tmp_path, [(0.0, 7.0), (7.0, 14.0), (14.0, 22.0)])
    a = SimpleNamespace(desk=str(desk), name="one", pin=pin, engine="gemini-video", model="")
    shown = film.v_cuts(a)
    assert "3 scenes · 22.000 s, no track" in shown and "24 s rendered on veo-3.0-fast-generate-001 ≈ $3.60" in shown
    assert "1. 0.000 → 7.000 (7.000 s) · render 8 s" in shown
    assert "refs: veo-3.0-fast-generate-001 takes no reference pictures — every scene names none" in shown
    a.model = "veo-3.1-fast-generate-preview"
    assert "refs: each scene names at most 3 reference pictures on veo-3.1-fast-generate-preview" in film.v_cuts(a)
    assert "refs: each scene names at most 13" in film.v_cuts(SimpleNamespace(**{**vars(a), "engine": "grok-video",
                                                                                  "model": ""}))
    long_desk, long_pin = _film_house(tmp_path / "b", [(0.0, 15.0)])
    with pytest.raises(Refusal, match=r"cut 1 is 15.000 s; veo-3.0-fast-generate-001 on gemini-video renders at most 8 s"):
        film.v_cuts(SimpleNamespace(desk=str(long_desk), name="one", pin=long_pin, engine="gemini-video", model=""))
    assert film.check_params("cuts", {"engine": "gemini-video", "model": "grok-imagine-video"}).startswith("model is one of")
    scenes = {"scenes": [{"index": 1, "start": 0.0, "end": 7.0, "duration": 8, "prompt": "p", "refs": ["refs/a.png"]}]}
    cuts = {"segments": [{"start": 0.0, "end": 7.0}]}
    with pytest.raises(Refusal, match="1 refs; at most 0 on veo-3.0-fast-generate-001"):
        film.check_scenes(json.dumps(scenes), cuts, "", "gemini-video")
    scenes["scenes"][0]["duration"] = 7
    with pytest.raises(Refusal, match="duration is 7, not 8"):
        film.check_scenes(json.dumps(scenes), cuts, "veo-3.1-generate-preview", "gemini-video")


def test_the_film_task_names_its_engine_and_a_posted_job_holds_only_written_out_cards(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md §4.1 Option A ([params.engine] grok-video|gemini-video; start, wait, last-frame use {{engine}})"""
    from xlii.tasks.parse import TaskParseError, bind_task_args
    from xlii.tasks.store import load_stock_pipeline

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    pipe = load_stock_pipeline("film")
    eng = next(p for p in pipe.params if p.name == "engine")
    assert (eng.default, eng.enum) == ("grok-video", ["grok-video", "gemini-video"])
    # engine, then canon (productions P1), script and footage (P4) go last, so a positional run line binds as before
    assert [p.name for p in pipe.params[-6:]] == ["engine", "canon", "script", "footage", "captions", "subtitles"]
    assert next(p for p in pipe.params if p.name == "model").default == ""
    shoot = next(s for s in pipe.steps if s.id == "shoot")
    lines = {s.id: (s.body or s.wait.get("poll", "")) for s in shoot.each_steps}
    assert lines["start"].startswith("/play {{engine}} start ") and "image={{each.prev.frame.output}}" in lines["start"]
    assert lines["render"].startswith("/play {{engine}} status ") and lines["frame"].startswith("/play {{engine}} last-frame ")
    stitch = next(s for s in pipe.steps if s.id == "stitch")
    assert stitch.body.startswith("/play grok-video stitch ")                         # engine-neutral, kept
    cuts = next(s for s in pipe.steps if s.id == "cuts")
    assert "engine={{engine}} model={{model}}" in cuts.body
    root = tmp_path / "proj"
    (root / ".xlii").mkdir(parents=True)
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={s: Seat(name=s, agent_desk=True) for s in ("scribe", "iris")}))
    rec = R.post(pipe, bind_task_args(pipe.params, ["name=one", "length=30", "brief=x", "engine=gemini-video"]),
                 project_root=root, xli_dir=root / ".xlii", options={"yes": True})
    body = json.dumps(rec["run"]["steps"])
    assert "/play {{engine}}" not in body and "/play gemini-video start" in body and "/play gemini-video status" in body
    with pytest.raises(TaskParseError, match="must be one of grok-video, gemini-video"):
        bind_task_args(pipe.params, ["name=two", "length=30", "brief=x", "engine=pillow"])


def test_a_card_param_is_checked_card_by_card_when_the_task_loads(tmp_path):
    """source: invariant a /play line's card is known at load: a param card only from an enum, each card checked as written out"""
    from xlii.tasks.parse import TaskParseError, specialize_card_line
    from xlii.tasks.store import _read_pipeline_toml

    def load(enum: str, line: str):
        p = tmp_path / "t.toml"
        p.write_text(f'name = "t"\n[params.c]\ndefault = "grok-video"\n{enum}\n[[step]]\nslash = {json.dumps(line)}\n')
        return _read_pipeline_toml(p, "t")

    load('enum = ["grok-video", "gemini-video"]', "/play {{c}} last-frame folder=f clip=a.mp4 output=b.png")
    with pytest.raises(TaskParseError, match=r"pillow has no action last-frame .*\(as pillow\)"):
        load('enum = ["grok-video", "pillow"]', "/play {{c}} last-frame folder=f clip=a.mp4 output=b.png")
    with pytest.raises(TaskParseError, match="names a param with no enum"):
        load("", "/play {{c}} last-frame folder=f clip=a.mp4 output=b.png")
    with pytest.raises(TaskParseError, match="names the card a /play line plays"):
        specialize_card_line("/play {{c}} start x=1", {"c": "slopcannon"}, {"c": ["grok-video", "gemini-video"]})


def test_the_film_end_to_end_on_veo_with_a_cut_list_in_veos_range(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md G1 gate (offline: start priced → status running → done → stitch, engine=gemini-video)"""
    from xlii.instrument_run import parse_play_line
    from xlii.tasks.parse import bind_task_args
    from xlii.tasks.store import load_stock_pipeline

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    veo = FakeVeoApi()
    monkeypatch.setenv("XLII_GEMINI_BASE", veo.base)
    seats = fake_seats(tmp_path, monkeypatch)
    fake_ffmpeg(tmp_path / "bin", png_bytes("green"), monkeypatch)
    programs = Programs(monkeypatch)
    root = tmp_path / "proj"
    (root / ".xlii").mkdir(parents=True)
    folder = root / ".xlii" / "agents" / "iris" / "film" / "one"
    house = root / ".xlii" / "agents" / "house" / "film" / "one"
    monkeypatch.setenv("FAKE_FILM_DIR", str(folder))
    monkeypatch.setenv("FAKE_HOUSE_DIR", str(house))
    scenes = {"scenes": [
        {"index": n, "start": a, "end": b, "duration": 8, "prompt": f"scene {n}", "refs": ["refs/fox.png"]}
        for n, (a, b) in enumerate([(0.0, 7.0), (7.0, 14.0), (14.0, 22.0), (22.0, 30.0)], 1)]}
    (seats / "scribe.txt").write_text(json.dumps(scenes))
    pipe = load_stock_pipeline("film")
    args = bind_task_args(pipe.params, ["name=one", "length=30", "brief=a fox walks into a bar",
                                        "engine=gemini-video", "model=veo-3.1-fast-generate-preview"])
    rec = R.post(pipe, args, project_root=root, xli_dir=root / ".xlii", options={"yes": True})
    t = [time.time()]

    def step(advance: float = 0.0) -> dict:
        t[0] += advance
        (out,) = R.run_due(now=t[0])
        return out

    def approve() -> dict:
        R.approve(rec["id"])
        return step()

    try:
        out = step()
        (cuts_argv,) = programs.cuts
        assert cuts_argv[cuts_argv.index("--engine") + 1] == "gemini-video"
        segs = json.loads((house / "cuts.json").read_text())["segments"]
        assert [round(s["end"] - s["start"], 3) for s in segs] == [7.0, 7.0, 8.0, 8.0]          # Veo's range
        assert out["ask"]["step"] == "cuts-ok", out.get("error")
        assert "32 s rendered on veo-3.1-fast-generate-preview ≈ $4.80" in out["ask"]["show"]
        out = approve()
        assert out["ask"]["step"] == "scenes-ok", out.get("error")
        assert "at most 3 reference pictures" in seat_asks(seats, "scribe")[0]
        assert json.loads((house / "scenes.json").read_text())["engine"] == "gemini-video"
        out = approve()
        rids = []
        for n in range(1, 5):
            ask = out["ask"]
            assert ask["step"] == f"shoot.{n}.start" and ask["plan"] is True, out.get("error")
            card, ((_a, params),) = parse_play_line(ask["command"][len("/play "):])
            assert card == "gemini-video" and params["duration"] == "8" and params["refs"] == "refs/fox.png"
            assert params["image"] == ("" if n == 1 else f"refs/scene-{n - 1}-{rids[-1]}.png")
            assert "render ≈ $1.20 for 8 s" in ask["preview"]
            out = approve()
            assert out["reason"] == R.POLL, out.get("error")
            rid = f"op-{n}"
            rids.append(rid)
            veo.ready.add(rid)
            out = step(61)
            assert out["ask"]["step"] == f"shoot.{n}.take", out.get("error")
            assert f"done renders/{rid}.mp4 (8 s)" in out["ask"]["show"]
            out = approve()
        assert out["state"] == R.DONE, out.get("error")
        posts = veo.posts()
        assert len(posts) == 4 and all(p["parameters"]["durationSeconds"] == 8 for p in posts)
        assert "image" not in posts[0]["instances"][0] and all("image" in p["instances"][0] for p in posts[1:])
        assert all(len(p["instances"][0]["referenceImages"]) == 1 for p in posts)
        kept = {"clips": [f"renders/{r}.mp4" for r in rids]}
        assert json.loads((house / "takes.json").read_text()) == kept
        frames = [a for a in programs.played if a[4] == "last-frame"]
        assert [next(x for x in a if x.startswith("--at=")) for a in frames] == \
            ["--at=7.0", "--at=7.0", "--at=8.0", "--at=8.0"]                  # each scene's end (review M1)
        (st,) = programs.stitch
        assert st[3] == "xlii.instrument_scripts.grok_video" and "--audio=clips" in st      # stitched by grok-video
        assert R.plan_counts(out) == {"asked": 4, "approved": 4, "usd": 4.8}
        assert (folder / "film.mp4").is_file()
    finally:
        veo.close()


# --------------------------------------------------------------------------- #
#  the G1 review fold (2026-10-19): each probe as a regression
# --------------------------------------------------------------------------- #

def _mp4_of(n: int) -> bytes:
    import random

    return MP4 + random.Random(n).randbytes(n)


def test_h1_a_clip_google_sends_inline_is_kept_and_one_over_the_cap_is_final(veo, folder, monkeypatch):
    """source: live review 2026-10-19 probe_image (H1: a 1 MiB answer cap threw away a paid result) — status reads an inline clip, and refuses one over its cap by name, once"""
    import base64

    rid = _started(folder, veo)
    clip = _mp4_of(2_000_000)                                                  # ~2.7 MB of base64 JSON
    veo.done_extra[rid] = {"done": True, "response": {"generateVideoResponse": {"generatedSamples": [
        {"video": {"bytesBase64Encoded": base64.b64encode(clip).decode()}}]}}}
    code, out, err = _run(_status(folder, rid))
    assert (code, out) == (0, f"done renders/{rid}.mp4 (8 s)"), err
    assert (folder / "renders" / f"{rid}.mp4").read_bytes() == clip
    big = _started(folder, veo)
    veo.done_extra[big] = veo.done_extra[rid]
    monkeypatch.setattr(gvid, "STATUS_READ_MAX", 1 << 20)
    assert _run(_status(folder, big))[1].startswith(f"failed too_large — {big}; Google said \"Google's answer is over 1 MiB")
    n = len(veo.requests)
    assert _run(_status(folder, big))[1].startswith(f"failed too_large — {big} (recorded") and len(veo.requests) == n


def test_m1_the_frame_that_leads_the_next_scene_in_is_the_last_one_the_film_shows(folder, monkeypatch, tmp_path):
    """source: live review 2026-10-19 (M1: an 8 s Veo take cut to a 7 s scene led the next scene with a frame the film never shows) — last-frame at= the scene's length"""
    from xlii.instrument_scripts import grok_video as gv

    assert gv.ffmpeg_argv(Path("c.mp4"), Path("f.png"))[6:8] == ["-sseof", "-1"]      # no at=: the clip's end, as before
    assert gv.ffmpeg_argv(Path("c.mp4"), Path("f.png"), 7.0)[6:10] == ["-ss", "6.750", "-t", "0.250"]
    (folder / "renders").mkdir()
    (folder / "renders" / "op-1.mp4").write_bytes(MP4)
    seen = []

    def spy(argv, **kw):
        seen.append(list(argv))
        Path(argv[-1]).write_bytes(png_bytes("green"))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(gv.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(gv.subprocess, "run", spy)
    rel = ".xlii/agents/iris/film/one"
    code, out, err = _run(["last-frame", str(folder), "--desk", str(_desk(folder)), "--clip",
                           str(folder / "renders" / "op-1.mp4"), "--output", str(folder / "refs" / "s1.png"),
                           "--at=7.0"])
    assert code == 0, err
    assert seen[0][6:10] == ["-ss", "6.750", "-t", "0.250"] and out.endswith("taken at 7.000 s, where its scene ends")
    assert gvid.task_output("last-frame", out) == "refs/s1.png"
    for bad in ("0", "-2", "x", "4000"):
        assert "at is seconds into the clip" in gvid.check_params("last-frame", {"folder": rel, "at": bad})
    assert gv.DATA_PARAMS == gvid.DATA_PARAMS == {"last-frame": ("at",)}


def _desk_task(tmp_path: Path, text: str):
    from xlii import tasks as T

    xli = tmp_path / "desk" / ".xlii"
    (xli / "tasks").mkdir(parents=True, exist_ok=True)
    (xli / "tasks" / "d.toml").write_text(text)
    return T, xli


EDGE_TASK = '''name = "d"
[params.c]
default = "grok-video"
enum = ["grok-video", "gemini-video"]
[[step]]
id = "a"
slash = "/play {{c}} start folder=.xlii/agents/iris/film/x prompt=hi duration=8"
[[step]]
id = "b"
slash = "/play {{c}} last-frame folder=.xlii/agents/iris/film/x clip=.xlii/agents/iris/film/x/renders/a.mp4 output=.xlii/agents/iris/film/x/refs/a.png"
[[edge]]
from = "a"
when = { branch = "no" }
to = "b"
'''


def test_m2_a_paid_card_param_line_keeps_its_no_edge_after_the_task_loaded(tmp_path):
    """source: live review 2026-10-19 probe_edge (M2: after load the plan read /play {{c}} start as free and refused its no edge)"""
    from xlii.job_runs import _unsupported_steps
    from xlii.tasks.parse import step_index_maps

    T, xli = _desk_task(tmp_path, EDGE_TASK)
    p = T.load_pipeline(xli, "d")
    assert step_index_maps(p)[1] == ["a", "b"]
    assert T.enumerate_paths(p) and any("/play {{c}} start" in line for line in T.render_plan(p))
    assert _unsupported_steps(p) == []


def test_l1_a_run_that_was_not_posted_holds_a_card_param_to_its_enum(tmp_path):
    """source: live review 2026-10-19 probe_nondurable (L1: the session engine filled {{c}} with any value)"""
    from xlii.tasks.engine import _play_fill_refusal

    choices = {"c": ["grok-video", "gemini-video"]}
    tmpl = "/play {{c}} last-frame folder=f clip=a.mp4 output=b.png"
    assert _play_fill_refusal(tmpl, tmpl.replace("{{c}}", "gemini-video"), choices) == ""
    assert "filled as 'slopcannon', not one of its enum" in _play_fill_refusal(
        tmpl, tmpl.replace("{{c}}", "slopcannon"), choices)
    assert "changed the /play line's card or steps" in _play_fill_refusal(
        tmpl, "/play gemini-video status folder=f request=x", choices)
    assert "not one of its enum" in _play_fill_refusal(tmpl, tmpl.replace("{{c}}", "grok-video"), {})


def test_l2_an_enum_value_that_is_not_a_card_id_is_refused_at_load(tmp_path):
    """source: live review 2026-10-19 probe_kernel inject2 (L2: an enum value with spaces wrote a whole line behind /play {{c}})"""
    T, xli = _desk_task(tmp_path, '''name = "d"
[params.c]
default = "grok-video"
enum = ["gemini-video status folder=x request=b", "grok-video"]
[[step]]
slash = "/play {{c}}"
''')
    with pytest.raises(T.TaskParseError, match="in its enum is not a card id"):
        T.load_pipeline(xli, "d")


def test_l3_a_run_with_no_args_takes_the_card_params_default_and_a_bad_value_is_a_job_refusal(tmp_path, monkeypatch):
    """source: live review 2026-10-19 probe_kernel (L3: the panes' spawn made a run with no args and raised; post raised a raw parse error)"""
    T, xli = _desk_task(tmp_path, EDGE_TASK)
    p = T.load_pipeline(xli, "d")
    run = T.new_run(p, carry0="")
    assert run.steps[0]["body"].startswith("/play grok-video start ")
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    with pytest.raises(R.JobRunError, match="names the card a /play line plays"):
        R.post(p, {"c": "evil"}, project_root=tmp_path / "desk", xli_dir=xli)
    no_default = T.load_pipeline(xli, "d")
    no_default.params[0].default = ""
    with pytest.raises(T.TaskError):
        T.new_run(no_default, carry0="")
    import inspect

    from xlii.repl_cmds import tasks as tasks_cmd

    assert "except T.TaskError" in inspect.getsource(tasks_cmd.spawn_saved_task)


def test_l4_a_clip_link_that_left_the_api_origin_never_gets_the_key_again(veo, monkeypatch):
    """source: live review 2026-10-19 probe_fetch (L4: origin → cdn → origin sent the key on the third hop)"""
    hops: list = []

    def pinned(url, ip, fh, budget):
        hops.append((url, ip))
        veo.clip_redirect = ""                       # the origin answers the clip on the way back
        return 302, f"{veo.base}/v1beta/files/again:download", 0

    monkeypatch.setattr(gvid, "public_ip", lambda host, port: "8.8.8.8")
    monkeypatch.setattr(gvid, "_fetch_pinned", pinned)
    veo.clip_redirect = "https://cdn.example/x.mp4"
    buf = io.BytesIO()
    assert gvid.fetch_clip(f"{veo.base}/v1beta/files/a:download", KEY, buf) == len(MP4) and buf.getvalue() == MP4
    assert hops == [("https://cdn.example/x.mp4", "8.8.8.8")]
    gets = [(r[1], "x-goog-api-key" in r[2]) for r in veo.requests]
    assert gets == [("/v1beta/files/a:download", True), ("/v1beta/files/again:download", False)]


def test_l5_a_public_host_is_globally_routable_and_the_checked_address_is_the_one_connected(monkeypatch):
    """source: live review 2026-10-19 (L5: CGNAT 100.64/10 passed the private check; a second lookup could rebind)"""
    def resolve(addr):
        return lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, port))]

    monkeypatch.setattr(gvid.socket, "getaddrinfo", resolve("100.64.0.7"))
    assert gvid.public_ip("cdn.example", 443) == "" and "not a public host" in gvid.clip_url_refusal("https://cdn.example/x")
    monkeypatch.setattr(gvid.socket, "getaddrinfo", resolve("203.0.113.9"))
    assert gvid.public_ip("cdn.example", 443) == ""                                   # TEST-NET: not global either
    monkeypatch.setattr(gvid.socket, "getaddrinfo", resolve("8.8.8.8"))
    assert gvid.public_ip("cdn.example", 443) == "8.8.8.8"
    seen = []

    def connect(addr, timeout=None, *a):
        seen.append(addr)
        raise OSError("no network in tests")

    monkeypatch.setattr(gvid.socket, "create_connection", connect)
    with pytest.raises(OSError):
        gvid._fetch_pinned("https://cdn.example/x.mp4", "8.8.8.8", io.BytesIO(), 10)
    assert seen == [("8.8.8.8", 443)]


def test_l6_a_model_off_its_engine_is_refused_when_the_film_is_posted(tmp_path, monkeypatch):
    """source: live review 2026-10-19 (L6: film's model lost its enum — a bad model failed at step 1, after posting)"""
    from xlii.roster import Roster, Seat, save_roster
    from xlii.tasks.parse import bind_task_args
    from xlii.tasks.store import load_stock_pipeline

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    save_roster(Roster(seats={s: Seat(name=s, agent_desk=True) for s in ("scribe", "iris")}))
    root = tmp_path / "proj"
    (root / ".xlii").mkdir(parents=True)
    pipe = load_stock_pipeline("film")

    def post(*extra: str) -> dict:
        args = bind_task_args(pipe.params, ["name=one", "length=30", "brief=x", *extra])
        return R.post(pipe, args, project_root=root, xli_dir=root / ".xlii", options={"yes": True})

    for extra, why in ((("engine=gemini-video", "model=grok-imagine-video"), "model is one of veo-"),
                       (("model=veo-3.0-fast-generate-001",), "model is one of grok-imagine-video"),
                       (("engine=gemini-video", "model=veo-9"), "model is one of veo-")):
        with pytest.raises(R.JobRunError, match=f"step cuts: cutlist cuts: {why}"):
            post(*extra)
    assert post("engine=gemini-video", "model=veo-2.0-generate-001")["state"] == R.QUEUED


@pytest.mark.parametrize("enum, line, why", [
    ('["grok-video", "gemini-image"]', "/play {{c}} generate prompt=hi output=a.png", "grok-video has no action generate"),
    ('["grok-video", "nope-card"]', "/play {{c}} status folder=f request=a", r"nope-card is not an instrument card here \(as nope-card\)"),
    ('["grok-video", "gig"]', "/play {{c}} status folder=f request=a", "in its enum is not a card id"),
    ('["grok-video", "gemini-image generate prompt=x output=y.png ;"]', "/play {{c}} status folder=f request=a",
     "in its enum is not a card id"),
    ('["grok-video"]', "/play {{ c }} status folder=f request=a", "not an instrument name"),
    ('[]', "/play {{c}} status folder=f request=a", "names a param with no enum"),
    ('["start", "status"]', "/play grok-video {{c}} folder=f request=a", "the action is written out"),
])
def test_review_probe_card_params_that_do_not_load(tmp_path, enum, line, why):
    """source: live review 2026-10-19 probe_kernel (each card param shape the reviewer tried: refused at load, by name)"""
    import json as _json

    d = (_json.loads(enum) or [""])[0]
    T, xli = _desk_task(tmp_path, f'name = "d"\n[params.c]\ndefault = "{d}"\nenum = {enum}\n[[step]]\nslash = {_json.dumps(line)}\n')
    with pytest.raises(T.TaskParseError, match=why):
        T.load_pipeline(xli, "d")
