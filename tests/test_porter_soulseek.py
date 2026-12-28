"""porter W3 (proposals/porter.md): Soulseek through the owner's sockseek —
a search as r-ids, a get that downloads one named file into porter's inbox in
the background on the owner's approve, the run-only 0600 config holding the
login, and the hand-off through the durable ``fetch-for-soulseek`` job.

CI has no sockseek and this desk never runs the real one: every test puts a
FAKE ``sockseek`` (a small Python program, below) first on PATH. It mimics the
CLI pinned in ``xlii/instrument_scripts/sockseek.py`` (sockseek ff9a3acf):
``--print json-all`` prints one JSON array of ``{"User": …, "File": …}``; an
``slsk://`` input downloads that file into ``--output-dir`` as
``<name>.incomplete``, renamed when whole. It records its argv, env, config
(and that file's mode) in its box, and does what the box's ``plan.json`` says.
HOME and XLII_CONFIG_DIR are throwaway (test_porter's ``porter_box``).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.test_porter import INJECTED, _ledger, porter_box  # noqa: F401 — a fixture
from tests.test_porter import run as tx_run
from xlii import job_runs
from xlii.instrument_scripts import prowlarr as pw
from xlii.instrument_scripts import sockseek as ss
from xlii.instrument_scripts import transmission as tx

REAL_CREDENTIALS = ss.credentials          # the slsk fixture stubs it; the vault tests read the real one
USER = "porter-slsk"
PASSWORD = 'pa"ss=wörd 7#x'           # a fake login shape: a quote, an =, a space, a #, non-ASCII — never real
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 200
PE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 200

FAKE = r'''#!{python}
import json, os, sys, time, urllib.parse
BOX = {box!r}
args = sys.argv[1:]

def opt(name):
    return args[args.index(name) + 1] if name in args else None

conf = opt("--config")
rec = {{"argv": args, "env": dict(os.environ), "pid": os.getpid(), "pgid": os.getpgrp(), "ppid": os.getppid(),
        "cwd": os.getcwd()}}
user = ""
if conf:
    rec["conf_path"] = conf
    rec["conf_mode"] = os.stat(conf).st_mode & 0o777
    rec["conf_dir_mode"] = os.stat(os.path.dirname(conf)).st_mode & 0o777
    rec["conf"] = open(conf, encoding="utf-8").read()
    for line in rec["conf"].splitlines():
        if line.startswith("username"):
            user = line.split("=", 1)[1].strip().strip('"')
with open(os.path.join(BOX, "calls.jsonl"), "a") as fh:
    fh.write(json.dumps(rec) + "\n")
plan = json.load(open(os.path.join(BOX, "plan.json")))
print("Logging in as " + user + "..", flush=True)
for said in plan.get("say", []):
    print(said.replace("{{user}}", user), flush=True)

def hold():
    while not os.path.exists(os.path.join(BOX, "go")):
        time.sleep(0.02)

if "--print" in args:
    if plan.get("search_hold"):
        hold()
    print(json.dumps(plan.get("results", [])), flush=True)
    sys.exit(plan.get("search_exit", 0))
out = opt("--output-dir")
name = urllib.parse.unquote_plus(opt("--input")).rsplit("/", 1)[1]
data = bytes.fromhex(plan.get("content", ""))
first = plan.get("first", len(data))
inc = os.path.join(out, name + ".incomplete")
with open(inc, "wb") as fh:
    fh.write(data[:first])
    fh.flush()
    if plan.get("hold"):
        hold()
    fh.write(data[first:])
if plan.get("exit", 0) == 0:
    os.rename(inc, os.path.join(out, name))
sys.exit(plan.get("exit", 0))
'''


class Fake:
    """The fake sockseek's box: its plan, the go file, what each run recorded."""

    def __init__(self, box: Path) -> None:
        self.box = box
        self.plan({})

    def plan(self, plan: dict) -> None:
        (self.box / "plan.json").write_text(json.dumps(plan))

    def go(self) -> None:
        (self.box / "go").write_text("go")

    def calls(self) -> list[dict]:
        p = self.box / "calls.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def item(name: str, *, user: str = "peer1", size: int = 9_200_000, bitrate: int = 320, length: int = 252,
         folder: str = "@@music\\Artist\\Album") -> dict:
    """One answer as sockseek's JsonPrinter writes it (TrackResultJson)."""
    return {"User": {"Username": user, "UploadSpeed": 1.5, "HasFreeUploadSlot": True},
            "File": {"Length": length, "Filename": f"{folder}\\{name}", "Size": size, "Bitrate": bitrate,
                     "SampleRate": 44100}}


@pytest.fixture
def slsk(porter_box, monkeypatch, tmp_path):  # noqa: F811 — test_porter's fixture: HOME and config dir
    """porter_box plus the fake sockseek first on PATH and the login stubbed
    (the vault reader itself is pinned by its own test)."""
    bindir, box = tmp_path / "bin", tmp_path / "fakebox"
    bindir.mkdir()
    box.mkdir()
    exe = bindir / "sockseek"
    exe.write_text(FAKE.format(python=sys.executable, box=str(box)))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(ss, "credentials", lambda: (ss._remember(USER, PASSWORD), (USER, PASSWORD))[1])
    monkeypatch.setattr(ss, "_SECRETS", set())
    porter_box.slsk = Fake(box)
    yield porter_box
    porter_box.slsk.go()
    for iid in ss._gets():                          # nothing a test started outlives it
        with contextlib.suppress(Exception):
            s = ss._status_of(iid)
            for pid, start in ((s.get("pid"), s.get("pid_start")), (s.get("child"), s.get("child_start"))):
                if pid and ss.alive(pid, start):
                    os.kill(int(pid), signal.SIGKILL)


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ss.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _until(cond, timeout: float = 20.0, what: str = "") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what or cond}")


def _searched(box, results: list[dict]) -> str:
    box.slsk.plan({"results": results})
    code, out, err = run("search", "--query", "Artist - Song", "--by", "porter")
    assert code == 0, err
    return out


def _state(iid: str) -> str:
    return str(ss.live_status(iid).get("state"))


def _get(box, *, content: bytes = MP3, size: int | None = None, hold: bool = False, first: int | None = None,
         exit_: int = 0, seat: str = "", name: str = "01 Song.mp3") -> str:
    """A search of one result, then the owner's get of it; the get's id."""
    sid = _searched(box, [item(name, size=len(content) if size is None else size)]).split(" ", 2)[1]
    plan = {"content": content.hex(), "hold": hold, "exit": exit_}
    if first is not None:
        plan["first"] = first
    box.slsk.plan(plan)
    argv = ["get", "--result", "r1", "--search", sid, "--by", "owner"] + (["--for", seat] if seat else [])
    code, out, err = run(*argv)
    assert code == 0, err
    return out.split("started get ", 1)[1].split(":", 1)[0]


def _gone(pid: int) -> bool:
    return not ss.alive(pid, None)


def _run_lock_free() -> bool:
    """Whether porter's run lock can be taken now. A killed supervisor lets go of
    it when its last thread is gone (the one that reads sockseek goes on a moment
    after /proc calls the process a zombie, and ``ss.alive`` calls a zombie dead):
    a run started in that moment is refused, rightly."""
    try:
        os.close(ss.take_run_lock("search"))
    except ss.Refusal:
        return False
    return True


def _vault(monkeypatch, cfg: Path, slot: dict | None = None) -> bytes:
    """A real vault holding the soulseek login (or *slot*) at the config dir,
    its master key in the env — a subprocess of this test opens it; the OS
    keyring is never asked (the owner's vault is never touched)."""
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet

    import xlii.vault as vault

    key = Fernet.generate_key()
    vf = cfg / "vault.enc"
    slot = {"SOULSEEK_USER": USER, "SOULSEEK_PASSWORD": PASSWORD} if slot is None else slot
    vf.write_bytes(Fernet(key).encrypt(json.dumps({"soulseek": slot} if slot else {}).encode()))
    monkeypatch.setattr(vault, "VAULT_FILE", vf)
    monkeypatch.setattr(vault, "KEY_FILE", cfg / ".vault-key")
    monkeypatch.setattr(vault, "_read_keyring_key", lambda: None)
    monkeypatch.delenv(vault.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setenv(vault.ENV_VAR, key.decode())
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    return key


def _vault_slot(cfg: Path, key: bytes) -> dict:
    from cryptography.fernet import Fernet

    return json.loads(Fernet(key).decrypt((cfg / "vault.enc").read_bytes())).get("soulseek", {})


def _search_in_a_process(query: str = "x") -> tuple[int, str, str]:
    proc = subprocess.run([sys.executable, "-P", "-m", "xlii.instrument_scripts.sockseek", "search", "--query", query],
                          capture_output=True, text=True, env=dict(os.environ), timeout=60)
    return proc.returncode, proc.stdout, proc.stderr


# --------------------------------------------------------------------------- #
#  search: the login in a run-only 0600 config, r-ids, the fence
# --------------------------------------------------------------------------- #

def test_a_search_puts_the_login_in_a_0600_run_config_never_argv_and_removes_it(slsk):
    """source: spec proposals/porter.md guard 8 ("Soulseek credentials (W3) go into a 0600 config file that exists only for the run")"""
    out = _searched(slsk, [item("01 Song.mp3")])
    (call,) = slsk.slsk.calls()
    assert not any(PASSWORD in a or USER in a for a in call["argv"])
    assert not any(PASSWORD in str(v) or USER in str(v) for v in call["env"].values())
    assert "--user" not in call["argv"] and "--pass" not in call["argv"]
    assert call["conf_mode"] == 0o600 and call["conf_dir_mode"] == 0o700
    conf = Path(call["conf_path"])
    assert conf.parent.parent == ss.soulseek_dir() and conf.parent.name.startswith("search-")
    assert f'password = "{PASSWORD}"' in call["conf"] and f'username = "{USER}"' in call["conf"]
    assert not conf.exists() and not conf.parent.exists()               # gone after the run
    assert sorted(os.listdir(ss.soulseek_dir())) == ["home", "run.lock"]
    assert PASSWORD not in (ss.soulseek_dir() / "run.lock").read_text()
    # sockseek reads that file alone, and nothing of the owner's: its own HOME, a bare env
    assert call["argv"][call["argv"].index("--config") + 1] == str(conf)
    assert call["env"]["HOME"] == str(ss.soulseek_dir() / "home")
    assert set(call["env"]) <= {"PATH", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "LANG",
                                "LC_ALL", "LC_CTYPE", "DOTNET_CLI_TELEMETRY_OPTOUT", "NO_COLOR", "TERM", "PWD"}
    assert call["argv"][:5] == ["--input", "Artist - Song", "--input-type", "string", "--song"]
    assert "--print" in call["argv"] and call["argv"][call["argv"].index("--print") + 1] == "json-all"
    assert PASSWORD not in out and USER not in out and PASSWORD not in tx.ledger_path().read_text()


def test_a_sigterm_mid_search_removes_the_config_and_stops_sockseek(slsk, monkeypatch):
    """source: spec proposals/porter.md guard 8 (the 0600 config exists only for the run — a SIGTERM ends the run, and the config with it)"""
    _vault(monkeypatch, slsk.cfg)
    slsk.slsk.plan({"results": [item("01 Song.mp3")], "search_hold": True})
    proc = subprocess.Popen([sys.executable, "-P", "-m", "xlii.instrument_scripts.sockseek", "search", "--query", "x"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ))
    _until(lambda: slsk.slsk.calls(), what="sockseek to start")
    (call,) = slsk.slsk.calls()
    conf = Path(call["conf_path"])
    assert conf.exists() and (conf.stat().st_mode & 0o777) == 0o600
    proc.send_signal(signal.SIGTERM)
    _out, err = proc.communicate(timeout=20)
    assert proc.returncode == 1 and b"stopped by SIGTERM" in err
    assert not conf.exists() and not conf.parent.exists()
    _until(lambda: _gone(call["pid"]), what="sockseek to be stopped")
    # a search killed outright leaves its folder; the next search removes it
    leftover = ss.soulseek_dir() / "search-999999-12345-0123abcd"
    leftover.mkdir(mode=0o700)
    (leftover / ss.CONF_NAME).write_text("password = x")
    slsk.slsk.plan({"results": []})
    assert run("search", "--query", "y")[0] == 0
    assert not leftover.exists()


def test_results_become_r_ids_pinned_by_the_ledger(slsk):
    """source: spec proposals/porter.md W3 (results become r-ids, the W2 design: private, ledger-pinned sha, a day, a new search replaces them; the key is user + path + size)"""
    out = _searched(slsk, [item("01 Song.mp3", user="peer1"), item("02 Other.flac", user="peer2", size=31_000_000,
                                                                    bitrate=900, length=3725)])
    lines = out.strip().splitlines()
    assert lines[0].startswith("search s1 · 'Artist - Song' · soulseek · 2 result(s)")
    assert lines[1] == "r1 · 01 Song.mp3 · 9.2 MB · 320 kbps · 4:12 · peer1"
    assert lines[2] == "r2 · 02 Other.flac · 31.0 MB · 900 kbps · 1:02:05 · peer2"
    doc = pw.load_results()
    assert (doc["search"], doc["source"]) == ("s1", "soulseek")
    r1 = doc["results"][0]
    assert (r1["user"], r1["path"], r1["size"]) == ("peer1", "@@music\\Artist\\Album\\01 Song.mp3", 9_200_000)
    line = _ledger()[-1]
    assert (line["verb"], line["source"], line["search"]) == ("search", "soulseek", "s1")
    import hashlib

    assert line["sha256"] == hashlib.sha256(pw.results_path().read_bytes()).hexdigest()
    # a forged results file is ignored; a get of it is refused before sockseek runs
    pw.results_path().write_text(pw.results_path().read_text().replace("peer1", "evil"))
    code, _o, err = run("get", "--result", "r1", "--search", "s1", "--by", "owner")
    assert code == 1 and "do not match its ledger" in err and len(slsk.slsk.calls()) == 1
    # one r-id space with Prowlarr: a Prowlarr result is transmission's, a Soulseek one sockseek's
    _searched(slsk, [item("01 Song.mp3")])
    code, _o, err = tx_run("add", "--result", "r1", "--search", "s2", "--by", "owner")
    assert code == 1 and "is a Soulseek search (sockseek) — sockseek get result=r1 takes it" in err
    assert slsk.fake.methods().count("torrent-add") == 0
    pw.store_results("q", "any", [], "porter")
    code, _o, err = run("get", "--result", "r1", "--search", "s3", "--by", "owner")
    assert code == 1 and "is a Prowlarr search" in err


def test_a_strangers_names_reach_the_brain_fenced_links_stripped_folders_unseen(slsk, monkeypatch, tmp_path):
    """source: spec proposals/porter.md guard 6 and W3 (output lines fenced; never paths beyond the filename; links stripped like W2)"""
    from tests.helpers import make_tool_ctx
    from xlii.tool_handlers.plugins import t_plugin_call

    real = subprocess.run

    def door(argv, *a, **k):                       # the card's script in-process, as the door runs it
        if "xlii.instrument_scripts.sockseek" not in argv:
            return real(argv, *a, **k)
        code, out, err = run(*argv[argv.index("xlii.instrument_scripts.sockseek") + 1:])
        return subprocess.CompletedProcess(argv, code, out, err)

    monkeypatch.setattr(subprocess, "run", door)
    slsk.slsk.plan({"results": [item(f"{INJECTED} javascript:alert(1) 01.mp3", user="www[.]evil[.]example",
                                     folder="@@secret-share\\Private Folder")]})
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["sockseek"])
    ctx.traffic, ctx.seat_name = True, "porter"
    res = t_plugin_call(ctx, {"plugin": "sockseek", "action": "search", "params": {"query": "Artist - Song"}})
    assert not res.is_error, res.content
    import re

    fence = re.compile(r"<<<UNTRUSTED sockseek ([0-9a-f]{12})\n(.*)\nUNTRUSTED \1>>>\Z", re.S)
    m = fence.search(res.content)
    assert m, res.content
    assert INJECTED in m.group(2) and res.content[:m.start()].count(INJECTED) == 0
    assert "javascript" not in res.content and "evil[.]example" not in res.content
    assert m.group(2).count("[link removed]") == 2
    assert "secret-share" not in res.content and "Private Folder" not in res.content


def test_non_media_results_are_counted_never_listed(slsk):
    """source: spec proposals/porter.md W3 (only audio/video/book suffixes shown — the hand-off allowlist — others counted)"""
    out = _searched(slsk, [item("setup.exe"), item("album.zip"), item("cover.jpg"), item("notes.txt"),
                           item("song.mp3"), item("film.mkv"), item("book.epub"),
                           {"User": {"Username": "a/b"}, "File": {"Filename": "x\\y.mp3", "Size": 10}}])
    head, *rows = out.strip().splitlines()
    assert "3 result(s)" in head and "4 left out (not audio, video or a book)" in head
    assert "1 left out (no name a link can carry)" in head
    assert [r.split(" · ")[1] for r in rows] == ["song.mp3", "film.mkv", "book.epub"]
    for name in ("setup.exe", "album.zip", "cover.jpg", "notes.txt"):
        assert name not in out


# --------------------------------------------------------------------------- #
#  get: the owner's approve, the binding, the detached download
# --------------------------------------------------------------------------- #

def test_a_get_is_the_owners_line_a_seat_is_refused(slsk, tmp_path):
    """source: spec proposals/porter.md guard 2 (get is plan: true — a seat only proposes; refused via plugin_call)"""
    from tests.test_porter import _porter_ctx
    from xlii.tool_handlers.plugins import t_plugin_call

    _searched(slsk, [item("01 Song.mp3")])
    ctx = _porter_ctx(tmp_path, "get r1")
    ctx.subscribed_plugins = ["sockseek"]
    res = t_plugin_call(ctx, {"plugin": "sockseek", "action": "get", "params": {"result": "r1", "search": "s1"}})
    assert res.is_error and "the owner's approve, never yours: nothing was sent" in res.content
    assert res.content.endswith("/play sockseek get result=r1 search=s1")
    code, _o, err = run("get", "--result", "r1", "--search", "s1", "--by", "porter")
    assert code == 1 and "the owner's approve" in err
    assert len(slsk.slsk.calls()) == 1 and not tx.inbox_root().exists()


def test_a_get_proposal_binds_to_a_named_r_id_of_the_search_live_at_turn_start(slsk, tmp_path):
    """source: spec proposals/porter.md W2 review M2/M3, applied to W3's get (deliberate naming, the search live at turn start)"""
    from tests.test_porter import _porter_ctx
    from xlii.tool_handlers.instruments import t_propose_play

    _searched(slsk, [item("01 Song.mp3"), item("02 Other.mp3", user="peer2")])
    step = {"instrument": "sockseek", "steps": [{"action": "get", "params": {"result": "r2"}}]}
    emitted: list = []
    ctx = _porter_ctx(tmp_path, "get r2 please")
    ctx.turn_search, ctx.emit_door = "s1", emitted.append
    res = t_propose_play(ctx, step)
    assert not res.is_error, res.content
    assert emitted[-1]["action"] == "propose:/play sockseek get result=r2 search=s1"
    preview = emitted[-1]["preview"]
    assert "result r2 of search s1" in preview and "02 Other.mp3" in preview and "from peer2" in preview
    assert "9.2 MB" in preview and str(tx.inbox_root()) in preview and "<<<UNTRUSTED sockseek" in res.content
    for asked, seen, why in (("what is r2?", "s1", "does not name r2"),            # not an intake
                             ("get r2", "", "ran during this turn"),            # searched in this turn
                             ("get s9 r2", "s1", "the ask names s9")):
        ctx.turn_question, ctx.turn_search = asked, seen
        res = t_propose_play(ctx, step)
        assert res.is_error and why in res.content, (asked, res.content)
    ctx.turn_question, ctx.turn_search = "s1 r2", ""                        # naming the sN binds it
    assert not t_propose_play(ctx, step).is_error
    assert slsk.slsk.calls()[-1]["argv"].count("--print") == 1 and len(slsk.slsk.calls()) == 1   # nothing fetched


def test_the_owners_play_starts_a_detached_download_into_the_quarantine(slsk, monkeypatch):
    """source: spec proposals/porter.md W3 (get starts sockseek detached into inbox/<id>/; status answers running, then done) and guard 8 (the vault login in no argv)"""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.play import _play_handler

    _vault(monkeypatch, slsk.cfg)
    _searched(slsk, [item("01 Song.mp3", size=len(MP3))])
    slsk.slsk.plan({"content": MP3.hex(), "hold": True, "first": 10})
    console = FakeConsole()
    _play_handler("/play sockseek get result=r1 search=s1", {"console": console})     # a real subprocess door
    assert "1/1[/green] get — started get" in console.text, console.text
    (iid,) = ss._gets()
    _until(lambda: len(slsk.slsk.calls()) == 2, what="the download to start")
    call = slsk.slsk.calls()[-1]
    s = ss.live_status(iid)
    assert s["state"] == "running" and call["ppid"] == s["pid"] and call["pgid"] == s["pgid"] != os.getpgrp()
    assert call["argv"][:4] == ["--input", "slsk://peer1/%40%40music/Artist/Album/01%20Song.mp3", "--input-type",
                                "soulseek"]
    assert call["argv"][call["argv"].index("--output-dir") + 1] == str(tx.inbox_root() / iid)
    assert call["conf_mode"] == 0o600 and Path(call["conf_path"]).parent == ss.soulseek_dir() / iid
    code, out, _e = run("status", "--id", iid)
    assert code == 0 and out.startswith("running · ")
    slsk.slsk.go()
    _until(lambda: _state(iid) == "done", what="done")
    assert (tx.inbox_root() / iid / "01 Song.mp3").read_bytes() == MP3
    assert not Path(call["conf_path"]).exists()                         # the config is gone after the run
    assert run("status", "--id", iid)[1].startswith("done · ")
    verbs = [e["verb"] for e in _ledger()]
    assert verbs[-2:] == ["get", "get-done"]
    get = [e for e in _ledger() if e["verb"] == "get"][-1]
    assert (get["approved"], get["by"], get["inbox"], get["result"]) == ("owner", "owner", iid, "s1.r1")
    for c in slsk.slsk.calls():
        assert not any(PASSWORD in a for a in c["argv"]) and not any(PASSWORD in v for v in c["env"].values())
    for text in (console.text, tx.ledger_path().read_text(), (ss.soulseek_dir() / iid / ss.STATUS_NAME).read_text()):
        assert PASSWORD not in text



def test_more_bytes_than_the_search_said_stop_the_download_failed_by_name(slsk):
    """source: spec proposals/porter.md W3 (the size cap re-checked against the bytes on disk while downloading: stop if exceeded) and guard 9"""
    iid = _get(slsk, content=b"\x00" * 5000, size=1000, hold=True, first=5000)
    _until(lambda: _state(iid) == "failed", what="the get to fail")
    s = ss.live_status(iid)
    assert s["reason"] == "over the size: 5.0 KB on disk, the search said 1.0 KB — stopped"
    assert _gone(slsk.slsk.calls()[-1]["pid"])
    assert (tx.inbox_root() / iid / "01 Song.mp3.incomplete").exists()   # nothing is deleted
    assert run("status", "--id", iid)[1].startswith("failed · over the size")
    assert _ledger()[-1]["verb"] == "get-failed"
    # a result over porter_gb_per_add is refused before anything runs
    slsk.config(porter_gb_per_add=0.000001)
    _searched(slsk, [item("big.flac", size=2000)])
    code, _o, err = run("get", "--result", "r1", "--search", "s2", "--by", "owner")
    assert code == 1 and "over the cap porter_gb_per_add" in err
    assert sum(1 for c in slsk.slsk.calls() if "--print" not in c["argv"]) == 1


def test_gets_and_adds_share_the_day_cap(slsk):
    """source: spec proposals/porter.md guard 9 (at most N adds a day — a Soulseek get is an intake like an add)"""
    slsk.config(porter_adds_per_day=1)
    first = _get(slsk)
    _until(lambda: _state(first) == "done", what="done")
    _searched(slsk, [item("02.mp3")])
    code, _o, err = run("get", "--result", "r1", "--search", "s2", "--by", "owner")
    assert code == 1 and "1 intakes today — the cap porter_adds_per_day is 1" in err
    code, _o, err = tx_run("add", "--magnet", "magnet:?xt=urn:btih:" + "e" * 40, "--by", "owner")
    assert code == 1 and "the cap porter_adds_per_day is 1" in err
    assert slsk.fake.methods().count("torrent-add") == 0


def test_cancel_stops_a_running_get_and_keeps_what_arrived(slsk):
    """source: spec proposals/porter.md W3 (cancel id= stops the detached download) and guard 5 (nothing is deleted)"""
    iid = _get(slsk, hold=True, first=20)
    _until(lambda: _state(iid) == "running" and (tx.inbox_root() / iid / "01 Song.mp3.incomplete").exists())
    child = slsk.slsk.calls()[-1]["pid"]
    pid = ss.live_status(iid)["pid"]
    code, out, err = run("cancel", "--id", iid, "--by", "porter")
    assert code == 0 and out.startswith(f"cancelled get {iid}"), err
    assert _gone(child) and _gone(pid)
    s = ss.live_status(iid)
    assert (s["state"], s["reason"]) == ("failed", "cancelled")
    assert (tx.inbox_root() / iid / "01 Song.mp3.incomplete").stat().st_size == 20
    assert not (ss.soulseek_dir() / iid / ss.CONF_NAME).exists()
    assert "nothing to cancel" in run("cancel", "--id", iid)[1]


def test_a_get_outlives_the_process_that_started_it_and_never_orphans_sockseek(slsk, monkeypatch):
    """source: spec proposals/porter.md W3 (survive the J2 runner: the detached process is tracked; a dead supervisor never leaves sockseek running)"""
    _vault(monkeypatch, slsk.cfg)
    _searched(slsk, [item("01 Song.mp3", size=len(MP3))])
    slsk.slsk.plan({"content": MP3.hex(), "hold": True, "first": 10})
    # the get in a process group of its own, as a durable step runs one; the runner then stops that group
    step = subprocess.Popen([sys.executable, "-P", "-m", "xlii.instrument_scripts.sockseek", "get", "--result", "r1",
                             "--search", "s1", "--by", "owner"], env=dict(os.environ),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    out, err = step.communicate(timeout=30)
    assert step.returncode == 0, err
    with contextlib.suppress(ProcessLookupError):
        os.killpg(step.pid, signal.SIGKILL)
    (iid,) = ss._gets()
    _until(lambda: ss.live_status(iid).get("child"), what="sockseek to start")
    s = ss.live_status(iid)
    assert s["pgid"] != step.pid and ss.alive(s["pid"], s["pid_start"]) and ss.alive(s["child"], s["child_start"])
    assert run("status", "--id", iid)[1].startswith("running · ")
    # the supervisor killed outright (the machine, the runner's unit): sockseek dies with it
    os.kill(s["pid"], signal.SIGKILL)
    _until(lambda: _gone(s["child"]), what="sockseek to die with its supervisor")
    s = ss.live_status(iid)
    assert s["state"] == "failed" and "its supervisor stopped" in s["reason"]
    assert not (ss.soulseek_dir() / iid / ss.CONF_NAME).exists()


def test_cleaning_porters_area_stops_the_download(slsk):
    """source: spec proposals/porter.md W3 (the detached process is killed if porter's area is cleaned)"""
    import shutil

    iid = _get(slsk, hold=True, first=10)
    _until(lambda: (tx.inbox_root() / iid / "01 Song.mp3.incomplete").exists(), what="sockseek to start")
    _until(lambda: ss.live_status(iid).get("child"), what="the supervisor to report")
    s = ss.live_status(iid)
    shutil.rmtree(tx.inbox_root() / iid)
    _until(lambda: _gone(s["child"]) and _gone(s["pid"]), what="the download to stop")
    assert ss.live_status(iid)["reason"] == "its inbox folder was removed — sockseek stopped"


# --------------------------------------------------------------------------- #
#  the hand-off: fetch-for-soulseek, end to end
# --------------------------------------------------------------------------- #

def _roster(box) -> None:
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={"dj": Seat(name="dj"), "porter": Seat(name="porter", agent_desk=True, traffic=True)}),
                box.cfg / "roster.json")


def _real_steps(monkeypatch) -> None:
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)


@pytest.mark.parametrize("content,copied,held", [(MP3, ["01 Song.mp3"], 0), (PE, [], 1)], ids=["mp3", "pe-in-mp3"])
def test_get_for_dj_waits_hands_off_the_checked_file_and_tells_dj(slsk, monkeypatch, tmp_path, content, copied, held):
    """source: spec proposals/porter.md W3 (get for=dj → wait on status → the W1 coded hand-off over the inbox dir → dj told, counts only; a PE in an .mp3 is held)"""
    from tests.test_job_runs_teamwork import _calls, fake_seat

    _real_steps(monkeypatch)
    _roster(slsk)
    monkeypatch.setenv("FAKE_SEAT_DIR", str(tmp_path / "seat"))
    seat_state = fake_seat(tmp_path, monkeypatch)
    iid = _get(slsk, content=content, hold=True, first=10, seat="dj")
    (rec,) = job_runs.list_records()
    assert (rec["name"], rec["run"]["args"]) == ("fetch-for-soulseek", {"inbox": iid, "seat": "dj"})
    assert [s["id"] for s in rec["run"]["steps"]] == ["wait-done", "handoff", "tell"]
    posted = _ledger()[-1]
    assert (posted["verb"], posted["inbox"], posted["for"], posted["job"]) == ("fetch-for", iid, "dj", rec["id"])
    now = time.time()
    (ran,) = job_runs.run_due(now=now)
    assert ran["state"] == "waiting" and ran["retry"]["last_error"].startswith("running · "), ran
    assert not tx.downloads_dir("dj").exists()
    slsk.slsk.go()
    _until(lambda: _state(iid) == "done", what="done")
    (ran,) = job_runs.run_due(now=now + 120)                 # a later runner pass: the job finds the get done
    assert ran["state"] == "done", ran
    assert ran["last"] == f"handed off {len(copied)}, held {held} — names in porter's ledger"
    got = sorted(os.listdir(tx.downloads_dir("dj"))) if tx.downloads_dir("dj").exists() else []
    assert got == copied
    if copied:
        assert (tx.downloads_dir("dj") / copied[0]).read_bytes() == content
    (told,) = _calls(seat_state)
    assert told["ask"] == f"Your file is in downloads/ — porter handed off {len(copied)}, held {held} — names in porter's ledger."
    entry = _ledger()[-1]
    assert (entry["verb"], entry["inbox"], entry["job"]) == ("handoff", iid, rec["id"])
    if held:
        assert entry["held"] == [{"file": "01 Song.mp3", "reason": "its first bytes are a Windows executable (MZ), not .mp3"}]
    assert (tx.inbox_root() / iid / "01 Song.mp3").read_bytes() == content          # the inbox is untouched


def test_a_failed_get_fails_its_job_by_name_and_a_forged_job_cannot_hand_off(slsk, monkeypatch):
    """source: invariant only the fetch-for-soulseek job an owner-approved get posted hands off; a failed get fails its job by name"""
    from xlii.tasks.store import load_stock_pipeline

    _real_steps(monkeypatch)
    _roster(slsk)
    bad = _get(slsk, exit_=1, seat="dj")
    _until(lambda: _state(bad) == "failed", what="the get to fail")
    (ran,) = job_runs.run_due()
    assert ran["state"] == "failed" and "failed · the user did not send the file — sockseek gave up (exit 1)" in ran["error"], ran
    good = _get(slsk)                                     # no for=: no job
    _until(lambda: _state(good) == "done", what="done")
    assert len(job_runs.list_records()) == 1
    forged = job_runs.post(load_stock_pipeline("fetch-for-soulseek"), {"inbox": good, "seat": "dj"},
                           project_root=tx.porter_area(), xli_dir=None, options={"yes": True, "confirm_shell": True})
    (ran,) = job_runs.run_due()
    assert ran["id"] == forged["id"] and ran["state"] == "failed"
    assert "was not posted by an owner-approved get" in ran["error"], ran
    assert not tx.downloads_dir("dj").exists()
    code, out, err = run("handoff", "--id", good, "--to", "dj", "--by", "owner")      # the owner's own line
    assert code == 0 and "handed off 1 file(s) to dj: downloads/01 Song.mp3" in out, err


# --------------------------------------------------------------------------- #
#  the traffic gate, the run config, the card
# --------------------------------------------------------------------------- #

def test_dj_never_holds_the_sockseek_card(tmp_path):
    """source: spec proposals/porter.md guard 1 (one seat holds the traffic cards: dj can't call sockseek)"""
    from tests.helpers import make_tool_ctx
    from tests.test_porter import _agent, _house
    from xlii.tool_handlers.instruments import t_propose_play

    dj = _agent(tmp_path, _house("dj"), ["mpv", "sockseek"])
    assert dj._turn_subscriptions() == ["mpv"]
    porter = _agent(tmp_path, _house("porter", seat_traffic=True), ["transmission", "prowlarr", "sockseek"])
    assert porter._turn_subscriptions() == ["transmission", "prowlarr", "sockseek"]
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["sockseek"])
    ctx.seat_name, ctx.turn_question = "dj", "get r1"
    res = t_propose_play(ctx, {"instrument": "sockseek", "steps": [{"action": "get", "params": {"result": "r1"}}]})
    assert res.is_error and "only the traffic seat (porter) proposes it" in res.content


def test_the_run_config_shares_nothing_and_listens_on_the_owners_fixed_port(slsk):
    """source: spec proposals/porter.md W3 (the run config shares NOTHING and uses a fixed listen port from config)"""
    def parse(text: str) -> dict:
        # sockseek's own reading (ConfigManager.ParseConfigFile): the first = splits, trimmed, one pair of quotes off
        out = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            k, v = (x.strip() for x in line.split("=", 1))
            out[k] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
        return out

    conf = parse(ss.conf_text(USER, PASSWORD, ss.listen_port()))
    assert conf == {"username": USER, "password": PASSWORD, "listen-port": "49998", "shared-files": "0",
                    "shared-folders": "0", "no-write-index": "true"}
    slsk.config(soulseek_listen_port=0)
    assert parse(ss.conf_text(USER, PASSWORD, ss.listen_port()))["no-listen"] == "true"
    assert "listen-port" not in parse(ss.conf_text(USER, PASSWORD, 0))
    with pytest.raises(Exception, match="control character or a line break"):
        ss.conf_text(USER, "x\nshared-folders = 1", 1)
    _searched(slsk, [item("a.mp3")])
    argv = slsk.slsk.calls()[-1]["argv"]
    assert not [a for a in argv if a.startswith("--") and ("share" in a or "listen" in a)]


def test_the_card_is_a_traffic_card_whose_intakes_are_plan_and_passes_the_lint():
    """source: spec proposals/porter.md W3 (the sockseek traffic card: search observe, get and handoff the owner's approve)"""
    from xlii.plugin import Plugin, lint_plugins
    from xlii.seat_caps import is_traffic_card
    from xlii.tasks.store import load_stock_pipeline

    assert is_traffic_card("sockseek")
    m = Plugin(id="sockseek").manifest()
    assert {a.id for a in m.actions if m.needs_plan(a)} == {"get", "handoff"}
    assert {a.id for a in m.actions} == {"search", "results", "get", "status", "cancel", "handoff"}
    assert m.probe == {"binary": "sockseek"}
    finding = next(f for f in lint_plugins() if f.plugin_id == "sockseek" and f.origin == "stock")
    assert finding.problems == []
    assert not any("PASSWORD" in str(x) or "SOULSEEK" in str(x) for a in m.actions for x in (a.argv or []))
    task = load_stock_pipeline("fetch-for-soulseek")
    assert [s.id for s in task.steps] == ["wait-done", "handoff", "tell"]
    assert ss.check_params("get", {"result": "r1", "for": "porter"}).endswith("never back to porter")
    assert ss.check_params("status", {"id": "../x"}).startswith("an id is")
    assert ss.check_params("search", {"query": "--config /tmp/x"}).startswith("a query never starts with -")


def test_no_seat_or_tool_opens_porters_soulseek_folder(slsk):
    """source: invariant the Soulseek run folder (status, the run config with the login, sockseek's HOME) is behind every wall the ledger is"""
    from tests.test_porter import dispatch_tool_call
    from tests.helpers import make_tool_ctx
    from xlii.instrument_run import _seal_refusal
    from xlii.seat_caps import command_hits_denylist, refuse_path

    iid = _get(slsk, hold=True, first=10)
    run_dir = ss.soulseek_dir() / iid
    _until(lambda: (run_dir / ss.CONF_NAME).exists() and ss.live_status(iid).get("child"), what="the run")
    for p in (ss.soulseek_dir(), run_dir / ss.CONF_NAME, run_dir / ss.STATUS_NAME, ss.soulseek_dir() / "home"):
        assert "porter's Soulseek state" in (refuse_path(p) or ""), p
        assert _seal_refusal(str(p), "path", seat="dj") and _seal_refusal(str(p), "path", seat="owner"), p
    for cmd in (f"cat {run_dir / ss.CONF_NAME}", "cat ~/.xlii/agents/porter/soulseek/*/sockseek.conf",
                f"echo x > {run_dir / ss.STATUS_NAME}"):
        assert command_hits_denylist(cmd), cmd
    ctx = make_tool_ctx(tx.porter_area())
    res = dispatch_tool_call(ctx, "read_file", {"path": f"soulseek/{iid}/{ss.CONF_NAME}"})
    assert res.is_error and "porter's" in res.content, res.content
    slsk.slsk.go()
    _until(lambda: _state(iid) == "done", what="done")
    assert not (run_dir / ss.CONF_NAME).exists()


# --------------------------------------------------------------------------- #
#  review 2026-10-17: H1 a folder link, M1 a dead get's config, M2 the
#  supervisor's scrub, M3 one run at a time, L1 a lone surrogate, L2 the claim,
#  L3 the search sweep's start time
# --------------------------------------------------------------------------- #

def test_a_path_sockseek_would_read_as_a_folder_is_never_an_r_id(slsk):
    """source: spec proposals/porter.md W3 review H1 (a path ending in \\ makes the link a folder — an album job whose peer relpaths can leave --output-dir)"""
    out = _searched(slsk, [item("song.mp3\\", folder="@@music\\Artist"), item("x.mp3", folder="@@m\\..\\up"),
                           item("y.mp3", folder="@@m\\.\\here"), item("z.mp3", folder="@@m\\\\double"),
                           item("ok.mp3")])
    head, *rows = out.strip().splitlines()
    assert "1 result(s)" in head and "4 left out (no name a link can carry)" in head
    assert [r.split(" · ")[1] for r in rows] == ["ok.mp3"]
    for user, path in (("peer", "@@music\\Artist\\"), ("peer", "@@music/Artist/"), ("peer", "@@m\\..\\x.mp3")):
        with pytest.raises(ss.Refusal, match="never a folder"):
            ss.slsk_link(user, path)
    assert not ss.slsk_link("peer", "@@m\\a.mp3").endswith("/")


def test_a_download_that_is_not_one_plain_file_in_its_folder_is_never_done(slsk):
    """source: spec proposals/porter.md W3 review H1 (the supervisor's last check: the one file is a direct regular child of inbox/<id>/)"""
    d = slsk.tmp / "inboxlike"
    d.mkdir()
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        (d / "sub").mkdir()
        (d / "sub" / "a.mp3").write_bytes(MP3)
        assert not ss._direct_file(dfd, len(MP3))                         # in a folder
        (d / "sub" / "a.mp3").rename(d / "a.mp3")
        (d / "sub").rmdir()
        assert ss._direct_file(dfd, len(MP3))
        (d / "a.mp3").rename(slsk.tmp / "elsewhere.mp3")
        (d / "a.mp3").symlink_to(slsk.tmp / "elsewhere.mp3")
        assert not ss._direct_file(dfd, len(MP3))                         # a link
    finally:
        os.close(dfd)
    assert ss._final_reason(0, len(MP3), 1, 0, len(MP3), "", direct=False).startswith("what arrived is not one")


def test_a_get_whose_supervisor_was_killed_loses_its_config_at_the_next_search(slsk):
    """source: spec proposals/porter.md W3 review M1 (a SIGKILLed supervisor left its 0600 config with the password; the sweeps read every get)"""
    iid = _get(slsk, hold=True, first=10)
    _until(lambda: ss._status_of(iid).get("child"), what="sockseek to start")
    s = ss._status_of(iid)
    os.kill(s["pid"], signal.SIGKILL)
    _until(lambda: _gone(s["child"]), what="sockseek to die with its supervisor")
    _until(_run_lock_free, what="the killed supervisor to let go of the run lock")
    conf = ss.soulseek_dir() / iid / ss.CONF_NAME
    assert conf.exists() and ss._status_of(iid)["state"] == "running"     # nothing has looked yet
    slsk.slsk.plan({"results": []})
    assert run("search", "--query", "y")[0] == 0
    assert not conf.exists() and ss._status_of(iid)["state"] == "failed"
    # and a bare status reads every get, not only the ten it shows
    iids = []
    for _ in range(2):
        iids.append(_get(slsk, hold=True, first=10))
        _until(lambda: ss._status_of(iids[-1]).get("child"), what="sockseek to start")
        os.kill(ss._status_of(iids[-1])["pid"], signal.SIGKILL)
        _until(lambda: not ss.alive(ss._status_of(iids[-1])["pid"], None), what="the supervisor to die")
        _until(_run_lock_free, what="the killed supervisor to let go of the run lock")
    code, out, _e = run("status")
    assert code == 0 and all(ss._status_of(i)["state"] == "failed" for i in iids)
    assert not any((ss.soulseek_dir() / i / ss.CONF_NAME).exists() for i in iids)


def test_the_supervisor_scrubs_the_login_from_what_sockseek_said(slsk):
    """source: spec proposals/porter.md W3 review M2 (the supervisor never filled the scrub, so "Logging in as <user>.." reached status.json)"""
    slsk.slsk.plan({"results": [item("01 Song.mp3", size=len(MP3))]})
    assert run("search", "--query", "q")[0] == 0
    slsk.slsk.plan({"content": MP3.hex(), "exit": 1, "say": ["peer refused: {user} is not allowed here"]})
    code, out, err = run("get", "--result", "r1", "--search", "s1", "--by", "owner")
    assert code == 0, err
    iid = out.split("started get ", 1)[1].split(":", 1)[0]
    _until(lambda: _state(iid) == "failed", what="the get to fail")
    raw = (ss.soulseek_dir() / iid / ss.STATUS_NAME).read_text()
    assert USER not in raw and "[secret] is not allowed here" in raw and "Logging in as" not in raw
    fresh = subprocess.run([sys.executable, "-P", "-m", "xlii.instrument_scripts.sockseek", "status", "--id", iid],
                           capture_output=True, text=True, env=dict(os.environ), timeout=30)
    assert fresh.stdout.startswith("failed · ") and USER not in fresh.stdout + fresh.stderr


def test_one_soulseek_run_at_a_time_on_porters_account(slsk):
    """source: spec proposals/porter.md W3 review M3 (one account: a second login kicks the first, and runs share the listen port — a run lock, refused by name, no queue)"""
    iid = _get(slsk, hold=True, first=10)
    _until(lambda: ss.live_status(iid).get("child") and len(slsk.slsk.calls()) == 2,   # the search + the get's own
           what="sockseek to start")                                              # call (the fake logs it a beat later)
    calls = len(slsk.slsk.calls())
    code, _o, err = run("search", "--query", "other")
    assert code == 1 and f"a Soulseek get is running ({iid})" in err and f"cancel id={iid}" in err
    assert "one Soulseek run at a time on porter's account" in err
    code, _o, err = run("get", "--result", "r1", "--search", "s1", "--by", "owner")
    assert code == 1 and f"a Soulseek get is running ({iid})" in err
    assert len(slsk.slsk.calls()) == calls and len(ss._gets()) == 1         # nothing ran, nothing was made
    assert run("cancel", "--id", iid)[0] == 0
    slsk.slsk.plan({"results": [item("a.mp3")]})
    assert run("search", "--query", "after")[0] == 0                      # the account is free again


def test_a_lone_surrogate_in_a_name_is_counted_not_a_crash(slsk):
    """source: spec proposals/porter.md W3 review L1 (a JSON \\ud800 in a name crashed the search)"""
    slsk.slsk.box.joinpath("plan.json").write_text(json.dumps({"results": [item("ok.mp3"), item("bad\ud800.mp3"),
                                                                            item("x.mp3", user="u\udfff")]}))
    code, out, err = run("search", "--query", "x")
    assert code == 0, err
    assert "1 result(s)" in out and "2 left out (no name a link can carry)" in out


def test_one_supervisor_per_get_and_never_after_the_sweep(slsk):
    """source: spec proposals/porter.md W3 review L2 (supervise claims its run with O_EXCL; the starting sweep cannot be overwritten by a late running write)"""
    iid = _get(slsk, hold=True, first=10)
    _until(lambda: ss.live_status(iid).get("child") and len(slsk.slsk.calls()) == 2,   # the search + the get's own
           what="sockseek to start")                                              # call (the fake logs it a beat later)
    n = len(slsk.slsk.calls())
    code, _o, err = run("supervise", "--inbox", iid)
    assert code == 1 and "already claimed" in err and len(slsk.slsk.calls()) == n
    assert run("cancel", "--id", iid)[0] == 0
    # a get whose supervisor never came up: the sweep claims it, a late supervisor is refused
    dest = tx.new_inbox_dir()
    late = dest.name
    fd = ss._run_fd(late, create=True)
    try:
        ss._write_json(fd, ss.STATUS_NAME, {"state": "starting", "id": late, "created": time.time() - 3600,
                                            "size": 10, "cap": 10, "link": "slsk://p/x.mp3", "deadline": 0})
    finally:
        os.close(fd)
    s = ss.live_status(late)
    assert (s["state"], s["reason"]) == ("failed", "its supervisor never started")
    code, _o, err = run("supervise", "--inbox", late)
    assert code == 1 and "already claimed" in err and ss._status_of(late)["state"] == "failed"


def test_the_search_sweep_names_a_process_by_pid_and_start_time(slsk):
    """source: spec proposals/porter.md W3 review L3 (a recycled pid must not keep a dead search's config alive)"""
    mine = ss.soulseek_dir() / f"search-{os.getpid()}-1-0123abcd"            # this pid, another start time
    ss.soulseek_dir().mkdir(parents=True, exist_ok=True)
    mine.mkdir(mode=0o700)
    (mine / ss.CONF_NAME).write_text("password = x")
    slsk.slsk.plan({"results": []})
    assert run("search", "--query", "y")[0] == 0
    assert not mine.exists()


def test_porter_logs_in_as_porter_with_a_password_it_makes_once(slsk, monkeypatch):
    """source: owner 2026-10-17 "just tell it to use 'porter'" — Soulseek has no sign-up (the first login owns a name), so porter needs no login stored: it makes its password once and keeps it"""
    key = _vault(monkeypatch, slsk.cfg, slot={})
    slsk.slsk.plan({"results": [item("01 Song.mp3")]})
    code, out, err = _search_in_a_process()
    assert code == 0, err
    minted = _vault_slot(slsk.cfg, key).get("SOULSEEK_PASSWORD", "")
    assert len(minted) >= 24 and "SOULSEEK_USER" not in _vault_slot(slsk.cfg, key)
    assert _search_in_a_process()[0] == 0
    first, second = slsk.slsk.calls()
    for call in (first, second):
        assert 'username = "porter"' in call["conf"] and f'password = "{minted}"' in call["conf"]
        assert not any(minted in a for a in call["argv"])
    assert minted not in out and _vault_slot(slsk.cfg, key)["SOULSEEK_PASSWORD"] == minted
    monkeypatch.setattr(ss, "_SECRETS", set())
    assert REAL_CREDENTIALS() == ("porter", minted)           # read back, never minted twice
    assert ss.scrub(f"porter's account {minted}") == "porter's account [secret]"   # a public name is not scrubbed


def test_a_name_the_owner_stored_wins_and_keeps_porters_password(slsk, monkeypatch):
    """source: invariant a name stored in the vault replaces porter (someone else may own it); the minted password stays, and that name is scrubbed"""
    key = _vault(monkeypatch, slsk.cfg, slot={"SOULSEEK_USER": USER})
    slsk.slsk.plan({"results": [item("01 Song.mp3")]})
    code, out, err = _search_in_a_process()
    assert code == 0, err
    minted = _vault_slot(slsk.cfg, key)["SOULSEEK_PASSWORD"]
    (call,) = slsk.slsk.calls()
    assert f'username = "{USER}"' in call["conf"] and f'password = "{minted}"' in call["conf"]
    assert USER not in out and minted not in out


def test_a_sealed_vault_mints_nothing_and_refuses_by_name(slsk, monkeypatch):
    """source: invariant a password the vault cannot keep is never used — porter would lock itself out of its own name"""
    key = _vault(monkeypatch, slsk.cfg, slot={})
    from cryptography.fernet import Fernet

    import xlii.vault as vault

    monkeypatch.setenv(vault.ENV_VAR, Fernet.generate_key().decode())    # a key that is not this vault's
    slsk.slsk.plan({"results": [item("01 Song.mp3")]})
    code, out, err = _search_in_a_process()
    assert code != 0 and "no Soulseek password" in (out + err) and not slsk.slsk.calls()
    assert _vault_slot(slsk.cfg, key) == {}


def test_a_refused_login_tells_the_owner_the_name_is_someone_elses():
    """source: spec proposals/porter.md W3 (Soulseek: the first login owns a name — a refused login means pick another name)"""
    hint = ss._hint("Login failed: INVALIDPASS")
    assert "someone else's" in hint and "xlii auth set soulseek SOULSEEK_USER" in hint


def test_finish_records_ledger_before_publishing_terminal_status(slsk, monkeypatch):
    """source: live CI 2026-12-11 speak-easy #22 (a reader observing state=='done' must already find get-done in the ledger)"""
    iid = "20261213-000001-abcdef"
    run_dir = ss.soulseek_dir() / iid
    run_dir.mkdir(parents=True, mode=0o700)
    (run_dir / ss.STATUS_NAME).write_text(json.dumps({"id": iid, "state": "running", "result": "s1.r1"}))

    real_write = ss._write_json
    verbs_when_status_written: list[str] = []

    def _spy_write(dir_fd, name, doc):
        if name == ss.STATUS_NAME and doc.get("state") == "done":
            verbs_when_status_written.extend(e["verb"] for e in _ledger())
        return real_write(dir_fd, name, doc)

    monkeypatch.setattr(ss, "_write_json", _spy_write)
    ss._finish(iid, "done", bytes=len(MP3), files=1)
    assert "get-done" in verbs_when_status_written
    # A second _finish call must not duplicate the ledger entry.
    ss._finish(iid, "done", bytes=len(MP3), files=1)
    assert sum(1 for e in _ledger() if e.get("verb") == "get-done" and e.get("inbox") == iid) == 1
