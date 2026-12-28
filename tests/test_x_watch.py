"""x-signin X3a: the owner's X mentions on the watch — the x card's ``watch``
(its own cursor, so a quiet pass reads nothing on X's meter), the spam rule,
the courier's brief that proposes a reply as the owner's line, and the posted
log every post leaves. The wire is test_x_signin's fake; nothing reaches X."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from tests import test_x_signin as xs
from tests.test_x_signin import ME, run, signed_in
from xlii import watch_engine as we
from xlii import x_oauth as xo
from xlii.instrument_scripts import x_account as xa


@pytest.fixture
def x(tmp_path, monkeypatch):
    """test_x_signin's throwaway vault, config dir and fake wire."""
    yield from xs.x.__wrapped__(tmp_path, monkeypatch)

# Sample @xlii_computer mentions with made-up ids, handles, words and times (speak-easy #46).
# Handles stay within X's 1–15 character [A-Za-z0-9_] limit enforced by watch_engine._TAG_RE.
LIVE = [
    ("2122800000000000001", "sample_X_acct", "@xlii_computer hello from a sample mention, testing 1 2 3", ""),
    ("2122700000000000001", "sample_X_acct_2", "@xlii_computer @sample_X_acct_6 Glad the tools helped get the "
                                               "sample project up and running.", ""),
    ("2122600000000000001", "sample_X_acct_3", "LIVE UPDATE: Sample announcement of a token launch\n\n"
                                               "MORE INFO: https://example.com/promo-1\n\nEligible user: @sample_X_acct  "
                                               "https://example.com/promo-2  #SampleTag", ""),
    ("2122500000000000001", "sample_X_acct_4", "@sample_X_acct_7 @sample_X_acct_8 @sample_X_acct  "
                                               "https://example.com/spam-1 https://example.com/spam-2", ""),
    ("2122400000000000001", "sample_X_acct_5", "@sample_X_acct @sample_X_acct_9 @sample_X_acct_2 "
                                               "So you are saying the sample build is in beta?",
     "2122400000000000000"),
]


def _mentions_route(x, posts, seen):
    users = sorted({a for _i, a, _t, _r in posts})

    def answer(call):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(call.url).query))
        seen.append(q)
        since = q.get("since_id", "")
        data = [{"id": i, "text": t, "author_id": f"u-{a}", "created_at": "2026-01-15T12:00:00.000Z",
                 **({"referenced_tweets": [{"type": "replied_to", "id": r}]} if r else {})}
                for i, a, t, r in posts if not since or (len(i), i) > (len(since), since)]
        return 200, {"data": data[: int(q["max_results"])],
                     "includes": {"users": [{"id": f"u-{a}", "username": a} for a in users]}}

    x.routes[("GET", f"/2/users/{ME['id']}/mentions")] = answer


@pytest.mark.parametrize("text,why", [(t, w) for (_i, _a, t, _r), w in zip(LIVE, [
    "", "", "a link with giveaway bait", "only tags and links", ""])])
def test_the_spam_rule_on_the_live_mentions(text, why):
    """source: spec proposals/x-signin.md X3a (tag-and-link and giveaway-bait spam mentions are classified, plain mentions pass)"""
    assert we.x_spam_reason(text) == why


def test_a_link_fired_at_many_accounts_is_spam_and_a_question_is_not():
    """source: invariant every spam rule is named, and a person talking to the account is never one"""
    assert we.x_spam_reason("@a @b @c @d look at this https://t.co/x") == "a link fired at 4 accounts"
    assert we.x_spam_reason("@xlii_computer does it run on a raspberry pi?") == ""


def test_mention_x_is_its_own_subject_read_by_the_x_card_every_15_minutes():
    """source: spec proposals/x-signin.md X3a (an x_mentions watch row over x.watch, social-watch S0's shape)"""
    from xlii.cmds.watch import _default_owner

    assert we.social_channel("mention:x") == "xmention"
    assert we.social_channel("mention:me.bsky.social") == "mention"      # Bluesky's is unchanged
    src = we.SOURCES["x_mentions"]
    assert (src.plugin, src.action, src.every_s) == ("x", "watch", 900)
    assert src.accepts({"subject": "mention:x"}) and not src.accepts({"subject": "mention:me.bsky.social"})
    assert _default_owner({"type": "post"}, "mention:x") == "courier"


def test_the_watcher_waits_until_x_is_signed_in(x):
    """source: invariant a watcher on a card that is not signed in waits with the line that signs it in, no fetch"""
    assert "xlii auth x" in we._xmention_ready({})
    signed_in(x)
    assert we._xmention_ready({}) == ""


def test_the_watch_reads_only_what_is_new_and_keeps_its_own_cursor(x):
    """source: spec proposals/x-signin.md Facts ($0.001 a post read: a quiet pass reads nothing)"""
    signed_in(x)
    seen: list = []
    _mentions_route(x, LIVE, seen)
    code, out, err = run(["watch"])
    assert code == 0, err
    first = json.loads(out)["mentions"]
    assert seen[0]["max_results"] == str(xa.WATCH_FIRST) and "since_id" not in seen[0]
    assert {m["id"] for m in first} == {i for i, *_ in LIVE}
    code, out, _ = run(["watch"])
    assert json.loads(out) == {"mentions": []}
    assert seen[1]["since_id"] == "2122800000000000001" and seen[1]["max_results"] == str(xa.WATCH_MAX)


def test_another_accounts_cursor_is_not_this_ones(x):
    """source: invariant a cursor read for one account never skips another's mentions"""
    signed_in(x)
    xa.write_cursor("999", "2122800000000000001")
    assert xa.read_cursor(ME["id"]) == ""


def test_a_mention_row_carries_its_post_id_and_a_spam_row_is_marked(x):
    """source: spec proposals/x-signin.md X3a (the reply needs the post id; spam stays on the radar, never a trip)"""
    entry = {"subject": "mention:x", "kind": "social"}
    parsed = {"mentions": [{"id": i, "date": "2026-01-15 12:00", "author": a, "answers": r, "text": t}
                           for i, a, t, r in LIVE]}
    rows = we._xmention_rows(entry, parsed)
    assert [r["post_id"] for r in rows] == [i for i, *_ in LIVE]
    assert rows[0]["channel"] == "xmention" and rows[0]["link"] == "https://x.com/sample_X_acct/status/2122800000000000001"
    assert rows[4]["answers"] == "2122400000000000000"
    assert [bool(r.get("spam")) for r in rows] == [False, False, True, True, False]


def test_spam_never_trips_and_the_brief_proposes_a_reply_as_the_owners_line():
    """source: owner 2026-11-17 "yes start X3" — the watch wakes courier for real mentions; the owner's approve posts"""
    from xlii.watch_triggers import _post, social_brief_text

    entry = {"subject": "mention:x", "kind": "social"}
    parsed = {"mentions": [{"id": i, "date": "2026-01-15 12:00", "author": a, "answers": r, "text": t}
                           for i, a, t, r in LIVE[2:4] + LIVE[:1]]}
    rows = we._xmention_rows(entry, parsed)
    trig = {"subject": "mention:x", "cond": {"type": "post"}, "set_at": 0}
    row, _key, note = _post(trig, rows, set())
    assert row["author"] == "sample_X_acct" and note.startswith("a new mention (xmention)")
    brief = social_brief_text(trig, row, note, batch=rows)
    assert "propose_play(instrument=\"x\"" in brief and "\"2122800000000000001\"" in brief
    assert "you never post" in brief and "never paste the post" in brief
    assert "sample_X_acct_3" not in brief and "sample_X_acct_4" not in brief        # spam rides in no fence


def test_every_post_leaves_a_line_in_the_posted_log(x):
    """source: live 2026-11-17 — the face's /play x reply left its new post id nowhere on disk"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    x.routes[("POST", "/2/tweets")] = (201, {"data": {"id": "2122900000000000001", "text": "t"}})
    code, _, err = run(["reply", "--to=2122800000000000001"], stdin="it worked")
    assert code == 0, err
    lines = [json.loads(ln) for ln in xa._config_file(xa.POSTED_FILE).read_text().splitlines()]
    assert lines[-1]["id"] == "2122900000000000001" and lines[-1]["status"] == "posted"
    assert lines[-1]["answers"] == "2122800000000000001" and lines[-1]["text"] == "it worked"
    assert lines[-1]["account"] == "xlii_computer" and lines[-1]["at"].endswith("Z")


def test_a_post_whose_answer_was_lost_is_logged_as_unknown(x, monkeypatch):
    """source: invariant a paid request whose answer was lost may have been sent — the log says unknown, not failed"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    real = x.__call__

    def lossy(method, url, **kw):
        if url == xo.POST_URL:
            raise xo.XAuthError("network: timed out")
        return real(method, url, **kw)

    monkeypatch.setattr(xo, "_http", lossy)
    code, _, _ = run(["post"], stdin="hello")
    assert code == 3
    last = json.loads(xa._config_file(xa.POSTED_FILE).read_text().splitlines()[-1])
    assert last["status"] == "unknown" and last["id"] == "" and last["text"] == "hello"


def test_the_x_card_watch_action_is_an_observe_read_fenced():
    """source: spec xlii/stock_plugins/x.md (the watcher's action reads, its output is strangers' words)"""
    from xlii.plugin import stock_markdown
    from xlii.plugin_manifest import parse_manifest

    action = parse_manifest(stock_markdown("x")).get_action("watch")
    assert action.risk == "observe" and action.untrusted_output
    assert not parse_manifest(stock_markdown("x")).needs_plan(action)


def test_a_mention_is_timed_by_xs_clock_not_the_desks(x, monkeypatch):
    """source: live 2026-11-17 — a UTC mention timestamp was parsed as local time, appearing older than the trigger and waking no one"""
    import datetime as dt
    import time

    from xlii.watch_triggers import _post

    monkeypatch.setenv("TZ", "SMP6SMD,M3.2.0,M11.1.0")
    time.tzset()
    try:
        signed_in(x)
        _mentions_route(x, LIVE[:1], [])
        code, out, err = run(["watch"])
        assert code == 0, err
        rows = we._xmention_rows({"subject": "mention:x", "kind": "social"}, json.loads(out))
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    posted = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.timezone.utc).timestamp()
    assert rows[0]["posted_ts"] == posted
    trig = {"subject": "mention:x", "cond": {"type": "post"}, "set_at": posted - 11 * 60}
    row, _key, _note = _post(trig, rows, set())
    assert row["post_id"] == LIVE[0][0]


def test_courier_knows_its_own_watcher_stores_the_mentions():
    """source: live 2026-11-17 — courier read observations subject=xlii_computer kind=news and said X mentions are not watched"""
    from xlii.opening_shop import LINKED_CARD_NOTES
    from xlii.stock_seats import _COURIER_ROLE

    assert "observations subject=mention:x kind=post" in _COURIER_ROLE
    assert "observations subject=mention:x" in LINKED_CARD_NOTES["x"]


def test_a_mention_the_account_already_answered_says_so_and_never_trips(x):
    """source: live 2026-11-18 courier turn 0012: "it worked" was posted at Gate X1, and courier called it a draft sitting unsent"""
    from xlii.watch_triggers import _post

    signed_in(x, *xo.SCOPES, xo.WRITE)
    _mentions_route(x, LIVE[:1], [])
    x.routes[("POST", "/2/tweets")] = (201, {"data": {"id": "2122900000000000001", "text": "t"}})
    assert run(["reply", f"--to={LIVE[0][0]}"], stdin="it worked")[0] == 0
    code, out, err = run(["mentions", "--max=10"])
    assert code == 0, err
    assert "ANSWERED by this account: posted 2122900000000000001" in out
    xa._config_file(xa.CURSOR_FILE).unlink(missing_ok=True)
    rows = we._xmention_rows({"subject": "mention:x", "kind": "social"}, json.loads(run(["watch"])[1]))
    assert rows[0]["replied"] == "posted 2122900000000000001"
    assert _post({"subject": "mention:x", "cond": {"type": "post"}, "set_at": 0}, rows, set()) is None


def test_another_accounts_reply_is_not_this_ones(x):
    """source: invariant the posted log answers for the account that posted, never for another signed-in account"""
    xa.record_post({"account_id": "999", "answers": LIVE[0][0], "status": "posted", "id": "1"})
    assert xa.answered(ME["id"]) == {}
    xa.record_post({"account_id": ME["id"], "answers": LIVE[0][0], "status": "unknown", "id": ""})
    assert xa.answered(ME["id"]) == {LIVE[0][0]: "maybe (X's answer was lost)"}


def test_a_mention_that_names_a_house_card_points_at_its_entry():
    """source: live 2026-11-18 courier turns 0011–0012: a mention naming a house card was misread as a typo of a common word"""
    from xlii import house_map as H
    from xlii.watch_triggers import _post, social_brief_text

    seats = [H.SeatEntry(name="sample_seat", what="", brain="pool", hire="read", flags=[], cards=["mugshots"],
                         skills=[], steps=[])]
    m = H.HouseMap(seats=seats, cards=H._cards(seats))
    note = H.named_note("@xlii_computer how do I run the mugshots card here?", m)
    assert "mugshots (card: house_map kind=card name=mugshots)" in note and "never take it for a typo" in note
    assert H.named_note("@sample_seat hello https://x.com/sample_seat/status/1", m) == ""      # a handle, a link: not the seat
    assert H.named_note("@xlii_computer hello from a sample mention, testing 1 2 3", m) == ""
    import unittest.mock as um

    with um.patch.object(H, "current", return_value=m):
        rows = we._xmention_rows({"subject": "mention:x", "kind": "social"}, {"mentions": [
            {"id": "2122800000000000002", "date": "2026-01-15 13:15", "author": "sample_X_acct", "answers": "",
             "text": "@xlii_computer how do I run the mugshots card here?"}]})
        trig = {"subject": "mention:x", "cond": {"type": "post"}, "set_at": 0}
        row, _key, n = _post(trig, rows, set())
        brief = social_brief_text(trig, row, n, batch=rows)
    assert brief.rstrip().endswith("never take it for a typo or a guess.")
    assert brief.index("house_map kind=card name=mugshots") > brief.rindex(">>>")    # outside the fence


def test_a_fenced_card_read_that_names_a_house_card_carries_the_note_above_the_fence(tmp_path, monkeypatch):
    """source: live 2026-11-18 courier turn 0012 (plugin_call x mentions: a mention naming a house card was misread as a typo)"""
    import re as _re

    from tests.helpers import make_tool_ctx
    from xlii import house_map as H
    from xlii.plugin_call import ActionResult
    from xlii.tool_handlers.plugins import t_plugin_call

    seats = [H.SeatEntry(name="sample_seat", what="", brain="pool", hire="read", flags=[], cards=["mugshots"],
                         skills=[], steps=[])]
    monkeypatch.setattr(H, "current", lambda *a, **k: H.HouseMap(seats=seats, cards=H._cards(seats)))
    body = "2122800000000000002 · 2026-01-15 13:15 · @sample_X_acct\n    @xlii_computer how do I run the mugshots card here?"
    monkeypatch.setattr("xlii.plugin_call.invoke_action", lambda *a, **k: ActionResult(
        plugin_id="tags", action_id="read", mode="interpret", code=200, body=body, user_text=body,
        model_text=body, error="", stored=[], played=True))
    ctx = make_tool_ctx(tmp_path, subscribed_plugins=["tags"])
    res = t_plugin_call(ctx, {"plugin": "tags", "action": "read", "params": {"file": str(tmp_path / "a.mp3")}})
    m = _re.search(r"<<<UNTRUSTED tags ([0-9a-f]{12})\n(.*)\nUNTRUSTED \1>>>\Z", res.content, _re.S)
    assert m, res.content
    assert "house_map kind=card name=mugshots" in res.content[:m.start()]
