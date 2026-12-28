"""Offline tests: guest chat isolation across seats, Mojo's address, and search_project (speak-easy #88).

source: xlii/cmds/sessions/ask.py, xlii/tool_handlers/files.py, xlii/daemon.py,
        xlii/seat_mouths.py, xlii/phone_handoff.py, xlii/job_steps.py, xlii/child_env.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from xlii import job_steps as JS
from xlii import phone_handoff as PH
from xlii import seat_mouths as SM
from xlii.child_env import GUEST_ENV
from xlii.cmds.sessions.ask import run_persona_oneshot
from xlii.config import GlobalConfig
from xlii.daemon_gate import DaemonConfig
from xlii.persona import Persona
from xlii.tool_context import ToolContext
from xlii.tool_handlers.files import t_search_project
from xlii.turn_store import persist_turn
from xlii.wiki import write_page

OWNER = "sample_owner@example.test"
GUEST = "sample_guest@example.test"


class _FakeConsole:
    def print(self, *_a, **_kw) -> None:
        pass


class _RecordingBackend:
    """Minimal chat backend that records the messages sent to the model and replies cleanly."""

    def __init__(self, reply: str = "Sample model reply.") -> None:
        self.reply = reply
        self.seen_histories: list[list[dict]] = []

    def complete(self, history, **_kw):
        self.seen_histories.append([dict(m) for m in history])
        return SimpleNamespace(
            content=self.reply,
            tool_calls=[],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            raw=None,
        )


def _setup_persona(tmp_path: Path, monkeypatch, name: str = "sample_seat") -> tuple[Persona, Path]:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    import xlii.config as C
    import xlii.persona as P

    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(P, "PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setattr(P, "CHAT_STATE_DIR", tmp_path / "chat")
    personas_dir = cfg_dir / "personas"
    personas_dir.mkdir(parents=True, exist_ok=True)
    md = personas_dir / f"{name}.md"
    md.write_text("You are a sample assistant.", encoding="utf-8")
    turns_dir = tmp_path / "chat" / name / "turns"
    turns_dir.mkdir(parents=True, exist_ok=True)
    persona = Persona(name=name)
    return persona, turns_dir


def test_guest_oneshot_loads_no_prior_turns_and_saves_nothing(tmp_path: Path, monkeypatch):
    """source: spec speak-easy #88 (on a guest's turn, run_persona_oneshot loads no earlier
    turns and saves none; the owner's next turn sees only the owner's history)."""
    persona, turns_dir = _setup_persona(tmp_path, monkeypatch, "sample_atlas")
    persist_turn(turns_dir, "Owner secret question about Sample Elm St", "Owner private answer via Sample Ave")
    before_files = sorted(p.name for p in turns_dir.iterdir())

    proj_root = tmp_path / "proj"
    xli_dir = proj_root / ".xlii"
    xli_dir.mkdir(parents=True, exist_ok=True)
    fake_project = SimpleNamespace(
        project_root=proj_root,
        xli_dir=xli_dir,
        collection_id="",
        name="sample_atlas",
    )
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project", lambda *_a, **_kw: fake_project)

    cfg = GlobalConfig()
    backend = _RecordingBackend(reply="Guest isolated reply.")

    # Replace Agent.run_turn so we record exact seeded history without needing a live provider
    seen_agent_histories: list[list[dict]] = []

    def _fake_run_turn(self, message, **_kw):
        seen_agent_histories.append([dict(m) for m in self.history])
        self.history.append({"role": "user", "content": message})
        self.history.append({"role": "assistant", "content": backend.reply})
        return backend.reply, set(), SimpleNamespace()

    monkeypatch.setattr("xlii.agent.Agent.run_turn", _fake_run_turn)

    # 1. Guest turn: sees NO prior owner turn and saves NOTHING
    monkeypatch.setenv(GUEST_ENV, "1")
    guest_reply = run_persona_oneshot(
        persona,
        "Guest asks: what was the owner's last question?",
        pool=None,
        cfg=cfg,
        console=_FakeConsole(),
        persist=True,
        drain=False,
        auto_pull=False,
        chat_backend=backend,
    )
    assert guest_reply == "Guest isolated reply."
    assert len(seen_agent_histories) == 1
    guest_seed_text = "\n".join(str(m.get("content") or "") for m in seen_agent_histories[0])
    assert "Owner secret question" not in guest_seed_text
    assert "Owner private answer" not in guest_seed_text
    assert [m["role"] for m in seen_agent_histories[0]] == ["system"]
    assert sorted(p.name for p in turns_dir.iterdir()) == before_files

    # 2. Owner turn: loads owner's prior turn, sees ZERO guest words, and persists normally
    monkeypatch.delenv(GUEST_ENV, raising=False)
    backend.reply = "Owner follow-up reply."
    owner_reply = run_persona_oneshot(
        persona,
        "Owner follow-up question",
        pool=None,
        cfg=cfg,
        console=_FakeConsole(),
        persist=True,
        drain=False,
        auto_pull=False,
        chat_backend=backend,
    )
    assert owner_reply == "Owner follow-up reply."
    assert len(seen_agent_histories) == 2
    owner_seed_text = "\n".join(str(m.get("content") or "") for m in seen_agent_histories[1])
    assert "Owner secret question" in owner_seed_text
    assert "Guest asks" not in owner_seed_text
    assert "Guest isolated reply" not in owner_seed_text
    assert len(list(turns_dir.iterdir())) > len(before_files)


def test_search_project_refused_on_guest_turn_and_works_for_owner(tmp_path: Path, monkeypatch):
    """source: spec speak-easy #88 (search_project does not reach old turns or wiki memory
    on a guest's turn, while working normally for the owner)."""
    proj_root = tmp_path / "proj"
    xli_dir = proj_root / ".xlii"
    xli_dir.mkdir(parents=True, exist_ok=True)
    write_page(xli_dir, "sample-note", "Private owner note about Sample Elm St", verified=True)

    ctx = ToolContext(
        project=SimpleNamespace(project_root=proj_root, xli_dir=xli_dir, collection_id=""),
        cfg=GlobalConfig(),
        clients=None,
        console=_FakeConsole(),
    )

    monkeypatch.setenv(GUEST_ENV, "1")
    guest_res = t_search_project(ctx, {"query": "Sample Elm St"})
    assert guest_res.is_error is True
    assert "Sample Elm St" not in guest_res.content
    assert "guest" in guest_res.content.casefold()

    monkeypatch.delenv(GUEST_ENV, raising=False)
    owner_res = t_search_project(ctx, {"query": "Sample Elm St"})
    assert owner_res.is_error is False
    assert "Sample Elm St" in owner_res.content


def test_run_seat_process_sets_guest_env_only_when_guest(monkeypatch):
    """source: spec speak-easy #88 (job_steps.run_seat_process sets XLII_GUEST_TURN=1
    when guest=True and omits it when guest=False)."""
    monkeypatch.delenv(GUEST_ENV, raising=False)
    seen_envs: list[dict[str, str]] = []

    class _FakeProc:
        pid = 1
        returncode = 0

        def communicate(self, input=None):
            return "Sample seat reply\n", ""

    def _fake_popen(_argv, **kw):
        seen_envs.append(dict(kw.get("env") or {}))
        return _FakeProc()

    monkeypatch.setattr("subprocess.Popen", _fake_popen)
    JS.run_seat_process("scribe", "Sample ask", None, guest=True)
    JS.run_seat_process("scribe", "Sample ask", None, guest=False)
    assert seen_envs[0].get(GUEST_ENV) == "1"
    assert GUEST_ENV not in seen_envs[1]


def test_daemon_run_agent_marks_guest_env_and_omits_for_owner(tmp_path: Path, monkeypatch):
    """source: spec speak-easy #88 (at Mojo's own address, a guest's turn passes
    XLII_GUEST_TURN=1 to xlii ask; the owner's does not)."""
    for extra in ("slixmpp", "omemo", "slixmpp_omemo"):
        pytest.importorskip(extra)
    from xlii.daemon import CommandDaemon

    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    cfg = DaemonConfig(
        jid="throne@example.test",
        password_env="PW",
        state_file=tmp_path / "state",
        verbs_dir=tmp_path / "verbs",
        audit_log=tmp_path / "audit.log",
        allowed_jids=[OWNER, GUEST],
        max_per_minute=30,
        lockout_threshold=5,
        lockout_duration_s=300,
        fallback_enabled=True,
        fallback_workspace=tmp_path,
        admin_jids=[OWNER],
    )
    daemon = CommandDaemon.__new__(CommandDaemon)
    daemon.cfg = cfg
    daemon.turn_handler = None
    daemon._audit = lambda *_a: None

    captured_envs: list[dict[str, str]] = []

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return b"Sample Mojo reply\n", b""

    async def _fake_exec(*_cmd, **kw):
        captured_envs.append(dict(kw.get("env") or {}))
        return _FakeProc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)

    reply_guest = asyncio.run(daemon._run_agent("Hello Mojo", str(tmp_path), guest=True))
    reply_owner = asyncio.run(daemon._run_agent("Hello Mojo", str(tmp_path), guest=False))

    assert reply_guest == "Sample Mojo reply"
    assert reply_owner == "Sample Mojo reply"
    assert captured_envs[0].get(GUEST_ENV) == "1"
    assert GUEST_ENV not in captured_envs[1]


def test_seat_door_and_handoff_mark_guest_turns_and_fail_closed(tmp_path: Path, monkeypatch):
    """source: spec speak-easy #88 (seat DMs and handed asks set XLII_GUEST_TURN=1 unless
    the house vouches that the sender is the owner)."""
    monkeypatch.setattr("xlii.roster.lane_open", lambda _s: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.delenv(GUEST_ENV, raising=False)

    seen_guests: list[bool] = []

    def _fake_run_seat_process(seat: str, ask: str, cwd, watch=None, *, guest: bool = False, **_kw):
        seen_guests.append(guest)
        return SimpleNamespace(ok=True, reply=f"reply:{seat}", detail="")

    monkeypatch.setattr("xlii.job_steps.run_seat_process", _fake_run_seat_process)

    class _Stanza:
        def __init__(self, sender: str):
            self.xml = ET.Element("{jabber:client}message")
            self._v = {"type": "chat", "from": sender, "body": ""}

        def __getitem__(self, k: str):
            return self._v[k]

    class _Inner:
        def __init__(self, body: str):
            self._b = body
            self.xml = ET.Element("{jabber:client}message")

        def __getitem__(self, k: str):
            return self._b if k == "body" else ""

    class _XEP:
        def is_encrypted(self, _s):
            return {"eu.siacs.conversations.axolotl"}

        async def decrypt_message(self, st):
            bare = st["from"].split("/")[0]
            return _Inner("Sample question"), SimpleNamespace(
                trust_level_name="TRUSTED", device_id=7, bare_jid=bare, identity_key="samplekey"
            )

    def _mouth(admins):
        cfg = (
            SimpleNamespace(allowed_jids=[OWNER, GUEST])
            if admins is None
            else DaemonConfig(
                jid="throne@example.test",
                password_env="PW",
                state_file=tmp_path / "state",
                verbs_dir=tmp_path / "verbs",
                audit_log=tmp_path / "audit.log",
                allowed_jids=[OWNER, GUEST],
                max_per_minute=30,
                lockout_threshold=5,
                lockout_duration_s=300,
                fallback_enabled=False,
                fallback_workspace=tmp_path,
                admin_jids=admins,
            )
        )
        house = SimpleNamespace(
            cfg=cfg,
            rate_limiter=SimpleNamespace(check=lambda _s: (True, "")),
            boundjid=SimpleNamespace(bare="throne@example.test"),
            _audit=lambda *_a: None,
        )
        xep = _XEP()

        class _M:
            account = SimpleNamespace(seat="scribe", jid="scribe@example.test", localpart="scribe", bench=False)
            started_at = 0.0
            running = False

            def __init__(self):
                self.house = house

            def show(self, _s):
                pass

            def __getitem__(self, _k):
                return xep

        return _M()

    async def _send(*_a, **_kw):
        return True

    # Guest DM -> guest=True; Owner DM -> guest=False; No admin_jids -> fail-closed guest=True
    asyncio.run(SM.handle_dm(_mouth([OWNER]), _Stanza(f"{GUEST}/phone"), cfg_load=lambda: SimpleNamespace(xmpp={}), send=_send))
    asyncio.run(SM.handle_dm(_mouth([OWNER]), _Stanza(f"{OWNER}/phone"), cfg_load=lambda: SimpleNamespace(xmpp={}), send=_send))
    asyncio.run(SM.handle_dm(_mouth(None), _Stanza(f"{OWNER}/phone"), cfg_load=lambda: SimpleNamespace(xmpp={}), send=_send))

    # Handed ask: default owner=False -> guest=True; owner=True -> guest=False
    monkeypatch.setattr(PH, "refusal", lambda _seat: "")
    rec = {"id": "h1", "seat": "scribe", "sender": GUEST, "ask": "Sample handed ask"}
    asyncio.run(PH.deliver(rec, mouths=[], house_send=_send, seat_send=_send, audit=lambda _s: None, state_dir=tmp_path))
    asyncio.run(PH.deliver(rec, mouths=[], house_send=_send, seat_send=_send, audit=lambda _s: None, state_dir=tmp_path, owner=True))

    assert seen_guests == [True, False, True, True, False]
