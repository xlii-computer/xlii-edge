"""Courier's live sheet (2026-11-08): the mention and mail watchers, the gmail
card's unread JSON, and a seat's sheet on the radar panel."""
from __future__ import annotations

import json

import pytest

from xlii import watch_engine as we


def test_mentions_and_mail_are_subjects_of_their_own():
    """source: owner 2026-11-08 — "does it watch socials … does it fetch dms like email on schedules" (mentions and mail get watchers)"""
    assert we.social_channel("mention:me.bsky.social") == "mention"
    assert we.social_channel("mail:gmail") == "mail"
    with pytest.raises(ValueError):
        we.social_channel("mail:outlook")
    with pytest.raises(ValueError):
        we.social_channel("mention:nodot")
    assert we.SOURCES["bsky_mentions"].every_s == 900 and we.SOURCES["mail_inbox"].every_s == 900


def test_a_mention_row_names_who_wrote_and_skips_my_own_posts():
    """source: spec xlii/watch_engine.py _mention_rows (the owner's own posts are never a mention)"""
    entry = {"subject": "mention:me.bsky.social", "kind": "social"}
    assert we._mention_params(entry) == {"q": "@me.bsky.social", "limit": "25"}
    parsed = {"posts": [
        {"uri": "at://did:plc:a/app.bsky.feed.post/3abc", "author": {"handle": "sample-bluesky.bsky.social"},
         "record": {"text": "hey @me.bsky.social", "createdAt": "2026-11-08T20:00:00Z"}, "likeCount": 2},
        {"uri": "at://did:plc:me/app.bsky.feed.post/3xyz", "author": {"handle": "me.bsky.social"},
         "record": {"text": "my own post"}},
    ]}
    rows = we._mention_rows(entry, parsed)
    assert len(rows) == 1 and rows[0]["channel"] == "mention" and rows[0]["author"] == "sample-bluesky.bsky.social"
    assert rows[0]["link"] == "https://bsky.app/profile/sample-bluesky.bsky.social/post/3abc"


def test_an_unread_thread_is_one_mail_row():
    """source: owner 2026-11-08 — "how often does it check mail" (the unread inbox every 15 minutes, read-only)"""
    entry = {"subject": "mail:gmail", "kind": "social"}
    parsed = {"threads": [{"id": "18f0abc", "date": "2026-11-08 14:02", "from": "Sample Sender <sample-sender@example.com>",
                           "subject": "lunch?", "snippet": "tomorrow at noon"}]}
    rows = we._mail_rows(entry, parsed)
    assert len(rows) == 1 and rows[0]["channel"] == "mail" and rows[0]["author"].startswith("Sample Sender")
    assert "lunch?" in rows[0]["text"] and rows[0]["link"].endswith("#inbox/18f0abc")


def test_the_gmail_card_lists_unread_as_json(monkeypatch):
    """source: spec xlii/instrument_scripts/gmail.py v_unread (what the mail watcher reads; same fields as inbox)"""
    from types import SimpleNamespace

    from xlii.instrument_scripts import gmail

    seen = {}

    def fake_rows(query, n):
        seen["q"] = query
        return [{"id": "18f0abc", "date": "d", "from": "f", "subject": "s", "snippet": "n", "messages": 1}]

    monkeypatch.setattr(gmail, "thread_rows", fake_rows)
    out = json.loads(gmail.v_unread(SimpleNamespace(max="5")))
    assert seen["q"] == "is:unread in:inbox" and out["threads"][0]["id"] == "18f0abc"


def test_mention_and_mail_triggers_default_to_the_courier():
    """source: owner 2026-11-08 — Courier is the postmaster: his cards wake him"""
    from xlii.cmds.watch import _default_owner

    assert _default_owner({"type": "post"}, "mail:gmail") == "courier"
    assert _default_owner({"type": "post"}, "mention:me.bsky.social") == "courier"
    assert _default_owner({"type": "post"}, "dm:bsky") == "courier"


def _sheet(monkeypatch, cards):
    import xlii.persona
    import xlii.seat_room

    monkeypatch.setattr(xlii.seat_room, "parse_loadout_plugins", lambda _loadout: list(cards))
    monkeypatch.setattr(xlii.persona.Persona, "loadout", lambda self: "")
    from xlii.panes.radar import RadarPane

    return RadarPane("radar://seat/courier")


def test_the_sheet_lists_a_row_per_watcher_on_the_seats_cards_and_the_rest_on_demand(monkeypatch):
    """source: owner 2026-11-08 — "checks what things on couriers cards are live. how often does it check mail, does it watch socials, or search on demand" """
    pane = _sheet(monkeypatch, ["bluesky_chat", "gmail", "gcal"])
    r = pane.render()
    texts = [row.text for row in r.rows]
    assert r.title.startswith("radar://seat/courier — live sheet")
    assert any(t.startswith("Bluesky DMs") for t in texts) and any(t.startswith("Gmail inbox") for t in texts)
    assert "gcal" in texts[-1]                                   # no watcher: on demand
    assert any("social watching is off" in t for t in texts)    # the default box watches the market only


def test_turning_a_watcher_live_only_fills_a_watch_line(monkeypatch):
    """source: spec xlii/panes/radar.py (the review-before-run law: a pane never writes the radar)"""
    pane = _sheet(monkeypatch, ["gmail"])
    pane.render()
    lines = [a.outcome.text for a in pane.actions()]
    assert "/watch trigger add mail:gmail --kind social --post --repeat --owner courier" in lines
    assert any(line.endswith("--xmpp") for line in lines) and "/watch tick --force" in lines


def test_the_plain_radar_is_unchanged():
    """source: spec xlii/panes/radar.py (radar:// without a seat is the radar as before)"""
    from xlii.panes.radar import RadarPane

    r = RadarPane("radar://").render()
    assert r.title.startswith("radar:// —")


def test_the_sheet_offers_x_mentions_when_the_seat_holds_the_x_card(monkeypatch):
    """source: spec proposals/x-signin.md X3a (courier's sheet turns the X mentions watcher live)"""
    pane = _sheet(monkeypatch, ["x"])
    texts = [row.text for row in pane.render().rows]
    assert any(t.startswith("X mentions") for t in texts)
    lines = [a.outcome.text for a in pane.actions()]
    assert "/watch trigger add mention:x --kind social --post --repeat --owner courier" in lines
