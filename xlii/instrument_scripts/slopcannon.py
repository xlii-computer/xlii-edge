"""SLOPCANNON verbs — the ``slopcannon`` stock card (xlii/stock_plugins/slopcannon.md).

``python -m xlii.instrument_scripts.slopcannon <verb> …``. SLOPCANNON
(https://slop.cc) is a hosted music-video harness: the agent directs, the
service generates, keeps the takes and assembles the film. It publishes its
own agent skill and a shell driver for it (``scripts/slopcannon-agent.mjs``,
Node 22, no npm dependencies); this card does not reimplement either.

- ``install`` fetches that skill bundle from the site's well-known index into
  the global skills folder, every path checked and every byte capped, with a
  ``.source.json`` naming each file's SHA-256 so an upstream change is seen;
- every other verb runs their driver with fixed verbs and typed flags, in a
  production folder on the desk (their ledger lives there), with an
  environment that carries only what it needs — the account token comes from
  xlii's vault as ``SLOPCANNON_AGENT_TOKEN``, never a flag. The driver takes
  its server from the folder's ledger and production file, so before any call
  both are held to https://api.slop.cc (the token goes nowhere else), the
  production file may not carry a gate's answer (``rightsAccepted``,
  ``approve``: those ride only the owner's approved line), and every path in
  it stays inside the folder; the driver's bytes must match the digest
  recorded at install;
- ``run`` (the whole managed drive: upload, quote, first scene, the rest,
  assembly) can take many minutes, longer than an instrument verb may hold
  the door, so it starts detached (it outlives xlii, like a player) and
  ``last`` reports where it got to — still running, stopped at a human gate
  with what it needs, finished, or failed.

The service's gates stay theirs and the owner's: ``run`` stops with exit 2 at
rights, approval, budget and first-scene review, and the flags that pass a
gate (``rights_accepted``, ``approve`` + ``max_credits``, ``review_first``)
are on the card's ``/play`` line the owner approves.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play, whole

SITE = "https://slop.cc"
API_ORIGIN = "https://api.slop.cc"
SKILL = "slopcannon-music-video"
INDEX_URL = f"{SITE}/.well-known/skills/index.json"
SKILL_BASE = f"{SITE}/.well-known/skills/{SKILL}"
DRIVER = "scripts/slopcannon-agent.mjs"
MAX_FILES = 60
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 6 * 1024 * 1024
FETCH_TIMEOUT = 5
INSTALL_BUDGET = 24.0                    # the whole fetch, inside the door's 30 s
SHORT_TIMEOUT = 25                       # inside the door's 30 s
NODE_MAJOR = 22
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_RIGHTS = re.compile(r"^rights-[0-9]{4}-[0-9]{2}-[0-9]{2}-v[0-9]+$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ", "SLOPCANNON_AGENT_TOKEN",
             "SLOPCANNON_FFMPEG_PATH", "SLOPCANNON_FFPROBE_PATH")
RUN_STATE = ".xlii-run.json"
LEDGER = "slopcannon-agent.json"
# production.json keys that name a file; each must stay inside the folder
_PATH_KEYS = ("song", "transcript", "bible", "workDir")
# a gate's answer the driver would take from the file when the flag is absent
_GATE_KEYS = ("rightsAccepted", "approve")


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def skill_dir() -> Path:
    from xlii.skills import global_skills_dir

    return global_skills_dir() / SKILL


# --------------------------------------------------------------------------- #
#  install: the skill bundle from the site's well-known index
# --------------------------------------------------------------------------- #

class _SameSite(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.hostname != "slop.cc" or u.port not in (None, 443):
            raise Refusal(f"{SITE} redirected off https://slop.cc to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, cap: int) -> bytes:
    opener = urllib.request.build_opener(_SameSite())
    req = urllib.request.Request(url, headers={"User-Agent": _client_id()})
    try:
        with opener.open(req, timeout=FETCH_TIMEOUT) as resp:
            body = resp.read(cap + 1)
    except Refusal:
        raise
    except urllib.error.HTTPError as e:
        raise Refusal(f"{url} answered {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise Refusal(f"cannot reach {SITE}: {getattr(e, 'reason', e)}") from None
    if len(body) > cap:
        raise Refusal(f"{url} is over {cap // 1024} KB; refused")
    return body


def _client_id() -> str:
    try:
        from xlii import __version__
    except Exception:  # noqa: BLE001
        __version__ = "unknown"
    return f"xlii/{__version__}"


def bundle_files(index: dict[str, Any]) -> list[str]:
    """The skill's files as the index lists them, plus SKILL.md; every path
    relative, plain, and inside the skill folder."""
    skills = index.get("skills") if isinstance(index, dict) else None
    entry = next((s for s in skills if isinstance(s, dict) and s.get("name") == SKILL), None) \
        if isinstance(skills, list) else None
    if entry is None:
        raise Refusal(f"{INDEX_URL} lists no skill named {SKILL}")
    listed = entry.get("files") or []
    if not isinstance(listed, list) or not all(isinstance(f, str) for f in listed):
        raise Refusal(f"{INDEX_URL} lists {SKILL}'s files as something other than a list of paths")
    files = ["SKILL.md", *listed]
    out: list[str] = []
    for f in files:
        if not _SAFE_PATH.match(f) or any(part in ("", ".", "..") for part in f.split("/")):
            raise Refusal(f"the index names a file this card will not write: {f!r}")
        if f not in out:
            out.append(f)
    if len(out) > MAX_FILES:
        raise Refusal(f"the index lists {len(out)} files, over {MAX_FILES}; refused")
    if DRIVER not in out:
        raise Refusal(f"the index does not list the driver {DRIVER}")
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def install(args: argparse.Namespace) -> str:
    deadline = time.monotonic() + INSTALL_BUDGET
    try:
        index = json.loads(_get(INDEX_URL, 256 * 1024) or b"{}")
    except ValueError:
        raise Refusal(f"{INDEX_URL} is not JSON") from None
    files = bundle_files(index)
    blobs: dict[str, bytes] = {}
    total = 0
    for f in files:
        if time.monotonic() > deadline:
            raise Refusal(f"fetching the skill took over {INSTALL_BUDGET:g} s; nothing was written, try again")
        blobs[f] = _get(f"{SKILL_BASE}/{f}", MAX_FILE_BYTES)
        total += len(blobs[f])
        if total > MAX_TOTAL_BYTES:
            raise Refusal(f"the bundle is over {MAX_TOTAL_BYTES // (1024 * 1024)} MB; refused")
    dest = skill_dir()
    before: dict[str, str] = {}
    if dest.exists():
        if args.update != "yes":
            raise Refusal(f"{SKILL} is already installed at {dest}; update=yes fetches it again")
        try:
            before = json.loads((dest / ".source.json").read_text()).get("files", {})
        except (OSError, ValueError):
            before = {}
    dest.parent.mkdir(parents=True, exist_ok=True)
    # staged beside the skills folder, not in it: the skills loader reads every folder there
    staging = dest.parent.parent / f".{SKILL}.part-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        for f, data in blobs.items():
            p = staging / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        record = {"source": SKILL_BASE, "index": INDEX_URL, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "files": {f: _sha(d) for f, d in blobs.items()}}
        (staging / ".source.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        if dest.exists():
            old = dest.parent.parent / f".{SKILL}.old-{os.getpid()}"
            dest.rename(old)
            staging.rename(dest)
            shutil.rmtree(old, ignore_errors=True)
        else:
            staging.rename(dest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    changed = sorted(f for f, h in record["files"].items() if before and before.get(f) != h)
    gone = sorted(set(before) - set(record["files"]))
    note = ""
    if before:
        note = f"; changed since the last fetch: {', '.join(changed) or 'nothing'}" + (f"; gone: {', '.join(gone)}" if gone else "")
    return (f"installed {SKILL} ({len(blobs)} files, {total // 1024} KB) into {dest}; "
            f"SKILL.md sha256 {record['files']['SKILL.md'][:16]}…{note}")


# --------------------------------------------------------------------------- #
#  the driver
# --------------------------------------------------------------------------- #

def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        raise Refusal(f"node is not on PATH; SLOPCANNON's driver needs Node.js {NODE_MAJOR} or newer")
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        major = int(out.lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refusal("cannot read node --version") from None
    if major < NODE_MAJOR:
        raise Refusal(f"node {out} is too old; SLOPCANNON's driver needs {NODE_MAJOR} or newer")
    return exe


def _driver() -> Path:
    """The installed driver, its bytes the ones install recorded."""
    d = skill_dir() / DRIVER
    if not d.is_file():
        raise Refusal(f"the SLOPCANNON skill is not installed ({d} missing): run the card's install first")
    try:
        want = json.loads((skill_dir() / ".source.json").read_text())["files"][DRIVER]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refusal("the SLOPCANNON skill has no install record: run the card's install (update=yes)") from None
    if _sha(d.read_bytes()) != want:
        raise Refusal(f"{d} changed since install; run install update=yes to fetch it again")
    return d


def _same_origin(url: Any) -> bool:
    u = urllib.parse.urlsplit(str(url or ""))
    return u.scheme == "https" and u.hostname == "api.slop.cc" and u.port in (None, 443) \
        and not u.username and not u.password


def check_ledger(workdir: Path) -> None:
    """The driver sends the token to the ledger's origin and endpoints: they
    must all be https://api.slop.cc."""
    path = workdir / LEDGER
    if not path.exists():
        return
    try:
        ledger = json.loads(path.read_text())
    except (OSError, ValueError):
        raise Refusal(f"{path.name} in {workdir} is not a ledger this card can read") from None
    if not isinstance(ledger, dict):
        raise Refusal(f"{path.name} in {workdir} is not a ledger this card can read")
    if "origin" in ledger and not _same_origin(ledger.get("origin")):
        raise Refusal(f"the ledger in {workdir} names another server ({ledger.get('origin')}); "
                      f"this card talks to {API_ORIGIN} only")
    endpoints = ledger.get("endpoints") or {}
    if not isinstance(endpoints, dict) or not all(_same_origin(v) for v in endpoints.values()):
        raise Refusal(f"the ledger in {workdir} records an endpoint off {API_ORIGIN}; refused")


def _inside(workdir: Path, raw: Any, what: str) -> None:
    if not isinstance(raw, str) or not raw:
        raise Refusal(f"production {what} must be a path inside the production folder")
    p = (workdir / raw).resolve()
    if p != workdir and workdir not in p.parents:
        raise Refusal(f"production {what} {raw!r} is outside the production folder; refused")


def check_production(production: Path, workdir: Path) -> None:
    """What the driver reads from the file: the server, a gate's answer, paths."""
    try:
        prod = json.loads(production.read_text())
    except (OSError, ValueError):
        raise Refusal(f"{production.name} is not JSON") from None
    if not isinstance(prod, dict):
        raise Refusal(f"{production.name} is not a production object")
    if "origin" in prod and not _same_origin(prod["origin"]):
        raise Refusal(f"{production.name} names another server ({prod['origin']}); this card talks to {API_ORIGIN} only")
    for key in _GATE_KEYS:
        if key in prod:
            raise Refusal(f"{production.name} carries {key}: a gate's answer rides only the /play line the owner "
                          "approves, never the file; remove it")
    for key in _PATH_KEYS:
        if key in prod:
            _inside(workdir, prod[key], key)
    refs = prod.get("references") or []
    if not isinstance(refs, list):
        raise Refusal(f"{production.name} references must be a list")
    for r in refs:
        if isinstance(r, dict) and "path" in r:
            _inside(workdir, r["path"], f"reference {r.get('name') or r.get('id') or ''}".strip())


def pin_origin(workdir: Path) -> None:
    """A folder with no ledger gets one pinned to the API before a signed-in
    verb runs (caps is keyless); an existing one is checked."""
    if not (workdir / LEDGER).exists():
        argv = [_node(), str(_driver()), "caps", "--origin", API_ORIGIN]
        env = {k: v for k, v in _child_env().items() if k != "SLOPCANNON_AGENT_TOKEN"}
        try:
            subprocess.run(argv, capture_output=True, text=True, cwd=str(workdir), env=env,
                           timeout=SHORT_TIMEOUT, check=False)
        except subprocess.TimeoutExpired:
            raise Refusal(f"reading {API_ORIGIN}'s capabilities took over {SHORT_TIMEOUT} s") from None
    check_ledger(workdir)


def _workdir(raw: str) -> Path:
    """The production folder: it must exist; the driver's ledger lives in it."""
    p = Path(os.path.expanduser(str(raw or ""))).resolve()
    if not p.is_dir():
        raise Refusal(f"no such production folder: {raw}")
    return p


def _child_env() -> dict[str, str]:
    """Only what the driver needs: never the desk's other provider keys."""
    return {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}


def _needs_token(verb: str) -> None:
    if verb not in ("caps", "rights", "status") and not os.environ.get("SLOPCANNON_AGENT_TOKEN"):
        raise Refusal("no SLOPCANNON token: the owner stores it once with `xlii auth set slopcannon SLOPCANNON_AGENT_TOKEN` "
                      "(created at https://slop.cc/account); it reaches the driver from the vault")


def _yes(v: Any) -> str:
    return "yes" if v is True else ("no" if v is False else "?")


def _signed(n: Any) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    return f"+{n}" if n > 0 else str(n)


def pretty(verb: str, obj: Any) -> Optional[str]:
    """The driver's answer for the verbs a person reads, as lines instead of
    JSON (the raw object stays in the ledger); None keeps the JSON."""
    if not isinstance(obj, dict) or obj.get("ok") is not True:
        return None
    if verb == "caps":
        return (f"{obj.get('origin') or API_ORIGIN}: {obj.get('status') or '?'} — quote {_yes(obj.get('quoteReady'))} · "
                f"submit {_yes(obj.get('submissionReady'))} · deliver {_yes(obj.get('contentReady'))} · "
                f"server assembly {_yes(obj.get('serverAssemblyReady'))} · scene audio on the server "
                f"{_yes(obj.get('serverSideSlicing'))}")
    if verb == "usage":
        entries = [e for e in obj.get("entries") or [] if isinstance(e, dict)]
        if not entries:
            return "Cannon Credit ledger: no entries yet"
        lines = [f"Cannon Credit ledger, newest first ({len(entries)}):"]
        for e in entries:
            when = str(e.get("createdAt") or e.get("postedAt") or "")[:10]
            avail, held = e.get("availableDeltaUnits"), e.get("reservedDeltaUnits")
            amounts = f"available {_signed(avail)}" + (f", held {_signed(held)}" if held not in (None, 0) else "")
            lines.append(f"  {when + ' ' if when else ''}{e.get('category') or '?'}"
                         f"{'/' + str(e['kind']) if e.get('kind') else ''}: {amounts}"
                         f"{' — ' + str(e['description']) if e.get('description') else ''}")
        if obj.get("nextCursor"):
            lines.append("  … older entries: usage with a higher limit")
        return "\n".join(lines)
    return None


def _summary(stdout: str, stderr: str, code: int, verb: str = "") -> str:
    """The driver's one JSON object, as a line a seat can read."""
    text = (stdout or "").strip() or (stderr or "").strip()
    try:
        obj = json.loads(text.splitlines()[-1] if text else "{}")
    except ValueError:
        obj = None
    if code == 2 and isinstance(obj, dict) and obj.get("needs"):
        return f"stopped at a human gate — needs: {json.dumps(obj.get('needs'))}; {json.dumps(obj)[:1500]}"
    if code != 0:
        raise Refusal(f"driver exit {code}: {text[:600] or '(no output)'}")
    shown = pretty(verb, obj)
    if shown is not None:
        return shown
    return json.dumps(obj)[:6000] if obj is not None else text[:6000]


def run_driver(verb: str, flags: list[str], workdir: Path, timeout: int = SHORT_TIMEOUT) -> str:
    _needs_token(verb)
    if verb == "caps":
        check_ledger(workdir)                  # caps carries --origin itself; a planted ledger is still refused
    else:
        pin_origin(workdir)
    argv = [_node(), str(_driver()), verb, *flags]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, cwd=str(workdir), env=_child_env(),
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise Refusal(f"the driver's {verb} took over {timeout} s; long work goes through run (detached) and last") from None
    return _summary(proc.stdout, proc.stderr, proc.returncode, verb)


def _id(name: str, value: str) -> str:
    if not _ID.match(str(value or "")):
        raise Refusal(f"{name} is a plain id (letters, digits, . _ : -), got {value!r}")
    return str(value)


def caps(args: argparse.Namespace) -> str:
    return run_driver("caps", ["--origin", API_ORIGIN], _workdir(args.workdir))


def rights(args: argparse.Namespace) -> str:
    return run_driver("rights", [], _workdir(args.workdir))


def status(args: argparse.Namespace) -> str:
    return run_driver("status", [], _workdir(args.workdir))


def usage(args: argparse.Namespace) -> str:
    return run_driver("usage", ["--limit", str(max(1, min(args.limit, 50)))], _workdir(args.workdir))


def workspace(args: argparse.Namespace) -> str:
    return run_driver("workspace", ["--project", _id("project", args.project)], _workdir(args.workdir))


# --------------------------------------------------------------------------- #
#  run (detached) and last
# --------------------------------------------------------------------------- #

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _proc_start(pid: int) -> Optional[str]:
    """The kernel's start time of *pid* (/proc/<pid>/stat field 22): with the
    pid it names one process, so a recycled pid is never taken for the run."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _ours(state: dict[str, Any]) -> bool:
    """Is the run *state* recorded still the very process it started?"""
    pid = int(state.get("pid") or 0)
    if not pid or not _alive(pid):
        return False
    recorded, now = state.get("proc_start"), _proc_start(pid)
    if recorded is None or now is None:
        return recorded is None and now is None   # no /proc on either side: the pid is all there is
    return recorded == now


def run_flags(args: argparse.Namespace, workdir: Path) -> list[str]:
    production = (workdir / args.production).resolve()
    if workdir not in production.parents or not production.is_file():
        raise Refusal(f"production must be a file inside the production folder, got {args.production!r}")
    check_production(production, workdir)
    flags = ["--production", str(production)]
    if args.rights_accepted != "none":
        if not _RIGHTS.match(args.rights_accepted):
            raise Refusal(f"rights_accepted is the platform's version (rights-YYYY-MM-DD-vN), got {args.rights_accepted!r}")
        flags += ["--rights-accepted", args.rights_accepted]
    if args.approve != "none":
        if args.approve != "all":
            raise Refusal(f"approve is none or all, got {args.approve!r}")
        if args.max_credits <= 0:
            raise Refusal("approve=all needs a whole-project max_credits ceiling above 0")
        flags += ["--approve", "all", "--max-credits", str(args.max_credits)]
    elif args.max_credits > 0:
        flags += ["--max-credits", str(args.max_credits)]
    if args.review_first != "none":
        if not _SHA.match(args.review_first):
            raise Refusal(f"review_first is the reviewed first take's sha256 (64 hex), got {args.review_first!r}")
        flags += ["--review-first", args.review_first]
    if args.assembly not in ("server", "local"):
        raise Refusal(f"assembly is server or local, got {args.assembly!r}")
    flags += ["--assembly", args.assembly, "--concurrency", str(max(1, min(args.concurrency, 16)))]
    return flags


def run(args: argparse.Namespace) -> str:
    workdir = _workdir(args.workdir)
    flags = run_flags(args, workdir)
    _needs_token("run")
    pin_origin(workdir)
    state_path = workdir / RUN_STATE
    if state_path.is_file():
        try:
            prev = json.loads(state_path.read_text())
        except ValueError:
            prev = {}
        if prev.get("pid") and _ours(prev):
            raise Refusal(f"a run is still going in {workdir} (pid {prev['pid']}, since {prev.get('started')}); last reads it")
    argv = [_node(), str(_driver()), "run", *flags]
    out, err = workdir / ".xlii-run.out", workdir / ".xlii-run.err"
    with out.open("wb") as fo, err.open("wb") as fe:
        proc = subprocess.Popen(argv, cwd=str(workdir), env=_child_env(), stdout=fo, stderr=fe,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    shown = [a if not a.startswith(str(workdir)) else os.path.relpath(a, workdir) for a in flags]
    state_path.write_text(json.dumps({"pid": proc.pid, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                      "proc_start": _proc_start(proc.pid), "flags": shown}) + "\n")
    return (f"started SLOPCANNON run in {workdir} (pid {proc.pid}, detached: it outlives this turn and xlii) "
            f"with {' '.join(shown)}; `last` says where it got to")


def last(args: argparse.Namespace) -> str:
    workdir = _workdir(args.workdir)
    state_path = workdir / RUN_STATE
    if not state_path.is_file():
        raise Refusal(f"no run has been started in {workdir}")
    st = json.loads(state_path.read_text())
    pid = int(st.get("pid") or 0)
    out = (workdir / ".xlii-run.out").read_text(errors="replace") if (workdir / ".xlii-run.out").is_file() else ""
    err = (workdir / ".xlii-run.err").read_text(errors="replace") if (workdir / ".xlii-run.err").is_file() else ""
    if _ours(st) and not out.strip():
        tail = " ".join(err.strip().splitlines()[-3:])[:400]
        return f"running (pid {pid}, since {st.get('started')}){': ' + tail if tail else ''}"
    text = out.strip() or err.strip()
    try:
        obj = json.loads(text.splitlines()[-1]) if text else {}
    except ValueError:
        obj = {}
    if isinstance(obj, dict) and obj.get("needs"):
        return f"stopped at a human gate (started {st.get('started')}) — needs: {json.dumps(obj.get('needs'))}; {json.dumps(obj)[:1500]}"
    if isinstance(obj, dict) and obj.get("ok") is False:
        return f"failed (started {st.get('started')}): {json.dumps(obj)[:1500]}"
    if obj:
        return f"finished (started {st.get('started')}): {json.dumps(obj)[:4000]}"
    return f"ended with no result (started {st.get('started')}); stderr: {err.strip()[-600:] or '(empty)'}"


def stop(args: argparse.Namespace) -> str:
    workdir = _workdir(args.workdir)
    state_path = workdir / RUN_STATE
    if not state_path.is_file():
        raise Refusal(f"no run has been started in {workdir}")
    st = json.loads(state_path.read_text())
    pid = int(st.get("pid") or 0)
    if not _ours(st):
        return f"no run is going in {workdir}"
    os.killpg(pid, signal.SIGTERM)              # its own session: the group is the run's alone
    deadline = time.monotonic() + 5
    while _alive(pid) and _proc_start(pid) == st.get("proc_start") and time.monotonic() < deadline:
        try:
            if os.waitpid(pid, os.WNOHANG)[0]:
                break
        except ChildProcessError:
            pass
        time.sleep(0.05)
    # the driver has no stop handler, so its ledger lock stays; it is ours to clear
    # only when it names this run's process, now gone
    lock = workdir / f"{LEDGER}.lock"
    cleared = ""
    try:
        holder = int(json.loads(lock.read_text()).get("pid") or 0)
    except (OSError, ValueError, AttributeError):
        holder = 0
    if holder == pid and not (_alive(pid) and _proc_start(pid) == st.get("proc_start")):
        lock.unlink(missing_ok=True)
        cleared = "; its ledger lock is cleared"
    return (f"stopped the run (pid {pid}){cleared}; the driver's ledger keeps every accepted job, "
            "and the next run resumes it rather than repeating paid work")


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.slopcannon",
               description="SLOPCANNON verbs for the slopcannon card: install the skill, read, and run its driver.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s = sub.add_parser("install", help="fetch the SLOPCANNON skill bundle into the global skills folder")
    s.add_argument("--update", choices=("yes", "no"), default="no")
    s.set_defaults(verb_fn=install)

    for name, fn, hlp in (("caps", caps, "can this origin quote, submit and deliver"),
                          ("rights", rights, "the platform's rights statement and its version, verbatim"),
                          ("status", status, "the production ledger as a table")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("workdir")
        s.set_defaults(verb_fn=fn)

    s = sub.add_parser("usage", help="the account's Cannon Credit ledger, newest first")
    s.add_argument("workdir")
    s.add_argument("--limit", type=whole, default=10)
    s.set_defaults(verb_fn=usage)

    s = sub.add_parser("workspace", help="a project's scenes, takes and selection revision")
    s.add_argument("workdir")
    s.add_argument("--project", required=True)
    s.set_defaults(verb_fn=workspace)

    s = sub.add_parser("run", help="the managed drive, detached; stops at every human gate")
    s.add_argument("workdir")
    s.add_argument("--production", required=True)
    s.add_argument("--rights-accepted", dest="rights_accepted", default="none")
    s.add_argument("--approve", default="none")
    s.add_argument("--max-credits", dest="max_credits", type=whole, default=0)
    s.add_argument("--review-first", dest="review_first", default="none")
    s.add_argument("--assembly", default="server")
    s.add_argument("--concurrency", type=whole, default=4)
    s.set_defaults(verb_fn=run)

    s = sub.add_parser("last", help="where the detached run got to")
    s.add_argument("workdir")
    s.set_defaults(verb_fn=last)

    s = sub.add_parser("stop", help="stop the detached run (its ledger keeps every accepted job)")
    s.add_argument("workdir")
    s.set_defaults(verb_fn=stop)
    return p


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face or job approval prompt shows under a proposed ``slopcannon run``
    line: the whole-project Cannon Credit ceiling, folder, rights version, and assembly."""
    if action_id != "run":
        return ""
    folder = " ".join(str(params.get("folder") or "").split())[:160]
    mc = str(params.get("max_credits") or "0").strip()
    rights = str(params.get("rights_accepted") or "none").strip()
    approve = str(params.get("approve") or "none").strip()
    assembly = str(params.get("assembly") or "server").strip()
    return (
        f"slopcannon run · max_credits={mc} Cannon Credits · approve={approve} · "
        f"rights={rights} · assembly={assembly} · folder={folder}"
    )


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
