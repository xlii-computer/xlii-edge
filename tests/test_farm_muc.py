"""Farm MUC offer envelope extensions (house-team P4)."""

from __future__ import annotations

import json

import pytest

from xlii.farm_muc import OfferSeatError, OP_OFFER, encode_offer, parse_farm_body
from xlii.farm_xmpp import FarmRuntime
from xlii.job_board import JobBoard


def test_encode_offer_without_seats_omits_key():
    """source: shape"""
    body = encode_offer(node="kimi-laptop", offers=["explore"])
    data = json.loads(body)
    assert "seats" not in data
    op, parsed = parse_farm_body(body)
    assert op == OP_OFFER
    assert "seats" not in parsed


def test_encode_offer_with_empty_seats_includes_key():
    """source: shape"""
    body = encode_offer(node="kimi-laptop", offers=["explore"], seats=[])
    data = json.loads(body)
    assert data["seats"] == []
    op, parsed = parse_farm_body(body)
    assert op == OP_OFFER
    assert parsed["seats"] == []


def test_encode_offer_forbidden_seat_field_raises():
    """source: spec proposals/house-team.md P4 (the farm MUC offer envelope)"""
    with pytest.raises(OfferSeatError, match="api_key"):
        encode_offer(
            node="n",
            offers=["explore"],
            seats=[{"id": "writer", "job": "explore", "hire": "read", "api_key": "x"}],
        )
    with pytest.raises(OfferSeatError, match="cap"):
        encode_offer(
            node="n",
            offers=["explore"],
            seats=[{"id": "writer", "job": "explore", "hire": "read", "cap": "worker"}],
        )
    with pytest.raises(OfferSeatError, match="path"):
        encode_offer(
            node="n",
            offers=["explore"],
            seats=[{"id": "writer", "job": "explore", "hire": "read", "specialty": "~/secrets"}],
        )


def test_v1_beacon_seats_always_empty(tmp_path):
    """source: spec proposals/house-team.md P4 (the farm MUC offer envelope)
    Nothing wires roster → offer in v1; FarmRuntime always emits seats=[]."""
    from types import SimpleNamespace

    cfg = SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "kimi",
            "node": "kimi-laptop",
            "board": str(tmp_path / "board"),
        }
    )
    board = JobBoard(tmp_path / "board")
    rt = FarmRuntime(
        cfg, node="kimi-laptop", board=board, send_body=lambda b: None, pickup=True,
    )
    data = json.loads(rt.current_offer_body())
    assert data.get("seats") == []
