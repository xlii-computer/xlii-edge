"""The ``hf-intake`` card's verbs: porter's Hugging Face downloads (2026-10-29).

``python -m xlii.instrument_scripts.hf_intake <verb> [args]`` brings one
Hugging Face repo, pinned to a commit, onto the owner's model shelf, on the
owner's approve. It is the same intake every traffic card makes
(proposals/porter.md), with one difference the owner chose: the shelf is
``hf_models_dir`` (a NAS share, say), not porter's inbox under ``~/.xlii``. A
470 GB model is never downloaded to the home disk and then copied.

* ``look --repo org/name [--kind model|dataset] [--revision main] [--formats safe|all]``
  reads the Hub's file list for that revision (one HTTPS GET, the owner's
  ``HF_TOKEN`` when the vault holds one). It prints the commit, the files the
  formats keep and what they leave out, the size, whether the repo is gated, and
  whether it fits the shelf's free space. Nothing is written.
* ``download … --by owner`` is the owner's approve (the card's ``plan: true``).
  It reads the list again and runs the checks, all under porter's ledger lock:
  the formats, the file count, porter's day cap ``porter_adds_per_day``
  (shared with every other intake), ``porter_hf_gb_per_add`` when set, the
  shelf's free space less :data:`FREE_MARGIN`, and an empty destination. It
  then makes a fresh staging folder ``<shelf>/.incoming/<id>/`` and keeps the
  approved manifest in porter's area, not on the share. It writes the ``hf``
  ledger line and posts the stock durable task :data:`FETCH_TASK`. The
  download is the job's: hours, a network that drops, a reboot.
* ``fetch --id <id> --by job`` is that job's one step, proved against the
  ledger line written here. It runs ``hf download <repo> <files…> --revision
  <commit> --local-dir <staging>``, which resumes what an earlier try left. The
  file names come from the manifest, never a glob. It runs in a throwaway HOME,
  with the token in its env only and every file it writes capped by the kernel
  at the manifest's largest file. A failed run prints the retry signal, so the
  job tries again. A finished run is checked: every manifest file is there as
  one plain file of its listed size, and nothing else is but hf's own
  ``.cache``. The files are then *renamed* onto ``<shelf>/<org>/<repo>/`` (the
  same filesystem, so no copy), with an ``.xlii-intake.json`` beside them. A
  file that fails the check holds the whole repo in staging, named.

Nothing here opens a downloaded file. ``formats=safe`` (the default) takes
weights that cannot run code when loaded (safetensors, gguf) and the config,
tokenizer and text files beside them. Pickle weights (``.bin``, ``.pt``,
``.ckpt``, …) and a repo's own Python are left out unless the owner's line
says ``formats=all``; xlii never loads either way.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional, Sequence

from xlii.instrument_scripts import Parser, Refusal, play, run_reader
from xlii.instrument_scripts import transmission as tx

__all__ = ["FETCH_TASK", "KINDS", "VERB", "check_params", "main", "manifest_files", "parse_repo",
           "preview_line", "select_files", "shelf_dir"]

SOURCE = "huggingface"
VERB = "hf"                          # its ledger verb: one of transmission.INTAKE_VERBS (the day cap)
FETCH_TASK = "fetch-hf"              # the stock durable task an approved download posts
HUB = "https://huggingface.co"
KINDS = ("model", "dataset")
FORMATS = ("safe", "all")
TOKEN_VAR = "HF_TOKEN"               # the vault slot (ns gig, as the huggingface gig preset keeps it)
API_TIMEOUT_S = 30.0
API_MAX_BYTES = 32 * 1024 * 1024
FILES_MAX = 5000
FREE_MARGIN = 10 * tx.GB             # the shelf keeps this much free after a download
FETCH_TIMEOUT_S = 7 * 24 * 3600.0    # one try of the download; the job retries a failed one
FETCH_MEMORY = 16 << 30              # hf and its Rust downloader's threads reserve address space
INCOMING = ".incoming"
RECEIPT = ".xlii-intake.json"
# weights that cannot run code when loaded, and the files that ride beside them
SAFE_SUFFIXES = (".safetensors", ".gguf", ".json", ".txt", ".md", ".model", ".tiktoken", ".jinja")
# named in the preview when a repo holds them: they load through pickle, or are code
UNSAFE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".py", ".h5", ".npy", ".npz")
_PART = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9])?"
_REPO = re.compile(rf"^({_PART})/({_PART})$")
_REVISION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


# --------------------------------------------------------------------------- #
#  names and the shelf
# --------------------------------------------------------------------------- #

def parse_repo(repo: Any) -> tuple[str, str]:
    """``(org, name)`` of an ``org/name`` repo id, or a refusal. No ``..``,
    no URL, no third part: the id becomes two folder names on the shelf."""
    s = str(repo or "").strip()
    m = _REPO.match(s)
    if not m or ".." in s:
        raise Refusal("a repo is the Hub's org/name (Qwen/Qwen3-8B), nothing else")
    return m.group(1), m.group(2)


def _kind(kind: Any) -> str:
    k = str(kind or "model").strip().lower()
    if k not in KINDS:
        raise Refusal(f"kind is one of {', '.join(KINDS)}")
    return k


def _revision(rev: Any) -> str:
    r = str(rev or "main").strip()
    if not _REVISION.match(r) or ".." in r:
        raise Refusal("a revision is a branch, a tag or a commit (main, v1.0, 40 hex)")
    return r


def _formats(f: Any) -> str:
    v = str(f or "safe").strip().lower()
    if v not in FORMATS:
        raise Refusal("formats is safe (safetensors, gguf and the files beside them) or all")
    return v


def settings() -> dict[str, Any]:
    """The shelf and the cap from the GLOBAL config (a file no seat may write),
    with porter's day cap."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir
    from xlii.project_paths import xlii_user_root

    out: dict[str, Any] = {**tx.settings(), "root": xlii_user_root() / "models", "hf_gb_per_add": 0.0}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cfg = GlobalConfig.load(global_config_dir() / "config.json")
    except Exception:  # noqa: BLE001 — an unreadable config means the defaults
        return out
    root = getattr(cfg, "hf_models_dir", "")
    if isinstance(root, str) and root.strip():
        out["root"] = Path(os.path.expanduser(root.strip()))
    cap = getattr(cfg, "porter_hf_gb_per_add", 0.0)
    out["hf_gb_per_add"] = float(cap) if isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0 else 0.0
    return out


def shelf_dir(root: Path, kind: str, org: str, name: str) -> Path:
    """Where a repo lives on the shelf: ``<root>/<org>/<name>``, a dataset
    under ``<root>/datasets/``."""
    return (root / "datasets" / org / name) if kind == "dataset" else (root / org / name)


def _shelf_root(st: dict[str, Any]) -> Path:
    root = Path(st["root"])
    if not root.is_absolute():
        raise Refusal(f"hf_models_dir {root} is not an absolute path")
    if not root.is_dir():
        raise Refusal(f"the shelf {root} is not there (hf_models_dir) — mount it, or make the folder")
    return root


def _live(what: str) -> None:
    """A dark house (``/dark``) sends nothing."""
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


def free_bytes(path: Path) -> int:
    s = os.statvfs(path)
    return s.f_bavail * s.f_frsize


# --------------------------------------------------------------------------- #
#  the Hub's file list
# --------------------------------------------------------------------------- #

def token() -> str:
    """The owner's Hugging Face token, vault first (ns gig, keyed HF_TOKEN),
    else the environment; '' when there is none."""
    try:
        from xlii.chat_backend import resolve_gig_key

        return resolve_gig_key("huggingface", TOKEN_VAR)
    except Exception:  # noqa: BLE001 — no vault: no token; a gated repo says how to store one
        return ""


def read_info(kind: str, repo: str, revision: str, tok: str = "") -> dict[str, Any]:
    """The Hub's answer for one repo at one revision, with every file's size
    (``?blobs=true``). One GET over HTTPS to huggingface.co, nothing else."""
    path = f"/api/{kind}s/{repo}/revision/{urllib.parse.quote(revision, safe='')}"
    req = urllib.request.Request(HUB + path + "?blobs=true", headers={"User-Agent": "xlii-hf-intake"})
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT_S) as r:  # noqa: S310 — a fixed https host  # nosec B310
            body = r.read(API_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            hint = "" if tok else f" — store a token: xlii auth set gig {TOKEN_VAR}"
            raise Refusal(f"the Hub refused {repo} ({e.code}): gated or private{hint}") from None
        if e.code == 404:
            raise Refusal(f"the Hub has no {kind} {repo} at revision {revision}") from None
        raise Refusal(f"the Hub answered {e.code} for {repo}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise Refusal(f"the Hub did not answer ({type(e).__name__})") from None
    if len(body) > API_MAX_BYTES:
        raise Refusal(f"the Hub's file list for {repo} is over {API_MAX_BYTES >> 20} MB — too many files")
    try:
        doc = json.loads(body)
    except ValueError:
        raise Refusal("the Hub's answer is not JSON") from None
    if not isinstance(doc, dict):
        raise Refusal("the Hub's answer is not an object")
    return doc


def _safe_name(name: Any) -> str:
    """A repo file's path, as a relative path with no ``..``, no absolute
    part, no backslash and no control character, else ''."""
    s = str(name or "")
    if not s or len(s) > 400 or s.startswith("/") or "\\" in s or any(ord(c) < 32 or ord(c) == 127 for c in s):
        return ""
    parts = s.split("/")
    if any(p in ("", ".", "..") for p in parts) or parts[0] == INCOMING or parts[-1] == RECEIPT:
        return ""
    return s


def manifest_files(doc: dict[str, Any]) -> list[tuple[str, int]]:
    """``[(path, size)]`` of every file the Hub lists, or a refusal when a
    name would leave the folder or a size is missing."""
    out: list[tuple[str, int]] = []
    for s in doc.get("siblings") or []:
        if not isinstance(s, dict):
            raise Refusal("the Hub's file list has an entry that is not an object")
        name = _safe_name(s.get("rfilename"))
        size = s.get("size")
        if not name:
            raise Refusal(f"the Hub lists a file name that would leave the folder ({tx.clean(s.get('rfilename'), 60)})")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise Refusal(f"the Hub gives no size for {tx.clean(name, 60)}")
        out.append((name, size))
    return out


def _is_safe(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    return not base.startswith(".") and base.lower().endswith(SAFE_SUFFIXES)


def select_files(files: list[tuple[str, int]], formats: str) -> tuple[list[tuple[str, int]], list[str]]:
    """``(kept, left out)``: ``safe`` keeps :data:`SAFE_SUFFIXES` (no dotfiles),
    ``all`` keeps every file but ``.gitattributes``."""
    kept, left = [], []
    for name, size in files:
        if name == ".gitattributes":
            continue
        if formats == "all" or _is_safe(name):
            kept.append((name, size))
        else:
            left.append(name)
    return kept, left


def _look(a: argparse.Namespace) -> dict[str, Any]:
    org, name = parse_repo(a.repo)
    kind, rev, formats = _kind(a.kind), _revision(a.revision), _formats(a.formats)
    repo = f"{org}/{name}"
    doc = read_info(kind, repo, rev, token())
    sha = str(doc.get("sha") or "")
    if not _SHA.match(sha):
        raise Refusal(f"the Hub gave no commit for {repo} at {rev}")
    kept, left = select_files(manifest_files(doc), formats)
    if not kept:
        raise Refusal(f"{repo} holds no file formats={formats} keeps" + (f" (it has {len(left)} others — "
                                                                          "formats=all takes them)" if left else ""))
    if len(kept) > FILES_MAX:
        raise Refusal(f"{repo} lists {len(kept)} files — an intake is at most {FILES_MAX}")
    unsafe = [n for n in left if n.lower().endswith(UNSAFE_SUFFIXES)]
    risky = [n for n, _s in kept if n.lower().endswith(UNSAFE_SUFFIXES)] if formats == "all" else []
    lic = (doc.get("cardData") or {}).get("license") if isinstance(doc.get("cardData"), dict) else None
    return {"org": org, "name": name, "repo": repo, "kind": kind, "revision": rev, "sha": sha, "formats": formats,
            "files": kept, "left": left, "unsafe": unsafe, "risky": risky,
            "size": sum(s for _n, s in kept), "largest": max(s for _n, s in kept),
            "gated": bool(doc.get("gated")), "license": str(lic or "")}


# --------------------------------------------------------------------------- #
#  look and download
# --------------------------------------------------------------------------- #

def _fits(info: dict[str, Any], st: dict[str, Any]) -> tuple[Path, Path, int, str]:
    """``(root, dest, free, why)``: ``why`` names the first check the repo fails
    (an occupied destination, the cap, the free space), '' when it fits."""
    root = _shelf_root(st)
    dest = shelf_dir(root, info["kind"], info["org"], info["name"])
    free = free_bytes(root)
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        return root, dest, free, f"{dest} is already there — remove it or name another revision's home by hand"
    cap = float(st["hf_gb_per_add"] or 0)
    if cap and info["size"] > cap * tx.GB:
        return root, dest, free, f"{tx.human_size(info['size'])} is over the cap porter_hf_gb_per_add of {cap:g} GB"
    if info["size"] + FREE_MARGIN > free:
        return root, dest, free, (f"{tx.human_size(info['size'])} does not fit: the shelf has {tx.human_size(free)} "
                                  f"free and keeps {tx.human_size(FREE_MARGIN)}")
    return root, dest, free, ""


def _summary(info: dict[str, Any]) -> str:
    bits = [f"{info['kind']} {info['repo']} @ {info['revision']} (commit {info['sha'][:12]})",
            f"{len(info['files'])} files · {tx.human_size(info['size'])} · formats={info['formats']}"]
    if info["gated"]:
        bits.append("gated (the vault's HF_TOKEN reads it)")
    if info["license"]:
        bits.append(f"license {tx.clean(info['license'], 40)}")
    if info["unsafe"]:
        bits.append(f"left out {len(info['unsafe'])} pickle/code file(s) ({', '.join(tx.clean(n, 50) for n in info['unsafe'][:3])})"
                    " — formats=all takes them")
    if info["risky"]:
        bits.append(f"TAKES {len(info['risky'])} pickle/code file(s) (formats=all) — never loaded by xlii")
    return " · ".join(bits)


def v_look(a: argparse.Namespace) -> str:
    _live("a Hugging Face look")
    info = _look(a)
    st = settings()
    try:
        _root, dest, free, why = _fits(info, st)
        where = f" · → {dest}/ · shelf free {tx.human_size(free)} · " + (f"would be refused: {why}" if why else "fits")
    except Refusal as e:
        where = f" · {e}"
    return _summary(info) + where


def _new_staging(root: Path) -> tuple[str, Path]:
    inc = root / INCOMING
    inc.mkdir(mode=0o700, exist_ok=True)
    if inc.is_symlink() or not inc.is_dir():
        raise Refusal(f"{inc} is not a plain folder")
    for _ in range(8):
        iid = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        d = inc / iid
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return iid, d
    raise Refusal("could not make a fresh staging folder")


def _write_manifest(iid: str, record: dict[str, Any]) -> None:
    fd = tx.open_in_area(f"{iid}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, sub="hf")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(record, fh)


def read_manifest(iid: str) -> dict[str, Any]:
    if not _ID.match(iid):
        raise Refusal("an id is the intake's <yyyymmdd>-<hhmmss>-<6 hex>, as the intake named it")
    try:
        fd = tx.open_in_area(f"{iid}.json", os.O_RDONLY, sub="hf")
    except OSError:
        raise Refusal(f"refused: {iid} is not a Hugging Face intake of porter's") from None
    with os.fdopen(fd, encoding="utf-8") as fh:
        return json.load(fh)


def v_download(a: argparse.Namespace) -> str:
    if str(getattr(a, "by", "") or "").strip() != "owner":
        raise Refusal("download is the owner's approve — it runs from the owner's /play line only")
    _live("a Hugging Face intake")
    info = _look(a)
    st = settings()
    with tx._ledger_lock():
        root, dest, free, why = _fits(info, st)
        n, day_cap = tx.adds_today(), int(st["adds_per_day"])
        if not why and n >= day_cap:
            why = f"{n} intakes today — the cap porter_adds_per_day is {day_cap}"
        if why:
            tx.ledger({"verb": "refused-over-cap", "repo": info["repo"], "reason": why, "by": "owner",
                       "source": SOURCE})
            raise Refusal(f"refused: {why}")
        iid, staging = _new_staging(root)
        _write_manifest(iid, {"repo": info["repo"], "kind": info["kind"], "revision": info["revision"],
                              "sha": info["sha"], "formats": info["formats"], "files": info["files"],
                              "staging": str(staging), "dest": str(dest)})
        tx.ledger({"verb": VERB, "inbox": iid, "repo": info["repo"], "kind": info["kind"], "sha": info["sha"],
                   "files": len(info["files"]), "size": info["size"], "dir": str(staging), "dest": str(dest),
                   "approved": "owner", "by": "owner", "source": SOURCE})
    job = _post_fetch(iid)
    return (f"{_summary(info)} → staging {staging}/ as intake {iid}; shelf free {tx.human_size(free)}" + job)


def _post_fetch(iid: str) -> str:
    try:
        from xlii import job_runs
        from xlii.tasks.store import load_stock_pipeline

        rec = job_runs.post(load_stock_pipeline(FETCH_TASK), {"intake": iid}, project_root=tx.porter_area(),
                            xli_dir=None, options={"yes": True, "confirm_shell": True},
                            posted_by="hf-intake download (the owner's approve)")
    except Exception as e:  # noqa: BLE001 — the intake stands; the owner posts the job by hand
        why = tx.clean(f"{type(e).__name__}: {e}", 160)
        tx.ledger({"verb": "fetch-hf-failed", "inbox": iid, "reason": why, "source": SOURCE})
        return f" · no fetch job ({why}) — the staging folder waits; nothing was downloaded"
    with tx._ledger_lock():
        tx.ledger({"verb": FETCH_TASK, "inbox": iid, "job": rec["id"], "approved": "owner", "source": SOURCE})
    return f" · durable job {rec['id']} downloads it, resumes after a drop, then shelves it (jobs://{rec['id']})"


# --------------------------------------------------------------------------- #
#  fetch: the job's step
# --------------------------------------------------------------------------- #

def _job_authority(a: argparse.Namespace, iid: str) -> str:
    """The step's job id, proved: a running ``fetch-hf`` job posted for exactly
    this intake, the ledger line written when it was posted, and no end
    ledgered for the intake yet."""
    from xlii import job_runs

    if str(getattr(a, "by", "") or "").strip() != "job":
        raise Refusal("fetch runs only as the fetch-hf job an approved download posted")
    job_id = str(os.environ.get(tx.JOB_VAR) or "").strip()
    rec = job_runs.load(job_id) if job_runs.is_durable_id(job_id) else None
    if rec is None or rec.get("kind") != job_runs.KIND_TASK or rec.get("name") != FETCH_TASK:
        raise Refusal(f"refused: job {tx.clean(job_id, 40) or '(none)'} is not a {FETCH_TASK} job")
    if rec.get("state") != job_runs.RUNNING or ((rec.get("run") or {}).get("args") or {}) != {"intake": iid}:
        raise Refusal("refused: that job is not running for this intake")
    posted = ended = False
    for e in tx.ledger_entries():
        if e.get("inbox") != iid or e.get("source") != SOURCE:
            continue
        if e.get("verb") == FETCH_TASK and e.get("job") == job_id:
            posted = True
        if e.get("verb") in (f"{VERB}-done", f"{VERB}-held"):
            ended = True
    if not posted:
        raise Refusal(f"refused: the ledger holds no approved download that posted job {job_id}")
    if ended:
        raise Refusal(f"refused: intake {iid} already ended (ledger)")
    return job_id


def fetch_argv(exe: str, m: dict[str, Any]) -> list[str]:
    files = [n for n, _s in m["files"]]
    return [exe, "download", m["repo"], *files, "--repo-type", m["kind"], "--revision", m["sha"],
            "--local-dir", m["staging"], "--quiet"]


def check_staging(staging: Path, files: list[tuple[str, int]]) -> list[tuple[str, str]]:
    """``[(name, why)]`` for every manifest file that is missing, not one plain
    file, or not its listed size, and every entry the manifest does not name
    (hf's own ``.cache`` aside). Read with ``lstat``; nothing is opened."""
    bad: list[tuple[str, str]] = []
    want = dict(files)
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(staging, followlinks=False):
        rel_dir = os.path.relpath(dirpath, staging)
        if rel_dir == ".":
            dirnames[:] = [d for d in dirnames if d != ".cache"]
        for d in list(dirnames):
            if os.path.islink(os.path.join(dirpath, d)):
                bad.append((os.path.normpath(os.path.join(rel_dir, d)), "a link"))
                dirnames.remove(d)
        for f in filenames:
            rel = os.path.normpath(os.path.join(rel_dir, f))
            st = os.lstat(os.path.join(dirpath, f))
            if rel not in want:
                bad.append((rel, "not in the approved file list"))
            elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                bad.append((rel, "not one plain file"))
            elif st.st_size != want[rel]:
                bad.append((rel, f"{st.st_size} bytes, the Hub lists {want[rel]}"))
            seen.add(rel)
    for name in want:
        if name not in seen:
            bad.append((name, "missing"))
    return bad


def shelve(staging: Path, dest: Path, root: Path, files: list[tuple[str, int]], receipt: dict[str, Any]) -> None:
    """Rename each file from staging onto the shelf (one filesystem: no copy),
    then write the receipt. The destination must be absent or empty."""
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise Refusal(f"{dest} filled while the download ran — the repo stays in {staging}/")
    if os.stat(staging).st_dev != os.stat(root).st_dev:
        raise Refusal("the shelf and its staging folder are on two filesystems — nothing is moved")
    dest.mkdir(parents=True, exist_ok=True)
    for name, _size in files:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(staging / name, target)
    with open(dest / RECEIPT, "x", encoding="utf-8") as fh:
        json.dump(receipt, fh, indent=1)


def v_fetch(a: argparse.Namespace) -> str:
    iid = str(a.id or "").strip()
    m = read_manifest(iid)
    job_id = _job_authority(a, iid)
    _live("a Hugging Face download")
    exe = shutil.which("hf")
    if exe is None:
        raise Refusal("hf is not on PATH — install the Hugging Face CLI (hf)")
    staging, dest = Path(m["staging"]), Path(m["dest"])
    files = [(str(n), int(s)) for n, s in m["files"]]
    env = {"HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1",
           "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1"}
    tok = token()
    if tok:
        env[TOKEN_VAR] = tok
    ran = run_reader(fetch_argv(exe, m), timeout=FETCH_TIMEOUT_S, max_bytes=4 << 20,
                     fsize=max(s for _n, s in files) + (1 << 20), memory=FETCH_MEMORY, extra_env=env)
    if ran.timed_out or ran.code != 0:
        tail = (ran.err or "").strip().splitlines()
        said = tx.scrub(tx.clean(tail[-1], 200)) if tail else ""
        tx.ledger({"verb": f"{VERB}-try-failed", "inbox": iid, "job": job_id, "code": ran.code,
                   "reason": said or ("stopped by the clock" if ran.timed_out else ""), "source": SOURCE})
        # the job's retry runs it again; hf download resumes what is there
        print(f"hf download did not finish (exit {ran.code}){': ' + said if said else ''}")
        print("xlii: retry 300 transient")
        raise SystemExit(75)
    bad = check_staging(staging, files)
    if bad:
        with tx._ledger_lock():
            tx.ledger({"verb": f"{VERB}-held", "inbox": iid, "job": job_id, "source": SOURCE,
                       "held": [{"file": n, "reason": r} for n, r in bad[:50]]})
        lines = [f"held {tx.clean(n, 80)}: {r}" for n, r in bad[:10]]
        raise Refusal("\n".join(lines) + f"\nintake {iid} held in {staging}/ — nothing went onto the shelf")
    receipt = {"repo": m["repo"], "kind": m["kind"], "revision": m["revision"], "sha": m["sha"],
               "formats": m["formats"], "files": len(files), "size": sum(s for _n, s in files),
               "intake": iid, "shelved": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    with tx._ledger_lock():
        shelve(staging, dest, staging.parent.parent, files, receipt)
        tx.ledger({"verb": f"{VERB}-done", "inbox": iid, "job": job_id, "dest": str(dest), "files": len(files),
                   "size": receipt["size"], "source": SOURCE})
    return f"shelved {m['repo']} ({len(files)} files, {tx.human_size(receipt['size'])}) → {dest}/"


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's static check of a proposed step ('' when fine); nothing is read or sent."""
    try:
        if action_id in ("look", "download"):
            parse_repo(params.get("repo"))
            _kind(params.get("kind"))
            _revision(params.get("revision"))
            _formats(params.get("formats"))
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """The preview under a proposed ``/play hf-intake download …`` line, from
    the line's own params and the owner's config — nothing is sent to the Hub."""
    if action_id != "download":
        return ""
    try:
        org, name = parse_repo(params.get("repo"))
        kind, rev, formats = _kind(params.get("kind")), _revision(params.get("revision")), _formats(params.get("formats"))
    except Refusal as e:
        return f"preview refused: {e}"
    st = settings()
    dest = shelf_dir(Path(st["root"]), kind, org, name)
    what = ("safetensors, gguf and the config/tokenizer/text files beside them; pickle weights and code left out"
            if formats == "safe" else "EVERY file, pickle weights and the repo's Python included (never loaded)")
    cap = f"porter_hf_gb_per_add {st['hf_gb_per_add']:g} GB" if st["hf_gb_per_add"] else "no GB cap (porter_hf_gb_per_add 0)"
    return (f"{kind} {org}/{name} @ {rev}, pinned to its commit at approve: {what} · a durable job downloads it into "
            f"{Path(st['root']) / INCOMING}/<a fresh id>/, resumes after a drop, checks every file's size against "
            f"the Hub's list, then moves it onto {dest}/ · refused when it does not fit the shelf's free space less "
            f"{tx.human_size(FREE_MARGIN)} · {cap} · intakes today {tx.adds_today()} of {int(st['adds_per_day'])}")


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.hf_intake", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for name, fn in (("look", v_look), ("download", v_download)):
        s = sub.add_parser(name)
        s.add_argument("--repo", default="")
        s.add_argument("--kind", default="model")
        s.add_argument("--revision", default="main")
        s.add_argument("--formats", default="safe")
        s.add_argument("--by", default="")
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("fetch")
    s.add_argument("--id", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_fetch)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one verb; everything it prints passes the ledger's scrub first."""
    import contextlib
    import io
    import sys

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = play(_parser(), argv)
        except SystemExit as e:  # fetch's retry signal: exit 75 after its line
            code = int(e.code) if isinstance(e.code, int) else 1
    sys.stdout.write(tx.scrub(out.getvalue()))
    sys.stderr.write(tx.scrub(err.getvalue()))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
