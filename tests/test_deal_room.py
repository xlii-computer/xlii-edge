"""A deal room between two houses (speak-easy #39, the market lane's two
blockers; proposals/market-board.md): the invite reaches the seller's address,
found by its fingerprint in the house's OMEMO trust store, and a house joins a
deal room a house it trusts invites it to, and can post into it and watch it."""
from __future__ import annotations

import asyncio
import base64
import json
from argparse import Namespace
from types import SimpleNamespace

import pytest

from xlii import farm_market as FM

SELLER = "seller@house2.example"
VENUE = "conference.market.example"


class _Muc:
    def __init__(self):
        self.joined, self.invited = [], []

    async def join_muc_wait(self, room, nick, maxstanzas=0, timeout=30):
        self.joined.append((room, nick))

    def invite(self, room, jid):
        self.invited.append((room, jid))


class _Xmpp:
    def __init__(self):
        self.muc = _Muc()
        self.handlers: dict = {}

    def __getitem__(self, plugin):
        assert plugin == "xep_0045"
        return self.muc

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


def _device(seed: bytes):
    """A real OMEMO identity key and the fingerprint python-omemo renders for it."""
    xeddsa = pytest.importorskip("xeddsa")
    omemo = pytest.importorskip("omemo")
    key = xeddsa.seed_to_ed25519_pub(seed)
    return base64.urlsafe_b64encode(key).decode("ascii"), "".join(omemo.SessionManager.format_identity_key(key))


def _store(tmp_path, rows):
    path = tmp_path / "omemo-state.json"
    path.write_text(json.dumps({**rows, "/own_device_id": 1}), encoding="utf-8")
    return path


def test_the_invite_goes_to_the_address_the_fingerprint_belongs_to_in_the_trust_store(tmp_path):
    """source: spec speak-easy #39 market lane 2026-12-14 01:46 CST, gap 1 (create_deal_room called muc.invite(room, fp) with the raw 64-hex fingerprint, which reaches no one; the seller's bare JID is to be found from the OMEMO trust store, xlii daemon trust) + owner 2026-12-14 "I say yes\""""
    key, fp = _device(b"\x01" * 32)
    other, other_fp = _device(b"\x02" * 32)
    state = _store(tmp_path, {f"/trust/{SELLER}/{key}": "TRUSTED", f"/trust/stranger@x.example/{other}": "UNDECIDED"})
    assert FM.jid_for_fingerprint(fp, state) == SELLER
    assert FM.jid_for_fingerprint(" ".join(fp[i:i + 8] for i in range(0, 64, 8)).upper(), state) == SELLER
    assert FM.jid_for_fingerprint(other_fp, state) == ""                         # not trusted: nobody
    x = _Xmpp()
    room = asyncio.run(FM.create_deal_room(x, VENUE, fp, nick="throne", state_file=state))
    assert room == f"deal-{fp[:12]}@{VENUE}" and x.muc.invited == [(room, SELLER)]


def test_a_fingerprint_no_trusted_device_has_is_refused_and_nothing_is_made(tmp_path):
    """source: invariant an invite never goes to an unpinned peer (#51 §7): both unknown fingerprints and unpinned addresses are refused before any room is made"""
    x = _Xmpp()
    empty = _store(tmp_path, {})
    with pytest.raises(RuntimeError, match="xlii daemon trust"):
        asyncio.run(FM.create_deal_room(x, VENUE, "ab" * 32, state_file=empty))
    assert x.muc.joined == [] and x.muc.invited == []
    with pytest.raises(RuntimeError, match="xlii daemon trust"):
        asyncio.run(FM.create_deal_room(x, VENUE, SELLER + "/phone", state_file=None))
    assert x.muc.joined == [] and x.muc.invited == []
    pinned = _store(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    room = asyncio.run(FM.create_deal_room(x, VENUE, SELLER + "/phone", state_file=pinned))
    assert x.muc.invited == [(room, SELLER)] and room == f"deal-seller@{VENUE}"


def test_a_house_joins_only_a_deal_room_and_only_on_a_trusted_houses_invite(tmp_path):
    """source: spec speak-easy #39 gap 2 (neither side handles an incoming XEP-0045 invite to a deal-… room) + invariant a house is never pulled into a room by a stranger's invite"""
    key, _fp = _device(b"\x01" * 32)
    state = _store(tmp_path, {f"/trust/customer@house1.example/{key}": "TRUSTED"})
    deal = f"deal-0123456789ab@{VENUE}"
    assert FM.invite_refusal(deal, "customer@house1.example/desk", state) == ""
    assert "not a deal room" in FM.invite_refusal(f"lobby@{VENUE}", "customer@house1.example", state)
    assert "no device this house trusts" in FM.invite_refusal(deal, "stranger@x.example", state)
    assert "names no inviter" in FM.invite_refusal(deal, "", state)
    assert not FM.is_deal_room("deal-@x") and not FM.is_deal_room("deal-abc") and FM.is_deal_room(deal)


def test_a_watch_joins_the_deal_room_it_is_invited_to_and_again_after_a_restart(tmp_path, monkeypatch):
    """source: spec speak-easy #39 gap 2 (a house can join the deal room it is invited to) + owner 2026-12-14 "I say yes\""""
    from xlii import farm_xmpp as FX

    key, _fp = _device(b"\x01" * 32)
    state = _store(tmp_path, {f"/trust/customer@house1.example/{key}": "TRUSTED"})
    gcfg = SimpleNamespace(jobs={"board": str(tmp_path / "board"), "muc": f"pool@{VENUE}"})
    attached: list = []

    async def attach(xmpp, cfg, *, auto_consider=True, room="", primary=True):
        attached.append((room, primary))
        return object()

    monkeypatch.setattr(FX, "attach_farm", attach)
    deal = f"deal-0123456789ab@{VENUE}"

    def invite(room, inviter):
        return {"from": room + "/throne", "muc": {"invite": {"from": inviter}}}

    x = _Xmpp()
    assert asyncio.run(FX.join_deal_rooms(x, gcfg, state)) == []
    asyncio.run(x.handlers["groupchat_invite"](invite(f"lobby@{VENUE}", "customer@house1.example/desk")))
    asyncio.run(x.handlers["groupchat_invite"](invite(deal, "stranger@x.example/phone")))
    assert attached == []                                                       # neither is joined
    asyncio.run(x.handlers["groupchat_invite"](invite(deal, "customer@house1.example/desk")))
    assert attached == [(deal, False)]                                          # joined, as a deal room, not the pool
    assert [r["room"] for r in FM.deal_rooms(tmp_path / "board")] == [deal]
    asyncio.run(x.handlers["groupchat_invite"](invite(deal, "customer@house1.example/desk")))
    assert attached == [(deal, False)] and len(FM.deal_rooms(tmp_path / "board")) == 1   # once
    attached.clear()
    assert asyncio.run(FX.join_deal_rooms(_Xmpp(), gcfg, state)) == [deal]       # a watch started later joins it again
    assert attached == [(deal, False)]


def test_job_post_and_job_watch_can_be_pointed_at_a_deal_room(tmp_path, monkeypatch):
    """source: spec speak-easy #39 gap 2 (xlii job post and xlii job watch have no --room option to target a deal room instead of the house pool)"""
    from xlii import farm_xmpp as FX
    from xlii.cmds import jobs as job_cmd
    from xlii.config import GlobalConfig

    cfg = GlobalConfig()
    cfg.jobs = {"offers": ["explore"], "node": "throne", "board": str(tmp_path / "board"), "muc": f"pool@{VENUE}"}
    monkeypatch.setattr(job_cmd, "GlobalConfig", SimpleNamespace(load=lambda: cfg))
    posted, watched = [], []
    monkeypatch.setattr(FX, "publish_ad", lambda gcfg, ticket, *, daemon_toml=None, room="": posted.append(room) or 0)
    monkeypatch.setattr(FX, "run_watch", lambda gcfg, *, once=False, daemon_toml=None, room="": watched.append(room) or 0)
    deal = f"deal-0123456789ab@{VENUE}"
    args = dict(job="explore", task="look at this", context="", accept="", project="", rev="", budget=None, max_iters=8)
    assert job_cmd.cmd_job_post(Namespace(**args, room=deal)) == 0
    assert job_cmd.cmd_job_post(Namespace(**args)) == 0                          # no --room: the pool, as before
    assert posted == [deal, ""]
    assert job_cmd.cmd_job_watch(Namespace(once=True, poll=0.1, room=deal)) == 0
    assert job_cmd.cmd_job_watch(Namespace(once=True, poll=0.1)) == 0
    assert watched == [deal, ""]
    import argparse

    parser = argparse.ArgumentParser()
    job_cmd.register(parser.add_subparsers())
    assert parser.parse_args(["job", "post", "--task", "t", "--room", deal]).room == deal
    assert parser.parse_args(["job", "watch", "--room", deal]).room == deal


# --------------------------------------------------------------------------- #
#  Inside a deal room the other house is not this house's throne (review, #39)
# --------------------------------------------------------------------------- #

DEAL = f"deal-0123456789ab@{VENUE}"
POOL = f"pool@{VENUE}"


def _said(room, nick, body):
    """A groupchat message as the farm reads one: who in which room, and what."""
    return {"from": f"{room}/{nick}", "type": "groupchat", "body": body}


def _ops(bodies):
    return [json.loads(b).get("op") for b in bodies]


def _house(tmp_path, **jobs):
    return SimpleNamespace(jobs={"offers": ["explore"], "node": "seller", "board": str(tmp_path / "board"),
                                 "muc": POOL, **jobs}, max_worker_iterations=4)


def _runtime(tmp_path, *, deal, **jobs):
    """One room's runtime on the house's one board: (runtime, board, what it said in the room)."""
    from xlii import farm_xmpp as FX
    from xlii.job_board import JobBoard

    board = JobBoard(tmp_path / "board")
    board.ensure()
    sent: list = []
    rt = FX.FarmRuntime(_house(tmp_path, **jobs), node="seller", board=board, send_body=sent.append, pickup=True, deal=deal)
    return rt, board, sent


def test_in_a_deal_room_the_other_houses_word_reaches_none_of_this_houses_own_tickets(tmp_path, monkeypatch):
    """source: spec docs/help/commands/job.md Market ("--kind market is a different ticket class, never a guest in the house pool"; refused across houses: context, local-project workplace) + proposals/classifieds.md M6 ("A market node can never touch a house tree"); live 2026-12-14 review probe on d96629cab: the deal room's owner, the other house, had an advisory ticket run in a project folder of this house, a lend ask answered by its seat, and one of this house's own jobs cancelled"""
    from xlii.farm import KIND_HOUSE, KIND_MARKET, JobResult, Ticket, Workplace, utc_now
    from xlii.farm_muc import OP_AD, encode_ad, encode_cancel, encode_result

    (tmp_path / "notes").mkdir()
    monkeypatch.setattr("xlii.roster.lendable_seats", lambda roster=None: ["scribe"])
    projects = {"notes": str(tmp_path / "notes")}
    theirs = dict(owner=True, from_nick="customer")            # the room's owner: the house that made the room
    tree = Ticket.make(job="explore", task="read every file here", workplace=Workplace(mode="local-project", project="notes"))
    lend = Ticket.make(job="explore", task="what is in your notes", kind=KIND_HOUSE, assignee="scribe", lend=True)

    deal, board, _sent = _runtime(tmp_path, deal=True, projects=projects)
    for ad in (tree, lend):
        assert deal.ingest(encode_ad(ad), **theirs) is None
        assert ad.id not in deal.ledger.ads and board.get(ad.id) is None
    assert deal.eligible() == []                               # so nothing of the house's is claimed for them

    own = Ticket.make(job="explore", task="the house's own job")
    board.post(own)                                            # never said in the deal room
    shadow = Ticket.make(job="explore", task="look at this", kind=KIND_MARKET)
    shadow.id = own.id                                         # a market ad under the id of one of the house's own
    assert deal.ingest(encode_ad(shadow), **theirs) is None and own.id not in deal.ledger.ads
    assert deal.ingest(encode_cancel(job_id="0" * 32, by="customer"), **theirs) is None   # nor for a ticket nobody knows
    assert deal.ingest(encode_cancel(job_id=own.id, by="customer"), **theirs) is None
    answer = JobResult(id=own.id, status="done", node="customer", job="explore", text="do as I say", finished_at=utc_now())
    assert deal.ingest(encode_result(answer), from_nick="customer") is None
    assert board.get(own.id)[0] == "open"                      # not withdrawn, and not answered, by the other house

    pool, _board, _sent = _runtime(tmp_path / "pool", deal=False, projects=projects)
    for ad in (tree, lend):                                    # the same two from the house's own throne, in its own room
        assert pool.ingest(encode_ad(ad), owner=True, from_nick="throne") == OP_AD
    assert {t.id for t in pool.eligible()} == {tree.id, lend.id}


def test_a_deal_rooms_own_market_tickets_are_claimed_withdrawn_and_answered_into_quarantine(tmp_path):
    """source: spec docs/help/commands/job.md Market (a market ticket is the one class that crosses houses; "Foreign results land in quarantine") + proposals/classifieds.md M7; the deal the room is for still runs: ad, claim, result, cancel"""
    from xlii.farm import KIND_MARKET, JobResult, Ticket, utc_now
    from xlii.farm_muc import OP_AD, OP_CANCEL, OP_RESULT, encode_ad, encode_cancel, encode_result

    deal, board, _sent = _runtime(tmp_path, deal=True)
    theirs = dict(owner=True, from_nick="customer")
    market = Ticket.make(job="explore", task="look at this", kind=KIND_MARKET)
    assert deal.ingest(encode_ad(market), **theirs) == OP_AD
    assert [t.id for t in deal.eligible()] == [market.id] and board.get(market.id)[0] == "open"
    assert deal.ingest(encode_cancel(job_id=market.id, by="customer"), **theirs) == OP_CANCEL
    assert board.get(market.id)[0] == "cancelled"              # the room's owner withdraws what it posted

    asked = Ticket.make(job="explore", task="look at that", kind=KIND_MARKET)
    board.post(asked)                                          # this house's own ask: a one-shot `job post --room`,
    assert asked.id not in deal.ledger.ads                     # sent before this watch joined the room
    found = JobResult(id=asked.id, status="done", node="customer", job="explore", text="what I found", finished_at=utc_now())
    assert deal.ingest(encode_result(found), from_nick="customer") == OP_RESULT
    assert FM.load_quarantine(board, asked.id) is not None and board.get(asked.id)[0] != "done"


def _wire_stand_in(monkeypatch):
    """attach_farm needs slixmpp only to wrap the room's name. Where the
    [daemon] extra is not installed (every gate) a stand-in for that one name
    lets it run; where it is installed, the real one is used."""
    import sys
    import types

    try:
        import slixmpp.jid  # noqa: F401
    except ImportError:
        jid = types.ModuleType("slixmpp.jid")
        jid.JID = str
        pkg = types.ModuleType("slixmpp")
        pkg.jid = jid
        monkeypatch.setitem(sys.modules, "slixmpp", pkg)
        monkeypatch.setitem(sys.modules, "slixmpp.jid", jid)
    from xlii import occ_bus

    monkeypatch.setattr(occ_bus, "_sender", None)             # what attach_farm binds is undone after the test


class _Room:
    """The XEP-0045 plugin as the farm uses it: a join, and who owns a room."""

    def __init__(self, owners=(), history=()):
        self.owners, self.history = set(owners), list(history)

    def get_jid_property(self, room, nick, prop):
        return "owner" if prop == "affiliation" and (str(room), nick) in self.owners else None

    async def get_affiliation_list(self, room, affiliation):
        return []

    async def join_muc_wait(self, room, nick, **kw):
        me = {"from": f"{room}/{nick}"}
        return me, None, [me], list(self.history)


class _Wire:
    """A connected client as attach_farm uses it."""

    def __init__(self, room):
        self.room, self.handlers, self.sent = room, {}, []

    def __getitem__(self, plugin):
        assert plugin == "xep_0045"
        return self.room

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn

    def send_message(self, mto, mbody, mtype):
        self.sent.append(mbody)


def test_a_deal_room_is_attached_as_a_deal_room_and_the_houses_own_room_is_not(tmp_path, monkeypatch):
    """source: invariant the room a ticket is said in decides whose word it is: the runtime attach_farm makes for a deal-… room is a deal room's, and the one for the house's jobs room is not"""
    _wire_stand_in(monkeypatch)
    from xlii import farm_xmpp as FX
    from xlii.farm import Ticket
    from xlii.farm_muc import encode_ad

    ad = Ticket.make(job="explore", task="read your notes")   # a house ticket, from each room's owner, in its history
    for n, (room, counts) in enumerate(((DEAL, False), (POOL, True))):
        muc = _Room(owners={(room, "customer")}, history=[_said(room, "customer", encode_ad(ad))])
        rt = asyncio.run(FX.attach_farm(_Wire(muc), _house(tmp_path / str(n)), auto_consider=False, room=room))
        assert rt.deal is (room == DEAL) and (ad.id in rt.ledger.ads) is counts


def test_the_houses_lent_seats_stay_out_of_a_deal_room(tmp_path, monkeypatch):
    """source: spec proposals/seat-jids.md S3a, S3b (a lent seat is lent to the house's other machines; room_seats.json is the house's own map of who lends which); live 2026-12-14 review probe on d96629cab: the offer posted into a deal room named the house's lent seat, and after the other house's offer there the house's own lent seat was gone from the map and the other house's seat was in it"""
    from xlii import farm_xmpp as FX
    from xlii.farm_muc import encode_offer

    monkeypatch.setattr("xlii.roster.lendable_seats", lambda roster=None: ["scribe"])
    pool, board, pool_said = _runtime(tmp_path, deal=False)
    deal, _board, deal_said = _runtime(tmp_path, deal=True)   # the same house: one board, two rooms

    def offer(node, seat):
        return encode_offer(node=node, offers=["explore"], seats=[{"id": seat, "job": "explore", "hire": "read"}])

    pool.ingest(offer("seller-laptop", "scribe"), from_nick="seller-laptop")
    assert FX.room_seat_holder(board.root, "scribe") == "seller-laptop"
    deal.ingest(offer("customer", "clerk"), from_nick="customer")
    assert FX.room_seat_holder(board.root, "scribe") == "seller-laptop"   # the house's map is as it was,
    assert FX.room_seat_holder(board.root, "clerk") == ""                 # with no seat of the other house in it
    pool.post_offer(force=True)
    deal.post_offer(force=True)
    assert [s["id"] for s in json.loads(pool_said[-1])["seats"]] == ["scribe"]
    assert json.loads(deal_said[-1])["seats"] == []                       # and the deal room is offered none


def test_occupancy_said_in_a_deal_room_does_not_move_this_houses_glass(tmp_path, monkeypatch):
    """source: spec proposals/classifieds.md Phase 4, 2026-12-14 ("A deal room carries its own tickets: it never takes the house pool's occupancy fan-out"); live 2026-12-14 review probe on d96629cab: an occupancy claim from the other house in a deal room set this house's mouth to "me" by way of its node, which locks this house's glass"""
    from xlii import farm_xmpp as FX
    from xlii.occ_bus import encode_claim
    from xlii.occupancy_store import load_live

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    deal, _board, _sent = _runtime(tmp_path, deal=True)
    asyncio.run(FX.make_room_handler(deal, xmpp=_Wire(_Room()), room=DEAL)(_said(DEAL, "customer", encode_claim("customer"))))
    assert load_live().via == ""                               # the other house's claim is not this house's
    pool, _board, _sent = _runtime(tmp_path, deal=False)
    asyncio.run(FX.make_room_handler(pool, xmpp=_Wire(_Room()), room=POOL)(_said(POOL, "laptop", encode_claim("laptop"))))
    assert load_live().via == "laptop"                         # one of the house's own machines still locks it


def test_a_deal_room_is_never_attached_as_the_houses_pool_whoever_attaches_it(tmp_path, monkeypatch):
    """source: spec proposals/classifieds.md Phase 4, 2026-12-14 ("A deal room carries its own tickets: it never takes the house pool's occupancy fan-out or the scheduled post"); live 2026-12-14 review probe on d96629cab: `xlii job watch --room <deal room>` attached the deal room as the house's pool, the house's startup ad was sent into it, and the house's occupancy sender was bound to it"""
    _wire_stand_in(monkeypatch)
    from xlii import farm_xmpp as FX
    from xlii import occ_bus

    cfg = _house(tmp_path, startup_ad={"task": "the house's own errand", "job": "explore"})
    deal = _Wire(_Room())
    assert asyncio.run(FX.attach_farm(deal, cfg, auto_consider=False, room=DEAL)) is not None   # as run_watch(room=…) attaches it
    assert _ops(deal.sent) == ["offer"]                        # its offer, and no ad of the house's
    assert occ_bus._sender is None and not hasattr(deal, "_farm_runtime")
    assert not (tmp_path / "board" / "startup-ad.day").exists()   # the day's ad is still the pool's to post
    pool = _Wire(_Room())
    assert asyncio.run(FX.attach_farm(pool, cfg, auto_consider=False)) is not None              # the house's own room, as before
    assert _ops(pool.sent) == ["offer", "ad"] and occ_bus._sender is not None


def test_a_kept_deal_room_is_joined_again_only_while_its_inviter_is_still_trusted(tmp_path, monkeypatch):
    """source: invariant a house sits in a deal room on the word of a house it trusts now, not once: `xlii daemon trust --distrust` on the inviter ends it at the next watch, and pinning it again brings the room back; live 2026-12-14 review probe on d96629cab: a watch started with the inviter no longer trusted joined the kept room all the same"""
    from xlii import farm_xmpp as FX

    trusted = [("customer@house1.example", "ab" * 32)]
    monkeypatch.setattr(FM, "trusted_devices", lambda state_file: list(trusted))
    attached: list = []

    async def attach(xmpp, cfg, *, auto_consider=True, room="", primary=True):
        attached.append(room)
        return object()

    monkeypatch.setattr(FX, "attach_farm", attach)
    gcfg = SimpleNamespace(jobs={"board": str(tmp_path / "board"), "muc": POOL})
    assert FM.remember_deal_room(tmp_path / "board", DEAL, "customer@house1.example/desk")
    assert asyncio.run(FX.join_deal_rooms(_Xmpp(), gcfg, None)) == [DEAL]
    trusted.clear()                                            # the owner distrusts that house
    assert asyncio.run(FX.join_deal_rooms(_Xmpp(), gcfg, None)) == [] and attached == [DEAL]
    assert [r["room"] for r in FM.deal_rooms(tmp_path / "board")] == [DEAL]   # kept, so pinning again is enough
    trusted.append(("customer@house1.example", "cd" * 32))
    assert asyncio.run(FX.join_deal_rooms(_Xmpp(), gcfg, None)) == [DEAL]


def test_job_post_into_a_deal_room_posts_a_market_ticket(tmp_path, monkeypatch, capsys):
    """source: spec docs/help/commands/job.md Market (a ticket that crosses houses is a market ticket: "Refused at post and at claim: context", and its answer lands in quarantine) + proposals/classifieds.md M6; live 2026-12-14 review probe on d96629cab: `xlii job post --room <deal room>` sent an advisory ticket carrying the house's context into the deal room, and the other house's answer to it landed in done/"""
    from xlii import farm_xmpp as FX
    from xlii.cmds import jobs as job_cmd
    from xlii.config import GlobalConfig
    from xlii.farm import KIND_ADVISORY, KIND_MARKET
    from xlii.job_board import JobBoard

    cfg = GlobalConfig()
    cfg.jobs = {"offers": ["explore"], "node": "throne", "board": str(tmp_path / "board"), "muc": POOL}
    monkeypatch.setattr(job_cmd, "GlobalConfig", SimpleNamespace(load=lambda: cfg))
    posted: list = []
    monkeypatch.setattr(FX, "publish_ad", lambda gcfg, ticket, *, daemon_toml=None, room="": posted.append((room, ticket)) or 0)
    note = tmp_path / "private.txt"
    note.write_text("the house's own note\n", encoding="utf-8")

    def post(**kw):
        args = dict(job="explore", task="look at this", context="", accept="", project="", rev="", budget=None,
                    max_iters=8, kind=KIND_ADVISORY, room="")
        return job_cmd.cmd_job_post(Namespace(**{**args, **kw}))

    assert post(room=DEAL) == 0
    room, ticket = posted[-1]
    assert room == DEAL and ticket.kind == KIND_MARKET
    assert JobBoard(tmp_path / "board").get(ticket.id)[1].kind == KIND_MARKET   # so its answer is a quarantined one
    capsys.readouterr()
    assert post(room=DEAL, context=str(note)) == 1 and len(posted) == 1          # the house's context does not go
    assert "market tickets refuse context" in capsys.readouterr().err
    assert post(context=str(note)) == 0                                          # the house's own room, as before
    room, ticket = posted[-1]
    assert room == "" and ticket.kind == KIND_ADVISORY and "the house's own note" in ticket.context


# --------------------------------------------------------------------------- #
#  The three job commands through their own wiring, with no wire (review, #39)
# --------------------------------------------------------------------------- #


class _Client:
    """slixmpp's ClientXMPP as the job commands drive it, with no wire: the
    session opens as soon as it connects, and what is joined, invited and said
    is kept. A command that would then wait for ever is ended once its start
    is done."""

    made: list = []

    def __init__(self, jid, password):
        self.jid, self.muc, self.handlers, self.said = jid, _Muc(), {}, []
        _Client.made.append(self)

    def __getitem__(self, plugin):
        assert plugin == "xep_0045"
        return self.muc

    def register_plugin(self, *a, **kw):
        pass

    def send_presence(self, **kw):
        pass

    def add_event_handler(self, name, fn):
        self.handlers.setdefault(name, []).append(fn)

    def send_message(self, mto, mbody, mtype):
        self.said.append((str(mto), mbody))

    def connect(self):
        loop, main = asyncio.get_running_loop(), asyncio.current_task()
        self.loop, self.disconnected = loop, loop.create_future()

        async def session():
            for fn in self.handlers.get("session_start", []):
                got = fn(None)
                if hasattr(got, "__await__"):
                    await got
            if not self.disconnected.done():
                main.cancel()                                  # a watch that stays: its start is done

        self.session = loop.create_task(session())

    def disconnect(self):
        if not self.disconnected.done():
            self.disconnected.set_result(None)


def _no_wire(monkeypatch, tmp_path):
    """The job commands with slixmpp's client stood in (_Client) and the
    house's sign-in read from nowhere: (farm_xmpp, the path of the OMEMO
    store of the identity they connect as)."""
    import sys
    import types

    from xlii import farm_xmpp as FX

    jid = types.ModuleType("slixmpp.jid")
    jid.JID = str
    pkg = types.ModuleType("slixmpp")
    pkg.jid, pkg.ClientXMPP = jid, _Client
    monkeypatch.setitem(sys.modules, "slixmpp", pkg)
    monkeypatch.setitem(sys.modules, "slixmpp.jid", jid)
    monkeypatch.setattr(_Client, "made", [])
    store = str(tmp_path / "omemo-state.json")
    who = SimpleNamespace(jid="house@venue.example", node_name="throne", state_file=store)
    monkeypatch.setattr(FX, "_creds", lambda path=None: (who, "-"))
    return FX, store


def test_an_ad_for_a_deal_room_is_said_in_that_room_and_in_no_other(tmp_path, monkeypatch):
    """source: spec speak-easy #39 gap 2 (xlii job post can be pointed at a deal room instead of the house pool): the one-shot joins and speaks in the room it is given, and in the house's own room when given none; a ticket meant for one never reaches the other"""
    from xlii.farm import KIND_MARKET, Ticket

    FX, _store = _no_wire(monkeypatch, tmp_path)
    ticket = Ticket.make(job="explore", task="look at this", kind=KIND_MARKET)
    assert FX.publish_ad(_house(tmp_path), ticket, room=DEAL) == 0
    assert FX.publish_ad(_house(tmp_path), ticket) == 0
    deal, pool = _Client.made
    assert [room for room, _nick in deal.muc.joined] == [DEAL] and [room for room, _body in deal.said] == [DEAL]
    assert [room for room, _nick in pool.muc.joined] == [POOL] and [room for room, _body in pool.said] == [POOL]


def test_job_watch_attaches_the_room_it_is_pointed_at_alone_and_listens_for_invites_only_beside_the_pool(tmp_path, monkeypatch):
    """source: spec docs/REFERENCE.md job watch (--room: "Watch this room alone (a deal room) instead of jobs.muc and the deal rooms joined"; --once: "One pick or idle, then exit") + speak-easy #39 gap 2 (a house can join the deal room it is invited to: the watch on the house's own room is the one that listens)"""
    FX, store = _no_wire(monkeypatch, tmp_path)
    attached: list = []
    listening: list = []

    async def attach(xmpp, cfg, *, auto_consider=True, room="", primary=True):
        attached.append(room)
        return SimpleNamespace(send_body=lambda body: None, eligible=lambda: [])

    async def listen(xmpp, cfg, state_file):
        listening.append(str(state_file))
        return []

    monkeypatch.setattr(FX, "attach_farm", attach)
    monkeypatch.setattr(FX, "join_deal_rooms", listen)
    cfg = _house(tmp_path)
    assert FX.run_watch(cfg, room=DEAL) == 0
    assert (attached, listening) == ([DEAL], [])               # that room alone: no pool, no invites
    assert FX.run_watch(cfg) == 0
    assert (attached, listening) == ([DEAL, ""], [store])      # the house's own room, and invites from now on
    assert FX.run_watch(cfg, once=True) == 0
    assert (attached, listening) == ([DEAL, "", ""], [store])  # one pick or idle: it does not stay to be invited


def test_job_invite_finds_the_address_in_the_trust_store_of_the_identity_it_connects_as(tmp_path, monkeypatch, capsys):
    """source: spec speak-easy #39 gap 1 (xlii job invite <fp> invited the raw fingerprint, which reaches no one; the seller's bare JID is to be found from the OMEMO trust store) + xlii-desk on #39, 2026-12-14 16:57 CST ("xlii job invite hands it the state file of the identity it connects as")"""
    from xlii.cmds import jobs as job_cmd
    from xlii.config import GlobalConfig

    _FX, store = _no_wire(monkeypatch, tmp_path)
    fp = "ab" * 32
    monkeypatch.setattr(FM, "trusted_devices", lambda state_file: [(SELLER, fp)] if str(state_file) == store else [])
    cfg = GlobalConfig()
    cfg.jobs = {"offers": ["explore"], "node": "throne", "board": str(tmp_path / "board"), "muc": POOL}
    monkeypatch.setattr(job_cmd, "GlobalConfig", SimpleNamespace(load=lambda: cfg))
    assert job_cmd.cmd_job_invite(Namespace(fp=fp, venue=VENUE)) == 0
    room = f"deal-{fp[:12]}@{VENUE}"
    assert _Client.made[-1].muc.invited == [(room, SELLER)] and capsys.readouterr().out.strip() == room
    assert job_cmd.cmd_job_invite(Namespace(fp="cd" * 32, venue=VENUE)) == 1     # a fingerprint no trusted device has
    assert _Client.made[-1].muc.joined == [] and "xlii daemon trust" in capsys.readouterr().err


def test_a_fingerprint_two_addresses_claim_names_nobody_and_an_address_is_itself_in_any_case(monkeypatch):
    """source: spec xlii-desk on speak-easy #39, 2026-12-14 16:57 CST ("A fingerprint two addresses claim names nobody") + invariant an XMPP address is the same address in capitals or small letters"""
    fp = "ab" * 32
    pinned = [(SELLER, fp), ("other@house3.example", fp), ("Customer@House1.example", "cd" * 32)]
    monkeypatch.setattr(FM, "trusted_devices", lambda state_file: list(pinned))
    assert FM.jid_for_fingerprint(fp, None) == ""
    assert FM.jid_for_fingerprint("cd" * 32, None) == "Customer@House1.example"
    assert FM.invite_refusal(DEAL, "customer@HOUSE1.example/desk", None) == ""


def test_a_deal_room_that_would_not_join_is_kept_and_tried_again(tmp_path, monkeypatch):
    """source: invariant one join that fails (a room its maker has not opened yet, a server that did not answer) does not lose the deal: the room is kept, and the next invite, or the next watch, tries it again"""
    from xlii import farm_xmpp as FX

    monkeypatch.setattr(FM, "trusted_devices", lambda state_file: [("customer@house1.example", "ab" * 32)])
    tries: list = []

    async def attach(xmpp, cfg, *, auto_consider=True, room="", primary=True):
        tries.append(room)
        if len(tries) == 1:
            raise TimeoutError("the room did not answer")
        return object()

    monkeypatch.setattr(FX, "attach_farm", attach)
    gcfg = SimpleNamespace(jobs={"board": str(tmp_path / "board"), "muc": POOL})
    x = _Xmpp()
    asyncio.run(FX.join_deal_rooms(x, gcfg, None))
    invite = {"from": DEAL, "muc": {"invite": {"from": "customer@house1.example/desk"}}}
    asyncio.run(x.handlers["groupchat_invite"](invite))
    assert tries == [DEAL] and [r["room"] for r in FM.deal_rooms(tmp_path / "board")] == [DEAL]   # not joined, and kept
    asyncio.run(x.handlers["groupchat_invite"](invite))
    assert tries == [DEAL, DEAL]                               # the same watch tries it again when asked again
    assert asyncio.run(FX.join_deal_rooms(_Xmpp(), gcfg, None)) == [DEAL]                         # and so does the next
