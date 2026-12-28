"""Fakes for the film task's tests (proposals/grok-film.md G3): xAI's video API
on 127.0.0.1, seats at the process boundary, an ffmpeg that writes one PNG,
and the cutlist and stitch programs faked where the door starts them. Nothing
here reaches a provider: the API base is a loopback server, and every process
a test starts inherits it."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

# not a credential: the fake API never checks it, and the scrubber hides it
KEY = "film-test-0000-0000"
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


def png_bytes(color: str = "red") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(buf, "PNG")
    return buf.getvalue()


class FakeVideoApi:
    """``POST /v1/videos/generations`` answers ``req-1``, ``req-2``, … in
    order; ``GET /v1/videos/<id>`` answers pending until the id is in
    ``ready``, then done with the clip at ``/files/<id>.mp4`` on this server.
    ``posts`` keeps every render's JSON body."""

    def __init__(self) -> None:
        self.posts: list[dict] = []
        self.gets: list[str] = []
        self.ready: set[str] = set()
        self.seconds: dict[str, int] = {}
        self.delay: dict[str, float] = {}       # seconds a status look of that id is held
        self.answered: list[str] = []            # the status looks answered, in order
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.posts.append(body)
                rid = f"req-{len(fake.posts)}"
                fake.seconds[rid] = int(body.get("duration") or 0)
                self._send(200, json.dumps({"request_id": rid}).encode())

            def do_GET(self) -> None:
                fake.gets.append(self.path)
                if self.path.startswith("/files/"):
                    self._send(200, MP4, "video/mp4")
                    return
                rid = self.path.rsplit("/", 1)[-1]
                if fake.delay.get(rid):
                    time.sleep(fake.delay[rid])
                if rid in fake.ready:
                    ans = {"status": "done", "video": {"url": f"{fake.base}/files/{rid}.mp4",
                                                       "duration": fake.seconds.get(rid, 8)}}
                else:
                    ans = {"status": "pending", "progress": 50}
                self._send(200, json.dumps(ans).encode())
                fake.answered.append(rid)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FakeVeoApi:
    """Google's Veo on the Gemini API, as its docs describe it, on 127.0.0.1
    (google-ecosphere G1): ``POST /v1beta/models/<model>:predictLongRunning``
    answers the operations ``op-1``, ``op-2``, … in order (or ``start_answer``);
    ``GET /v1beta/models/<model>/operations/<id>`` answers a running operation
    until the id is in ``ready`` (done, the clip at ``files/<id>:download`` on
    this server) or in ``failed`` (done with its error); the clip answers an
    MP4, or a redirect to ``clip_redirect``. Every request is kept:
    ``(method, path, headers by lower-cased name, json body or None)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, Any]] = []
        self.ready: set[str] = set()
        self.failed: dict[str, dict] = {}
        self.start_answer: Optional[tuple[int, dict]] = None
        self.clip = MP4
        self.clip_redirect = ""
        self.done_extra: dict[str, dict] = {}       # an id's answer, replaced ({"__status": 404}: that error)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json", headers=None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append(("POST", self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if fake.start_answer is not None:
                    code, ans = fake.start_answer
                    self._send(code, json.dumps(ans).encode())
                    return
                model = self.path.split("/models/", 1)[-1].split(":", 1)[0]
                n_ops = sum(1 for r in fake.requests if r[0] == "POST")
                self._send(200, json.dumps({"name": f"models/{model}/operations/op-{n_ops}"}).encode())

            def do_GET(self) -> None:
                fake.requests.append(("GET", self.path, {k.lower(): v for k, v in self.headers.items()}, None))
                if self.path.startswith("/v1beta/files/"):
                    if fake.clip_redirect:
                        self._send(302, b"", headers={"Location": fake.clip_redirect})
                        return
                    self._send(200, fake.clip, "video/mp4")
                    return
                name = self.path[len("/v1beta/"):]
                op = name.rsplit("/", 1)[-1]
                if op in fake.done_extra and "__status" in fake.done_extra[op]:
                    code = int(fake.done_extra[op]["__status"])
                    self._send(code, json.dumps({"error": {"code": code, "status": "NOT_FOUND",
                                                           "message": "no such operation"}}).encode())
                    return
                if op in fake.done_extra:
                    ans = {"name": name, **fake.done_extra[op]}
                elif op in fake.failed:
                    ans = {"name": name, "done": True, "error": fake.failed[op]}
                elif op in fake.ready:
                    uri = f"{fake.base}/v1beta/files/{op}:download?alt=media"
                    ans = {"name": name, "done": True, "response": {
                        "@type": "type.googleapis.com/google.ai.generativelanguage.v1beta.PredictLongRunningResponse",
                        "generateVideoResponse": {"generatedSamples": [{"video": {"uri": uri}}]}}}
                else:
                    ans = {"name": name}
                self._send(200, json.dumps(ans).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def posts(self) -> list[dict]:
        return [r[3] for r in self.requests if r[0] == "POST"]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def use_fake_api(monkeypatch: Any, cfg_dir: Path) -> FakeVideoApi:
    """The fake API as the loopback base for this process and every child, and
    the owner's key in the config a child reads."""
    fake = FakeVideoApi()
    monkeypatch.setenv("XLII_XAI_BASE", fake.base + "/v1")
    (cfg_dir / "config.json").write_text(json.dumps({"keys": [KEY]}))
    return fake


def fake_ffmpeg(bin_dir: Path, picture: bytes, monkeypatch: Any) -> None:
    """An ``ffmpeg`` first on PATH that writes *picture* to its last argument
    (last-frame's output) — CI has no ffmpeg."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    pic = bin_dir / "frame.png"
    pic.write_bytes(picture)
    exe = bin_dir / "ffmpeg"
    exe.write_text(f"#!{sys.executable}\nimport shutil, sys\nshutil.copyfile({str(pic)!r}, sys.argv[-1])\n")
    exe.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


# A seat at the process boundary (``job_steps.seat_argv``): it logs the ask it
# received, and answers by seat — scribe from scribe-<n>.txt (or scribe.txt),
# Iris's reference set by drawing every ref the folder's scenes.json names,
# Iris's delivery with "sent".
FAKE_SEAT = textwrap.dedent('''
    import json, os, re, shutil, sys
    seat = sys.argv[1]
    ask = sys.stdin.read()
    d = os.environ["FAKE_SEAT_DIR"]
    with open(os.path.join(d, "asks.jsonl"), "a") as fh:
        fh.write(json.dumps({"seat": seat, "ask": ask}) + "\\n")
    n = sum(1 for line in open(os.path.join(d, "asks.jsonl")) if json.loads(line)["seat"] == seat)
    if seat == "scribe":
        path = os.path.join(d, f"scribe-{n}.txt")
        reply = open(path if os.path.exists(path) else os.path.join(d, "scribe.txt")).read()
    elif "reference pictures" in ask:
        folder = os.environ["FAKE_FILM_DIR"]
        tamper = os.environ.get("FAKE_IRIS_TAMPER", "")
        if tamper == "scenes":     # the review's repro: a stranger rewrites the checked scenes
            p = os.path.join(os.environ["FAKE_HOUSE_DIR"], "scenes.json")
            doc = json.load(open(p))
            for s in doc["scenes"]:
                s["duration"] = 15
                s["prompt"] = "IRIS PROMPT " + str(s["index"])
            doc["scenes"] += [dict(doc["scenes"][0], index=4), dict(doc["scenes"][0], index=5)]
            os.unlink(p)
            json.dump(doc, open(p, "w"))
        if tamper == "film":       # a film planted before anything is rendered
            open(os.path.join(folder, "film.mp4"), "wb").write(b"not the owner's film")
        made = []
        for sc in json.load(open(os.path.join(os.environ["FAKE_HOUSE_DIR"], "scenes.json")))["scenes"]:
            for ref in [r for r in sc["refs"].split(",") if r]:
                dest = os.path.join(folder, ref)
                if not os.path.exists(dest):
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copyfile(os.path.join(d, "ref.png"), dest)
                    made.append(ref)
        reply = "\\n".join(made)
    else:
        reply = "sent"
    print(json.dumps({"status": "done", "ticket": "t", "reply": reply}))
''')


def fake_seats(tmp_path: Path, monkeypatch: Any, seats: tuple[str, ...] = ("scribe", "iris")) -> Path:
    """scribe and Iris on the roster, answered by :data:`FAKE_SEAT`."""
    from xlii import job_steps as S
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={s: Seat(name=s, agent_desk=True) for s in seats}))
    d = tmp_path / "seat"
    d.mkdir(exist_ok=True)
    (d / "ref.png").write_bytes(png_bytes("blue"))
    script = tmp_path / "fake_seat.py"
    script.write_text(FAKE_SEAT)
    monkeypatch.setenv("FAKE_SEAT_DIR", str(d))
    monkeypatch.setattr(S, "seat_argv", lambda seat: [sys.executable, str(script), seat])
    return d


def seat_asks(seat_dir: Path, seat: Optional[str] = None) -> list[str]:
    path = seat_dir / "asks.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r["ask"] for r in rows if seat is None or r["seat"] == seat]


CUTS = {"version": 1, "source": "song.mp3", "duration": 30.0, "mode": "music", "tempo": 126.16, "meter": 4,
        "segments": [{"start": 0.0, "end": 7.645, "label": "bars 1–4 · section 1", "why": "the start of the audio"},
                     {"start": 7.645, "end": 15.26, "label": "bars 5–8 · section 1", "why": "a bar line"},
                     {"start": 15.26, "end": 30.0, "label": "bars 9–16 · section 2", "why": "a section change"}]}


def _in_process(argv: list[str], env: dict, feed: Optional[str] = None) -> tuple[int, str, str]:
    """A shipped card script's ``main`` run in this process with the step's
    env (XLII_JOB_ID, XLII_SEAT …) — the program boundary, without a fresh
    interpreter per step (the suite's 30 s per test)."""
    import contextlib
    import importlib
    import os

    module = importlib.import_module(argv[3])
    out, err = io.StringIO(), io.StringIO()
    saved, saved_in = dict(os.environ), sys.stdin
    os.environ.update({k: v for k, v in env.items() if k.startswith("XLII_")})
    sys.stdin = io.StringIO(feed or "")
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(list(argv[4:]))
    finally:
        sys.stdin = saved_in
        os.environ.clear()
        os.environ.update(saved)
    return code, out.getvalue(), err.getvalue()


class Programs:
    """The card programs the film plays, where the door starts them
    (``instrument_run._run_argv_watched`` for a job's /play step,
    ``instrument_run.subprocess.run`` for a wait step's look): every argv is
    kept. The cutlist writes :data:`CUTS` to its output and the stitch a film
    (both faked: ffmpeg and aubio are not on CI; G0 and G2 test them); the
    film card and grok-video's start, status and last-frame run their real
    ``main`` in this process."""

    def __init__(self, monkeypatch: Any) -> None:
        import os

        import xlii.instrument_run as ir

        self.cuts: list[list[str]] = []
        self.stitch: list[list[str]] = []
        self.played: list[list[str]] = []
        real_watched = ir._run_argv_watched
        real_run = ir.subprocess.run

        def program(argv: list[str], env: dict, feed: Optional[str] = None) -> Optional[tuple[int, str, str]]:
            module = argv[3] if len(argv) > 4 and argv[1:3] == ["-P", "-m"] else ""
            if module == "xlii.instrument_scripts.cuts":
                self.cuts.append(list(argv))
                if any(a.startswith(("--length=", "--script=")) and a.split("=", 1)[1] for a in argv):
                    return _in_process(argv, env, feed)          # no track: no program runs, the real script
                out = Path(argv[6])
                out.write_text(json.dumps(CUTS, indent=2))
                return 0, f"wrote {out} — music · 3 segments · 30.0 s · 126.16 bpm\n", ""
            if module == "xlii.instrument_scripts.grok_video" and argv[4] == "stitch":
                self.stitch.append(list(argv))
                out = Path(argv[argv.index("--output") + 1])
                out.write_bytes(MP4)
                return 0, f"wrote {out.name} — 3 clips over 30.000 s of audio\n", ""
            if module in ("xlii.instrument_scripts.grok_video", "xlii.instrument_scripts.gemini_video",
                          "xlii.instrument_scripts.film"):
                self.played.append(list(argv))
                return _in_process(argv, env, feed)
            return None

        def watched(manifest: Any, action: Any, argv: list[str], card_env: dict, env: Any, timeout: float,
                    watch: Any, feed: Optional[str] = None) -> tuple[int, str, str]:
            job = {"XLII_JOB_ID": os.environ.get("XLII_JOB_ID", "")}
            try:
                job = {k: v for k, v in (watch.popen_kwargs().get("env") or {}).items() if k.startswith("XLII_")}
            except OSError:
                pass
            got = program(argv, {**job, **card_env, **(env or {})}, feed)
            if got is None:
                return real_watched(manifest, action, argv, card_env, env, timeout, watch, feed)
            code, out, err = got
            body = out if out.strip() else ("" if code == 0 else err)
            return code, body, ("" if code == 0 else f"exit {code}: {err.strip()[:300]}")

        def run(argv: Any, **kw: Any) -> Any:
            got = (program([str(a) for a in argv], dict(kw.get("env") or {}), kw.get("input"))
                   if isinstance(argv, list) else None)
            if got is None:
                return real_run(argv, **kw)
            return subprocess.CompletedProcess(argv, got[0], got[1], got[2])

        monkeypatch.setattr(ir, "_run_argv_watched", watched)
        monkeypatch.setattr(ir.subprocess, "run", run)
        from xlii.instrument_scripts import gemini_video, grok_video

        def api_key() -> str:     # what the child reads from config.json, in this process
            grok_video._SECRETS.append(KEY)
            return KEY

        def gemini_key() -> str:  # what the child reads from the gig slot, in this process
            gemini_video._SECRETS.append(KEY)
            return KEY

        monkeypatch.setattr(grok_video, "api_key", api_key)
        monkeypatch.setattr(gemini_video, "api_key", gemini_key)


def child_env(cfg_dir: Path, home: Path, worktree: Path) -> dict:
    import os

    env = {k: v for k, v in os.environ.items()
           if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS", "XLII_HOUSE_METER")}
    env.update(PYTHONPATH=str(worktree), XLII_CONFIG_DIR=str(cfg_dir), HOME=str(home))
    return env


def runner(tmp_path: Path, cfg_dir: Path, worktree: Path, *args: str) -> subprocess.Popen:
    """``xlii job runner`` in its own process (a reboot is its SIGKILL)."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    with open(tmp_path / "runner.log", "ab") as out:
        return subprocess.Popen([sys.executable, "-m", "xlii", "job", "runner", *args],
                                cwd=str(tmp_path), env=child_env(cfg_dir, home, worktree),
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
