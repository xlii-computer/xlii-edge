"""House LIVE/DARK meter and assert_live gates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii.chat_backend import HomeBackend, OpenAICompatBackend
from xlii.client import Clients
from xlii.config import KeyPair
from xlii.power import HouseDark, assert_live, house_is_dark, house_meter, set_meter
from xlii.worker_agent import WorkerAgent
from tests.helpers import make_agent
from tests.test_gigwork import _resp, make_msg


@pytest.fixture
def power_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    state_dir = tmp_path / "state"
    cfg_dir.mkdir()
    state_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def _dark_file(cfg_dir):
    path = cfg_dir / "power"
    path.write_text("dark\n", encoding="utf-8")
    return path


def test_missing_power_file_is_live(power_env):
    """source: shape"""
    assert house_meter() == "live"
    assert not house_is_dark()
    assert_live()


def test_env_dark_wins_over_live_file(power_env, monkeypatch):
    """source: shape"""
    (power_env / "power").write_text("live\n", encoding="utf-8")
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    assert house_meter() == "dark"
    assert house_is_dark()


def test_unknown_token_fails_closed(power_env):
    """source: invariant unknown token fails closed"""
    (power_env / "power").write_text("mystery\n", encoding="utf-8")
    assert house_meter() == "dark"
    assert house_is_dark()


def test_empty_meter_file_fails_closed(power_env):
    # a torn write leaves an existing-but-empty file: dark, not live
    """source: invariant empty meter file fails closed"""
    (power_env / "power").write_text("", encoding="utf-8")
    assert house_meter() == "dark"


def test_unreadable_meter_file_fails_closed(power_env, monkeypatch):
    """source: invariant unreadable meter file fails closed"""
    (power_env / "power").write_text("live\n", encoding="utf-8")

    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert house_meter() == "dark"


def test_unknown_env_value_fails_closed(power_env, monkeypatch):
    """source: invariant unknown env value fails closed"""
    (power_env / "power").write_text("live\n", encoding="utf-8")
    monkeypatch.setenv("XLII_HOUSE_METER", "drak")
    assert house_meter() == "dark"


def test_env_live_wins_over_garbage_file(power_env, monkeypatch):
    """source: shape"""
    (power_env / "power").write_text("mystery\n", encoding="utf-8")
    monkeypatch.setenv("XLII_HOUSE_METER", "live")
    assert house_meter() == "live"


def test_live_resets_a_garbage_meter(power_env):
    """source: shape"""
    (power_env / "power").write_text("mystery\n", encoding="utf-8")
    set_meter("live", actor="test")
    assert house_meter() == "live"


def test_set_meter_writes_file_and_audit(power_env):
    """source: shape"""
    set_meter("dark", actor="test")
    path = power_env / "power"
    assert path.read_text(encoding="utf-8") == "dark\n"
    assert oct(path.stat().st_mode & 0o777) == oct(0o600)
    audit = power_env.parent / ".xlii" / "house-audit.jsonl"
    assert audit.is_file()
    row = json.loads(audit.read_text(encoding="utf-8").strip())
    assert row["actor"] == "test"
    assert row["decision"] == "dark"


def test_set_meter_rejects_invalid():
    """source: invariant set meter rejects invalid"""
    with pytest.raises(ValueError, match="live.*dark"):
        set_meter("nope", actor="test")


def test_from_keypair_constructs_when_dark_and_the_first_call_refuses(power_env, monkeypatch):
    """source: invariant from keypair constructs when dark and the first call refuses
    2026-09-27: the desktop face died at boot on a DARK house — client
    CONSTRUCTION was refused, so the sidecar never reached the menubar whose
    switch turns the house LIVE. Constructing the SDK clients makes no HTTP;
    the meter gates the call (assert_live is first in every model-HTTP path)."""
    _dark_file(power_env)
    monkeypatch.delenv("XAI_REGION", raising=False)
    kp = KeyPair(api_key="xai-test", management_api_key="mgmt-test", label="t")
    clients = Clients.from_keypair(kp, require_management=False)
    assert str(clients.chat.base_url).startswith("https://api.x.ai/v1")
    from xlii.client import iter_collection_documents

    with pytest.raises(HouseDark):
        next(iter_collection_documents(clients.xai, "c"))


def test_session_pool_boots_dark_so_the_switch_can_appear(power_env, monkeypatch):
    """source: invariant session pool boots dark so the switch can appear
    The whole boot path the face sidecar takes (boot_session_pool →
    ClientPool.from_config → Clients.from_keypair) comes up on a DARK house;
    the first model call is what refuses."""
    _dark_file(power_env)
    monkeypatch.delenv("XAI_REGION", raising=False)
    from xlii.config import GlobalConfig
    from xlii.session_boot import boot_session_pool

    cfg = GlobalConfig(keys=["xai-test-key"])
    boot = boot_session_pool(cfg, require_management=False)
    assert boot.pool is not None and len(boot.pool.clients) == 1
    assert house_is_dark()


def test_home_backend_create_refused_when_dark(power_env):
    """source: invariant home backend create refused when dark"""
    _dark_file(power_env)
    backend = HomeBackend(SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **k: (_ for _ in ()).throw(AssertionError("http"))
            ),
        )),
    ))
    with pytest.raises(HouseDark):
        backend.create(model="m", messages=[])


def test_openai_compat_backend_refused_when_dark(power_env, monkeypatch):
    """source: invariant openai compat backend refused when dark"""
    _dark_file(power_env)
    monkeypatch.setenv("KIMI_TEST_KEY", "k")
    backend = OpenAICompatBackend(
        label="kimi", model="m", api_key="k", base_url="https://api.moonshot.test/v1",
    )
    with pytest.raises(HouseDark):
        backend.create(model="m", messages=[])


def test_worker_run_zero_create_when_dark(tmp_path, power_env, monkeypatch):
    """source: invariant worker run zero create when dark"""
    _dark_file(power_env)
    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 3
    calls = []

    class _Completions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return _resp(make_msg("nope", None))

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
        label="primary",
    )
    w = WorkerAgent(clients=clients, project=agent.project, cfg=agent.cfg, role="explore")
    with pytest.raises(HouseDark):
        w.run("task")
    assert calls == []


def test_journal_complete_refused_when_dark(power_env):
    """source: invariant journal complete refused when dark"""
    _dark_file(power_env)
    from xlii.journal import _journal_complete

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **k: (_ for _ in ()).throw(AssertionError("http"))
            ),
        )),
    )
    cfg = SimpleNamespace(home={"provider": "xai"})
    with pytest.raises(HouseDark):
        _journal_complete(cfg, clients, "m", [{"role": "user", "content": "hi"}])


def test_fire_scheduled_post_skipped_when_dark(power_env):
    """source: invariant fire scheduled post skipped when dark"""
    _dark_file(power_env)
    from xlii.farm_schedule import fire_scheduled_post

    cfg = SimpleNamespace(jobs={
        "startup_ad": {"task": "post me", "job": "explore"},
        "board": str(power_env / "board"),
        "node": "test-node",
    })
    assert fire_scheduled_post(cfg, stamp_path=power_env / "stamp") is None


def test_farm_eligible_empty_when_dark(power_env, tmp_path):
    """source: invariant farm eligible empty when dark"""
    from xlii.farm_muc import encode_ad
    from xlii.farm_xmpp import FarmRuntime
    from xlii.job_board import JobBoard

    _dark_file(power_env)
    cfg = SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "kimi",
            "node": "laptop",
            "board": str(tmp_path / "board"),
        },
        max_worker_iterations=4,
    )
    board = JobBoard(tmp_path / "board")
    rt = FarmRuntime(cfg, node="laptop", board=board, send_body=lambda b: None, pickup=True)
    from xlii.farm import Ticket

    t = Ticket.make(job="explore", task="look")
    rt.ingest(encode_ad(t), owner=True)
    assert rt.eligible() == []


def test_pick_and_run_cancelled_when_dark(power_env, tmp_path, monkeypatch):
    """source: invariant pick and run cancelled when dark"""
    from xlii.config import KeyPair
    from xlii.farm import Ticket
    from xlii.job_board import JobBoard
    from xlii.job_run import pick_and_run

    _dark_file(power_env)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    t = Ticket.make(job="explore", task="look around")
    board.post(t)
    cfg = SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "",
            "node": "testnode",
            "board": str(tmp_path / "board"),
        },
        max_worker_iterations=4,
        key_pairs=lambda: [KeyPair(api_key="xai-test", management_api_key="mgmt", label="t")],
    )

    def boom(*a, **k):
        raise AssertionError("worker factory must not run while DARK")

    result = pick_and_run(cfg, board, worker_factory=boom)
    assert result is not None
    assert result.status == "cancelled"
    assert not board.list_open()
    assert list((tmp_path / "board" / "claimed").glob("*.json")) == []


def test_farm_consider_skips_run_ticket_when_dark(power_env, tmp_path, monkeypatch):
    """source: invariant farm consider skips run ticket when dark"""
    import asyncio

    from xlii.farm_muc import encode_ad
    from xlii.farm_xmpp import FarmRuntime
    from xlii.job_board import JobBoard

    _dark_file(power_env)
    monkeypatch.setattr("xlii.farm_xmpp.CLAIM_GRACE_S", 0)
    cfg = SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "kimi",
            "node": "laptop",
            "board": str(tmp_path / "board"),
        },
        max_worker_iterations=4,
    )
    board = JobBoard(tmp_path / "board")
    rt = FarmRuntime(cfg, node="laptop", board=board, send_body=lambda b: None, pickup=True)
    from xlii.farm import Ticket

    t = Ticket.make(job="explore", task="look")
    rt.ingest(encode_ad(t), owner=True)

    def boom(*a, **k):
        raise AssertionError("run_ticket must not run while DARK")

    monkeypatch.setattr("xlii.farm_xmpp.run_ticket", boom)
    assert asyncio.run(rt.consider(t)) is None


def test_farm_beacon_has_no_dark_field_when_dark(power_env, tmp_path):

    """source: shape"""
    from xlii.farm_xmpp import FarmRuntime
    from xlii.job_board import JobBoard

    _dark_file(power_env)
    cfg = SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "kimi",
            "node": "laptop",
            "board": str(tmp_path / "board"),
        },
        max_worker_iterations=4,
    )
    board = JobBoard(tmp_path / "board")
    rt = FarmRuntime(cfg, node="laptop", board=board, send_body=lambda b: None, pickup=True)
    body = json.loads(rt.current_offer_body())
    assert body.get("offers") == []
    assert "dark" not in body


def test_jam_merge_synth_refused_when_dark(power_env):
    """source: invariant jam merge synth refused when dark"""
    _dark_file(power_env)
    from xlii.jam import _merge_synth, _Plane

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **k: (_ for _ in ()).throw(AssertionError("http"))
            ),
        )),
    )
    cfg = SimpleNamespace(
        get_model_for_role=lambda role: "m",
        worker_temp=lambda: 0.2,
    )
    with pytest.raises(HouseDark):
        _merge_synth([], "question?", cfg=cfg, plane=_Plane(brain="xai", clients=clients))


def test_cli_dark_live_round_trip(power_env, monkeypatch):
    """source: invariant cli dark live round trip"""
    from xlii.cmds.power import cmd_dark, cmd_live

    assert cmd_dark(argparse.Namespace()) == 0
    assert house_meter() == "dark"
    assert cmd_live(argparse.Namespace()) == 0
    assert house_meter() == "live"


def test_repl_dark_refused_off_desk(power_env):
    """source: shape"""
    from tests.helpers import FakeConsole
    from xlii.commands import dispatch_repl_command, iter_repl_commands
    from xlii.repl_cmds.dark import register

    if "dark" not in {c.name for c in iter_repl_commands()}:
        register()
    con = FakeConsole()
    con.xlii_foreground = False
    ctx = {"console": con, "command_scope": "code", "elevated": True}
    assert dispatch_repl_command("/dark", ctx) is True
    assert "foreground human" in con.text.lower()
    assert house_meter() == "live"


def test_repl_dark_live_on_foreground_desk(power_env):
    """source: shape"""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.dark import h_dark, h_live

    con = FakeConsole()
    con.xlii_foreground = True
    ctx = {"console": con}
    assert h_dark("/dark", ctx) is True
    assert house_meter() == "dark"
    assert h_live("/live", ctx) is True
    assert house_meter() == "live"


def test_status_shows_house_dark_segment(power_env):
    """source: invariant status shows house dark segment"""
    from xlii import status as st

    _dark_file(power_env)
    assert st.house_meter_segment() == "house[DARK]"
    set_meter("live", actor="test")
    assert st.house_meter_segment() == ""


def test_daemon_run_agent_refuses_when_dark(power_env):
    """source: invariant daemon run agent refuses when dark"""
    import asyncio

    # slixmpp/omemo come from the optional `[daemon]` extra; CI installs `[dev,tui]`.
    pytest.importorskip("omemo")
    from xlii.daemon import CommandDaemon

    _dark_file(power_env)
    stub = SimpleNamespace(turn_handler=None)
    out = asyncio.run(CommandDaemon._run_agent(stub, "ping", "main"))
    assert out == "[house DARK]"


def test_server_tools_refused_when_dark(power_env):
    """source: invariant server tools refused when dark"""
    _dark_file(power_env)
    from xlii.server_tools import _server_tool_call

    clients = SimpleNamespace(
        chat=SimpleNamespace(responses=SimpleNamespace(
            create=lambda **k: (_ for _ in ()).throw(AssertionError("http"))
        ))
    )
    class _Cfg:
        def get_model_for_role(self, role):
            return "grok-4.20-reasoning"

    with pytest.raises(HouseDark):
        _server_tool_call(
            clients, _Cfg(), user_input="q", tool={"type": "web_search"},
        )


def test_pinecone_scan_paths_refused_when_dark(power_env, monkeypatch):
    """source: invariant pinecone scan paths refused when dark
    `xlii memory gc` scans namespaces over the network — DARK must stop it."""
    _dark_file(power_env)
    from xlii import storage_pinecone as sp

    def _no_client(cfg):
        raise AssertionError("connected to Pinecone while DARK")

    monkeypatch.setattr(
        sp.PineconeBackend, "_connect_client", staticmethod(_no_client)
    )
    cfg = SimpleNamespace(memory={})
    with pytest.raises(HouseDark):
        sp.list_namespaces(cfg, "xlii")
    with pytest.raises(HouseDark):
        sp.install_ids_in_namespace(cfg, "xlii", "ns")
    with pytest.raises(HouseDark):
        sp.delete_namespace(cfg, "xlii", "ns")


def test_embeddings_refused_when_dark(power_env):
    """source: invariant embeddings refused when dark"""
    _dark_file(power_env)
    from xlii.embedder import OpenAICompatEmbedder

    emb = OpenAICompatEmbedder(
        base_url="https://api.openai.com/v1",
        api_key_env="XLII_TEST_EMBED_KEY",
        model="text-embedding-3-small",
        dimension=1536,
        key_optional=True,
    )
    emb._client = SimpleNamespace(
        embeddings=SimpleNamespace(
            create=lambda **k: (_ for _ in ()).throw(AssertionError("http"))
        )
    )
    with pytest.raises(HouseDark):
        emb.embed(["hello"])


def test_set_meter_lands_0600_atomically(power_env, monkeypatch):
    """source: shape"""
    import stat

    set_meter("dark", actor="test")
    path = power_env / "power"
    assert path.read_text(encoding="utf-8") == "dark\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("xlii.atomicio.os.replace", boom)
    with pytest.raises(OSError):
        set_meter("live", actor="test")
    assert house_meter() == "dark"
