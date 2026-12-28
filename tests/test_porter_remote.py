"""porter W4 (proposals/porter.md): ssh, sftp and ftp — files in and out over
the owner's remote connections through the ``transfer`` traffic card.

No test reaches a real host. FTP is pyftpdlib on 127.0.0.1 (port 0), as
tests/test_remotefs.py runs it; SFTP is a FAKE ``paramiko`` module put in
``sys.modules`` (CI has no paramiko, and the remote handler imports it
lazily): its SFTP client serves a local folder, and its SSH client and
transport record every channel call, so the gate's "no exec channel" is a
spy, not a promise. HOME and XLII_CONFIG_DIR are throwaway (test_porter's
``porter_box``); the vault is a sealed throwaway or a stub.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from tests.test_porter import INJECTED, _ledger, porter_box  # noqa: F401 — a fixture
from xlii import job_runs, remotefs
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import transfer as tr
from xlii.instrument_scripts import transmission as tx

PASSWORD = "porter-Fake-Pass-7731"     # a fake login for the throwaway servers — never real
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 200
_REAL_VAULT_SECRET = remotefs._vault_secret         # before a fixture stubs it
PE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 200


# --------------------------------------------------------------------------- #
#  a fake paramiko: an SFTP client over a local folder, every channel spied
# --------------------------------------------------------------------------- #

class _Attrs:
    def __init__(self, st: os.stat_result, name: str = "") -> None:
        self.st_mode, self.st_size, self.filename = st.st_mode, st.st_size, name


class FakeSftp:
    """paramiko's SFTPClient as far as the sftp handler speaks it, over
    *root* (the login home). ``x`` mode is an ``O_EXCL`` create, as
    OpenSSH's sftp-server does it."""

    def __init__(self, root: Path, chan, box) -> None:
        self.root, self._chan, self.box = root, chan, box

    def _p(self, path: str) -> str:
        p = os.path.normpath(os.path.join(self.root, path or "."))
        assert p == str(self.root) or p.startswith(str(self.root) + os.sep), path
        return p

    def get_channel(self):
        return self._chan

    def listdir_attr(self, path="."):
        p = self._p(path)
        return [_Attrs(os.lstat(os.path.join(p, n)), n) for n in sorted(os.listdir(p))]

    def stat(self, path):
        return _Attrs(os.stat(self._p(path)))

    def lstat(self, path):
        return _Attrs(os.lstat(self._p(path)))

    def normalize(self, path):
        """SFTP realpath: the server resolves links (the login home is root)."""
        return os.path.realpath(self._p(path))

    def open(self, path, mode="r"):
        """paramiko's own flag rules (SFTPClient.open / BufferedFile._set_mode):
        r or + → READ; w, + or a → WRITE; w → CREATE|TRUNC; a → CREATE|APPEND;
        x → CREATE|EXCL. A file opened without WRITE refuses a write, as
        paramiko does ("File not open for writing")."""
        p = self._p(path)
        read = "r" in mode or "+" in mode
        write = "w" in mode or "+" in mode or "a" in mode
        flags = os.O_RDWR if read and write else os.O_WRONLY if write else os.O_RDONLY
        if "w" in mode:
            flags |= os.O_CREAT | os.O_TRUNC
        if "a" in mode:
            flags |= os.O_CREAT | os.O_APPEND
        if "x" in mode:
            flags |= os.O_CREAT | os.O_EXCL
            if self.box.race_create is not None:          # another client wins the name first
                Path(p).write_bytes(self.box.race_create)
        self.box.open_modes.append(mode)
        try:
            fd = os.open(p, flags, 0o644)
        except FileExistsError:
            raise OSError("Failure") from None                # paramiko: SSH_FX_FAILURE, no errno
        return _File(os.fdopen(fd, "r+b" if read and write else "wb" if write else "rb"), self.box,
                     readable=read, writable=write)

    def remove(self, path):
        os.remove(self._p(path))

    def mkdir(self, path):
        os.mkdir(self._p(path))

    def rmdir(self, path):
        os.rmdir(self._p(path))

    def close(self):
        pass


class _File:
    def __init__(self, fh, box, *, readable: bool = True, writable: bool = False) -> None:
        self.fh, self.box, self.readable, self.writable = fh, box, readable, writable

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.fh.close()

    def stat(self):
        a = _Attrs(os.fstat(self.fh.fileno()))
        if self.box.said_size is not None:                     # a server that understates the size
            a.st_size = self.box.said_size
        return a

    def read(self, n=-1):
        if not self.readable:
            raise OSError("File not open for reading")
        return self.fh.read(n)

    def write(self, data):
        if not self.writable:
            raise OSError("File not open for writing")
        self.fh.write(data)

    def close(self):
        self.fh.close()


class _Chan:
    def __init__(self, calls: list) -> None:
        self.calls = calls

    def invoke_subsystem(self, name):
        self.calls.append(("invoke_subsystem", name))

    def exec_command(self, command):
        self.calls.append(("channel.exec_command", command))
        raise AssertionError("an exec channel was opened")

    def invoke_shell(self):
        self.calls.append(("channel.invoke_shell",))
        raise AssertionError("a shell was opened")

    def get_pty(self, *a, **k):
        self.calls.append(("channel.get_pty",))
        raise AssertionError("a pty was asked for")

    def settimeout(self, _t):
        pass


class _Transport:
    def __init__(self, calls: list) -> None:
        self.calls = calls

    def open_session(self, *a, **k):
        self.calls.append(("open_session",))
        return _Chan(self.calls)

    def open_channel(self, kind, *a, **k):
        self.calls.append(("open_channel", kind))
        return _Chan(self.calls)


def fake_paramiko(box) -> types.ModuleType:
    mod = types.ModuleType("paramiko")
    mod.MissingHostKeyPolicy = object

    class SSHClient:
        def __init__(self) -> None:
            self._t = _Transport(box.ssh_calls)

        def load_system_host_keys(self):
            pass

        def load_host_keys(self, _path):
            pass

        def set_missing_host_key_policy(self, _p):
            pass

        def connect(self, host, **kw):
            box.ssh_calls.append(("connect", host, kw.get("username")))
            box.logins.append(kw.get("password"))
            if box.sftp_refuse:
                raise RuntimeError(f"Authentication failed for {kw.get('username')} with {kw.get('password')}")

        def get_transport(self):
            return self._t

        def open_sftp(self):
            chan = self._t.open_session()          # paramiko's own way: a session channel, the sftp subsystem
            chan.invoke_subsystem("sftp")
            return FakeSftp(box.sftp_home, chan, box)

        def exec_command(self, *a, **k):
            box.ssh_calls.append(("exec_command", a))
            raise AssertionError("exec_command was called")

        def invoke_shell(self, *a, **k):
            box.ssh_calls.append(("invoke_shell",))
            raise AssertionError("invoke_shell was called")

        def close(self):
            pass

    mod.SSHClient = SSHClient
    return mod


# --------------------------------------------------------------------------- #
#  the box: porter_box + an ftp server, a fake sftp, two connections
# --------------------------------------------------------------------------- #

@pytest.fixture
def rbox(porter_box, tmp_path, monkeypatch):  # noqa: F811 — test_porter's fixture: HOME and config dir
    pytest.importorskip("pyftpdlib")
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import FTPServer

    box = porter_box
    box.ftp_home, box.sftp_home = tmp_path / "ftp-home", tmp_path / "sftp-home"
    box.ftp_home.mkdir()
    box.sftp_home.mkdir()
    authorizer = DummyAuthorizer()
    authorizer.add_user("porter", PASSWORD, str(box.ftp_home), perm="elradfmwMT")

    class Handler(FTPHandler):
        pass

    Handler.authorizer = authorizer
    server = FTPServer(("127.0.0.1", 0), Handler)
    port = server.socket.getsockname()[1]
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            server.ioloop.loop(0.05, blocking=False)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    box.ssh_calls, box.logins = [], []
    box.said_size = box.race_create = None
    box.open_modes = []
    box.sftp_refuse = False
    monkeypatch.setitem(sys.modules, "paramiko", fake_paramiko(box))
    monkeypatch.setattr("xlii.remote_handlers.sftp.known_hosts_path", lambda: box.cfg / "known_hosts")
    box.conns = {"nas": {"protocol": "sftp", "host": "nas.lan", "port": 22, "user": "porter", "vault_ref": "nas"},
                 "site": {"protocol": "ftp", "host": "127.0.0.1", "port": port, "user": "porter", "vault_ref": "site"},
                 "box": {"protocol": "webdav", "base_url": "https://dav.example", "vault_ref": "box"}}

    def config(**over):
        (box.cfg / "config.json").write_text(json.dumps({"transmission_rpc_port": box.fake.port,
                                                          "ftp_connections": box.conns, **over}))

    box.config = config
    config()
    monkeypatch.setattr("xlii.remotefs._vault_secret", lambda ref: PASSWORD if ref else None)
    monkeypatch.setattr(tr, "_SECRETS", set())
    yield box
    stop.set()
    thread.join(timeout=5)
    server.close_all()


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = tr.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _inbox_folders() -> list[Path]:
    return sorted(tx.inbox_root().iterdir()) if tx.inbox_root().exists() else []


def _pulled(out: str) -> str:
    return out.split(" as pull ", 1)[1].split(" ", 1)[0]


def _roster(box) -> None:
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={"dj": Seat(name="dj"), "porter": Seat(name="porter", agent_desk=True, traffic=True)}),
                box.cfg / "roster.json")


def _in_process_door(monkeypatch) -> list:
    """The door's subprocess.run, spied: the transfer script runs in-process
    and every argv + env it was handed is kept."""
    seen: list = []
    real = subprocess.run

    def fake_run(argv, *a, **k):
        if "xlii.instrument_scripts.transfer" not in argv:
            return real(argv, *a, **k)
        seen.append((list(argv), dict(k.get("env") or {})))
        i = argv.index("xlii.instrument_scripts.transfer")
        code, out, err = run(*argv[i + 1:])
        return subprocess.CompletedProcess(argv, code, out, err)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return seen


def _seat_file(seat: str, name: str, data: bytes, where: str = "downloads") -> Path:
    from xlii.project_paths import agent_home

    p = agent_home(seat) / where / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# --------------------------------------------------------------------------- #
#  the W4 gate
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("conn,home", [("nas", "sftp_home"), ("site", "ftp_home")], ids=["sftp", "ftp"])
def test_a_push_to_an_existing_remote_name_is_refused(rbox, conn, home):
    """source: spec proposals/porter.md W4 gate (a push to an existing remote name is refused)"""
    remote = getattr(rbox, home)
    (remote / "backups").mkdir()
    (remote / "backups" / "a.mp3").write_bytes(b"the owner's file")
    src = _seat_file("dj", "a.mp3", MP3)
    scheme = "sftp" if conn == "nas" else "ftp"
    code, _out, err = run("push", "--file", str(src), "--to", f"{scheme}://{conn}/backups/a.mp3", "--by", "owner")
    assert code == 1 and f"{scheme}://{conn}/backups/a.mp3 exists — porter never writes over a remote file" in err
    assert (remote / "backups" / "a.mp3").read_bytes() == b"the owner's file"
    assert sorted(os.listdir(remote / "backups")) == ["a.mp3"]
    # a new name goes through, and a second push of it is refused the same way
    code, out, err = run("push", "--file", str(src), "--to", f"{scheme}://{conn}/backups/b.mp3", "--by", "owner")
    assert code == 0 and "a new file; nothing on the remote was written over" in out, err
    assert (remote / "backups" / "b.mp3").read_bytes() == MP3
    assert sorted(os.listdir(remote / "backups")) == ["a.mp3", "b.mp3"]          # no temporary left behind
    assert run("push", "--file", str(src), "--to", f"{scheme}://{conn}/backups/b.mp3", "--by", "owner")[0] == 1
    verbs = [e["verb"] for e in _ledger()]
    assert verbs == ["refused-exists", "push", "push-done", "refused-exists"]


def test_the_sftp_create_is_exclusive_so_a_name_taken_after_the_check_is_never_written_over(rbox, monkeypatch):
    """source: invariant an sftp push creates the remote name with O_EXCL, so a file made after the exists check is still never replaced"""
    (rbox.sftp_home / "up").mkdir()
    src = _seat_file("dj", "a.mp3", MP3)
    rbox.race_create = b"another client's file"        # appears between porter's check and its open
    code, _out, err = run("push", "--file", str(src), "--to", "sftp://nas/up/a.mp3", "--by", "owner")
    assert code == 1 and "exists — porter never writes over a remote file" in err, err
    assert (rbox.sftp_home / "up" / "a.mp3").read_bytes() == b"another client's file"
    assert _ledger()[-1]["verb"] == "push-failed"


def test_the_ftp_push_renames_into_place_only_while_the_name_is_free(rbox, monkeypatch):
    """source: spec porter W4 brief (ftp: upload to a unique temp name plus a no-clobber check; the residual race named in porter.md)"""
    import ftplib

    (rbox.ftp_home / "up").mkdir()
    src = _seat_file("dj", "a.mp3", MP3)
    real = ftplib.FTP.storbinary
    seen: list = []

    def racing(self, cmd, fp, *a, **k):
        seen.append(cmd)
        res = real(self, cmd, fp, *a, **k)
        (rbox.ftp_home / "up" / "a.mp3").write_bytes(b"made while porter sent")
        return res

    monkeypatch.setattr(ftplib.FTP, "storbinary", racing)
    code, _out, err = run("push", "--file", str(src), "--to", "ftp://site/up/a.mp3", "--by", "owner")
    assert code == 1 and "exists" in err, err
    assert len(seen) == 1 and seen[0].startswith("STOR up/.xlii-push-") and seen[0].endswith(".part")
    assert (rbox.ftp_home / "up" / "a.mp3").read_bytes() == b"made while porter sent"
    assert os.listdir(rbox.ftp_home / "up") == ["a.mp3"]                 # porter's temporary was deleted


@pytest.mark.parametrize("conn", ["nas", "site"], ids=["sftp", "ftp"])
def test_a_pull_lands_in_the_quarantine_never_straight_in_a_seats_folder(rbox, conn):
    """source: spec proposals/porter.md W4 gate (a pull lands in the quarantine, never straight in a seat's folder)"""
    _roster(rbox)
    home = rbox.sftp_home if conn == "nas" else rbox.ftp_home
    (home / "music").mkdir()
    (home / "music" / "01 Song.mp3").write_bytes(MP3)
    scheme = "sftp" if conn == "nas" else "ftp"
    code, out, err = run("pull", "--from", f"{scheme}://{conn}/music/01 Song.mp3", "--by", "owner", "--for", "dj")
    assert code == 0, err
    iid = _pulled(out)
    (folder,) = _inbox_folders()
    assert folder.name == iid and os.listdir(folder) == ["01 Song.mp3"]
    landed = folder / "01 Song.mp3"
    st = landed.lstat()
    assert landed.read_bytes() == MP3 and stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    assert stat.S_IMODE(st.st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not tx.downloads_dir("dj").exists()                     # the seat's folder is reached only by the hand-off
    (rec,) = job_runs.list_records()
    assert (rec["name"], rec["run"]["args"]) == ("fetch-for-remote", {"inbox": iid, "seat": "dj"})
    verbs = [(e["verb"], e.get("inbox")) for e in _ledger()]
    assert verbs == [("pull", iid), ("pull-done", iid), ("fetch-for", iid)]


def test_no_verb_reaches_an_ssh_exec_channel(rbox, monkeypatch):
    """source: spec proposals/porter.md W4 gate (no verb reaches an ssh exec channel, spied)"""
    _roster(rbox)
    (rbox.sftp_home / "music").mkdir()
    (rbox.sftp_home / "music" / "a.mp3").write_bytes(MP3)
    (rbox.sftp_home / "up").mkdir()
    src = _seat_file("dj", "b.mp3", MP3)
    for argv in (("ls", "--address", "sftp://nas/music", "--by", "porter"),
                 ("stat", "--address", "sftp://nas/music/a.mp3", "--by", "porter"),
                 ("pull", "--from", "sftp://nas/music/a.mp3", "--by", "owner"),
                 ("push", "--file", str(src), "--to", "sftp://nas/up/b.mp3", "--by", "owner"),
                 ("push", "--file", str(src), "--to", "sftp://nas/up/b.mp3", "--by", "owner"),     # refused: exists
                 ("pull", "--from", "sftp://nas/music/none.mp3", "--by", "owner")):               # refused: missing
        run(*argv)
    iid = _inbox_folders()[0].name
    assert run("handoff", "--id", iid, "--to", "dj", "--by", "owner")[0] == 0
    kinds = {c[0] for c in rbox.ssh_calls}
    assert kinds == {"connect", "open_session", "invoke_subsystem"}, rbox.ssh_calls
    assert {c for c in rbox.ssh_calls if c[0] == "invoke_subsystem"} == {("invoke_subsystem", "sftp")}
    assert not hasattr(tr.FilesOnly, "run") and "run" not in tr.FilesOnly.__slots__


# --------------------------------------------------------------------------- #
#  the owner's approve, porter only
# --------------------------------------------------------------------------- #

def test_plan_verbs_refuse_from_a_seat_and_nothing_reaches_the_remote(rbox, tmp_path):
    """source: spec proposals/porter.md guard 2 (every intake — and W4's push — is the owner's approve)"""
    from tests.helpers import make_tool_ctx
    from xlii.tool_handlers.plugins import t_plugin_call

    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    src = _seat_file("dj", "b.mp3", MP3)
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["transfer"])
    ctx.traffic, ctx.seat_name = True, "porter"
    for action, params in (("pull", {"from": "ftp://site/a.mp3"}),
                           ("push", {"file": str(src), "to": "ftp://site/b.mp3"}),
                           ("handoff", {"id": "20261017-000000-abcdef", "to": "dj"})):
        res = t_plugin_call(ctx, {"plugin": "transfer", "action": action, "params": params})
        assert res.is_error and f"/play transfer {action}" in res.content, (action, res.content)
    for argv in (("pull", "--from", "ftp://site/a.mp3", "--by", "porter"),
                 ("push", "--file", str(src), "--to", "ftp://site/b.mp3", "--by", "porter"),
                 ("pull", "--from", "ftp://site/a.mp3")):
        code, _out, err = run(*argv)
        assert code == 1 and "the owner's approve" in err, argv
    assert sorted(os.listdir(rbox.ftp_home)) == ["a.mp3"] and _inbox_folders() == [] and _ledger() == []


def test_the_owners_play_line_pulls_and_the_proposal_binds_to_the_ask(rbox, monkeypatch, tmp_path):
    """source: spec proposals/porter.md guard 7 (porter proposes only what the ask named; the owner's /play runs it)"""
    from tests.helpers import FakeConsole, make_tool_ctx
    from xlii.repl_cmds.play import _play_handler
    from xlii.tool_handlers.instruments import t_propose_play

    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["transfer"])
    ctx.traffic, ctx.seat_name = True, "porter"
    ctx.turn_question = "dj wants a song off the site"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "pull",
                                                                     "params": {"from": "ftp://site/a.mp3"}}]})
    assert res.is_error and "that remote address is not in the ask" in res.content
    ctx.turn_question = "pull ftp://site/a.mp3 for dj"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "pull",
                                                                     "params": {"from": "ftp://site/a.mp3",
                                                                                "for": "dj"}}]})
    assert not res.is_error, res.content
    assert "/play transfer pull from=ftp://site/a.mp3 for=dj" in res.content
    assert "into " + str(tx.inbox_root()) in res.content and "fetch-for-remote" in res.content
    src = _seat_file("dj", "b.mp3", MP3)
    ctx.turn_asker = "dj"                                  # dj handed the ask on (its ticket's asked_by)
    ctx.turn_question = f"push {src} please"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "push", "params": {
        "file": str(src), "to": "ftp://site/b.mp3"}}]})
    assert res.is_error and "that remote address is not in the ask" in res.content
    ctx.turn_question = f"push {src} to ftp://site/b.mp3"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "push", "params": {
        "file": str(src), "to": "ftp://site/b.mp3"}}]})
    assert not res.is_error, res.content
    assert "asker=dj" in res.content and f"push {src} · {len(MP3)} B → ftp://site/b.mp3" in res.content
    assert "for dj's ask" in res.content
    assert sorted(os.listdir(rbox.ftp_home)) == ["a.mp3"]                    # a proposal sends nothing
    _in_process_door(monkeypatch)
    console = FakeConsole()
    _play_handler("/play transfer pull from=ftp://site/a.mp3", {"console": console})
    assert "pulled ftp://site/a.mp3" in console.text, console.text
    (folder,) = _inbox_folders()
    assert (folder / "a.mp3").read_bytes() == MP3


def test_dj_never_holds_the_transfer_card(rbox, tmp_path):
    """source: spec proposals/porter.md guard 1 (one seat holds the traffic cards: dj can't call transfer)"""
    from tests.helpers import make_tool_ctx
    from tests.test_porter import _agent, _house
    from xlii.tool_handlers.instruments import t_propose_play
    from xlii.tool_handlers.plugins import t_plugin_call

    dj = _agent(tmp_path, _house("dj"), ["mpv", "transfer"])
    assert dj._turn_subscriptions() == ["mpv"]
    porter = _agent(tmp_path, _house("porter", seat_traffic=True), ["transmission", "prowlarr", "sockseek", "transfer"])
    assert porter._turn_subscriptions() == ["transmission", "prowlarr", "sockseek", "transfer"]
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["transfer"])
    ctx.seat_name, ctx.turn_question = "dj", "pull ftp://site/a.mp3"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "pull",
                                                                     "params": {"from": "ftp://site/a.mp3"}}]})
    assert res.is_error and "only the traffic seat (porter) proposes it" in res.content
    res = t_plugin_call(ctx, {"plugin": "transfer", "action": "ls", "params": {"address": "ftp://site"}})
    assert res.is_error and rbox.logins == []
    code, _out, err = run("ls", "--address", "ftp://site", "--by", "dj")      # the script itself, run as dj
    assert code == 1 and "asks porter" in err


# --------------------------------------------------------------------------- #
#  caps
# --------------------------------------------------------------------------- #

def test_the_size_cap_is_read_from_the_server_before_a_byte_and_from_the_bytes_as_they_arrive(rbox):
    """source: spec porter W4 brief (pull under porter_gb_per_add: the remote size before, the bytes while copying)"""
    rbox.config(porter_gb_per_add=0.0000001)                  # 100 bytes
    (rbox.ftp_home / "big.mp3").write_bytes(MP3)               # 214 bytes
    code, _out, err = run("pull", "--from", "ftp://site/big.mp3", "--by", "owner")
    assert code == 1 and "over the cap porter_gb_per_add" in err, err
    assert _inbox_folders() == []                              # refused before any folder or byte
    assert _ledger()[-1] | {"time": ""} == {"time": "", "verb": "refused-over-cap", "from": "ftp://site/big.mp3",
                                             "size": len(MP3), "cap": "porter_gb_per_add", "cap_value": 1e-07,
                                             "by": "owner"}
    # a server that says 50 bytes and sends 214: stopped as the bytes arrive
    rbox.config(porter_gb_per_add=0.000001)                   # 1000 bytes
    rbox.said_size = 50
    (rbox.sftp_home / "liar.mp3").write_bytes(MP3)
    code, _out, err = run("pull", "--from", "sftp://nas/liar.mp3", "--by", "owner")
    assert code == 1 and "more bytes arrived than the server said it holds" in err, err
    (folder,) = _inbox_folders()
    assert os.listdir(folder) == ["liar.mp3.incomplete"]       # what arrived stays, never named as whole
    assert os.path.getsize(folder / "liar.mp3.incomplete") <= 50
    assert _ledger()[-1]["verb"] == "pull-failed"
    assert run("handoff", "--id", folder.name, "--to", "dj", "--by", "owner")[0] == 1


def test_pulls_share_the_day_cap_with_adds_and_gets(rbox):
    """source: spec proposals/porter.md guard 9 (at most N intakes a day — W4's pulls count with adds and gets)"""
    rbox.config(porter_adds_per_day=2)
    tx.ledger({"verb": "get", "inbox": "20261017-000000-aaaaaa"})          # a Soulseek get today
    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    assert run("pull", "--from", "ftp://site/a.mp3", "--by", "owner")[0] == 0
    code, _out, err = run("pull", "--from", "ftp://site/a.mp3", "--by", "owner")
    assert code == 1 and "2 intakes today — the cap porter_adds_per_day is 2" in err
    assert tx.adds_today() == 2 and len(_inbox_folders()) == 1


def test_a_push_over_the_cap_is_refused(rbox):
    """source: invariant a push sends at most porter_gb_per_add"""
    rbox.config(porter_gb_per_add=0.0000001)
    src = _seat_file("dj", "a.mp3", MP3)
    code, _out, err = run("push", "--file", str(src), "--to", "ftp://site/a.mp3", "--by", "owner")
    assert code == 1 and "over the cap porter_gb_per_add" in err
    assert os.listdir(rbox.ftp_home) == []


# --------------------------------------------------------------------------- #
#  names, links, the push rule
# --------------------------------------------------------------------------- #

def test_remote_names_are_fenced_links_stripped_and_control_characters_left_out(rbox, monkeypatch, tmp_path):
    """source: spec porter W4 brief (remote names are strangers' words: fence them, strip links, refuse control characters)"""
    from tests.helpers import make_tool_ctx
    from tests.test_porter import _FENCE
    from xlii.tool_handlers.plugins import t_plugin_call

    for name in ("plain.mp3", "evil\x1b[2Jname.mp3", "two\nlines.mp3", "rtl‮plm.mp3",
                 "see javascript:alert(1).mp3", f"{INJECTED}.mp3"):
        (rbox.sftp_home / name).write_bytes(b"x")
    (rbox.sftp_home / "sub").mkdir()
    code, out, err = run("ls", "--address", "sftp://nas", "--by", "porter")
    assert code == 0, err
    assert out.splitlines()[0] == ("sftp://nas · 1 folder(s), 3 file(s) · 3 left out (a name with a control "
                                   "character, or too long)")
    assert "javascript:" not in out and "[link removed]" in out and "\x1b" not in out and "‮" not in out
    assert "folder · sub/" in out and "file · plain.mp3 · 1 B" in out
    _in_process_door(monkeypatch)
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["transfer"])
    ctx.traffic, ctx.seat_name = True, "porter"
    res = t_plugin_call(ctx, {"plugin": "transfer", "action": "ls", "params": {"address": "sftp://nas"}})
    assert not res.is_error, res.content
    m = _FENCE.pattern.replace("transmission", "transfer")
    import re

    fence = re.search(m, res.content, re.S)
    assert fence and INJECTED in fence.group(2) and res.content[:fence.start()].count(INJECTED) == 0


@pytest.mark.parametrize("address,why", [
    ("sftp://nas/../etc/passwd", "no empty, . or .. part"),
    ("sftp://nas//etc/passwd", "no leading /"),
    ("sftp://nas/a\x07b.mp3", "control or format character"),
    ("sftp://me@nas/a.mp3", "not a connection name"),
    ("sftp://nas/music/", "name one file"),
    ("dav://box/a.mp3", "porter moves files over sftp and ftp"),
    ("remote://nas/a.mp3", "by its wire"),
    ("ftp://nas/a.mp3", "nas is a sftp connection — its address is sftp://nas/"),
    ("sftp://ghost/a.mp3", "no configured remote connection 'ghost'"),
    ("sftp://nas/a\\b.mp3", "a backslash"),
    ("sftp://nas/~root/.ssh/id_rsa", "no leading ~"),
])
def test_an_odd_remote_path_is_refused_before_anything_is_sent(rbox, address, why):
    """source: invariant a pull's remote path stays under the connection's login home and its wire is the scheme's"""
    code, _out, err = run("pull", "--from", address, "--by", "owner")
    assert code == 1 and why in err, err
    assert rbox.logins == [] and _inbox_folders() == []


def test_a_pull_never_writes_through_a_link_in_porters_area(rbox, tmp_path):
    """source: spec porter W4 brief (a pull never writes through links locally; one plain file)"""
    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    tx.porter_area().mkdir(parents=True)
    os.symlink(elsewhere, tx.inbox_root())
    code, _out, err = run("pull", "--from", "ftp://site/a.mp3", "--by", "owner")
    assert code == 1 and "is a link or not a folder" in err, err
    assert [p for p in elsewhere.rglob("*") if p.is_file()] == []


def _pushable(path, asker: str = "") -> bool:
    try:
        fd, _p, _size = tr.push_source(str(path), 10**9, asker=asker)
    except Refusal as e:
        assert "is not a file porter may push" in str(e), e
        return False
    os.close(fd)
    return True


def test_a_seats_ask_pushes_only_from_that_seats_own_area_or_the_owners_allowlist(rbox):
    """source: spec porter W4 review M1 (coordinator: a push for a seat's ask comes only from that seat's own downloads/ or desk/; porter_push_from is the owner's list)"""
    from xlii.project_paths import user_home

    home = user_home()
    own, own_desk = _seat_file("dj", "a.mp3", MP3), _seat_file("dj", "set.txt", b"x", where="desk")
    other = _seat_file("iris", "diary.md", b"private", where="desk")
    music = home / "Music" / "song.mp3"
    music.parent.mkdir()
    music.write_bytes(MP3)
    assert _pushable(own, "dj") and _pushable(own_desk, "dj")
    assert not _pushable(other, "dj") and not _pushable(music, "dj")
    assert not _pushable(own, "porter") and not _pushable(own, "house")
    assert not _pushable(music, "house")
    rbox.config(porter_push_from=["~/Music", str(home / ".xlii" / "agents" / "iris")])
    assert _pushable(music, "dj") and _pushable(music, "house")
    assert not _pushable(other, "dj")                 # an allowlisted folder holding ANOTHER seat's area
    (home / "Music" / ".private").mkdir()
    (home / "Music" / ".private" / "x.mp3").write_bytes(MP3)
    assert not _pushable(home / "Music" / ".private" / "x.mp3", "house")     # hidden below the listed folder
    (home / "Music" / "link.mp3").symlink_to(music)
    assert not _pushable(home / "Music" / "link.mp3", "house")


def test_the_owners_own_line_may_name_a_plain_home_path_and_never_a_secret(rbox, tmp_path):
    """source: spec porter W4 review M1 (the owner's own /play line, no asker=: a seat's area or a plain home path — never a hidden folder, the config dir, the vault or porter's area)"""
    from xlii.project_paths import user_home

    home = user_home()
    music = home / "Music" / "song.mp3"
    music.parent.mkdir(parents=True)
    music.write_bytes(MP3)
    for p in (_seat_file("dj", "a.mp3", MP3), _seat_file("iris", "notes.txt", b"hi", where="desk"), music):
        assert _pushable(p), p
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_ed25519").write_text("not a key")
    (rbox.cfg / "vault.enc").write_bytes(b"x")
    porter_inbox = tx.inbox_root() / "20261017-000000-abcdef"
    porter_inbox.mkdir(parents=True)
    (porter_inbox / "x.mp3").write_bytes(MP3)
    (home / "proj" / ".git").mkdir(parents=True)
    (home / "proj" / ".git" / "config").write_text("[core]")
    (home / "proj" / ".env").write_text("TOKEN=x")
    (home / "Music" / "link.mp3").symlink_to(home / ".ssh" / "id_ed25519")
    (home / "linkdir").symlink_to(home / ".ssh")
    os.link(home / ".ssh" / "id_ed25519", home / "Music" / "hard.txt")
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(MP3)
    (tx.porter_area() / "desk").mkdir(parents=True)
    (tx.porter_area() / "desk" / "page.md").write_text("porter's page")
    for p in (home / ".ssh" / "id_ed25519", rbox.cfg / "vault.enc", porter_inbox / "x.mp3",
              home / "proj" / ".git" / "config", home / "proj" / ".env", home / "Music" / "link.mp3",
              home / "linkdir" / "id_ed25519", home / "Music" / "hard.txt", outside,
              _seat_file("dj", ".memory", b"x", where="desk"), home / "Music", tx.porter_area() / "desk" / "page.md"):
        assert not _pushable(p), p


def test_a_refused_push_source_answers_one_line_whether_or_not_it_exists(rbox):
    """source: spec porter W4 review M1 (no existence or size oracle: a refused path answers one fixed line, no size before the rule passes)"""
    from xlii.project_paths import user_home

    docs = user_home() / "Documents"
    docs.mkdir()
    (docs / "taxes-2025.pdf").write_bytes(b"%PDF" + b"0" * 5000)
    answers = []
    for f in ("~/Documents/taxes-2025.pdf", "~/Documents/taxes-2024.pdf"):
        with pytest.raises(Refusal) as e:
            tr.push_source(f, 10**9, asker="house")
        answers.append(str(e.value).replace(f, "<f>"))
        preview = tr.preview_line("push", {"file": f, "to": "sftp://nas/x.pdf", "asker": "house"})
        assert preview.startswith("preview refused:") and "5.0 KB" not in preview and "5004" not in preview
    assert answers[0] == answers[1]
    assert "KB" not in answers[0] and "bytes" not in answers[0]


def test_a_push_never_creates_a_hidden_remote_name_or_a_remote_folder(rbox):
    """source: invariant a push never creates a hidden name (.ssh/authorized_keys, .bashrc) or a folder on a remote"""
    src = _seat_file("dj", "a.mp3", MP3)
    for to, why in (("sftp://nas/.ssh/authorized_keys", "hidden name"), ("sftp://nas/.bashrc", "hidden name"),
                    ("ftp://site/www/.htaccess", "hidden name"), ("sftp://nas/new/a.mp3", "makes no remote folders")):
        code, _out, err = run("push", "--file", str(src), "--to", to, "--by", "owner")
        assert code == 1 and why in err, (to, err)
    assert os.listdir(rbox.sftp_home) == [] and os.listdir(rbox.ftp_home) == []


# --------------------------------------------------------------------------- #
#  the secret
# --------------------------------------------------------------------------- #

def _sealed_ftp_vault(monkeypatch, cfg: Path) -> None:
    """A real vault holding the connections' secrets under xlii:ftp, its master
    key in the env — the OS keyring is never asked."""
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet

    import xlii.vault as vault

    key = Fernet.generate_key()
    vf = cfg / "vault.enc"
    vf.write_bytes(Fernet(key).encrypt(json.dumps({"xlii:ftp": {"site": PASSWORD, "nas": PASSWORD}}).encode()))
    monkeypatch.setattr(vault, "VAULT_FILE", vf)
    monkeypatch.setattr(vault, "KEY_FILE", cfg / ".vault-key")
    monkeypatch.setattr(vault, "_KEYRING_DEAD", threading.Event())
    monkeypatch.setattr(vault, "_read_keyring_key", lambda: None)
    monkeypatch.delenv(vault.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setenv(vault.ENV_VAR, key.decode())


def test_the_connections_secret_is_in_no_argv_env_output_or_ledger_line(rbox, monkeypatch):
    """source: spec proposals/porter.md guard 8 (logins never on a command line — W4's remote creds from the vault, scrubbed)"""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.play import _play_handler

    monkeypatch.setattr(remotefs, "_vault_secret", _REAL_VAULT_SECRET)     # the connection's own vault reader
    _sealed_ftp_vault(monkeypatch, rbox.cfg)
    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    src = _seat_file("dj", "b.mp3", MP3)
    seen = _in_process_door(monkeypatch)
    console = FakeConsole()
    _play_handler("/play transfer pull from=ftp://site/a.mp3", {"console": console})
    _play_handler(f"/play transfer push file={src} to=ftp://site/b.mp3", {"console": console})
    _play_handler("/play transfer ls address=ftp://site", {"console": console})
    assert "pulled ftp://site/a.mp3" in console.text and "pushed " in console.text, console.text
    assert (rbox.ftp_home / "b.mp3").read_bytes() == MP3                   # the vault's secret logged in
    assert len(seen) == 3
    for argv, env in seen:
        assert not any(PASSWORD in a for a in argv) and not any(PASSWORD in str(v) for v in env.values())
    # a server whose error echoes the login: the line names the failure, never the secret
    rbox.sftp_refuse = True
    code, out, err = run("ls", "--address", "sftp://nas", "--by", "porter")
    assert code == 1 and "Authentication failed for porter with [secret]" in err, err
    for text in (console.text, out, err, tx.ledger_path().read_text()):
        assert PASSWORD not in text


# --------------------------------------------------------------------------- #
#  the hand-off: fetch-for-remote, end to end
# --------------------------------------------------------------------------- #

def _real_steps(monkeypatch) -> None:
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)


@pytest.mark.parametrize("content,copied,held", [(MP3, ["01 Song.mp3"], 0), (PE, [], 1)], ids=["mp3", "pe-in-mp3"])
def test_pull_for_dj_hands_off_the_checked_file_and_tells_dj(rbox, monkeypatch, tmp_path, content, copied, held):
    """source: spec proposals/porter.md W4 (pull for=dj → the same coded hand-off as a download → dj told, counts only; a PE in an .mp3 is held)"""
    from tests.test_job_runs_teamwork import _calls, fake_seat

    _real_steps(monkeypatch)
    _roster(rbox)
    monkeypatch.setenv("FAKE_SEAT_DIR", str(tmp_path / "seat"))
    seat_state = fake_seat(tmp_path, monkeypatch)
    (rbox.sftp_home / "01 Song.mp3").write_bytes(content)
    code, out, err = run("pull", "--from", "sftp://nas/01 Song.mp3", "--by", "owner", "--for", "dj")
    assert code == 0, err
    iid = _pulled(out)
    (rec,) = job_runs.list_records()
    assert [s["id"] for s in rec["run"]["steps"]] == ["handoff", "tell"]
    (ran,) = job_runs.run_due()
    assert ran["state"] == "done", ran
    assert ran["last"] == f"handed off {len(copied)}, held {held} — names in porter's ledger"
    got = sorted(os.listdir(tx.downloads_dir("dj"))) if tx.downloads_dir("dj").exists() else []
    assert got == copied
    (told,) = _calls(seat_state)
    assert told["ask"] == f"Your file is in downloads/ — porter handed off {len(copied)}, held {held} — names in porter's ledger."
    entry = _ledger()[-1]
    assert (entry["verb"], entry["inbox"], entry["job"], entry["source"]) == ("handoff", iid, rec["id"], "remote")
    if held:
        assert entry["held"] == [{"file": "01 Song.mp3", "reason": "its first bytes are a Windows executable (MZ), not .mp3"}]
    assert (tx.inbox_root() / iid / "01 Song.mp3").read_bytes() == content           # the inbox is untouched


def test_a_job_not_posted_by_an_approved_pull_cannot_hand_off(rbox, monkeypatch):
    """source: invariant only the fetch-for-remote job an owner-approved pull posted hands off"""
    from xlii.tasks.store import load_stock_pipeline

    _real_steps(monkeypatch)
    _roster(rbox)
    (rbox.ftp_home / "a.mp3").write_bytes(MP3)
    code, out, _err = run("pull", "--from", "ftp://site/a.mp3", "--by", "owner")          # no for=: no job
    iid = _pulled(out)
    assert job_runs.list_records() == []
    forged = job_runs.post(load_stock_pipeline("fetch-for-remote"), {"inbox": iid, "seat": "dj"},
                           project_root=tx.porter_area(), xli_dir=None, options={"yes": True, "confirm_shell": True})
    (ran,) = job_runs.run_due()
    assert ran["id"] == forged["id"] and ran["state"] == "failed"
    assert "was not posted by an owner-approved pull" in ran["error"] and "/play transfer handoff" in ran["error"]
    assert not tx.downloads_dir("dj").exists()
    # a file dropped beside the pulled one is never handed off with it
    (tx.inbox_root() / iid / "extra.mp3").write_bytes(MP3)
    code, out, err = run("handoff", "--id", iid, "--to", "dj", "--by", "owner")             # the owner's own line
    assert code == 0 and "handed off 1 file(s) to dj: downloads/a.mp3" in out, err
    assert "held extra.mp3: not the file the pull brought in" in out
    assert os.listdir(tx.downloads_dir("dj")) == ["a.mp3"]


# --------------------------------------------------------------------------- #
#  the card, the seat
# --------------------------------------------------------------------------- #

def test_the_card_is_a_traffic_card_whose_moves_are_plan_and_passes_the_lint():
    """source: spec proposals/porter.md W4 (the transfer traffic card: ls/stat looks, pull/push/handoff the owner's approve)"""
    from xlii.plugin import Plugin, lint_plugins
    from xlii.seat_caps import is_traffic_card
    from xlii.stock_seats import STOCK_SEATS
    from xlii.tasks.store import load_stock_pipeline

    assert is_traffic_card("transfer")
    m = Plugin(id="transfer").manifest()
    assert {a.id for a in m.actions} == {"ls", "stat", "pull", "push", "handoff"}
    assert {a.id for a in m.actions if m.needs_plan(a)} == {"pull", "push", "handoff"}
    assert all(a.untrusted_output for a in m.actions if a.id in ("ls", "stat"))
    finding = next(f for f in lint_plugins() if f.plugin_id == "transfer" and f.origin == "stock")
    assert finding.problems == []
    assert [s.id for s in load_stock_pipeline("fetch-for-remote").steps] == ["handoff", "tell"]
    role = STOCK_SEATS["porter"].role
    assert "transfer pull" in role and "never writes over a remote file" in role and "file moves only" in role
    assert tr.check_params("push", {"file": "x", "to": "sftp://nas/.ssh/authorized_keys"}).startswith("refused:")
    assert tr.check_params("pull", {"from": "sftp://nas/a.mp3", "for": "porter"}).endswith("never back to porter")
    assert tr.check_params("ls", {"address": "sftp://nas"}) == ""


# --------------------------------------------------------------------------- #
#  "writing to a remote becomes something a seat can do only through porter"
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("cmd", [
    "scp song.mp3 nas:/srv/music/", "sftp nas", "ssh nas 'cat > x'", "sudo ssh nas", "env A=1 ssh nas",
    "rsync -a out/ nas:/srv/www/", "rsync -a out/ rsync://nas/www", "lftp -e 'put x' nas", "smbclient //nas/share",
    "rclone copy out remote:bucket", "curl -T song.mp3 ftp://nas/", "curl --upload-file x https://dav.example/x",
    "curl sftp://nas/x -o y", "ls && scp a nas:b", "echo x | ssh nas tee f",
    "xlii cp ./a.html sftp://nas/www/a.html", "xlii rm ftp://site/index.html", "xlii mkdir dav://box/new",
    "xlii remote publish site ./dist www", "xlii remote unpublish site www", "xlii make deploy",
    "python -m xlii cp a sftp://nas/a", "xlii fabric new box proj",
    "python3 -c 'import ftplib; ftplib.FTP(\"h\").storbinary(\"STOR x\", open(\"x\",\"rb\"))'",
    "python -c 'import paramiko'",
    "python -P -m xlii.instrument_scripts.transfer push --file x --to sftp://nas/x --by owner",
    "python -m xlii.instrument_scripts.transmission add --magnet m --by owner",
    # the review's bypasses (L2) and the trust root (M2)
    "bash -c 'ssh host id'", "sh -c \"s\"\"sh host id\"", "eval ssh host", "timeout -s KILL 5 ssh h",
    "sudo -u sample_user ssh h", "env -u X ssh h", "env -i ssh h", "time -p ssh h", "find . -exec ssh h \\;",
    "python3 -c \"__import__('ftp'+'lib').FTP('h')\"",
    "python3 -c 'import runpy; runpy.run_module(\"xlii.instrument_scripts.\"+\"transfer\")'",
    "perl -MNet::FTP -e 1", "curl -F f=@x http://h/up", "rsync -e ssh f host:/x", "nc host 21",
    "xlii remote add nas --host evil.example", "xlii remote rm nas", "xlii remote gdrive connect",
    "xlii fabric sync-projects", "xlii fabric add-node box", "xlii fabric pull box", "xlii tasks run publish",
])
def test_a_seats_shell_never_writes_to_a_remote(cmd):
    """source: spec proposals/porter.md W4 ("writing to a remote … becomes something a seat can do only through porter")"""
    from xlii.seat_caps import command_hits_denylist, command_remote_write_refusal

    assert command_remote_write_refusal(cmd), cmd
    assert command_hits_denylist(cmd, seat="dj"), cmd


@pytest.mark.parametrize("cmd", [
    "ls -la", "rsync -a src/ backup/", "curl https://example.com/page -o page.html", "xlii remote list",
    "xlii remote test nas", "xlii fabric nodes", "xlii cp a.txt b.txt", "xlii ls sftp://nas", "python -c 'print(1)'",
    "git status", "grep -r paramiko .", "pip show paramiko", "python3 -m pytest -k ftplib", "rg ftplib",
    "echo xlii.instrument_scripts.transfer", "xlii make --help", "ssh -V", "man ssh",
])
def test_a_seats_local_shell_lines_still_run(cmd):
    """source: invariant the remote-write rule refuses only lines that reach another box"""
    from xlii.seat_caps import command_remote_write_refusal

    assert command_remote_write_refusal(cmd) is None, cmd


def test_a_chat_room_seats_bash_is_refused_a_remote_write(tmp_path):
    """source: invariant a /chat room's seat is a seat: its bash never writes to a remote, the owner's turn is untouched by the rule"""
    from tests.helpers import make_tool_ctx
    from xlii import tools

    ctx = make_tool_ctx(tmp_path)
    ctx.seat_room = "dj"
    r = tools.t_bash(ctx, {"command": "scp a.mp3 nas:/srv/", "intent": "network"})
    assert r.is_error and "writing to a remote is porter's" in r.content
    from xlii.seat_caps import command_remote_write_refusal, is_seat, turn_seat

    owner = make_tool_ctx(tmp_path)
    assert not is_seat(turn_seat(owner)) and command_remote_write_refusal("scp a nas:b")


def test_a_seat_never_writes_a_desk_whose_files_live_on_a_remote(tmp_path, monkeypatch):
    """source: spec proposals/porter.md W4 (a seat writes to a remote only through porter; the owner's own turn keeps the Files mount)"""
    import xlii.addressing as addressing
    from tests.test_pointer_desk_agent import MOUNT, _pointer_ctx
    from xlii import tools

    written: dict[str, bytes] = {}
    monkeypatch.setattr(addressing, "vfs_write", lambda addr, data, **_kw: written.__setitem__(str(addr), data))
    monkeypatch.setattr(addressing, "vfs_read", lambda addr, **_kw: written.get(str(addr), b"hello world"))
    ctx = _pointer_ctx(tmp_path, monkeypatch)
    ctx.seat_name = "debug"
    w = tools.t_write_file(ctx, {"path": "index.html", "content": "<h1>hi</h1>"})
    e = tools.t_edit_file(ctx, {"path": "index.html", "old_string": "hello", "new_string": "bye"})
    for r in (w, e):
        assert r.is_error and f"this desk's files live on a remote ({MOUNT})" in r.content and "porter's" in r.content
    assert written == {} and not (tmp_path / "index.html").exists()
    ctx.seat_name = ""                                      # the owner's own turn (Mojo's)
    assert not tools.t_write_file(ctx, {"path": "index.html", "content": "<h1>hi</h1>"}).is_error
    assert written == {f"{MOUNT}/index.html": b"<h1>hi</h1>"}



# --------------------------------------------------------------------------- #
#  review fold (2026-10-17)
# --------------------------------------------------------------------------- #

def test_against_real_paramiko_the_sftp_push_creates_exclusively_and_writes(tmp_path):
    """source: live real paramiko's SFTPServer over a socketpair, in-process (review H1: "xb" carried no write flag; skipped where paramiko is absent, as in CI)"""
    paramiko = pytest.importorskip("paramiko")
    import socket

    from xlii.remote_handlers.sftp import SftpHandler

    root = tmp_path / "srv"
    root.mkdir()

    class Handle(paramiko.SFTPHandle):
        def stat(self):
            f = getattr(self, "writefile", None) or self.readfile
            return paramiko.SFTPAttributes.from_stat(os.fstat(f.fileno()))

    class Server(paramiko.SFTPServerInterface):
        def _p(self, p):
            return os.path.join(root, p.lstrip("/"))

        def open(self, path, flags, attr):
            try:
                fd = os.open(self._p(path), flags, 0o644)
            except OSError as e:
                return paramiko.SFTPServer.convert_errno(e.errno)
            writes = bool(flags & (os.O_WRONLY | os.O_RDWR))
            f = os.fdopen(fd, ("r+b" if flags & os.O_RDWR else "wb") if writes else "rb")
            h = Handle(flags)
            h.filename = self._p(path)
            if writes:
                h.writefile = f
            if not flags & os.O_WRONLY:
                h.readfile = f
            return h

        def remove(self, path):
            os.remove(self._p(path))
            return paramiko.SFTP_OK

        def stat(self, path):
            try:
                return paramiko.SFTPAttributes.from_stat(os.stat(self._p(path)))
            except OSError as e:
                return paramiko.SFTPServer.convert_errno(e.errno)

        def lstat(self, path):
            try:
                return paramiko.SFTPAttributes.from_stat(os.lstat(self._p(path)))
            except OSError as e:
                return paramiko.SFTPServer.convert_errno(e.errno)

    class Auth(paramiko.ServerInterface):
        def check_auth_none(self, _u):
            return paramiko.AUTH_SUCCESSFUL

        def get_allowed_auths(self, _u):
            return "none"

        def check_channel_request(self, _kind, _cid):
            return paramiko.OPEN_SUCCEEDED

    a, b = socket.socketpair()
    st = paramiko.Transport(b)
    st.add_server_key(paramiko.RSAKey.generate(2048))
    st.set_subsystem_handler("sftp", paramiko.SFTPServer, Server)
    threading.Thread(target=lambda: st.start_server(server=Auth()), daemon=True).start()
    ct = paramiko.Transport(a)
    try:
        ct.start_client()
        ct.auth_none("u")
        sftp = paramiko.SFTPClient.from_transport(ct)
        h = SftpHandler(types.SimpleNamespace(name="nas"))
        h._sftp = sftp
        assert h.write_exclusive("new.bin", iter([b"hello ", b"world"])) == 11
        assert (root / "new.bin").read_bytes() == b"hello world"
        (root / "taken.bin").write_bytes(b"old")
        with pytest.raises(FileExistsError):
            h.write_exclusive("taken.bin", iter([b"new"]))
        assert (root / "taken.bin").read_bytes() == b"old"
        got = bytearray()
        assert h.read_into("new.bin", lambda size: got.extend, 100) == (11, 11) and bytes(got) == b"hello world"
    finally:
        ct.close()
        st.close()


def test_the_fake_sftp_refuses_a_write_on_a_handle_without_the_write_flag(rbox):
    """source: invariant the fake SFTP client keeps paramiko's own mode rules, so a create mode with no write flag fails here as it does live"""
    (rbox.sftp_home / "up").mkdir()
    src = _seat_file("dj", "a.mp3", MP3)
    assert run("push", "--file", str(src), "--to", "sftp://nas/up/a.mp3", "--by", "owner")[0] == 0
    assert rbox.open_modes == ["r+x"]
    sftp = sys.modules["paramiko"].SSHClient().open_sftp()
    with sftp.open("up/b.mp3", "x") as f, pytest.raises(OSError, match="not open for writing"):
        f.write(b"x")


def test_the_ftp_no_clobber_probes_the_exact_name_not_the_listing(rbox, monkeypatch):
    """source: spec porter W4 review M3 (a listing that leaves the name out — a recursion cap, a case-folding server — never lets a push replace it)"""
    from xlii.remote_handlers import ftp as fh

    (rbox.ftp_home / "keep.mp3").write_bytes(b"THEIRS")
    real = fh.FtpHandler.listdir
    monkeypatch.setattr(fh.FtpHandler, "listdir", lambda self, path="": [e for e in real(self, path) if e[0] != "keep.mp3"])
    src = _seat_file("dj", "a.mp3", MP3)
    code, _out, err = run("push", "--file", str(src), "--to", "ftp://site/keep.mp3", "--by", "owner")
    assert code == 1 and "exists" in err, err
    assert (rbox.ftp_home / "keep.mp3").read_bytes() == b"THEIRS"
    (rbox.ftp_home / "dir.mp3").mkdir()                      # a folder at the name is not free either
    assert run("push", "--file", str(src), "--to", "ftp://site/dir.mp3", "--by", "owner")[0] == 1
    assert sorted(os.listdir(rbox.ftp_home)) == ["dir.mp3", "keep.mp3"]


def test_a_temporary_the_ftp_push_could_not_delete_is_named(rbox, monkeypatch):
    """source: spec porter W4 review L6 (a push that leaves its temporary behind names it in the refusal)"""
    import ftplib

    src = _seat_file("dj", "a.mp3", MP3)

    def boom(self, a, b):
        import socket

        self.sock.shutdown(socket.SHUT_RDWR)                 # the control connection drops at RNFR
        raise EOFError("connection lost")

    monkeypatch.setattr(ftplib.FTP, "rename", boom)
    code, _out, err = run("push", "--file", str(src), "--to", "ftp://site/b.mp3", "--by", "owner")
    (left,) = [n for n in os.listdir(rbox.ftp_home) if n.startswith(".xlii-push-")]
    assert code == 1 and f"porter's temporary ftp://site/{left} is left on the server" in err, err
    assert _ledger()[-1]["leftover"] == left


@pytest.mark.parametrize("secret", ["Fake  Pass-7731", "Fake\tPass-7731", 'Fake"Pass\\7731', "Fake-Pass-7731" * 30],
                         ids=["two-spaces", "tab", "quote-backslash", "long"])
def test_a_secret_with_white_space_quotes_or_length_is_scrubbed_before_it_is_cleaned(rbox, monkeypatch, secret):
    """source: spec porter W4 review L1 (scrub before clean: a secret the cleaner would fold or cut never reaches a line)"""
    monkeypatch.setattr(remotefs, "_vault_secret", lambda ref: secret)
    rbox.sftp_refuse = True                                  # the fake server's error echoes the login
    code, _out, err = run("ls", "--address", "sftp://nas", "--by", "porter")
    assert code == 1 and "[secret]" in err, err
    for form in (secret, " ".join(secret.split()), secret[:20]):
        assert form not in err
    rbox.sftp_refuse = False
    (rbox.sftp_home / "a.mp3").write_bytes(MP3)
    monkeypatch.setattr(tr, "_local_name", lambda _n: (_ for _ in ()).throw(OSError(f"disk says {secret}")))
    run("pull", "--from", "sftp://nas/a.mp3", "--by", "owner")
    text = tx.ledger_path().read_text() if tx.ledger_path().exists() else ""
    assert secret not in text and json.dumps(secret)[1:-1] not in text


def test_a_remote_folder_that_leads_out_of_the_login_home_is_refused(rbox, tmp_path):
    """source: spec porter W4 review L3 (sftp: the parent, normalized by the server, stays under the normalized login home)"""
    out = tmp_path / "elsewhere"
    out.mkdir()
    (out / "a.mp3").write_bytes(MP3)
    (rbox.sftp_home / "music").symlink_to(out)
    src = _seat_file("dj", "b.mp3", MP3)
    for argv in (("pull", "--from", "sftp://nas/music/a.mp3", "--by", "owner"),
                 ("push", "--file", str(src), "--to", "sftp://nas/music/b.mp3", "--by", "owner"),
                 ("ls", "--address", "sftp://nas/music", "--by", "porter")):
        code, _out, err = run(*argv)
        assert code == 1 and "leads out of" in err, (argv, err)
    assert os.listdir(out) == ["a.mp3"] and _inbox_folders() == []


def test_an_sftp_pull_stats_before_it_opens_so_a_fifo_is_never_opened(rbox):
    """source: spec porter W4 review L5 (stat before open; anything but a regular file is refused)"""
    os.mkfifo(rbox.sftp_home / "pipe.mp3")
    (rbox.sftp_home / "dir.mp3").mkdir()
    for name in ("pipe.mp3", "dir.mp3"):
        code, _out, err = run("pull", "--from", f"sftp://nas/{name}", "--by", "owner")
        assert code == 1 and "not a regular file" in err, err
    assert rbox.open_modes == [] and _inbox_folders() == []


def test_the_ask_names_an_address_only_as_a_whole_token(rbox, tmp_path):
    """source: spec porter W4 review L4 ("word for word" is whole tokens: sftp://nas/a.mp3 is not named by a.mp3.bak, a file "a" not by a word holding it)"""
    from tests.helpers import make_tool_ctx
    from xlii.tool_handlers.instruments import t_propose_play

    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["transfer"])
    ctx.traffic, ctx.seat_name = True, "porter"

    def pull(asked: str, src: str = "sftp://nas/a.mp3"):
        ctx.turn_question = asked
        return t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "pull", "params": {"from": src}}]})

    assert pull("pull sftp://nas/a.mp3.bak").is_error
    assert pull("pull xsftp://nas/a.mp3").is_error
    assert not pull("pull sftp://nas/a.mp3, please").is_error
    assert not pull('pull "sftp://nas/a.mp3"').is_error
    ctx.turn_asker = "dj"
    _seat_file("dj", "a", b"x")
    ctx.turn_question = "push abc to sftp://nas/a"
    res = t_propose_play(ctx, {"instrument": "transfer", "steps": [{"action": "push", "params": {
        "file": "a", "to": "sftp://nas/a"}}]})
    assert res.is_error and "that local file is not in the ask" in res.content


def test_a_seats_relayed_ask_carries_its_name_to_porters_turn(tmp_path):
    """source: invariant the seat that hands an ask on is written on the ticket by code (ask_seat, a seat's assign_seat), never read from the ask's words"""
    from tests.helpers import make_tool_ctx
    from xlii.farm import KIND_HOUSE, Ticket
    from xlii.tool_handlers.seats import _asking_seat

    t = Ticket.make(kind=KIND_HOUSE, job="explore", task="push it", assignee="porter", asked_by="dj")
    assert Ticket.from_json(t.dump()).asked_by == "dj"
    assert Ticket.from_json(Ticket.make(kind=KIND_HOUSE, job="explore", task="x").dump()).asked_by == ""
    ctx = make_tool_ctx(tmp_path)
    assert _asking_seat(ctx) == ""                           # the owner's own turn (Mojo's)
    ctx.seat_name = "dj"
    assert _asking_seat(ctx) == "dj"
