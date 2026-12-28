"""Mojo hands a seat an ask from the phone (speak-easy #35; proposals/
mojo-knows-its-house.md K9): the phone's one-shot turn has no seat runner,
so the ask goes to the daemon, which runs the seat at once and answers in the
seat's own chat, with one line in Mojo's chat and the whole answer in Mojo's
memory. Silence is the one outcome not allowed."""
from __future__ import annotations

import asyncio
import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_tool_ctx
from tests.test_seat_run import _cfg, _roster
from xlii import phone_handoff as PH
from xlii import seat_mouths as SM
from xlii.job_board import JobBoard
from xlii.tool_handlers.seats import t_assign_seat

OWNER = "me@home.example"
OTHER = "guest@home.example"


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.delenv(PH.SPOOL_ENV, raising=False)
    # both lanes open: the owner, 2026-12-14 ("b."), a closed lane blocks a hand-off
    _roster({"atlas": {"cap": "worker", "hire": "read", "brain": "pool", "lane": True},
             "scribe": {"cap": "worker", "hire": "read", "brain": "pool", "lane": True}})
    return tmp_path


def _phone_turn(tmp_path, cfg):
    """The daemon's one-shot turn: no sitting, so no seat runner."""
    ctx = make_tool_ctx(tmp_path)
    ctx.cfg, ctx.sitting, ctx.console = cfg, None, FakeConsole()
    return ctx


class _Mouth:
    def __init__(self, seat):
        self.account = SimpleNamespace(seat=seat)
        self.shown: list = []

    def show(self, state):
        self.shown.append(state)


class _Wire:
    """Where each thing went: (from, to, text)."""

    def __init__(self, *, own_chat_fails=False):
        self.sent: list = []
        self.audits: list = []
        self.own_chat_fails = own_chat_fails

    async def house(self, to, text):
        self.sent.append(("mojo", to, text))

    async def seat(self, mouth, to, text):
        if self.own_chat_fails:
            raise ConnectionError("stream closed")
        self.sent.append((mouth.account.seat, to, text))


def _answer(reply="", ok=True, detail=""):
    return lambda name, ask: SimpleNamespace(ok=ok, reply=reply, detail=detail)


def _handed(tmp_path, seat="atlas", task="route to the shop from here", turns=True):
    spool = tmp_path / "spool"
    spool.mkdir(exist_ok=True)
    turns_dir = tmp_path / "chat" / "mojo" / "turns"
    turns_dir.mkdir(parents=True, exist_ok=True)
    PH.post(spool, seat, task, turns_dir=turns_dir if turns else None)
    (rec,) = PH.take(spool, OWNER, tmp_path / "state")
    return rec, turns_dir


def _deliver(tmp_path, rec, wire, *, mouths=(), run_seat=None, echo="line"):
    asyncio.run(PH.deliver(rec, mouths=list(mouths), house_send=wire.house, seat_send=wire.seat, echo=echo,
                           audit=wire.audits.append, state_dir=tmp_path / "state", run_seat=run_seat))


def _memory(turns_dir):
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(Path(turns_dir).glob("*.md")))


@pytest.fixture
def may_run(monkeypatch):
    monkeypatch.setattr(PH, "refusal", lambda seat: "")


# --------------------------------------------------------------------------- #
#  the turn: handed on, said at once
# --------------------------------------------------------------------------- #

def test_a_phone_turn_hands_the_ask_to_the_daemon_and_mojo_is_told_to_say_so_at_once(house, monkeypatch):
    """source: owner 2026-12-14 "yes, build it" (speak-easy #35) + live 2026-12-13 11:15 CST (asked on the phone for scribe's full essay, mojo's assign_seat failed twice with "this surface has no seat runner")"""
    spool = house / "spool"
    spool.mkdir()
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    cfg = _cfg(house)
    r = t_assign_seat(_phone_turn(house, cfg), {"seat": "scribe", "task": "paste the whole essay back",
                                                 "context": "the history of Ukraine"})
    assert not r.is_error and r.content.startswith("handed to scribe: the daemon runs it as soon as this answer is sent")
    assert "do not say you will check back" in r.content
    (f,) = list(spool.glob("h*.json"))
    rec = json.loads(f.read_text(encoding="utf-8"))
    assert (rec["seat"], rec["task"], rec["context"]) == ("scribe", "paste the whole essay back", "the history of Ukraine")
    assert f.stat().st_mode & 0o777 == 0o600
    board = JobBoard(house / "board")
    board.ensure()
    assert list(board.open_dir.glob("*.json")) == []                    # no ticket nothing would claim


def test_with_no_daemon_to_hand_it_to_the_refusal_says_plainly_that_nothing_was_handed(house):
    """source: live 2026-12-13 11:15 CST (the old refusal said "Assign from the home/talk surface"; mojo blamed cloudbox, then throne, and asked the owner to switch) + invariant assign seat without runner fails closed"""
    r = t_assign_seat(_phone_turn(house, _cfg(house)), {"seat": "scribe", "task": "paste the essay"})
    assert r.is_error and "nothing was handed to scribe" in r.content and "no seat runner" in r.content
    assert "not about which machine" in r.content and "home/talk" not in r.content


# --------------------------------------------------------------------------- #
#  the answer: the seat's own chat, one line in mojo's, mojo's memory
# --------------------------------------------------------------------------- #

def test_the_seat_answers_in_its_own_chat_once_with_one_line_in_mojos_and_mojo_remembers_it_word_for_word(house, may_run):
    """source: owner 2026-12-14 "the agent if it has the jid can respond to me personally. but it must also respond to mojo" and "yes, one line in mojo's chat" (speak-easy #35, dispatch 02:36 CST)"""
    rec, turns_dir = _handed(house)
    wire, atlas = _Wire(), _Mouth("atlas")
    _deliver(house, rec, wire, mouths=[_Mouth("scribe"), atlas], run_seat=_answer("Shop: 12.4 mi, 19 min, via IL-59."))
    assert wire.sent == [("atlas", OWNER, "Shop: 12.4 mi, 19 min, via IL-59."),
                         ("mojo", OWNER, "[mojo] atlas has answered, in atlas's chat.")]
    assert atlas.shown == [(SM.BUSY, "busy")]                                    # it ran in atlas's own line, shown busy
    memory = _memory(turns_dir)
    assert "Shop: 12.4 mi, 19 min, via IL-59." in memory and f"seat reply carried: atlas {rec['id']} done" in memory
    assert PH.leftovers(house / "state") == []                                   # answered: nothing left to answer again
    assert wire.audits == ["handoff atlas: work", "handoff atlas: done"]          # never the ask, never the answer


def test_a_refusal_a_failure_and_a_timeout_are_each_answered_in_both_places(house, monkeypatch):
    """source: spec speak-easy #35 dispatch 2026-12-14 (a failure, a refusal or a timeout is answered in the same two places; silence is the one outcome not allowed) + owner 2026-12-14 "I just dont want dropped\""""
    monkeypatch.setattr(PH, "refusal", lambda seat: f"{seat}'s lane is closed; nothing ran")
    rec, turns_dir = _handed(house)
    ran: list = []
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=lambda n, a: ran.append(a))
    assert ran == [] and wire.sent == [("atlas", OWNER, "[atlas] did not finish: atlas's lane is closed; nothing ran"),
                                       ("mojo", OWNER, "[mojo] atlas did not finish: atlas's lane is closed; nothing ran")]
    assert "refused" in _memory(turns_dir) and wire.audits == ["handoff atlas: refused"]

    monkeypatch.setattr(PH, "refusal", lambda seat: "")
    rec, turns_dir = _handed(house)
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=_answer(ok=False, detail="the engine is not answering"))
    assert [t for _w, _to, t in wire.sent] == ["[atlas] did not finish: the engine is not answering",
                                               "[mojo] atlas did not finish: the engine is not answering"]

    monkeypatch.setattr(SM, "SEAT_ASK_TIMEOUT_S", 0.05)
    rec, turns_dir = _handed(house)
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=lambda n, a: time.sleep(0.4))
    assert len(wire.sent) == 2 and all("did not finish: it took over" in t for _w, _to, t in wire.sent)
    assert wire.audits[-1] == "handoff atlas: timed out"


def test_a_failure_that_speaks_of_minutes_is_filed_as_a_failure_not_a_timeout(house, may_run):
    """source: invariant the audit and Mojo's memory name what happened: a failure is never filed as a timeout"""
    rec, turns_dir = _handed(house)
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")],
             run_seat=_answer(ok=False, detail="the provider says try again in 2 minutes"))
    assert [t for _w, _to, t in wire.sent] == ["[atlas] did not finish: the provider says try again in 2 minutes",
                                               "[mojo] atlas did not finish: the provider says try again in 2 minutes"]
    assert wire.audits == ["handoff atlas: work", "handoff atlas: failed"]
    memory = _memory(turns_dir)
    assert f"atlas {rec['id']} failed" in memory and "timed out" not in memory


def test_a_seat_with_no_address_answers_through_mojos_chat_and_a_lost_own_chat_falls_back_there(house, may_run):
    """source: spec speak-easy #35 dispatch 2026-12-14 (a seat with no address of its own answers through mojo's chat) + invariant silence is the one outcome not allowed"""
    rec, _ = _handed(house, seat="scribe", task="paste the essay")
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=_answer("Kievan Rus' …"))
    assert wire.sent == [("mojo", OWNER, "[scribe] Kievan Rus' …")]               # once, the whole answer
    rec, _ = _handed(house)
    wire = _Wire(own_chat_fails=True)
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=_answer("12.4 mi"))
    assert wire.sent == [("mojo", OWNER, "[atlas] 12.4 mi")]
    assert "handoff atlas: its own chat did not take it (ConnectionError)" in wire.audits


def test_what_lands_in_mojos_chat_is_one_setting(house, may_run, tmp_path):
    """source: spec speak-easy #35 dispatch 2026-12-14 (what lands in mojo's chat kept as one setting)"""
    rec, _ = _handed(house)
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=_answer("12.4 mi"), echo="whole")
    assert wire.sent == [("atlas", OWNER, "12.4 mi"), ("mojo", OWNER, "[atlas] 12.4 mi")]
    from xlii.daemon_gate import DaemonConfig

    def load(extra):
        path = tmp_path / "daemon.toml"
        path.write_text('[daemon]\njid = "daemon@home.example"\n' + extra, encoding="utf-8")
        return DaemonConfig.load(path)

    assert load("").handoff_echo == "line"
    assert load('[agent_fallback]\nhandoff_echo = "Whole"\n').handoff_echo == "whole"
    with pytest.raises(ValueError, match="handoff_echo"):
        load('[agent_fallback]\nhandoff_echo = "loud"\n')


def test_an_ask_held_when_the_daemon_stopped_is_answered_when_it_starts_once_and_never_run_again(house):
    """source: owner 2026-12-14 "I just dont want dropped, ill check on the ticket in 15 minute' type things" + invariant each hand-off is answered once in each place, only to the address that gave it"""
    rec, turns_dir = _handed(house, task="route to the shop from here")
    wire = _Wire()
    n = asyncio.run(PH.answer_leftovers(house / "state", house_send=wire.house, audit=wire.audits.append))
    assert n == 1 and wire.sent == [("mojo", OWNER, "[mojo] the box restarted while atlas had “route to the shop "
                                                    "from here”; nothing came back. Ask again.")]
    assert "restarted" in _memory(turns_dir) and wire.audits == ["handoff atlas: restarted"]
    assert asyncio.run(PH.answer_leftovers(house / "state", house_send=wire.house, audit=wire.audits.append)) == 0
    assert len(wire.sent) == 1


def test_the_daemon_gives_only_the_phones_turn_a_spool_and_starts_what_it_left(house, monkeypatch):
    """source: spec speak-easy #35 dispatch 2026-12-14 (sent when the job ends, in seconds, not on a slow tick; never to another address)"""
    assert PH.with_spool({"A": "1"}, "") == {"A": "1"}
    assert PH.with_spool({"A": "1"}, "/run/x") == {"A": "1", PH.SPOOL_ENV: "/run/x"}
    for extra in ("slixmpp", "omemo", "slixmpp_omemo"):          # the daemon's half needs the [daemon] extra
        pytest.importorskip(extra)
    from xlii import daemon as D

    assert D._with_handoff({"A": "1"}, "/run/x") == {"A": "1", PH.SPOOL_ENV: "/run/x"}
    started: list = []

    class _D:
        cfg = SimpleNamespace(state_file=house / "state" / "omemo.json")
        audits: list = []

        def _audit(self, s, b, st):
            self.audits.append((s, st))

        def _keep_task(self, coro):
            started.append(coro)
            coro.close()

        async def _deliver_handoff(self, rec):
            return rec

    spool = house / "turn-spool"
    spool.mkdir()
    PH.post(spool, "atlas", "route to the shop")
    d = _D()
    assert D.CommandDaemon._start_handoffs(d, spool, OWNER) == 1 and len(started) == 1
    (rec,) = PH.leftovers(house / "state")
    assert rec["sender"] == OWNER and d.audits == [(OWNER, "handoff atlas: handed")]
    assert D.CommandDaemon._start_handoffs(d, None, OTHER) == 0


# --------------------------------------------------------------------------- #
#  what the hand-off refuses, whom it answers, what the seat is asked
# --------------------------------------------------------------------------- #

def test_a_dark_house_a_seat_off_the_roster_and_a_closed_lane_are_each_refused_and_nothing_runs(house, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K9 (a refusal: the house dark, a seat not on the roster, its lane closed)"""
    _roster({"atlas": {"cap": "worker", "hire": "read", "brain": "pool", "lane": True},
             "scribe": {"cap": "worker", "hire": "read", "brain": "pool"}})
    assert PH.refusal("atlas") == ""
    assert PH.refusal("scribe") == ("scribe's lane is closed: mojo hands work only to a seat whose lane the owner has "
                                     "opened, and `/seat lane on scribe` at the desk opens it; nothing ran")
    assert PH.refusal("nobody") == "nobody is not on the roster"
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    assert PH.refusal("atlas") == "the house is dark; nothing ran"
    # through deliver with nothing stood in for the refusal: nothing runs, and it is said in both places
    rec, _ = _handed(house)
    ran: list = []
    wire = _Wire()
    _deliver(house, rec, wire, mouths=[_Mouth("atlas")], run_seat=lambda n, a: ran.append(a))
    assert ran == [] and wire.audits == ["handoff atlas: refused"]
    assert [t for _w, _to, t in wire.sent] == ["[atlas] did not finish: the house is dark; nothing ran",
                                               "[mojo] atlas did not finish: the house is dark; nothing ran"]


def test_a_turns_file_that_names_another_address_is_answered_only_to_the_one_that_gave_the_order(house, may_run):
    """source: spec proposals/mojo-knows-its-house.md K9 (three places, once each, only to the address that gave the order)"""
    spool = house / "spool"
    spool.mkdir()
    rec = PH.post(spool, "atlas", "route to the shop")
    (spool / f"{rec['id']}.json").write_text(json.dumps({**rec, "sender": OTHER}), encoding="utf-8")
    (taken,) = PH.take(spool, OWNER, house / "state")                             # the daemon knows who wrote to it
    assert taken["sender"] == OWNER
    assert [r["sender"] for r in PH.leftovers(house / "state")] == [OWNER]        # and so after a restart
    wire = _Wire()
    _deliver(house, taken, wire, mouths=[_Mouth("atlas")], run_seat=_answer("12.4 mi"))
    assert [(w, to) for w, to, _t in wire.sent] == [("atlas", OWNER), ("mojo", OWNER)]


def test_a_grant_asked_from_the_phone_is_refused_and_nothing_is_handed(house, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K9 (a spend or harness grant is still refused on this road: the grant's question is asked at a prompt, and the phone's turn has none)"""
    _roster({"iris": {"cap": "worker", "hire": "read", "brain": "pool", "images": True, "lane": True}})
    spool = house / "spool"
    spool.mkdir()
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    asked: list = []
    monkeypatch.setattr("xlii.tools._confirm", lambda prompt: asked.append(prompt) or "y")
    ask = {"seat": "iris", "task": "a picture of a kitten and a dog", "spend_cap_usd": 2, "spend_on": ["generate_image"]}
    r = t_assign_seat(_phone_turn(house, _cfg(house)), ask)
    assert r.is_error and "nothing was handed to iris" in r.content and "grant" in r.content
    turn = _phone_turn(house, _cfg(house))
    turn.owner_absent = "a one-shot turn"                                         # where the turn knows nobody can answer
    r = t_assign_seat(turn, ask)
    assert r.is_error and r.content.startswith("no spend grant: a grant is the owner's yes")
    assert asked == [] and list(spool.iterdir()) == []                            # the owner was not asked; nothing was handed
    r = t_assign_seat(_phone_turn(house, _cfg(house)), {"seat": "iris", "task": "a picture of a kitten and a dog"})
    assert not r.is_error and len(list(spool.glob("h*.json"))) == 1               # without the grant it is handed on


def test_the_seat_is_asked_the_task_with_the_context_mojo_gave(house, may_run):
    """source: invariant what Mojo wrote for the seat, task and context, is what the seat is asked"""
    spool = house / "spool"
    spool.mkdir()
    PH.post(spool, "scribe", "paste the whole essay back", context="the history of Ukraine")
    (rec,) = PH.take(spool, OWNER, house / "state")
    asked: list = []

    def run_seat(name, ask):
        asked.append((name, ask))
        return SimpleNamespace(ok=True, reply="Kievan Rus' …", detail="")

    _deliver(house, rec, _Wire(), run_seat=run_seat)
    assert asked == [("scribe", "paste the whole essay back\n\nthe history of Ukraine")]


def test_asks_handed_to_one_address_run_one_at_a_time(house, may_run):
    """source: spec proposals/mojo-knows-its-house.md K9 (in the same line as that address's DMs, shown busy)"""
    atlas = _Mouth("atlas")
    recs = [_handed(house, task=f"route {n}")[0] for n in range(3)]
    live, peak = [0], [0]

    def run_seat(name, ask):
        live[0] += 1
        peak[0] = max(peak[0], live[0])
        time.sleep(0.1)
        live[0] -= 1
        return SimpleNamespace(ok=True, reply=ask, detail="")

    wire = _Wire()

    async def all_at_once():
        await asyncio.gather(*(PH.deliver(rec, mouths=[atlas], house_send=wire.house, seat_send=wire.seat,
                                          audit=wire.audits.append, state_dir=house / "state", run_seat=run_seat)
                               for rec in recs))

    asyncio.run(all_at_once())
    assert peak[0] == 1
    assert sorted(t for w, _to, t in wire.sent if w == "atlas") == ["route 0", "route 1", "route 2"]


# --------------------------------------------------------------------------- #
#  the daemon's own send: a seat's session that cannot encrypt to the phone
# --------------------------------------------------------------------------- #

def _daemon():
    for extra in ("slixmpp", "omemo", "slixmpp_omemo"):          # the daemon module needs the [daemon] extra
        pytest.importorskip(extra)
    from xlii import daemon as D

    return D


class _Session:
    """A session as the daemon's send_encrypted uses one: an address, a
    message and an OMEMO plugin. *omemo* is what the plugin does with a reply.
    "seals" encrypts it for the phone. "no device" is a store that holds no
    trusted device of the owner's, as a seat's does until that phone has
    written to the seat: python-omemo raises NoEligibleDevices. "nothing"
    hands back no stanza, and "no keys" a stanza sealed for nobody."""

    def __init__(self, who, left, omemo="seals", seat=""):
        self.who, self.left, self.omemo = who, left, omemo
        self.boundjid = f"{who}@home.example/box"
        self.shown: list = []
        if seat:
            self.account = SimpleNamespace(seat=seat)

    def __getitem__(self, plugin):
        assert plugin == "xep_0384"
        return self

    def make_message(self, mto, mtype):
        class _Message(dict):
            def set_to(self, jid):
                self["to"] = str(jid)

            def set_from(self, jid):
                self["from"] = str(jid)

        return _Message()

    def show(self, state):
        self.shown.append(state)

    async def refresh_device_lists(self, jids, force_download=False):
        return None

    async def release_held_back(self):
        return None

    async def encrypt_message(self, msg, recipients):
        if self.omemo == "no device":
            from omemo import NoEligibleDevices

            raise NoEligibleDevices(frozenset({OWNER}), "no eligible devices")
        if self.omemo == "nothing":
            return None, []
        ns = "{eu.siacs.conversations.axolotl}"
        xml = ET.Element("message")
        header = ET.SubElement(ET.SubElement(xml, f"{ns}encrypted"), f"{ns}header")
        if self.omemo == "seals":
            ET.SubElement(header, f"{ns}key", {"rid": "100"})
        if self.omemo == "other device":                       # sealed for a device that is not the phone's
            ET.SubElement(header, f"{ns}key", {"rid": "200"})
        return SimpleNamespace(xml=xml, send=lambda: self.left.append((self.who, msg["to"], msg["body"]))), []

    async def get_session_manager(self):
        """The owner's phone is device 100; device 200 is someone's other one."""
        class _Store:
            async def get_device_information(self, bare_jid):
                from collections import namedtuple

                device = namedtuple("DeviceInformation", "device_id")
                return frozenset({device(100)}) if bare_jid == OWNER else frozenset()

        return _Store()


def _house_daemon(house, left, *, seats, echo="line"):
    """What CommandDaemon._deliver_handoff reads of the daemon: its own
    session, its seats' sessions, its setting, its audit and its state."""
    d = _Session("daemon", left)
    d.seat_mouths = list(seats)
    d.cfg = SimpleNamespace(state_file=house / "state" / "omemo.json", handoff_echo=echo)
    d.audits = []
    d._audit = lambda sender, body, status: d.audits.append((sender, body, status))
    return d


def test_a_seats_send_that_says_it_did_not_go_is_answered_in_mojos_chat(house, may_run):
    """source: spec proposals/mojo-knows-its-house.md K9 (a seat whose session will not take it answers through Mojo's chat instead) + owner 2026-12-14 "I just dont want dropped" (speak-easy #35)"""
    async def dropped(mouth, to, text):                         # the daemon's send, when the reply would not encrypt
        return False

    rec, turns_dir = _handed(house)
    wire = _Wire()
    asyncio.run(PH.deliver(rec, mouths=[_Mouth("atlas")], house_send=wire.house,
                           seat_send=PH.must_send(dropped, "atlas"), audit=wire.audits.append,
                           state_dir=house / "state", run_seat=_answer("12.4 mi")))
    assert wire.sent == [("mojo", OWNER, "[atlas] 12.4 mi")]                      # the whole answer, not a line about it
    assert wire.audits == ["handoff atlas: work", "handoff atlas: its own chat did not take it (NotSent)",
                           "handoff atlas: done"]
    assert "12.4 mi" in _memory(turns_dir)

    async def went(mouth, to, text):
        wire.sent.append((mouth.account.seat, to, text))
        return True

    rec, _ = _handed(house)
    wire = _Wire()
    asyncio.run(PH.deliver(rec, mouths=[_Mouth("atlas")], house_send=wire.house,
                           seat_send=PH.must_send(went, "atlas"), audit=wire.audits.append,
                           state_dir=house / "state", run_seat=_answer("12.4 mi")))
    assert wire.sent == [("atlas", OWNER, "12.4 mi"), ("mojo", OWNER, "[mojo] atlas has answered, in atlas's chat.")]


def test_the_daemons_send_says_whether_the_reply_went():
    """source: invariant a reply that will not encrypt is dropped, never sent in the clear, and the caller is told it did not go"""
    D = _daemon()
    for omemo, went in (("seals", True), ("no device", False), ("nothing", False), ("no keys", False),
                        ("other device", False)):
        left: list = []
        assert asyncio.run(D.send_encrypted(_Session("atlas", left, omemo), OWNER, "12.4 mi")) is went, omemo
        assert left == ([("atlas", OWNER, "12.4 mi")] if went else []), omemo


def test_an_answer_the_seats_own_session_did_not_send_goes_to_mojos_chat_and_is_not_called_answered_there(
        house, may_run, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K9 (a seat whose session will not take it answers through Mojo's chat instead) + owner 2026-12-14 "I just dont want dropped" (speak-easy #35)"""
    D = _daemon()
    from xlii import job_steps

    monkeypatch.setattr(job_steps, "run_seat_process",
                        lambda seat, ask, cwd, **_kw: SimpleNamespace(ok=True, reply="Shop: 12.4 mi.", detail=""))
    for omemo in ("no device", "nothing", "no keys", "other device"):
        rec, turns_dir = _handed(house)
        left: list = []
        d = _house_daemon(house, left, seats=[_Session("scribe", left, seat="scribe"),
                                              _Session("atlas", left, omemo, seat="atlas")])
        asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
        assert left == [("daemon", OWNER, "[atlas] Shop: 12.4 mi.")], omemo      # the whole answer, once, where it can be read
        assert (OWNER, None, "handoff atlas: its own chat did not take it (NotSent)") in d.audits, omemo
        assert "Shop: 12.4 mi." in _memory(turns_dir) and PH.leftovers(house / "state") == []
    # a session that does encrypt it: the seat's own chat, and one line in Mojo's
    rec, _ = _handed(house)
    left = []
    d = _house_daemon(house, left, seats=[_Session("atlas", left, seat="atlas")])
    asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
    assert left == [("atlas", OWNER, "Shop: 12.4 mi."), ("daemon", OWNER, "[mojo] atlas has answered, in atlas's chat.")]


# --------------------------------------------------------------------------- #
#  the daemon's own wiring: the spool reaches the turn, what it left is started
# --------------------------------------------------------------------------- #

def _phone_daemon(D, house, started):
    """CommandDaemon with no XMPP session: its real _dispatch, _run_agent and
    _start_handoffs. What it would run and answer lands in *started*."""
    from xlii.daemon_gate import DaemonConfig, ElevationGate

    class _Daemon(D.CommandDaemon):
        def __init__(self):
            self.cfg = DaemonConfig(
                jid="daemon@home.example", password_env="PW", state_file=house / "state" / "omemo.json",
                verbs_dir=house / "verbs", audit_log=house / "audit.log", allowed_jids=[OWNER],
                max_per_minute=10, lockout_threshold=5, lockout_duration_s=300,
                fallback_enabled=True, fallback_workspace="")
            self.elevation = ElevationGate("")
            self.audits: list = []

        def __del__(self):
            pass

        def _audit(self, sender, body, status):
            self.audits.append((sender, status))

        def _turn_budget_allows(self, sender):
            return True

        async def _deliver_outbox(self, to_jid, outbox):
            return 0

        async def _deliver_handoff(self, rec):
            started.append(rec)

    return _Daemon()


def test_the_daemons_dispatch_tells_the_phones_turn_its_spool_and_starts_what_it_left_and_the_faux_phones_none(
        house, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K9 (the daemon gives each phone turn a hand-off spool; it runs what the turn left as soon as Mojo's answer is sent; only to the address that gave the order)"""
    D = _daemon()
    envs: list = []
    started: list = []

    class _Turn:
        """The turn's own process: where its env names a spool, Mojo's assign_seat leaves an ask there."""
        returncode = 0

        def __init__(self, env):
            envs.append(dict(env))
            if env.get(PH.SPOOL_ENV):
                PH.post(Path(env[PH.SPOOL_ENV]), "atlas", "route to the shop")

        async def communicate(self):
            return b"I handed it to atlas.\n", b""

    async def spawn(*cmd, **kw):
        return _Turn(kw["env"])

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(house / "occ.json"))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(D, "daemon_agent_persona", lambda cfg, **k: "mojo")
    monkeypatch.setattr(D, "ask_command_line", lambda prompt, **k: ["xlii", "ask", prompt])
    monkeypatch.setattr("xlii.child_env.daemon_child_env", lambda cfg, **k: {"PATH": "/usr/bin"})
    monkeypatch.setattr(D.asyncio, "create_subprocess_exec", spawn)
    d = _phone_daemon(D, house, started)

    async def turn(sender):
        reply = await d._dispatch(sender, "have atlas route me to the shop")
        await asyncio.gather(*d.__dict__.get("_handoff_tasks", ()))
        return reply

    assert asyncio.run(turn(OWNER)) == "I handed it to atlas."
    (env,) = envs
    assert env["PATH"] == "/usr/bin" and Path(env[PH.SPOOL_ENV]).name.startswith("xlii-handoff-")
    assert [(r["seat"], r["task"], r["sender"]) for r in started] == [("atlas", "route to the shop", OWNER)]
    assert (OWNER, "handoff atlas: handed") in d.audits
    assert not Path(env[PH.SPOOL_ENV]).exists()                  # the spool was the turn's own and went with it
    # the faux phone's page is no chat a seat could answer in: its turn is told of no spool
    envs.clear()
    started.clear()
    assert asyncio.run(turn("faux-phone:owner")) == "I handed it to atlas."
    assert PH.SPOOL_ENV not in envs[0] and started == []
    assert not any("handoff" in status for sender, status in d.audits if sender != OWNER)


def test_a_handed_ask_runs_as_a_guests_unless_the_daemon_says_it_is_the_owners(house, may_run, monkeypatch):
    """source: invariant speak-easy #82 (atlas's kept route is the owner's: an ask handed on by Mojo from a guest,
    or from anybody at a house with no owner list, never runs as the owner's)"""
    from xlii import job_steps

    asked: list = []
    monkeypatch.setattr(job_steps, "run_seat_process",
                        lambda seat, ask, cwd, *, guest: asked.append(guest) or SimpleNamespace(ok=True, reply="ok", detail=""))
    for owner in ({}, {"owner": True}, {"owner": False}):
        rec, _ = _handed(house)
        wire = _Wire()
        asyncio.run(PH.deliver(rec, mouths=[_Mouth("atlas")], house_send=wire.house, seat_send=wire.seat,
                               audit=wire.audits.append, state_dir=house / "state", **owner))
    assert asked == [True, False, True]
    # the word is the same one the seat's own door goes by
    cfg = SimpleNamespace(admin_jids=[OWNER], allowed_jids=[OWNER, OTHER])
    assert SM._is_owner_sender(SimpleNamespace(cfg=cfg), f"{OWNER}/phone")
    assert not SM._is_owner_sender(SimpleNamespace(cfg=cfg), f"{OTHER}/phone")


def test_the_daemon_says_whose_ask_it_hands_on(house, may_run, monkeypatch):
    """source: invariant speak-easy #82 (the owner is who the house's own list says, never who the hand-off says)"""
    D = _daemon()
    from xlii import job_steps

    asked: list = []
    monkeypatch.setattr(job_steps, "run_seat_process",
                        lambda seat, ask, cwd, *, guest: asked.append(guest) or SimpleNamespace(ok=True, reply="ok", detail=""))
    left: list = []
    d = _house_daemon(house, left, seats=[_Session("atlas", left, seat="atlas")])
    for who, admins in ((OWNER, [OWNER]), (OTHER, [OWNER]), (OWNER, None)):
        rec, _ = _handed(house)
        rec["sender"] = who
        d.cfg.__dict__.pop("admin_jids", None)
        if admins is not None:
            d.cfg.admin_jids = admins
        asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
    assert asked == [False, True, True]


def test_the_daemon_puts_the_whole_answer_in_mojos_chat_too_when_the_setting_says_whole(house, may_run, monkeypatch):
    """source: spec speak-easy #35 dispatch 2026-12-14 (what lands in mojo's chat kept as one setting)"""
    D = _daemon()
    from xlii import job_steps

    monkeypatch.setattr(job_steps, "run_seat_process",
                        lambda seat, ask, cwd, **_kw: SimpleNamespace(ok=True, reply="Shop: 12.4 mi.", detail=""))
    rec, _ = _handed(house)
    left: list = []
    d = _house_daemon(house, left, seats=[_Session("atlas", left, seat="atlas")], echo="whole")
    asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
    assert left == [("atlas", OWNER, "Shop: 12.4 mi."), ("daemon", OWNER, "[atlas] Shop: 12.4 mi.")]


# --------------------------------------------------------------------------- #
#  the owner's three answers (2026-12-14, speak-easy #35)
# --------------------------------------------------------------------------- #

def test_a_closed_lane_is_refused_at_once_in_plain_words_and_nothing_is_handed(house, monkeypatch):
    """source: owner 2026-12-14 "b." (speak-easy #35: a closed lane blocks the hand-off; dispatch 13:21 CST: mojo says so in plain words, names the seat and says how the lane is opened, at once, and nothing is posted to the runner)"""
    _roster({"atlas": {"cap": "worker", "hire": "read", "brain": "pool", "lane": True},
             "doctor": {"cap": "worker", "hire": "read", "brain": "pool"}})
    spool = house / "spool"
    spool.mkdir()
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    r = t_assign_seat(_phone_turn(house, _cfg(house)), {"seat": "doctor", "task": "check the box's keys"})
    assert r.is_error and r.content.startswith("assign_seat: nothing was handed to doctor: doctor's lane is closed")
    assert "`/seat lane on doctor` at the desk opens it" in r.content and "do not say it was handed on" in r.content
    assert "nothing ran" not in r.content and list(spool.glob("h*.json")) == []
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    r = t_assign_seat(_phone_turn(house, _cfg(house)), {"seat": "atlas", "task": "route to the shop"})
    assert r.is_error and "nothing was handed to atlas: the house is dark" in r.content and list(spool.glob("h*.json")) == []


def test_one_message_hands_on_three_asks_at_most_and_none_past_the_houses_open_job_cap(house, monkeypatch):
    """source: owner 2026-12-14 "and yes" (speak-easy #35, review's point 4: thirty assign_seat calls in one phone turn were all handed; three a turn at most, none while the house's open-job cap is held by pending hand-offs)"""
    spool = house / "spool"
    spool.mkdir()
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    cfg = _cfg(house)
    said = [t_assign_seat(_phone_turn(house, cfg), {"seat": "atlas", "task": f"route {i}"}) for i in range(5)]
    assert [r.is_error for r in said] == [False, False, False, True, True]
    assert "one message hands on at most 3 asks" in said[3].content and len(list(spool.glob("h*.json"))) == 3
    # the daemon holds three already (the roster's cap is 4): this turn may hand on one
    for f in spool.glob("h*.json"):
        f.unlink()
    state = house / "state"
    for i in range(3):
        PH.post(spool, "atlas", f"held {i}")
    PH.take(spool, OWNER, state)
    PH.note_pending(spool, state)
    said = [t_assign_seat(_phone_turn(house, cfg), {"seat": "scribe", "task": f"note {i}"}) for i in range(2)]
    assert [r.is_error for r in said] == [False, True]
    assert "the house already holds 4 handed asks, its cap of 4 open jobs" in said[1].content


def test_an_answer_too_long_for_one_memory_turn_is_kept_whole_and_named_there(house, may_run):
    """source: owner 2026-12-14 "agree on mojos memory" (speak-easy #35, review's point 2: mojo kept the first 2,000 characters; the whole answer as a file in mojo's own project, named in the carried turn) + live 2026-12-13 11:15 CST (scribe's full essay)"""
    essay = "Kievan Rus'. " * 1000                                                    # 13,000 characters
    rec, turns_dir = _handed(house, seat="scribe", task="paste the whole essay")
    _deliver(house, rec, _Wire(), mouths=[_Mouth("scribe")], run_seat=_answer(essay))
    kept = turns_dir.parent / "handoffs" / f"{rec['id']}.md"
    assert kept.is_file() and kept.stat().st_mode & 0o777 == 0o600
    assert essay.strip() in kept.read_text(encoding="utf-8")                        # word for word
    memory = _memory(turns_dir)
    assert f"the whole answer: {kept}" in memory and "chars omitted" in memory and len(memory) < 4000
    rec, turns_dir = _handed(house, seat="scribe", task="a short one")
    _deliver(house, rec, _Wire(), mouths=[_Mouth("scribe")], run_seat=_answer("Short and whole."))
    assert not (turns_dir.parent / "handoffs" / f"{rec['id']}.md").exists()       # it fits: memory holds it whole


def test_a_second_daemon_on_the_same_folder_never_answers_a_living_ones_asks_as_lost(house):
    """source: spec speak-easy #35 review 2026-12-14 point 6 (the face's phone bridge is a second daemon on the same state folder; logging in while the standalone daemon runs a handed ask, it would answer that ask "the box restarted … nothing came back" and the real answer would follow)"""
    import os
    import subprocess
    import sys

    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    state = house / "state"
    recs = {}
    for name, holder, ago in (("living", os.getppid(), 60), ("stopped", gone.pid, 60), ("old", os.getppid(), 3600)):
        rec, _ = _handed(house, task=name)
        rec.update(holder=holder, taken=int(time.time()) - ago)
        (state / PH.STATE / f"{rec['id']}.json").write_text(json.dumps(rec), encoding="utf-8")
        recs[name] = rec
    assert {r["task"] for r in PH.orphans(state)} == {"stopped", "old"}           # the living daemon's ask is its own
    wire = _Wire()
    assert asyncio.run(PH.answer_leftovers(state, house_send=wire.house, audit=wire.audits.append)) == 2
    assert [r["task"] for r in PH.leftovers(state)] == ["living"]



def test_a_benched_seat_refuses_the_hand_off_as_a_closed_lane_does(house, monkeypatch):
    """source: owner 2026-12-14 "yes to both" (speak-easy #35: a benched seat refuses the hand-off as a closed lane does, naming the seat and saying it is benched; review's point 5)"""
    from xlii import seat_mouths

    benched = {"atlas"}
    monkeypatch.setattr(seat_mouths, "seat_accounts", lambda cfg: [
        SimpleNamespace(seat=n, benched=n in benched) for n in ("atlas", "scribe")])
    assert PH.refusal("atlas") == ("atlas is benched: mojo hands no work to a benched seat, and "
                                   "`/seat bench atlas off` at the desk brings it back; nothing ran")
    assert PH.refusal("scribe") == ""
    spool = house / "spool"
    spool.mkdir()
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    r = t_assign_seat(_phone_turn(house, _cfg(house)), {"seat": "atlas", "task": "route to the shop"})
    assert r.is_error and "nothing was handed to atlas: atlas is benched" in r.content and list(spool.glob("h*.json")) == []


# --------------------------------------------------------------------------- #
#  the device that asked (review's second read, 2026-12-14, speak-easy #35)
# --------------------------------------------------------------------------- #

def test_a_handed_ask_keeps_the_device_that_wrote_and_the_seats_own_send_is_held_to_it(house):
    """source: owner 2026-12-14 "yes to both" (speak-easy #35, dispatch 14:18 CST: an answer sealed only for another of the owner's devices, and not for the phone that asked, counts as not sent)"""
    spool = house / "spool"
    spool.mkdir()
    PH.post(spool, "atlas", "route to the shop")
    (path,) = spool.glob("h*.json")
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "device": "999"}), encoding="utf-8")
    (rec,) = PH.take(spool, OWNER, house / "state", device="100")
    assert rec["device"] == "100"                                       # the daemon's word, never the turn's file's
    assert [r["device"] for r in PH.leftovers(house / "state")] == ["100"]   # kept with the held ask
    asked: list = []

    async def send(mouth, to, text, **kw):
        asked.append(kw)
        return kw.get("must_reach") != "100"                           # a session that cannot seal for device 100

    with pytest.raises(PH.NotSent):
        asyncio.run(PH.must_send(send, "atlas", device=rec["device"])(None, OWNER, "12.4 mi"))
    asyncio.run(PH.must_send(send, "atlas")(None, OWNER, "12.4 mi"))    # no device known: the address alone
    assert asked == [{"must_reach": "100"}, {}]
    PH.post(spool, "atlas", "another")
    (rec,) = PH.take(spool, OWNER, house / "state")
    assert rec["device"] == ""


class _TwoDevices:
    """Mixed into :class:`_Session`: a seat's store in which the owner's address
    has two devices, 100 and 200. "other device" seals for 200 only."""

    async def get_session_manager(self):
        class _Store:
            async def get_device_information(self, bare_jid):
                from collections import namedtuple

                device = namedtuple("DeviceInformation", "device_id")
                return frozenset({device(100), device(200)}) if bare_jid == OWNER else frozenset()

        return _Store()


def test_an_answer_sealed_for_another_of_the_owners_devices_and_not_the_one_that_asked_goes_to_mojos_chat(
        house, may_run, monkeypatch):
    """source: owner 2026-12-14 "yes to both" (speak-easy #35, dispatch 14:18 CST: an answer sealed only for another of the owner's devices, and not for the phone that asked, counts as not sent; this is the dropped answer the owner said must not happen)"""
    D = _daemon()
    from xlii import job_steps

    class _Seat(_TwoDevices, _Session):
        pass

    # the address is served (200 is the owner's too), so the address alone calls it sent
    left: list = []
    assert asyncio.run(D.send_encrypted(_Seat("atlas", left, "other device"), OWNER, "12.4 mi")) is True
    # held to the device that asked, it did not go, and nothing left the box
    left.clear()
    assert asyncio.run(D.send_encrypted(_Seat("atlas", left, "other device"), OWNER, "12.4 mi", must_reach="100")) is False
    assert left == []
    assert asyncio.run(D.send_encrypted(_Seat("atlas", left, "other device"), OWNER, "12.4 mi", must_reach="200")) is True
    assert asyncio.run(D.send_encrypted(_Seat("atlas", left, "seals"), OWNER, "12.4 mi", must_reach=100)) is True   # an id as a number

    monkeypatch.setattr(job_steps, "run_seat_process",
                        lambda seat, ask, cwd, **_kw: SimpleNamespace(ok=True, reply="Shop: 12.4 mi.", detail=""))
    # asked from the phone (100); the seat's session seals for the owner's other device only
    rec, turns_dir = _handed(house)
    rec["device"] = "100"
    left = []
    d = _house_daemon(house, left, seats=[_Seat("atlas", left, "other device", seat="atlas")])
    asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
    assert left == [("daemon", OWNER, "[atlas] Shop: 12.4 mi.")]         # the whole answer, once, where that phone reads it
    assert (OWNER, None, "handoff atlas: its own chat did not take it (NotSent)") in d.audits
    assert "Shop: 12.4 mi." in _memory(turns_dir) and PH.leftovers(house / "state") == []
    # asked from the device it is sealed for: the seat's own chat, and one line in Mojo's
    rec, _ = _handed(house)
    rec["device"] = "200"
    left = []
    d = _house_daemon(house, left, seats=[_Seat("atlas", left, "other device", seat="atlas")])
    asyncio.run(D.CommandDaemon._deliver_handoff(d, rec))
    assert left == [("atlas", OWNER, "Shop: 12.4 mi."), ("daemon", OWNER, "[mojo] atlas has answered, in atlas's chat.")]


def test_a_device_list_that_cannot_be_read_or_is_empty_drops_no_reply():
    """source: spec proposals/mojo-knows-its-house.md K9 (a device list that cannot be read drops nothing: only a known miss drops a reply)"""
    D = _daemon()

    class _NoStore(_Session):
        async def get_session_manager(self):
            raise RuntimeError("the store is locked")

    class _EmptyStore(_Session):
        async def get_session_manager(self):
            return SimpleNamespace(get_device_information=_nobody)

    async def _nobody(bare_jid):
        return frozenset()

    for session in (_NoStore, _EmptyStore):
        left: list = []
        assert asyncio.run(D.send_encrypted(session("atlas", left, "other device"), OWNER, "12.4 mi")) is True, session
        assert left == [("atlas", OWNER, "12.4 mi")]


def test_the_daemon_tells_the_turn_what_it_holds_and_keeps_the_device_that_wrote_with_what_the_turn_hands_on(
        house, monkeypatch):
    """source: owner 2026-12-14 "and yes" and "yes to both" (speak-easy #35: none past the house's cap, which the turn can keep only if the daemon tells it what it holds; an answer not for the phone that asked counts as not sent, and only the intake knows which device wrote)"""
    D = _daemon()
    pending: list = []
    started: list = []

    class _Turn:
        returncode = 0

        def __init__(self, env):
            spool = Path(env[PH.SPOOL_ENV])
            pending.append((spool / PH.PENDING).read_text(encoding="utf-8"))
            PH.post(spool, "atlas", "route to the shop")

        async def communicate(self):
            return b"I handed it to atlas.\n", b""

    async def spawn(*cmd, **kw):
        return _Turn(kw["env"])

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(house / "occ.json"))
    monkeypatch.setenv("XLII_PAIRING_PATH", str(house / "xlii-pairing.json"))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(D, "daemon_agent_persona", lambda cfg, **k: "mojo")
    monkeypatch.setattr(D, "ask_command_line", lambda prompt, **k: ["xlii", "ask", prompt])
    monkeypatch.setattr("xlii.child_env.daemon_child_env", lambda cfg, **k: {"PATH": "/usr/bin"})
    monkeypatch.setattr(D.asyncio, "create_subprocess_exec", spawn)
    d = _phone_daemon(D, house, started)

    async def turn(device):
        named = D._ASKING_DEVICE.set(device)
        try:
            await d._dispatch(OWNER, "have atlas route me to the shop")
        finally:
            D._ASKING_DEVICE.reset(named)
        await asyncio.gather(*d.__dict__.get("_handoff_tasks", ()))

    asyncio.run(turn("100"))
    asyncio.run(turn(""))
    assert [r["device"] for r in started] == ["100", ""]
    assert pending == ["0", "1"]                 # the second turn is told of the ask the daemon still holds

    # the intake: the device the message was decrypted from is the one named for the turn, and for that turn only
    from tests.test_daemon_inbound import _FakeDaemon, _FakeStanza

    seen: list = []

    class _Intake(_FakeDaemon):
        async def _dispatch(self, sender, body, attachments=None):
            seen.append(D._ASKING_DEVICE.get())
            return ""

    async def intake():
        await _Intake(trust_level="TRUSTED")._on_message(_FakeStanza())
        return D._ASKING_DEVICE.get()                      # read in the same task, after the turn

    assert asyncio.run(intake()) == "" and seen == ["42"]


def test_a_held_ask_names_the_daemon_that_took_it_and_one_from_before_that_was_kept_is_still_answered(house):
    """source: spec speak-easy #35 review 2026-12-14 point 6 (each held ask records the daemon process that took it; a daemon answers as lost only the asks no living daemon holds)"""
    import os

    state = house / "state"
    rec, _ = _handed(house, task="taken by this process")
    assert rec["holder"] == os.getpid() and abs(rec["taken"] - time.time()) < 5
    assert PH.leftovers(state)[0]["holder"] == os.getpid()               # in the kept file too
    old, _ = _handed(house, task="kept before a holder was written")
    for key in ("holder", "taken"):
        old.pop(key)
    (state / PH.STATE / f"{old['id']}.json").write_text(json.dumps(old), encoding="utf-8")
    assert "kept before a holder was written" in {r["task"] for r in PH.orphans(state)}
