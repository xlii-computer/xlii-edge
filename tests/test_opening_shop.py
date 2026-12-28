"""Opening shop — the house ledger every seat run starts from (2026-09-27).

Stork drafted `gig:muse` against a provider named `meta-muse`, Mojo asked for a
config file that does not exist, doctor grepped a desk for the global config.
The ledger is rendered in code at every seat run: roster · gig providers with
key SET/UNSET (never the value) · allow · the seat's procedure."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii.farm import JobResult
from xlii.opening_shop import (
    PROCEDURES,
    ambient_for_seat_run,
    configured_gig_names,
    house_ledger,
    opening_shop,
    provider_line,
    render_ledger,
)


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setenv("HOME", str(tmp_path))
    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()
    return cfg_dir


def _cfg(providers=None, allow=("kimi",)):
    providers = providers if providers is not None else {
        "meta-muse": {"base_url": "https://api.meta.ai/v1", "api_key_env": "META_MUSE_API_KEY",
                      "model": "muse-spark-1.3", "kind": "openai_compat"},
        "kimi": {"base_url": "https://api.moonshot.ai/v1", "api_key_env": "KIMI_API_KEY",
                 "model": "kimi-latest", "kind": "openai_compat"},
    }
    return SimpleNamespace(gigwork={"providers": providers, "defaults": {"allow": list(allow)}})


def test_ledger_lists_the_roster_and_the_providers_with_key_state(cfg_env, monkeypatch):
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    monkeypatch.setenv("META_MUSE_API_KEY", "sk-very-secret-value")
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_key",
                        lambda *a, **k: pytest.fail("the ledger must not open the vault without its master key"))
    led = house_ledger(_cfg())
    names = [s[0] for s in led.seats]
    assert {"stork", "doctor", "howie"} <= set(names)
    stork = next(s for s in led.seats if s[0] == "stork")
    assert stork[1] == "pool" and stork[2] == "read" and "seatbuilder" in stork[3]
    prov = {p[0]: p for p in led.providers}
    assert prov["meta-muse"][1:4] == ("openai_compat", "muse-spark-1.3", "META_MUSE_API_KEY")
    assert prov["meta-muse"][4] == "set" and prov["kimi"][4] == "vault not asked"   # vault never asked without its master key
    assert led.allow == ["kimi"]
    text = render_ledger(led)
    assert "META_MUSE_API_KEY set" in text and "KIMI_API_KEY vault not asked" in text
    assert "KIMI_API_KEY unset" not in text            # "unset" must never mean "vault not asked" (#61)
    assert "sk-very-secret-value" not in text          # the state, never the value
    assert "gig providers (brain gig:<name>)" in text


def test_opening_shop_carries_the_seats_procedure(cfg_env):
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    block = opening_shop("stork", _cfg())
    assert block.startswith("[house]") and block.endswith("[/house]")
    assert PROCEDURES["stork"] in block
    assert "exact name" in block
    other = opening_shop("mailman", _cfg())
    assert "procedure:" in other and PROCEDURES["stork"] not in other


def test_ledger_never_raises_on_a_broken_house(cfg_env, monkeypatch):
    """source: invariant ledger never raises on a broken house"""
    bad = SimpleNamespace(gigwork={"providers": {"broken": "not-an-object"}})
    led = house_ledger(bad)
    assert led.providers == [] and any("gig providers" in n for n in led.notes)
    assert "note: gig providers" in render_ledger(led)
    # An unreadable roster is a note too.
    monkeypatch.setattr("xlii.roster.load_roster", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    led2 = house_ledger(_cfg())
    assert led2.seats == [] and any("roster unreadable" in n for n in led2.notes)
    assert opening_shop("stork", bad).startswith("[house]")
    # cfg=None loads the (tmp, empty) global config — still a block.
    assert "[house]" in opening_shop("doctor", None)


def test_ambient_only_on_seat_runs(cfg_env):
    # A plain persona one-shot (no seat_role) is not a seat: no ledger.
    """source: invariant ambient only on seat runs"""
    assert ambient_for_seat_run("", "stork", _cfg(), "prior") == "prior"
    out = ambient_for_seat_run("You are Stork.", "stork", _cfg(), "prior")
    assert out.startswith("prior\n\n[house]") and out.endswith("[/house]")
    assert ambient_for_seat_run("role", "stork", _cfg(), "").startswith("[house]")


def test_provider_line_for_mojo(cfg_env, monkeypatch):
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    monkeypatch.setenv("META_MUSE_API_KEY", "v")
    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    line = provider_line(_cfg())
    assert line.startswith("[HOUSE LEDGER] gig providers configured:")
    assert "meta-muse (openai_compat · muse-spark-1.3 · META_MUSE_API_KEY set)" in line
    assert "allow: kimi" in line and "no other provider file" in line
    assert provider_line(_cfg(providers={})) == "[HOUSE LEDGER] gig providers configured: none."


def test_configured_gig_names(cfg_env):
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    assert configured_gig_names(_cfg()) == ["kimi", "meta-muse"]
    assert configured_gig_names(SimpleNamespace(gigwork={"providers": {"x": "bad"}})) is None


def test_job_result_carries_proposals_through_json():
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    r = JobResult(id="a" * 32, status="done", node="n", job="explore", text="t",
                  proposals=["/seat add muse_test --brain gig:meta-muse"])
    d = r.to_dict()
    assert d["proposals"] == ["/seat add muse_test --brain gig:meta-muse"]
    back = JobResult.from_dict(json.loads(json.dumps(d)))
    assert back.proposals == r.proposals
    # Absent on the wire → empty, and never written when empty.
    plain = JobResult(id="a" * 32, status="done", node="n", job="explore")
    assert "proposals" not in plain.to_dict()
    assert JobResult.from_dict({"id": "a" * 32, "status": "done", "proposals": "junk"}).proposals == []


def test_jobs_view_shows_the_proposed_line():
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    from xlii.addressing.builtins.jobs import _format_job_result

    r = JobResult(id="a" * 32, status="done", node="n", job="explore", text="drafted",
                  proposals=["/seat add muse_test"])
    lines = _format_job_result(r)
    assert lines[0] == "drafted"
    assert any("proposed — run it to accept: `/seat add muse_test`" in ln for ln in lines)


def test_face_lays_a_proposal_row_under_a_finished_house_job():
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    from xlii.serve_face.jobs_mixin import FaceJobsMixin as JobsMixin

    sent: list = []
    fake = SimpleNamespace(send=sent.append, _noted_tape_jobs=set(),
                           _render_job_note=lambda job: "note")
    fake._land_job_reply = lambda job, result: JobsMixin._land_job_reply(fake, job, result)
    result = JobResult(id="b" * 32, status="done", node="n", job="explore", text="t",
                       proposals=["/seat add muse_test --brain gig:meta-muse"])
    job = SimpleNamespace(job_id="b" * 32, status="done", name="stork", kind="house",
                          error="", result=result, elapsed=lambda: 1.0)
    reg = SimpleNamespace(jobs=lambda kind=None, active=None: [job])
    JobsMixin._stream_finished_job_notes(fake, reg)
    assert sent[0]["type"] == "tool_finished" and sent[0]["name"] == "stork · explore"
    assert sent[0]["content"] == "" and f"jobs://{'b' * 32}" in sent[0]["args_preview"]
    assert sent[1]["type"] == "assistant_answer" and sent[1]["role"] == "stork" and sent[1]["markdown"] == "t"
    assert sent[2] == {"type": "proposal", "line": "/seat add muse_test --brain gig:meta-muse",
                       "by": "stork", "name": ""}
    JobsMixin._stream_finished_job_notes(fake, reg)   # fire-once
    assert len(sent) == 3


def test_repl_notice_names_the_proposal():
    """source: spec proposals/opening-shop.md (opening shop: the house ledger every seat run starts from)"""
    from xlii.jobs import DONE, _make_notifier

    printed: list = []
    state = SimpleNamespace(console=SimpleNamespace(print=printed.append))
    result = JobResult(id="c" * 32, status="done", node="n", job="explore",
                       proposals=["/seat add muse_test --role \"[x]\""])
    job = SimpleNamespace(job_id="c" * 32, status=DONE, name="stork", kind="house",
                          detail="c" * 32, error="", result=result, elapsed=lambda: 2.0)
    _make_notifier(state)(job)
    assert printed and "stork proposes — run it to accept: /seat add muse_test" in printed[0]
    assert "\\[x]" in printed[0]          # rich markup escaped, not eaten


def test_ledger_asks_the_vault_only_when_its_master_key_is_in_the_environment(cfg_env, monkeypatch):
    """source: shape"""
    from xlii.opening_shop import _key_state

    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)
    asked: list = []
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_key", lambda n, e: asked.append(e) or "k")
    assert _key_state("kimi", "KIMI_API_KEY", False) == "vault not asked" and asked == []
    monkeypatch.setenv("XLII_VAULT_KEY", "master")
    assert _key_state("kimi", "KIMI_API_KEY", False) == "set" and asked == ["KIMI_API_KEY"]
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_key", lambda n, e: "")
    assert _key_state("kimi", "KIMI_API_KEY", False) == "unset"


def test_ledger_lists_the_seats_own_cards_with_action_signatures(cfg_env, monkeypatch):
    """source: shape
    A plugin seat reads its doors from the ledger: card · key state · the
    action ids with their required params. No plugin_search / plugin_get
    turns to learn an action id (Biff's first live ask, 2026-10-04)."""
    from xlii.opening_shop import house_ledger, opening_shop, seat_cards
    from xlii.roster import Roster, save_roster
    from xlii.stock_seats import install_stock_seat

    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)
    monkeypatch.delenv("ALPHA_VANTAGE_KEY", raising=False)
    save_roster(Roster(seats={}))
    assert install_stock_seat("biff")[0]
    cards = {pid: (state, sigs) for pid, state, sigs in seat_cards("biff")}
    assert cards["yahoo-finance"][0] == "no key"
    assert "quote {symbol}" in cards["yahoo-finance"][1] and "search {q}" in cards["yahoo-finance"][1]
    assert cards["sec-edgar"][0] == "vault not asked"        # keyed, no env, vault not asked (#61)
    assert "submissions {cik}" in cards["sec-edgar"][1] and " set" not in cards["sec-edgar"][1]
    assert cards["alpha-vantage"][0] == "vault not asked"
    assert "key unset" not in opening_shop("biff", _cfg())   # never misread as missing key
    monkeypatch.setenv("ALPHA_VANTAGE_KEY", "demo")
    assert dict((p, s) for p, s, _ in seat_cards("biff"))["alpha-vantage"] == "set"
    block = opening_shop("biff", _cfg())
    assert "cards (plugin_call <card> <action> {params}):" in block
    assert "  yahoo-finance · key no key · " in block and "quote {symbol}" in block
    # a seat with no cards gets no cards block; an unknown seat neither
    assert "cards (" not in opening_shop("stork", _cfg())
    assert house_ledger(_cfg(), seat_name="nobody").cards == []


def test_the_tape_note_folds_the_trace_and_keeps_the_reply():
    """source: shape
    Biff's Apple answer (2026-10-04) was unreadable on the tape: the turn
    section carried a Google News render, twenty headlines with full redirect
    links. The note keeps the reply verbatim and folds the turn to its marks."""
    from xlii.addressing.builtins.jobs import fold_trace
    from xlii.serve_face.jobs_mixin import FaceJobsMixin as JobsMixin

    body = "\n".join(f"  · Headline {i}\n      Pub · Tue\n      https://news.google.com/rss/articles/CBMi{i:040d}"
                     for i in range(20))
    text = ("--- turn ---\nApple's price and what's being said — Yahoo for the quote.\n"
            "→ plugin_call AAPL\nprice: 333.69 USD\n✓ plugin_call\n⇒ 2 tool(s) in parallel\n"
            "✓ plugin_search (parallel)\n→ plugin_call\nGoogle News\n" + body + "\n✓ plugin_call\n"
            "--- reply ---\nApple (AAPL) last regular-session price $333.69 USD.\n\nNot a recommendation.")
    folded = fold_trace(text)
    reply = folded.split("--- reply ---", 1)[1]
    assert reply == text.split("--- reply ---", 1)[1]                 # verbatim
    turn = folded.split("--- reply ---", 1)[0]
    assert "✓ plugin_call" in turn and "⇒ 2 tool(s) in parallel" in turn and "price: 333.69 USD" in turn
    assert "Google News" in turn and "Headline 0" in turn               # two lines of context after a mark
    assert "Headline 1" not in turn and "CBMi" not in turn               # the render and its links folded
    assert turn.count("\n") <= 18 and "more lines on jobs://" in turn
    assert fold_trace("plain reply, no markers") == "plain reply, no markers"
    # the face lands it as a live turn would: one collapsed tool row, then the
    # reply as an answer bubble under the seat's chip, kept on the talk tape
    result = JobResult(id="d" * 32, status="done", node="n", job="explore", text=text)
    job = SimpleNamespace(job_id="d" * 32, status="done", name="biff", kind="house",
                          error="", result=result, elapsed=lambda: 107.0)
    sent: list = []
    tape: list = []
    fake = SimpleNamespace(send=sent.append, _noted_tape_jobs=set(),
                           _append_talk_turn=lambda role, t, who="": tape.append((role, who, t)))
    fake._land_job_reply = lambda job, result: JobsMixin._land_job_reply(fake, job, result)
    JobsMixin._stream_finished_job_notes(fake, SimpleNamespace(jobs=lambda kind=None, active=None: [job]))
    assert [e["type"] for e in sent] == ["tool_finished", "assistant_answer"]
    tool, answer = sent
    assert tool["name"] == "biff · explore" and tool["args_preview"] == f"107s · jobs://{'d' * 32}"
    assert "✓ plugin_call" in tool["content"] and "Headline 19" not in tool["content"]
    assert answer["role"] == "biff" and answer["mode"] == "chat"
    assert answer["markdown"] == text.split("--- reply ---", 1)[1].strip()
    assert tape == [("assistant", "biff", answer["markdown"])]
    # a failed job is still a plain note
    bad = SimpleNamespace(job_id="e" * 32, status="failed", name="biff", kind="house",
                          error="boom", result=None, elapsed=lambda: 3.0)
    sent.clear()
    fake._render_job_note = lambda j: "note"
    JobsMixin._stream_finished_job_notes(fake, SimpleNamespace(jobs=lambda kind=None, active=None: [bad]))
    assert sent == [{"type": "meta_message", "text": "note", "level": "error"}]
