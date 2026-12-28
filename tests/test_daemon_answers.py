"""The daemon over a phone: a bare yes answers the open approval, and replies
leave as XMPP message styling (owner's phone screenshots, 2026-11-06)."""

from __future__ import annotations

from xlii import fabric_approvals as fa
from xlii.daemon_gate import answer_to_pending, bare_answer, classify_dispatch, xmpp_styling


def test_a_bare_yes_answers_the_one_open_approval_and_nothing_else(tmp_path):
    """source: owner 2026-11-06 phone screenshot — "y" to "[approval 43c896] … [y/N]" started the paid image over and asked again"""
    for word in ("y", "Yes", "ok.", "yep!", "approve"):
        assert bare_answer(word) == "approve", word
    for word in ("n", "No", "nope", "deny"):
        assert bare_answer(word) == "deny", word
    for chat in ("yes draw it bigger", "no idea", "", "why"):
        assert bare_answer(chat) == "", chat
    assert answer_to_pending("y", ["43c896"]) == ("/approve 43c896", "")
    assert answer_to_pending("no", ["43c896"], grammar="bare") == ("deny 43c896", "")
    assert answer_to_pending("y", []) == ("y", "")                                  # nothing open: chat
    assert answer_to_pending("yes draw it bigger", ["43c896"]) == ("yes draw it bigger", "")
    body, reply = answer_to_pending("yes", ["43c896", "52611f"])
    assert body == "yes" and "2 asks are open" in reply and "/approve 52611f" in reply  # several: nothing decided
    decision = classify_dispatch(answer_to_pending("y", ["43c896"])[0], verbs_dir=tmp_path,
                                 fallback_enabled=True, grammar="slash", is_admin=True)
    assert decision.kind == "approval" and decision.approval_action == "approve" and decision.approval_id == "43c896"
    guest = classify_dispatch("/approve 43c896", verbs_dir=tmp_path, fallback_enabled=True,
                              grammar="slash", is_admin=False)
    assert guest.kind != "approval"                                               # still the owner's alone


def test_the_approval_line_drops_the_terminal_hint_and_offers_yes(tmp_path):
    """source: owner 2026-11-06 phone screenshot — the line said [y/N], and a phone has no y/N prompt to answer"""
    rec = fa.request('approve paid action? generate 1 image(s) estimated cost: ~$0.05 (approx) [y/N]',
                     now=1000.0, state_dir=tmp_path)
    line = fa.ask_line(rec)
    assert "[y/N]" not in line and "(approx) — reply yes, or /approve" in line and f"/deny {rec.id}" in line
    other = fa.request("run `git push`", now=1001.0, state_dir=tmp_path)
    assert fa.open_ids(now=1002.0, state_dir=tmp_path) == [rec.id, other.id]        # oldest first
    fa.decide(rec.id, "deny", now=1003.0, state_dir=tmp_path)
    assert fa.open_ids(now=1004.0, state_dir=tmp_path) == [other.id]
    assert fa.open_ids(now=1001.0 + fa.APPROVAL_TTL_S, state_dir=tmp_path) == []      # expired


def test_replies_leave_as_xmpp_styling_with_code_untouched():
    """source: owner 2026-11-06 phone screenshot — Conversations showed raw ** and a | table"""
    text = ("## Status\n**Short answer:** none *yet*.\n\n| Kind | Status |\n|---|---|\n| `turns/` | **yes** |\n"
            "| index | no |\n\n- see [docs](https://example.org/a)\n```\n**raw** | x |\n```")
    out = xmpp_styling(text).split("\n")
    assert out[0] == "*Status*" and out[1] == "*Short answer:* none _yet_."
    block = out[out.index("```"):out.index("```") + 5]
    assert block == ["```", "Kind    Status", "turns/  yes", "index   no", "```"]
    assert "• see docs (https://example.org/a)" in out
    assert out[-3:] == ["```", "**raw** | x |", "```"]                               # code passes as written
    assert xmpp_styling("plain words, 2*3*4 and a_b_c") == "plain words, 2*3*4 and a_b_c"
