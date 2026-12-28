"""Seat JIDs S0 — a roster seat's own address on the house (proposals/seat-jids.md)."""

from __future__ import annotations

import json

import pytest

from xlii.jid_house import JidError, add_account, list_accounts, seat_jid, seat_localpart


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A temp config with an XMPP house and a roster holding sarah; the vault
    store is captured, never a real vault."""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    import xlii.config as C
    from xlii.config import GlobalConfig

    (tmp_path / "cfg").mkdir(exist_ok=True)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "cfg" / "config.json")
    cfg = GlobalConfig.load()
    cfg.xmpp = {"domain": "home.example"}
    cfg.save()
    from xlii.roster import seat_add

    seat_add("sarah")
    stored: dict = {}
    monkeypatch.setattr("xlii.jid_house._store_password", lambda local, pw: stored.__setitem__(local, pw) or True)
    return GlobalConfig, stored, tmp_path / "cfg"


class _Console:
    def __init__(self):
        self.printed: list[str] = []

    def print(self, *a, **kw):
        self.printed.append(str(a[0]) if a else "")


def test_a_seat_gets_one_address_only_when_it_is_on_the_roster(house):
    """source: spec proposals/seat-jids.md S0 gate (a seat's account is minted only for a seat on the roster)"""
    cfg_cls, stored, _ = house
    cfg = cfg_cls.load()
    with pytest.raises(JidError, match="no seat 'nobody' on the roster"):
        add_account(cfg, "nobody", role="seat")
    mint = add_account(cfg, "sarah", role="seat", register=False)
    assert mint.jid == "sarah@home.example" and mint.seat == "sarah" and mint.role == "seat"
    cfg = cfg_cls.load()
    assert seat_jid(cfg, "sarah") == "sarah@home.example" and seat_localpart(cfg, "sarah") == "sarah"
    assert [m.seat for m in list_accounts(cfg)] == ["sarah"]
    with pytest.raises(JidError, match="already has sarah@home.example"):
        add_account(cfg, "sarah-two", role="seat", seat="sarah", register=False)
    assert seat_jid(cfg, "iris") == ""


def test_the_password_is_in_the_vault_and_in_no_file_xlii_writes(house):
    """source: spec proposals/house-team.md v2-C (vault secret per JID, never in roster.json) — seat-jids S0 gate"""
    cfg_cls, stored, cfg_dir = house
    add_account(cfg_cls.load(), "sarah", role="seat", register=False)
    pw = stored["sarah"]
    assert len(pw) >= 16
    for f in cfg_dir.rglob("*"):
        if f.is_file():
            assert pw not in f.read_text(errors="replace"), f.name
    roster = json.loads((cfg_dir / "roster.json").read_text())
    assert "jid" not in json.dumps(roster)                                     # the ledger is the one record


def test_slash_seat_jid_mints_shows_and_keeps_the_password_off_the_tape(house):
    """source: invariant the tape is kept, so a password never goes on it: a BYO server gets the register line with PASSWORD in its place and the terminal line that reveals it"""
    cfg_cls, stored, _ = house
    from xlii.repl_cmds.roster import _seat_handler

    c = _Console()
    _seat_handler("/seat jid sarah", {"console": c})
    tape = "\n".join(c.printed)
    assert "sarah: sarah@home.example (on the ledger" in tape
    assert "prosodyctl register sarah home.example PASSWORD" in tape and "xlii jid show sarah --reveal" in tape
    assert stored["sarah"] not in tape
    show = _Console()
    _seat_handler("/seat show sarah", {"console": show})
    assert "jid: sarah@home.example" in show.printed
    again = _Console()
    _seat_handler("/seat jid sarah", {"console": again})
    assert again.printed == ["sarah: sarah@home.example"]                    # asked again: shown, not re-minted


def test_removing_a_seat_names_the_address_it_leaves(house):
    """source: spec proposals/seat-jids.md S0 gate (removing the seat says which account remains and the line that removes it)"""
    cfg_cls, _, _ = house
    from xlii.repl_cmds.roster import _seat_handler

    _seat_handler("/seat jid sarah", {"console": _Console()})
    c = _Console()
    _seat_handler("/seat rm sarah", {"console": c})
    assert any("sarah@home.example is still on the house" in s and "xlii jid rm sarah@home.example" in s
               for s in c.printed)


def test_jid_rm_takes_the_account_off_the_ledger_and_prints_the_deluser_line(house, monkeypatch):
    """source: invariant xlii jid rm removes one house account from the ledger and the vault, and with no admin remote prints the server's deluser line"""
    cfg_cls, _, _ = house
    import argparse

    from xlii.cmds import jid as jid_cmd

    add_account(cfg_cls.load(), "sarah", role="seat", register=False)
    unset = []
    monkeypatch.setattr("xlii.vault.Vault.unlock", classmethod(lambda cls, **kw: type("V", (), {
        "unset": lambda self, ns, key: unset.append((ns, key))})()))
    lines = []
    monkeypatch.setattr(jid_cmd.console, "print", lambda *a, **kw: lines.append(str(a[0]) if a else ""))
    assert jid_cmd.cmd_jid_rm(argparse.Namespace(localpart="sarah@home.example", yes=True)) == 0
    assert seat_jid(cfg_cls.load(), "sarah") == "" and unset == [("xlii:xmpp", "sarah")]
    assert any("prosodyctl deluser sarah@home.example" in s for s in lines)


# --------------------------------------------------------------------------- #
#  S1 — the mouth: one session per seat JID, presence = DARK · bench · busy
# --------------------------------------------------------------------------- #

class _FakeMouth:
    def __init__(self, account, password, **kw):
        self.account, self.password, self.kw = account, password, kw
        self.connected = False
        self.sent: list = []
        self.shown = None

    def connect(self):
        self.connected = True

    def show(self, state):
        if state != self.shown:
            self.sent.append(state)
            self.shown = state


def _two_seats(house):
    cfg_cls, stored, cfg_dir = house
    from xlii.roster import seat_add

    seat_add("iris")
    add_account(cfg_cls.load(), "sarah", role="seat", register=False)
    add_account(cfg_cls.load(), "iris", role="seat", register=False)
    return cfg_cls, stored, cfg_dir


def test_one_process_holds_a_session_per_seat_and_skips_one_with_no_password(house, caplog):
    """source: spec proposals/seat-jids.md S1 gate (one process holds N sessions; a seat JID with no password in the vault is skipped and named, never crashes the daemon)"""
    from xlii import seat_mouths as SM

    cfg_cls, stored, cfg_dir = _two_seats(house)
    passwords = {"sarah": stored["sarah"]}                           # iris's never reached the vault
    with caplog.at_level("WARNING"):
        mouths = SM.start_mouths(cfg_cls.load(), state_dir=cfg_dir, password_for=lambda lp: passwords.get(lp, ""),
                                 factory=_FakeMouth)
    assert [m.account.jid for m in mouths] == ["sarah@home.example"] and mouths[0].connected
    assert mouths[0].password == stored["sarah"]
    assert "seat iris (iris@home.example): no password in the vault" in caplog.text

    def boom(account, password, **kw):
        raise RuntimeError("slixmpp missing")

    assert SM.start_mouths(cfg_cls.load(), state_dir=cfg_dir, password_for=lambda lp: "pw", factory=boom) == []


def test_presence_is_dark_then_bench_then_busy(house, monkeypatch):
    """source: spec proposals/house-team.md v2-C (presence is bench/busy; unavailable = benched; DARK stays house-wide) — seat-jids S1 gate"""
    from xlii import seat_mouths as SM

    assert SM.presence_for(dark=True, benched=False, busy=True) == ("unavailable", "the house is dark")
    assert SM.presence_for(dark=False, benched=True, busy=True) == ("unavailable", "benched")
    assert SM.presence_for(dark=False, benched=False, busy=True) == ("dnd", "busy")
    assert SM.presence_for(dark=False, benched=False, busy=False) == ("", "free")
    cfg_cls, stored, cfg_dir = _two_seats(house)
    mouths = SM.start_mouths(cfg_cls.load(), state_dir=cfg_dir, password_for=lambda lp: "pw", factory=_FakeMouth)
    sarah, iris = sorted(mouths, key=lambda m: m.account.seat, reverse=True)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: {"iris"})
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    SM.tick(mouths, cfg_cls.load())
    assert sarah.sent == [("", "free")] and iris.sent == [("dnd", "busy")]
    SM.tick(mouths, cfg_cls.load())
    assert len(sarah.sent) == 1                                         # no change, nothing on the wire
    from xlii.jid_house import set_bench

    set_bench(cfg_cls.load(), "sarah", True)
    SM.tick(mouths, cfg_cls.load())
    assert sarah.sent[-1] == ("unavailable", "benched")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    SM.tick(mouths, cfg_cls.load())
    assert sarah.sent[-1] == iris.sent[-1] == ("unavailable", "the house is dark")


def test_busy_reads_the_claimed_tickets_on_the_board(house, tmp_path, monkeypatch):
    """source: invariant a seat is busy while a ticket of its own is claimed on the job board, whichever process claimed it"""
    from xlii import seat_mouths as SM
    from xlii.job_board import JobBoard

    root = tmp_path / "jobs"
    monkeypatch.setattr("xlii.farm.job_board_root", lambda cfg: root)
    board = JobBoard(root)
    board.ensure()
    seen = []
    monkeypatch.setattr(JobBoard, "list_claimed",
                        lambda self: seen.append(self.root) or [type("T", (), {"assignee": "iris"})(),
                                                               type("T", (), {"assignee": ""})()])
    assert SM.busy_seats(None) == {"iris"} and seen == [root]


def test_slash_seat_bench_takes_a_seat_off_the_air_and_back(house):
    """source: spec proposals/house-team.md v2-C (per-seat off is bench, presence; not a second DARK)"""
    cfg_cls, _, _ = house
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.seat_mouths import seat_accounts

    c = _Console()
    _seat_handler("/seat bench sarah", {"console": c})
    assert "has no address" in c.printed[0]
    add_account(cfg_cls.load(), "sarah", role="seat", register=False)
    c = _Console()
    _seat_handler("/seat bench sarah", {"console": c})
    assert seat_accounts(cfg_cls.load())[0].benched and "benched" in c.printed[0]
    _seat_handler("/seat bench sarah off", {"console": _Console()})
    assert not seat_accounts(cfg_cls.load())[0].benched


def test_the_seat_mouths_module_loads_without_slixmpp(monkeypatch):
    """source: invariant /seat bench reads the seat mouths on a base install: slixmpp is imported only where a session is made"""
    import importlib
    import sys

    monkeypatch.setitem(sys.modules, "slixmpp", None)
    import xlii.seat_mouths as SM

    importlib.reload(SM)
    assert SM.presence_for(dark=False, benched=False, busy=False) == ("", "free")


# --------------------------------------------------------------------------- #
#  S2 — the work door: a DM to a seat's address runs that seat
# --------------------------------------------------------------------------- #

def test_the_door_drops_seats_and_strangers_and_refuses_on_dark_bench_or_busy():
    """source: spec proposals/house-team.md v2-C (DM to reviewer@ is work-traffic if a human sent it; seat-to-seat without a ticket is refused) — seat-jids S2 gate (anyone else, or a seat with no ticket, is refused)"""
    from xlii.seat_mouths import door_decision

    base = dict(seat_senders={"iris@home.example"}, allowlisted=True, dark=False, benched=False, busy=False,
                lane_open=True)   # a closed lane refuses: tests/test_seat_lanes.py
    assert door_decision(sender="me@home.example", **base) == ("run", "")
    assert door_decision(sender="iris@home.example", **base)[0] == "drop"
    assert door_decision(sender="x@evil.example", **{**base, "allowlisted": False}) == ("drop", "not in whitelist")
    assert door_decision(sender="me@home.example", **{**base, "dark": True, "benched": True})[1].startswith("the house is dark")
    assert door_decision(sender="me@home.example", **{**base, "benched": True}) == ("refuse", "benched")
    assert door_decision(sender="me@home.example", **{**base, "busy": True})[0] == "refuse"


class _Xep:
    def __init__(self, *, encrypted=True, body="draft the release note", trust="TRUSTED"):
        self.encrypted, self.body, self.trust = encrypted, body, trust

    def is_encrypted(self, stanza):
        return self.encrypted

    async def decrypt_message(self, stanza):
        return {"body": self.body}, type("D", (), {"trust_level_name": self.trust, "identity_key": b"k1"})()

    async def get_session_manager(self):
        return _SM(self)


class _SM:
    def __init__(self, xep):
        self.xep = xep
        self.set: list = []

    async def get_device_information(self, jid):
        return frozenset({type("I", (), {"identity_key": b"k1", "trust_level_name": self.xep.trust})()})

    async def set_trust(self, jid, key, level):
        self.xep.trust = level


class _Limiter:
    def check(self, sender):
        return True, ""


class _House(dict):
    def __init__(self, allowed, trust="TRUSTED", admin_jids=None):
        super().__init__({"xep_0384": _Xep(trust=trust)})
        self.cfg = type("C", (), {"allowed_jids": allowed, "admin_jids": list(admin_jids or [])})()
        self.rate_limiter = _Limiter()
        self.boundjid = type("J", (), {"bare": "throne@home.example"})()
        self.audits: list = []

    def _audit(self, sender, body, status):
        self.audits.append((sender, body, status))


class _Mouth(dict):
    def __init__(self, account, house, xep):
        super().__init__({"xep_0384": xep})
        self.account, self.house = account, house
        self.running = False
        self.shown: list = []

    def show(self, state):
        self.shown.append(state)

    def make_message(self, **kw):
        sent = self.plain

        class M(dict):
            def send(self):
                sent.append(self["body"])
        return M()


def _dm(house_fixture, monkeypatch, *, sender="me@home.example", xep=None, allowed=("me@home.example",),
        house_trust="TRUSTED", lane=True):
    import asyncio

    from xlii import seat_mouths as SM

    from xlii.jid_house import seat_jid

    cfg_cls, _, _ = house_fixture
    if not seat_jid(cfg_cls.load(), "sarah"):
        _two_seats(house_fixture)
    house = _House(list(allowed), trust=house_trust)
    mouth = _Mouth(SM.SeatAccount("sarah", "sarah@home.example", "sarah"), house, xep or _Xep())
    mouth.plain = []
    sent, ran = [], []
    send = lambda client, to, body: _async(sent.append((client, to, body)))  # noqa: E731 — the daemon's sender, faked
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    if lane is not None:   # None: the real roster decides (seat-lanes L0)
        monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: lane)

    def run_seat(name, ask):
        ran.append((name, ask))
        return type("A", (), {"ok": True, "reply": "Here is the note.", "detail": ""})()

    stanza = {"type": "chat", "from": sender + "/phone"}
    asyncio.run(SM.handle_dm(mouth, stanza, cfg_load=cfg_cls.load, run_seat=run_seat, send=send))
    return mouth, house, sent, ran


async def _noop():
    return None


def _async(_):
    return _noop()


def test_a_dm_from_the_owner_runs_the_seat_and_the_reply_comes_from_its_own_address(house, monkeypatch):
    """source: spec proposals/seat-jids.md S2 gate (the reply is from the seat's own JID; the seat runs as in a local run)"""
    mouth, house_, sent, ran = _dm(house, monkeypatch)
    assert ran == [("sarah", "draft the release note")]
    assert sent == [(mouth, "me@home.example", "Here is the note.")] and mouth.shown == [("dnd", "busy")]
    assert ("me@home.example", None, "seat sarah: work") in house_.audits         # the audit never keeps the ask


def test_strangers_and_other_seats_get_nothing_run_and_nothing_sent(house, monkeypatch):
    """source: spec proposals/seat-jids.md S2 gate (a refused sender gets nothing run)"""
    for sender in ("x@evil.example", "iris@home.example"):
        mouth, house_, sent, ran = _dm(house, monkeypatch, sender=sender, allowed=("me@home.example", "iris@home.example"))
        assert ran == [] and sent == [] and mouth.plain == []


def test_an_unencrypted_dm_is_refused_in_plain_and_a_benched_seat_says_so(house, monkeypatch):
    """source: invariant a seat's address takes OMEMO only, as the house does, and a benched seat answers that it is benched without running"""
    import asyncio

    from xlii import seat_mouths as SM
    from xlii.jid_house import set_bench

    mouth, _, sent, ran = _dm(house, monkeypatch, xep=_Xep(encrypted=False))
    assert ran == [] and mouth.plain == ["[sarah] OMEMO required; message rejected."]
    cfg_cls, _, _ = house
    set_bench(cfg_cls.load(), "sarah", True)
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: True)   # an open lane (seat-lanes L0)
    h = _House(["me@home.example"])
    m = _Mouth(SM.SeatAccount("sarah", "sarah@home.example", "sarah"), h, _Xep())
    m.plain = []
    out = []
    asyncio.run(SM.handle_dm(m, {"type": "chat", "from": "me@home.example/phone"}, cfg_load=cfg_cls.load,
                             run_seat=lambda n, a: (_ for _ in ()).throw(AssertionError("ran")),
                             send=lambda client, to, body: _async(out.append(body))))
    assert out == ["[sarah] benched"]


def test_the_house_trust_vouches_for_the_owners_device_once_and_nothing_else(house, monkeypatch):
    """source: invariant the house's own OMEMO trust is the anchor: a device the daemon trusts for that sender is trusted in the seat's store, and an untrusted one is refused with the pin line"""
    mouth, _, sent, ran = _dm(house, monkeypatch, xep=_Xep(trust="UNDECIDED"))
    assert ran and mouth["xep_0384"].trust == "TRUSTED"                       # vouched: the seat's store now trusts it
    mouth, _, sent, ran = _dm(house, monkeypatch, xep=_Xep(trust="UNDECIDED"), house_trust="UNDECIDED")
    assert ran == [] and "device not trusted" in sent[0][2] and "throne@home.example" in sent[0][2]


# --------------------------------------------------------------------------- #
#  S3a — lending: /seat lend, lendable_seats, the offer lists lent seats
# --------------------------------------------------------------------------- #

class _Desk(_Console):
    """A console with a human at it: request_input answers from a feed."""

    xlii_foreground = True

    def __init__(self, answers):
        super().__init__()
        self.answers = list(answers)

    def request_input(self, prompt, *, secret=False):
        self.printed.append(prompt)
        return self.answers.pop(0) if self.answers else None


def test_lending_a_seat_takes_the_typed_phrase_and_only_a_read_worker_seat(house):
    """source: spec proposals/house-team.md v2-B (/seat lend on: human_only + typed confirm; write/operator seats cannot be lendable)"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import lendable_seats, load_roster, seat_add

    wrong = _Desk(["lend sara"])
    _seat_handler("/seat lend on sarah", {"console": wrong})
    assert not load_roster().seats["sarah"].lend and "not lent" in wrong.printed[-1]
    ok = _Desk(["lend sarah"])
    _seat_handler("/seat lend on sarah", {"console": ok})
    assert "Type 'lend sarah' to confirm" in ok.printed[0] and lendable_seats() == ["sarah"]
    _seat_handler("/seat lend off sarah", {"console": _Console()})            # off asks nothing
    assert lendable_seats() == []
    seat_add("coder", hire="write")
    c = _Desk(["lend coder"])
    _seat_handler("/seat lend on coder", {"console": c})
    assert "lend cannot be true on write or operator seats" in c.printed[-1] and lendable_seats() == []


def test_the_offer_lists_lent_seats_and_none_when_benched_or_dark(house, tmp_path):
    """source: spec proposals/house-team.md v2-B (offer seats: id, job, hire — never keys or paths; empty when DARK or benched)"""
    import json
    from types import SimpleNamespace

    from xlii.farm_xmpp import FarmRuntime
    from xlii.job_board import JobBoard
    from xlii.roster import seat_edit

    _cfg_cls, _stored, cfg_dir = house
    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    gcfg = SimpleNamespace(jobs={"offers": ["explore"], "node": "throne", "board": str(tmp_path / "board")})
    rt = FarmRuntime(gcfg, node="throne", board=JobBoard(tmp_path / "board"), send_body=lambda b: None, pickup=True)
    assert json.loads(rt.current_offer_body())["seats"] == [{"id": "sarah", "job": "explore", "hire": "read"}]
    rt.pickup = False                                                          # benched
    assert json.loads(rt.current_offer_body())["seats"] == []
    rt.pickup = True
    (cfg_dir / "power").write_text("dark\n")
    assert json.loads(rt.current_offer_body())["seats"] == []


# --------------------------------------------------------------------------- #
#  S3b — a lend ask: claimed and run only by the machine that lends the seat
# --------------------------------------------------------------------------- #

def _rt(tmp_path, node, sent=None):
    from types import SimpleNamespace

    from xlii.farm_xmpp import FarmRuntime
    from xlii.job_board import JobBoard

    gcfg = SimpleNamespace(jobs={"offers": ["explore"], "node": node, "board": str(tmp_path / node)})
    return FarmRuntime(gcfg, node=node, board=JobBoard(tmp_path / node),
                       send_body=(sent.append if sent is not None else (lambda b: None)), pickup=True)


def _house_ad(*, lend):
    from xlii.farm import KIND_HOUSE, Ticket

    return Ticket.make(kind=KIND_HOUSE, job="explore", task="sort the inbox", assignee="sarah",
                       cap_snap="worker", traffic="work", lend=lend)


def test_only_a_lend_ask_for_a_seat_this_machine_lends_is_claimable(house):
    """source: spec proposals/seat-jids.md S3b gate (a ticket the poster runs itself is never claimed elsewhere; a lend ask is run by the machine that holds the seat and nowhere else)"""
    from xlii.farm import Ticket, skip_reason
    from xlii.roster import seat_edit

    ask, own = _house_ad(lend=True), _house_ad(lend=False)
    assert Ticket.from_dict(ask.to_dict()).lend is True and "lend" not in own.to_dict()
    assert skip_reason(own, None) == "kind 'house' is not advisory"             # the poster runs it; nobody claims it
    assert skip_reason(ask, None) == "seat 'sarah' is not lent from this machine"
    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    assert skip_reason(ask, None) is None
    assert skip_reason(own, None) == "kind 'house' is not advisory"             # still: no double run


def test_a_lend_ask_runs_through_the_seat_runner_on_the_lending_machine(house, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md v2-B (consider calls run_seat_ticket when assignee matches a local lendable seat; claim node = occupancy nick)"""
    import asyncio

    from xlii import farm_xmpp
    from xlii.farm import JobResult
    from xlii.farm_muc import encode_ad
    from xlii.roster import seat_edit

    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    monkeypatch.setattr(farm_xmpp, "CLAIM_GRACE_S", 0, raising=False)
    monkeypatch.setattr("xlii.farm_muc.CLAIM_GRACE_S", 0)
    ran = []

    def seat_runner(ticket, gcfg, **kw):
        ran.append(ticket.assignee)
        return JobResult(id=ticket.id, status="done", node="?", job=ticket.job, text="inbox sorted")

    monkeypatch.setattr("xlii.seat_run.run_seat_ticket", seat_runner)
    monkeypatch.setattr(farm_xmpp, "run_ticket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("run_ticket")))
    sent: list = []
    rt = _rt(tmp_path, "laptop", sent)
    ask = _house_ad(lend=True)
    rt.ingest(encode_ad(ask), owner=True)
    result = asyncio.run(rt.consider(ask))
    assert ran == ["sarah"] and result.status == "done" and result.node == "laptop"
    assert any('"op": "claim"' in b for b in sent) and any('"op": "result_ptr"' in b for b in sent)
    assert not any("inbox sorted" in b for b in sent)
    own = _house_ad(lend=False)
    rt.ingest(encode_ad(own), owner=True)
    assert asyncio.run(rt.consider(own)) is None and ran == ["sarah"]           # never claimed: no double run


def test_a_seat_lent_elsewhere_gets_a_lend_ask_and_nothing_runs_here(house, tmp_path):
    """source: spec proposals/house-team.md v2-B ("borrow my other box's inbox seat") — seat-jids S3b: the posting machine runs nothing; only the job room's owner posts one"""
    import json

    import pytest

    from xlii.farm_muc import encode_offer
    from xlii.roster import RosterError
    from xlii.seat_run import LEND_ASK, SeatRunError, post_house_seat

    cfg_cls, _, _ = house
    throne = _rt(tmp_path, "throne")
    throne.ingest(encode_offer(node="laptop", offers=["explore"],
                               seats=[{"id": "inbox", "job": "explore", "hire": "read"}]), from_nick="laptop")
    rooms = json.loads((throne.board.root / "room_seats.json").read_text())
    assert rooms["inbox"]["node"] == "laptop" and "throne" not in json.dumps(rooms)
    published = []
    cfg = cfg_cls.load()
    cfg.jobs = {"muc": "deals@rooms.home.example", "board": str(throne.board.root)}

    def never(*a, **k):
        raise AssertionError("ran locally")

    ticket, how = post_house_seat("inbox", "sort the inbox", cfg, board=throne.board, is_owner=True,
                                  publish=lambda cfg, t: published.append(t.id), oneshot=never)
    assert how == LEND_ASK and ticket.lend and ticket.assignee == "inbox" and published == [ticket.id]
    with pytest.raises(SeatRunError, match="only the job room's owner"):
        post_house_seat("inbox", "again", cfg, board=throne.board, is_owner=False, oneshot=never)
    assert [t.id for t in throne.board.list_open()] == [ticket.id]              # the refused one left no ticket
    with pytest.raises(RosterError, match="no seat 'nobody'"):
        post_house_seat("nobody", "x", cfg, board=throne.board, is_owner=True, oneshot=never)


# --------------------------------------------------------------------------- #
#  S3c — a lent seat speaks for itself in the room, vouched by its house
# --------------------------------------------------------------------------- #

def test_a_lent_seat_with_an_address_is_offered_with_its_own_nick(house, tmp_path):
    """source: spec proposals/house-team.md v2-C (the occupancy nick is the seat JID localpart) — seat-jids S3c"""
    import json

    from xlii.roster import seat_edit

    cfg_cls, _, _ = house
    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    add_account(cfg_cls.load(), "sarah-bot", role="seat", seat="sarah", register=False)
    rt = _rt(tmp_path, "throne")
    assert json.loads(rt.current_offer_body())["seats"] == [
        {"id": "sarah", "job": "explore", "hire": "read", "nick": "sarah-bot"}]


def test_a_seats_claim_counts_only_when_its_house_vouches_for_the_nick(house, tmp_path):
    """source: spec proposals/seat-jids.md S3c gate (a seat nick the house does not vouch for is ignored; IDENTITY_OPS hold with the seat as occupant)"""
    from xlii.farm_muc import encode_ad, encode_claim, encode_offer

    rt = _rt(tmp_path, "observer")
    ask = _house_ad(lend=True)
    rt.ingest(encode_ad(ask), owner=True)
    claim = encode_claim(job_id=ask.id, node="sarah-bot", house="laptop")
    assert rt.ingest(claim, from_nick="sarah-bot") is None                    # no offer from laptop yet
    rt.ingest(encode_offer(node="laptop", offers=["explore"],
                           seats=[{"id": "sarah", "job": "explore", "hire": "read", "nick": "sarah-bot"}]),
              from_nick="laptop")
    assert rt.ingest(encode_claim(job_id=ask.id, node="sample_stranger", house="laptop"), from_nick="sample_stranger") is None
    assert rt.ingest(claim, from_nick="impostor") is None                      # the nick must be the claimed node
    assert rt.ingest(claim, from_nick="sarah-bot") == "claim"
    assert rt.ledger.winner(ask.id) == "sarah-bot"
    assert rt.ingest(encode_claim(job_id="x" * 32, node="laptop"), from_nick="laptop") == "claim"   # a machine: as before


def test_a_lend_ask_is_claimed_and_answered_under_the_seats_own_nick(house, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md v2-C (lend = that JID, never throne@; the claim's node is the seat's nick) — seat-jids S3c"""
    import asyncio
    import json

    from xlii import farm_xmpp
    from xlii.farm import JobResult
    from xlii.farm_muc import encode_ad
    from xlii.roster import seat_edit

    cfg_cls, _, _ = house
    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    add_account(cfg_cls.load(), "sarah-bot", role="seat", seat="sarah", register=False)
    monkeypatch.setattr(farm_xmpp, "CLAIM_GRACE_S", 0)
    monkeypatch.setattr("xlii.seat_run.run_seat_ticket",
                        lambda t, g, **kw: JobResult(id=t.id, status="done", node="?", job=t.job, text="sorted"))
    machine, as_seat = [], []
    rt = _rt(tmp_path, "laptop", machine)
    rt.seat_senders["sarah-bot"] = as_seat.append
    ask = _house_ad(lend=True)
    rt.ingest(encode_ad(ask), owner=True)
    result = asyncio.run(rt.consider(ask))
    assert result.status == "done" and result.node == "sarah-bot"
    sent = [json.loads(b) for b in as_seat]
    assert [m["op"] for m in sent] == ["claim", "result_ptr"]
    assert all(m.get("house") == "laptop" for m in sent) and sent[0]["node"] == "sarah-bot"
    assert not any("sorted" in b for b in as_seat)
    assert not any('"op": "claim"' in b or '"op": "result_ptr"' in b for b in machine)   # the machine did not speak for it


def test_a_lent_seats_session_joins_the_room_as_itself_once_the_house_is_there(house, monkeypatch):
    """source: spec proposals/seat-jids.md S3c (the seat joins on its own session, nick = its localpart; the house, the room's owner, makes its address a member)"""
    import asyncio
    from types import SimpleNamespace

    from xlii import seat_mouths as SM
    from xlii.roster import seat_edit

    cfg_cls, _, _ = house
    calls = []

    class Muc:
        def __init__(self, who):
            self.who = who

        async def set_affiliation(self, room, affiliation, *, jid=None):
            calls.append((self.who, "affiliation", str(room), affiliation, str(jid)))

        async def join_muc_wait(self, room, nick, **kw):
            calls.append((self.who, "join", str(room), nick))

    class Client(dict):
        def __init__(self, who, account=None):
            super().__init__({"xep_0045": Muc(who)})
            self.account = account

        def send_message(self, **kw):
            calls.append((self["xep_0045"].who, "say", kw["mbody"]))

    offers = []
    rt = SimpleNamespace(seat_senders={}, post_offer=lambda force=False: offers.append(force))
    house_client = Client("house")
    house_client._farm_runtime = rt
    mouth = Client("sarah", SM.SeatAccount("sarah", "sarah@home.example", "sarah"))

    def cfg_with_room():
        c = cfg_cls.load()
        c.jobs = {"muc": "deals@rooms.home.example"}
        return c

    assert asyncio.run(SM.join_room(mouth, house_client, cfg_with_room, wait=0.1)) is False   # not lent
    assert calls == []
    seat_edit("sarah", {"lend": True}, ceremony=True)   # the desk ceremony, as /seat lend on
    assert asyncio.run(SM.join_room(mouth, house_client, cfg_with_room, wait=0.1)) is True
    assert calls == [("house", "affiliation", "deals@rooms.home.example", "member", "sarah@home.example"),
                     ("sarah", "join", "deals@rooms.home.example", "sarah")]
    rt.seat_senders["sarah"]('{"op": "claim"}')
    assert calls[-1] == ("sarah", "say", '{"op": "claim"}') and offers == [True]
    lonely = Client("house")                                                   # never joined the room
    assert asyncio.run(SM.join_room(mouth, lonely, cfg_with_room, wait=0.05)) is False


# --------------------------------------------------------------------------- #
#  seat-lanes L0 — the lane switch: a seat answers the phone only when opened
# --------------------------------------------------------------------------- #

def test_the_door_refuses_a_closed_lane_and_names_the_switch():
    """source: spec proposals/seat-lanes.md L0 gate (a DM to a seat with a closed lane is refused without running the seat)"""
    from xlii.seat_mouths import door_decision

    base = dict(seat_senders=set(), allowlisted=True, dark=False, benched=False, busy=False, seat="iris")
    verdict, why = door_decision(sender="me@home.example", **base)
    assert verdict == "refuse" and "`/seat lane on iris`" in why
    assert door_decision(sender="me@home.example", **base, lane_open=True) == ("run", "")
    assert door_decision(sender="x@evil.example", **{**base, "allowlisted": False}) == ("drop", "not in whitelist")


def test_a_dm_to_a_seat_whose_lane_is_closed_is_refused_without_running(house, monkeypatch):
    """source: spec proposals/seat-lanes.md L0 gate (a DM to a seat with a closed lane is refused without running the seat)"""
    mouth, _house, sent, ran = _dm(house, monkeypatch, lane=None)        # the real roster: no lane opened
    assert ran == []
    assert sent and "lane is closed" in sent[-1][2] and "/seat lane on sarah" in sent[-1][2]


def test_opening_a_lane_takes_the_desk_and_the_typed_phrase(house):
    """source: spec proposals/seat-lanes.md L0 gate (opening the lane from a task step or a non-console surface is refused)"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import lane_open, load_roster

    away = _Console()
    away.xlii_foreground = False                                         # a surface marked as no human (a job, the face's tools)
    _seat_handler("/seat lane on sarah", {"console": away})
    assert not lane_open("sarah") and "needs a human at the desk" in away.printed[-1]
    mute = _Console()                                                    # can't prompt anyone (a pipe, a task step's capture)
    _seat_handler("/seat lane on sarah", {"console": mute})
    assert not lane_open("sarah") and "stays closed" in mute.printed[-1]
    wrong = _Desk(["lane sara"])
    _seat_handler("/seat lane on sarah --cap 3", {"console": wrong})
    assert not lane_open("sarah") and "stays closed" in wrong.printed[-1]
    ok = _Desk(["lane sarah"])
    _seat_handler("/seat lane on sarah --cap 3", {"console": ok})
    seat = load_roster().seats["sarah"]
    assert "Type 'lane sarah' to confirm" in ok.printed[0]
    assert seat.lane and seat.lane_cap_usd == 3.0 and "cap $3/day" in ok.printed[-1]
    _seat_handler("/seat lane off sarah", {"console": _Console()})        # off asks nothing
    assert not lane_open("sarah")


def test_seat_edit_cannot_open_a_lane_or_lend_a_seat_around_the_ceremony(house):
    """source: spec proposals/seat-lanes.md L0 gate (opening the lane from a task step or a non-console surface is refused)
    /seat edit reaches seat_edit from any surface (a task step too), so the
    ceremony fields refuse there; lend had the same hole before L0."""
    import pytest

    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import RosterError, lane_open, lendable_seats, seat_edit

    out = _Console()
    _seat_handler("/seat edit sarah --lane true", {"console": out})
    assert not lane_open("sarah") and "changes only at the desk" in out.printed[-1]
    _seat_handler("/seat edit sarah --lend true", {"console": out})
    assert lendable_seats() == [] and "changes only at the desk" in out.printed[-1]
    with pytest.raises(RosterError):
        seat_edit("sarah", {"lane_cap_usd": 50})
    assert seat_edit("sarah", {"lane": True}, ceremony=True).lane


def test_a_closed_lane_is_the_default_and_an_unreadable_roster_opens_nothing(house, monkeypatch):
    """source: invariant a lane fails closed: an unknown seat or a roster that will not load is a closed lane"""
    from xlii import roster as R

    assert R.lane_open("sarah") is False and R.lane_open("nobody") is False
    assert "lane: closed" in R.format_seat_show(R.load_roster().seats["sarah"])

    def boom(*a, **k):
        raise OSError("roster unreadable")

    monkeypatch.setattr(R, "load_roster", boom)
    assert R.lane_open("sarah") is False


def test_a_seat_process_starts_without_the_daemons_secrets_but_with_the_vault_key(monkeypatch):
    """source: spec proposals/seat-lanes.md L0 gate (the seat process env lacks the daemon's secrets)"""
    from xlii import job_steps

    for name, val in {"XLII_DAEMON_TOTP_SECRET": "T0TP", "XLII_DAEMON_KEY": "DKEY",
                      "XAI_MANAGEMENT_API_KEY": "MGMT", "XMPP_THRONE_PASSWORD": "PW",
                      "XLII_VAULT_KEY": "VK", "ANTHROPIC_API_KEY": "sk-test"}.items():
        monkeypatch.setenv(name, val)
    seen = {}

    class _Proc:
        returncode = 0
        pid = 1

        def communicate(self, input=None):
            return '{"status": "done", "reply": "ok"}', ""

    def fake_popen(argv, **kw):
        seen.update(kw.get("env") or {})
        return _Proc()

    monkeypatch.setattr(job_steps.subprocess, "Popen", fake_popen)
    job_steps.run_seat_process("sarah", "hello", None)
    for name in ("XLII_DAEMON_TOTP_SECRET", "XLII_DAEMON_KEY", "XAI_MANAGEMENT_API_KEY", "XMPP_THRONE_PASSWORD"):
        assert name not in seen
    assert seen["XLII_VAULT_KEY"] == "VK" and seen["ANTHROPIC_API_KEY"] == "sk-test"


# --- fix pile #2 (2026-11-09): a backlog never runs; live asks one at a time ---------

class _BodyXep(_Xep):
    """Each stanza carries its own body (the fake's single body would hide the order)."""

    async def decrypt_message(self, stanza):
        return {"body": stanza["text"]}, type("D", (), {"trust_level_name": "TRUSTED", "identity_key": b"k1"})()


class _Stanza(dict):
    """A message stanza; with *stamp*, the XEP-0203 delay the server adds to one it held."""

    def __init__(self, text, stamp=None):
        super().__init__({"type": "chat", "from": "me@home.example/phone", "text": text})
        import xml.etree.ElementTree as ET

        self.xml = ET.Element("message")
        if stamp is not None:
            ET.SubElement(self.xml, "{urn:xmpp:delay}delay", {"stamp": stamp})


def _burst(house_fixture, monkeypatch, stanzas, *, run_s=0.0, started_ago=None):
    """Every stanza handed to one seat address at once, on one loop."""
    import asyncio
    import threading
    import time as _time

    from xlii import seat_mouths as SM
    from xlii.jid_house import seat_jid

    cfg_cls, _, _ = house_fixture
    if not seat_jid(cfg_cls.load(), "sarah"):
        _two_seats(house_fixture)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: True)
    monkeypatch.setattr(SM, "HELD_ANSWER_S", 0.05)
    house = _House(["me@home.example"])
    mouth = _Mouth(SM.SeatAccount("sarah", "sarah@home.example", "sarah"), house, _BodyXep())
    mouth.plain = []
    if started_ago is not None:
        mouth.started_at = _time.time() - started_ago
    sent, ran, live, peak = [], [], [0], [0]
    lock = threading.Lock()

    def run_seat(name, ask):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        _time.sleep(run_s)
        with lock:
            live[0] -= 1
        ran.append(ask)
        return type("A", (), {"ok": True, "reply": f"done: {ask}", "detail": ""})()

    async def main():
        send = lambda client, to, body: _async(sent.append(body))  # noqa: E731
        await asyncio.gather(*(SM.handle_dm(mouth, s, cfg_load=cfg_cls.load, run_seat=run_seat, send=send)
                               for s in stanzas))
        await asyncio.sleep(0.2)                       # the held burst's one answer
    asyncio.run(main())
    return sent, ran, peak[0], house


def test_messages_the_server_held_while_the_seat_was_offline_never_run(house, monkeypatch):
    """source: owner 2026-11-09 "That's the car bomb idea. We need to not have old DMs backlogs" """
    from datetime import datetime, timedelta, timezone

    old = (datetime.now(timezone.utc) - timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    older = (datetime.now(timezone.utc) - timedelta(hours=7, minutes=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stanzas = [_Stanza(f"play set {i}", stamp=s) for i, s in enumerate((older, old, old, old, old, old), 1)]
    sent, ran, _peak, house_ = _burst(house, monkeypatch, stanzas)
    assert ran == []                                                       # none of the six ran
    assert len(sent) == 1 and "6 messages came while this address was offline" in sent[0]
    assert "None of them ran" in sent[0] and "1. " in sent[0] and "play set 6" in sent[0]
    assert sum("held: came while offline" in a[2] for a in house_.audits) == 6


def test_an_unstamped_burst_right_after_login_is_held_and_a_fresh_stamp_runs(house, monkeypatch):
    """source: live 2026-11-09 00:14 — the offline dump lands right after login; Prosody's may carry no stamp (face_remote's rule)"""
    from datetime import datetime, timezone

    sent, ran, _peak, _h = _burst(house, monkeypatch, [_Stanza("stop the music")], started_ago=0.5)
    assert ran == [] and "1 message came while this address was offline" in sent[0]
    fresh = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sent, ran, _peak, _h = _burst(house, monkeypatch, [_Stanza("what is playing", stamp=fresh)], started_ago=60)
    assert ran == ["what is playing"] and sent == ["done: what is playing"]


def test_a_live_burst_runs_one_seat_process_at_a_time_in_order_and_says_busy_past_the_queue(house, monkeypatch):
    """source: spec proposals/fix-pile-2026-11-09.md #2 gate — a burst of N DMs runs one seat process at a time"""
    from xlii import seat_mouths as SM

    stanzas = [_Stanza(f"ask {i}") for i in range(1, 7)]
    sent, ran, peak, _h = _burst(house, monkeypatch, stanzas, run_s=0.05, started_ago=60)
    assert peak == 1                                                       # never two at once
    assert ran == [f"ask {i}" for i in range(1, SM.QUEUE_MAX + 2)]         # one running, QUEUE_MAX waiting, in order
    assert sum("busy, with" in s for s in sent) == 6 - (SM.QUEUE_MAX + 1)
