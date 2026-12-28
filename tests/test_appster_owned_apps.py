"""Offline tests for appster §6 owned apps: maker vs owner, dynamic `made`
widget discovery and wire, #69 two marks, coded app delivery by the owning
seat, #71 outside-navigation and send_file .xdc guards, and seat rename/rm
lifecycle (proposals/appster.md §6; speak-easy #62).
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from tests.test_seat_jids import _House, _Mouth, _Xep
from xlii import appster_desk as AD
from xlii import command_class as CC
from xlii import desk_digest as DD
from xlii import roster as R
from xlii import seat_mouths as SM
from xlii import stock_seats as SS
from xlii import widget_wire as WW
from xlii.tool_handlers.media import t_send_file

THREAD = "{jabber:client}thread"
STORE = "{urn:xmpp:hints}store"
NO_STORE = "{urn:xmpp:hints}no-store"
OWNER = "sample_owner@home.example"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import xlii.config as C
    import xlii.persona as P
    import xlii.plugin as PL
    from xlii.seat_restock import reset_startup_notice_state

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.delenv("XLII_AGENT", raising=False)
    monkeypatch.delenv("XLII_SEAT", raising=False)
    monkeypatch.delenv("XLII_JOB_ID", raising=False)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(P, "PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setattr(PL, "PLUGINS_DIR", cfg_dir / "plugins")
    monkeypatch.setattr(R, "ROSTER_FILE", cfg_dir / "roster.json")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    cfg = C.GlobalConfig.load()
    cfg.xmpp = {"domain": "home.example"}
    cfg.save()
    reset_startup_notice_state()
    yield tmp_path
    reset_startup_notice_state()


class _Stanza(dict):
    def __init__(self, sender: str, *, thread: str = "t-made", held_s: int = 0):
        super().__init__({"type": "chat", "from": sender, "body": ""})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if held_s:
            when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - held_s))
            ET.SubElement(self.xml, "{urn:xmpp:delay}delay", stamp=when)


class _Sealed:
    def __init__(self):
        self.xml = ET.Element("{jabber:client}message")
        ET.SubElement(self.xml, STORE)


def _door(monkeypatch: pytest.MonkeyPatch, body: str | dict, *, seat: str,
          thread: str = "t-made", held_s: int = 0):
    from xlii.config import GlobalConfig

    h = _House([OWNER])
    raw = body if isinstance(body, str) else json.dumps(body)
    m = _Mouth(SM.SeatAccount(seat, f"{seat}@home.example", seat), h, _Xep(encrypted=True, body=raw))
    m.plain = []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: True)
    sent, turns, files = [], [], []

    async def send(client, to, text, dress=None):
        sealed = _Sealed()
        if dress is not None:
            dress(sealed)
        sent.append((to, json.loads(text) if text.startswith("{") else text, sealed))

    async def send_file(client, to, path):
        files.append((client.account.seat, to, path))

    def run_seat(name, ask):
        turns.append((name, ask))
        return type("A", (), {"ok": True, "reply": "seat reply", "detail": ""})()

    asyncio.run(SM.handle_dm(
        m,
        _Stanza(OWNER + "/phone", thread=thread, held_s=held_s),
        cfg_load=GlobalConfig.load,
        run_seat=run_seat,
        send=send,
        send_file=send_file,
    ))
    return h, sent, turns, files


def _make_coded_dir(base: Path, *, name: str = "Sample Gauge", html: str = "<h1>Sample Gauge</h1>") -> Path:
    d = base / f"src-{name.lower().replace(' ', '-')}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.toml").write_text(f'name = "{name}"\ndescription = "Offline sample"\n', encoding="utf-8")
    (d / "index.html").write_text(f"<!doctype html><html><body>{html}</body></html>", encoding="utf-8")
    return d


def test_maker_owner_separation_and_dynamic_made_widget_advertising(env: Path):
    """source: spec proposals/appster.md §6 (registry keeps maker apart from owner; owning seat advertises urn:xlii:widget:made only while it owns an active app; sync_widgets refreshes caps dynamically)"""
    assert "made" not in WW.widgets_of("turner")
    assert WW.NS_WIDGET + "made" not in WW.features_of("turner")

    # Register a described app owned by turner: maker is appster, owner is turner
    app = AD.register_shape_app(
        shape="counter",
        name="Sample Parts",
        spec={"start": 0, "step": 1},
        for_seat="turner",
    )
    assert app["maker"] == "appster"
    assert app["owner"] == "turner"
    assert app["for"] == "turner"
    assert "made" in WW.widgets_of("turner")
    assert WW.NS_WIDGET + "made" in WW.features_of("turner")
    assert "made" not in WW.widgets_of("atlas")
    assert "made" not in WW.widgets_of("appster")

    # Unapproved coded app for atlas does NOT advertise made until approved
    coded_dir = _make_coded_dir(env, name="Sample Dial")
    waiting = AD.register_coded_app(coded_dir, for_seat="atlas", app_id="sample-dial")
    assert waiting["maker"] == "appster" and waiting["owner"] == "atlas"
    assert "made" not in WW.widgets_of("atlas")

    approved = AD.approve_coded_app("sample-dial")
    assert approved["state"] == "ready"
    assert "made" in WW.widgets_of("atlas")
    assert WW.NS_WIDGET + "made" in WW.features_of("atlas")

    # Dynamic XEP-0030/0115 caps sync on a live mouth
    added_f: list[str] = []
    removed_f: list[str] = []
    caps_broadcasts: list[bool] = []

    class _FakeDisco:
        def add_feature(self, feat: str):
            added_f.append(feat)

        def del_feature(self, feature: str = ""):
            removed_f.append(feature)

    class _FakeCaps:
        async def update_caps(self, broadcast: bool = False):
            caps_broadcasts.append(broadcast)

    fake_mouth = SimpleNamespace(plugin={"xep_0030": _FakeDisco(), "xep_0115": _FakeCaps()})
    # Remove turner's app -> turner stops advertising made and sync_widgets broadcasts the removal
    fake_mouth._advertised_features = set(WW.features_of("turner"))
    assert AD.remove_app(app["id"]) is True
    assert "made" not in WW.widgets_of("turner")
    changed = asyncio.run(SM.sync_widgets(fake_mouth, "turner"))
    assert changed is True
    assert WW.NS_WIDGET + "made" in removed_f
    assert caps_broadcasts == [True]
    # Second sync with no change is a no-op
    assert asyncio.run(SM.sync_widgets(fake_mouth, "turner")) is False


def test_made_wire_two_marks_isolation_and_zero_turns(env: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec proposals/appster.md §6 & speak-easy #69 (made wire requires outer thread and 'made': 1 with app as a field; owning seat serves only its own apps; never a seat turn)"""
    turner_app = AD.register_shape_app(
        shape="tally",
        name="Sample Tally",
        spec={"marks": ["ok", "scrap"]},
        for_seat="turner",
    )
    atlas_app = AD.register_shape_app(
        shape="counter",
        name="Sample Miles",
        spec={"start": 0, "step": 1},
        for_seat="atlas",
    )
    # Waiting coded app owned by turner must NOT show in made apps until approved
    AD.register_coded_app(_make_coded_dir(env, name="Sample Pending"), for_seat="turner", app_id="sample-pending")

    # 1. hello + apps through real seat_mouths door at turner (with outer thread)
    _h, sent, turns, _files = _door(monkeypatch, {"made": 1, "cmd": "hello", "id": "h1"}, seat="turner", thread="t-m1")
    assert turns == [] and len(sent) == 1
    assert sent[0][1] == {"made": 1, "ack": "hello", "id": "h1", "seat": "turner", "can": ["apps", "send", "get"]}
    assert sent[0][2].xml.find(THREAD).text == "t-m1"
    assert sent[0][2].xml.find(NO_STORE) is not None and sent[0][2].xml.find(STORE) is None

    _h, sent, turns, _files = _door(monkeypatch, {"made": 1, "cmd": "apps", "id": "a1"}, seat="turner", thread="t-m1")
    assert turns == []
    listed_ids = [a["id"] for a in sent[0][1]["apps"]]
    assert listed_ids == [turner_app["id"]]  # excludes atlas_app and unapproved sample-pending

    # 2. send with both marks ("made": 1 + outer thread, app as field) lands in turner's fenced digest
    _h, sent, turns, _files = _door(
        monkeypatch,
        {"made": 1, "cmd": "send", "id": "s1", "app": turner_app["id"], "data": {"marks": [{"mark": "ok", "n": 4}]}},
        seat="turner",
        thread="t-m1",
    )
    assert turns == []
    assert sent[0][1] == {"made": 1, "ack": "send", "id": "s1", "line": "turner has it."}
    digest_block = DD.desk_digest("turner")
    assert "<<<UNTRUSTED appster " in digest_block
    assert "Sample Tally" in digest_block and "ok=4" in digest_block

    # 3. Cross-seat send refused: turner cannot accept send for atlas's app
    _h, sent, turns, _files = _door(
        monkeypatch,
        {"made": 1, "cmd": "send", "id": "s-cross", "app": atlas_app["id"], "data": {"n": 9}},
        seat="turner",
        thread="t-m1",
    )
    assert turns == [] and sent[0][1]["no"] == "closed"
    assert AD.read_seat_submissions("atlas") == []

    # 4. #69 mark 1: with no outer <thread> the body is no wire ask (speak-easy #69: "A typed JSON ask with no
    #    thread is then a chat turn, not the widget's"): nothing is recorded, no `made` answer goes out, and the
    #    body reaches the seat as typing
    _h_nt, sent_nt, turns_nt, _files = _door(
        monkeypatch,
        {"made": 1, "cmd": "send", "id": "s-nothread", "app": turner_app["id"], "data": {"marks": [{"mark": "ok", "n": 99}]}},
        seat="turner",
        thread="",
    )
    assert all(r["ask_id"] != "s-nothread" for r in AD.read_seat_submissions("turner"))
    assert not any(isinstance(doc, dict) and "made" in doc for _to, doc, _sealed in sent_nt)
    assert [name for name, _ask in turns_nt] == ["turner"] and json.loads(turns_nt[0][1])["id"] == "s-nothread"

    # 5. #69 mark 2: app id used as wire key instead of "made" is nobody's (dropped, never a turn)
    _h_key, sent_key, turns_key, _files = _door(
        monkeypatch,
        {turner_app["id"]: 1, "cmd": "send", "id": "s-badkey", "data": {"marks": [{"mark": "ok", "n": 50}]}},
        seat="turner",
        thread="t-m1",
    )
    assert turns_key == [] and sent_key == []

    # 6. Workshop verbs (make/remove) are refused on made
    for workshop_cmd in ("make", "remove"):
        doc, _ = AD.run_made("turner", {"made": 1, "cmd": workshop_cmd, "id": "w1"})
        assert doc["no"] == "bad-cmd"


def test_coded_app_delivered_by_owning_seat_and_guards_block_navigation_and_send_file(env: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec proposals/appster.md §6 & speak-easy #71 (owning seat delivers approved coded .xdc into its own chat by code; pack refuses outside navigation; send_file refuses .xdc files)"""
    good_dir = _make_coded_dir(env, name="Sample Meter")
    AD.register_coded_app(good_dir, for_seat="turner", app_id="sample-meter")
    AD.approve_coded_app("sample-meter")

    # Owning seat (turner) delivers the verified .xdc file by code on made get
    _h, sent, turns, files = _door(
        monkeypatch,
        {"made": 1, "cmd": "get", "id": "g1", "app": "sample-meter"},
        seat="turner",
        thread="t-get",
    )
    assert turns == []
    assert sent[0][1]["ack"] == "get"
    assert len(files) == 1 and files[0][0] == "turner" and files[0][2] == AD.xdc_path_for("sample-meter")

    # Another seat owning an app (atlas) is refused getting turner's coded app
    AD.register_shape_app(shape="counter", name="Atlas Count", spec={"start": 0, "step": 1}, for_seat="atlas")
    _h2, sent2, turns2, files2 = _door(
        monkeypatch,
        {"made": 1, "cmd": "get", "id": "g2", "app": "sample-meter"},
        seat="atlas",
        thread="t-get",
    )
    assert turns2 == [] and files2 == [] and sent2[0][1]["no"] == "closed"

    # #71 outside navigation patterns are refused by pack_xdc
    for idx, bad_html in enumerate((
        "<script>window.open('x')</script>",
        "<script>location.assign('x')</script>",
        "<script>location.href = 'x'</script>",
        "<a href='mailto:sample@example.invalid'>mail</a>",
        "<a href='xmpp:sample@home.example'>chat</a>",
        "<meta http-equiv='refresh' content='0;url=x'>",
        "<a href='#a' target='_blank'>open</a>",
    )):
        bad_dir = _make_coded_dir(env / f"bad-{idx}", name=f"Bad {idx}", html=bad_html)
        with pytest.raises(AD.AppsterError):
            AD.pack_xdc(bad_dir, env / f"bad-{idx}.xdc")

    # send_file refuses .xdc files from a turn so the registry is the only path in
    proj_dir = env / "proj"
    proj_dir.mkdir()
    xdc_file = proj_dir / "sneaky.xdc"
    xdc_file.write_bytes(b"PK\x03\x04fake")
    outbox_dir = env / "outbox"
    outbox_dir.mkdir()
    ctx = SimpleNamespace(
        project=SimpleNamespace(project_root=proj_dir),
        outbox_dir=outbox_dir,
        seat_name="turner",
    )
    res = t_send_file(ctx, {"path": "sneaky.xdc"})
    assert res.is_error is True and ".xdc" in res.content
    assert list(outbox_dir.iterdir()) == []


def test_rename_carries_owned_apps_and_seat_rm_withdraws_unless_rehomed(env: Path):
    """source: spec proposals/appster.md §6 (seat rename carries owned apps and inbox; xlii appster move re-homes an app; seat rm withdraws apps still owned by the removed seat)"""
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat, role_digest

    # 1. Keeping restock of a renamed seat (broker -> market) carries owned apps + inbox
    old_role = "You are broker, old stock role."
    personas = env / "cfg" / "personas"
    personas.mkdir(parents=True, exist_ok=True)
    (personas / "broker.md").write_text("---\nid: broker\nplugins: [xlii-market]\n---\nVoice.\n", encoding="utf-8")
    R.save_roster(R.Roster(seats={
        "broker": R.Seat(
            name="broker", persona="broker", role=old_role,
            plugins=True, agent_desk=True, loadout_only=True,
            stock_role_sha=role_digest(old_role),
        ),
    }))
    # Seed a legacy row owned by broker + inbox submission
    AD._save_registry([{
        "id": "deal-tally", "name": "Deal Tally", "kind": "shape", "shape": "counter",
        "spec": {"start": 0, "step": 1}, "v": 1, "at": 100, "maker": "appster", "owner": "broker", "for": "broker",
    }])
    AD._record_submission("broker", {"id": "deal-tally", "name": "Deal Tally", "shape": "counter"}, {"n": 3},
                          thread="t1", ask_id="s1")

    diff = diff_stock_seat("broker")
    assert diff is not None and diff.appster_to_update == 1
    ok, note = apply_keeping_restock("broker")
    assert ok is True and "appster apps moved (1)" in note
    assert [a["id"] for a in AD.list_apps(for_seat="market")] == ["deal-tally"]
    assert AD.list_apps(for_seat="broker") == []
    assert "made" in WW.widgets_of("market") and "made" not in WW.widgets_of("broker")
    assert len(AD.read_seat_submissions("market")) == 1

    # 2. Re-homing saves an app before seat rm; unmoved apps (including .xdc) are withdrawn on seat rm
    SS.install_stock_seat("turner")
    SS.install_stock_seat("atlas")
    stay = AD.register_shape_app(shape="counter", name="Keep Counter", spec={"start": 0, "step": 1}, for_seat="turner")
    gone_shape = AD.register_shape_app(shape="timer", name="Drop Timer", spec={"secs": 30}, for_seat="turner")
    coded = AD.register_coded_app(_make_coded_dir(env, name="Drop Coded"), for_seat="turner", app_id="drop-coded")
    assert AD.xdc_path_for(coded["id"]).is_file()

    assert CC.classify(["appster", "move", stay["id"], "atlas"]).cls == CC.OWNER
    moved = AD.rehome_app(stay["id"], "atlas", owner_only=True)
    assert moved["owner"] == "atlas" and moved["maker"] == "appster"

    R.seat_rm("turner")
    assert AD.list_apps(for_seat="turner") == []
    assert "made" not in WW.widgets_of("turner")
    assert not AD.xdc_path_for(coded["id"]).exists()
    assert not any(a["id"] == gone_shape["id"] for a in AD.list_apps())
    assert [a["id"] for a in AD.list_apps(for_seat="atlas")] == [stay["id"]]
    assert "made" in WW.widgets_of("atlas")
