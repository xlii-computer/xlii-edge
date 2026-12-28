"""watch-engine E3 — the evaluator pass: relevance and materiality, the keyword
fallback, dedupe across sources, the material trigger, and the Clef adapter.

Gate: on a recorded day of headlines, the material items score above the
threshold and the rest below; the keyword fallback runs with no evaluator
configured; evaluator spend shows in the ledger.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii import brain_ledger as BL
from xlii import watch_engine as WE
from xlii import watch_score as WS
from xlii import watch_triggers as WT
from xlii.roster import Roster, Seat, save_roster

T0 = 1_791_300_000.0
STEP = 900.0

DAY_OF_HEADLINES = [
    # (title, publisher, material?)
    ("Nvidia downgraded to Neutral at Bank X on supply concerns", "Reuters", True),
    ("Nvidia cuts guidance after export ban widens", "Bloomberg", True),
    ("SEC opens probe into Nvidia accounting", "WSJ", True),
    ("3 Reasons Nvidia Stock Could Soar in 2027", "Motley Fool", False),
    ("Top 10 AI stocks to buy now", "Zacks", False),
    ("Nvidia shares rise 1% in quiet trading", "MarketWatch", False),
    ("Nvidia vs AMD: which is the better buy?", "Fool", False),
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "cfg" / "watch"
    monkeypatch.setattr(WE, "watch_dir", lambda: root)
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    save_roster(Roster(seats={"biff": Seat(name="biff", persona="biff", role="r", live=True)}))
    cfg = SimpleNamespace(watch={}, jobs={"board": str(tmp_path / "jobs")}, cc_followup_minutes=15)
    return SimpleNamespace(root=root, cfg=cfg, tmp=tmp_path)


def headlines(subject, items, now, source="news"):
    rows = [{"subject": subject, "kind": "news", "title": t, "publisher": p, "link": f"https://e.com/{i}",
             "key": f"{source}{i}"} for i, (t, p, _m) in enumerate(items)]
    WE.append_observations(rows, source=source, runner="test", now=now)


# ------------------------------------------------------------------ the gate, keyword fallback

def test_gate_keyword_fallback_separates_material_from_noise_and_spends_nothing(env):
    """source: spec proposals/watch-engine.md E3"""
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES, T0 + 60)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert rep["backend"] == "keyword" and rep["scored"] == 7 and rep["material"] == 3 and not rep["errors"]
    scores = {r["title"]: r for r in WE.read_observations("NVDA", kind="score")}
    for title, _pub, material in DAY_OF_HEADLINES:
        assert scores[title]["material"] is material, title
        assert scores[title]["backend"] == "keyword" and scores[title]["relevance"] >= 0.3
    assert BL.read_lines() == []                                              # the word list costs nothing
    # a second pass scores nothing new
    assert WS.score_new(env.cfg, now=T0 + 180)["scored"] == 0
    assert [r["title"] for r in WS.material_rows("NVDA")] == [t for t, _p, m in DAY_OF_HEADLINES if m]


def test_dedupe_across_sources_scores_a_story_once(env):
    """source: invariant dedupe across sources scores a story once"""
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES[:1], T0 + 60, source="news")
    WE.append_observations([{"subject": "NVDA", "kind": "news", "key": "gd1", "publisher": "GDELT",
                             "title": "Nvidia downgraded to Neutral at Bank X on supply concerns - Reuters"}],
                           source="gdelt", runner="test", now=T0 + 90)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert rep["scored"] == 1 and rep["duplicates"] == 1
    rows = WE.read_observations("NVDA", kind="score")
    dup = next(r for r in rows if r["backend"] == "dedupe")
    assert dup["dup_of"] == "news0" and dup["material"] is False and dup["relevance"] is None
    assert WS.title_key("Nvidia downgraded to Neutral at Bank X on supply concerns - Reuters") == WS.title_key(DAY_OF_HEADLINES[0][0])


# ------------------------------------------------------------------ the evaluator path

class _Judge:
    """A registered backend: scores by the same word list, records the calls."""

    def __init__(self):
        self.calls: list = []

    def evaluate(self, state, questions, *, model="", timeout=30):
        self.calls.append((state, questions))
        answers = {}
        for h in state["headlines"]:
            rel, mat = WS.keyword_score(h["title"], state["subject"], state["label"])
            answers[f"rel{h['i']}"] = {"type": "noul", "noul": rel}
            answers[f"mat{h['i']}"] = {"type": "score", "score": mat * (len(WS.LEVELS) - 1), "confidence": 0.8}
        return {"answers": answers, "model": "jev-latest", "usage": {"prompt_tokens": 400, "completion_tokens": 20, "cost_usd": 0.0012}}


def test_a_configured_evaluator_scores_in_batches_and_its_spend_lands_in_the_ledger(env):
    """source: spec proposals/watch-engine.md E3"""
    from xlii import evaluator as ev

    judge = _Judge()
    ev.register_backend("fakejudge", judge)
    env.cfg.watch = {"evaluator": "fakejudge"}
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES, T0 + 60)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert rep["backend"] == "fakejudge" and rep["scored"] == 7 and rep["material"] == 3 and not rep["errors"]
    assert len(judge.calls) == 1
    state, questions = judge.calls[0]
    assert state["subject"] == "NVDA" and len(state["headlines"]) == 7 and len(questions) == 14
    assert questions["mat0"]["type"] == "score" and questions["mat0"]["criteria"] == WS.LEVELS
    assert questions["rel0"]["type"] == "noul" and "namesake" in questions["rel0"]["instructions"]
    rows = WE.read_observations("NVDA", kind="score")
    assert all(r["backend"] == "fakejudge" for r in rows) and sum(r["material"] for r in rows) == 3
    (line,) = BL.read_lines()
    assert (line["agent"], line["brain"], line["role"], line["in"], line["out"], line["usd"]) == (
        "watch", "evaluator:fakejudge", "judges", 400, 20, 0.0012)


def test_a_judge_that_is_down_falls_back_to_the_word_list_and_says_so(env):
    """source: spec proposals/watch-engine.md E3"""
    from xlii import evaluator as ev

    class Down:
        def evaluate(self, *a, **k):
            raise ev.EvaluatorError("evaluator has no TYPESAFE_API_KEY: key not stored")

    ev.register_backend("downjudge", Down())
    env.cfg.watch = {"evaluator": "downjudge"}
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES[:3], T0 + 60)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert rep["scored"] == 3 and rep["material"] == 3
    assert rep["errors"] == ["downjudge: EvaluatorError: evaluator has no TYPESAFE_API_KEY: key not stored"]
    assert all(r["backend"] == "keyword" for r in WE.read_observations("NVDA", kind="score"))


def test_the_daily_cap_holds_and_malformed_answers_read_as_unknown(env):
    """source: spec proposals/watch-engine.md E3"""
    from xlii import evaluator as ev

    class Odd:
        def evaluate(self, state, questions, **k):
            return {"answers": {"rel0": {"noul": "x"}}}                 # mat0 missing, rel0 malformed

    ev.register_backend("oddjudge", Odd())
    env.cfg.watch = {"evaluator": "oddjudge", "score_cap": 2}
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES[:4], T0 + 60)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert rep["scored"] == 2 and rep["capped"] is True
    rows = WE.read_observations("NVDA", kind="score")
    assert rows[0]["relevance"] == 0.5 and rows[0]["materiality"] == 0.5 and rows[0]["material"] is False
    # the next day the cap resets
    rep = WS.score_new(env.cfg, now=T0 + 86400 + 120)
    assert rep["scored"] == 2


# ------------------------------------------------------------------ the material trigger

def test_a_material_trigger_trips_once_per_material_headline(env):
    """source: invariant a material trigger trips once per material headline"""
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    tr = WT.add_trigger("NVDA", cond={"type": "material", "min": 0.67}, owner="biff", repeat=True, now=T0)
    assert WT.describe(tr) == "NVDA · material news (0.67 or more) · brief"
    headlines("NVDA", DAY_OF_HEADLINES[3:5], T0 + 60)              # noise only
    WS.score_new(env.cfg, now=T0 + 120)
    posts: list = []
    noise_only = WT.check_triggers(env.cfg, now=T0 + 130, post=lambda s, t: posts.append(t) or "a" * 32)
    assert noise_only.trips == []
    headlines("NVDA", DAY_OF_HEADLINES[:1], T0 + 200, source="late")
    WS.score_new(env.cfg, now=T0 + 220)
    (trip,) = WT.check_triggers(env.cfg, now=T0 + 230, post=lambda s, t: posts.append(t) or "a" * 32).trips
    assert trip["note"] == "material headline (0.72)"                          # the headline rides fenced, not in the head
    assert "Nvidia downgraded to Neutral" in posts[0] and trip["key"] == "material:score:late0"
    # the same score seen again trips nothing; a new material one trips once more
    assert WT.check_triggers(env.cfg, now=T0 + 240, post=lambda s, t: "a" * 32).trips == []
    headlines("NVDA", DAY_OF_HEADLINES[1:2], T0 + 300, source="later")
    WS.score_new(env.cfg, now=T0 + 320)
    assert len(WT.check_triggers(env.cfg, now=T0 + 330, post=lambda s, t: "a" * 32).trips) == 1
    assert len(WT.load_triggers()[0]["fired"]) == 2


def test_the_door_and_the_cli_take_material(env, monkeypatch, capsys):
    """source: spec proposals/watch-engine.md E3"""
    from argparse import Namespace

    from xlii.cmds import watch as C
    from xlii.tool_handlers.radar import t_trigger

    r = t_trigger(SimpleNamespace(live_seat="biff", turn_question="tell me when something real hits Nvidia", cfg=env.cfg),
                  {"op": "add", "subject": "NVDA", "material": 0.8, "repeat": True})
    assert not r.is_error and "NVDA · material news (0.8 or more) · brief" in r.content
    monkeypatch.setattr(C, "_cfg", lambda: env.cfg)
    ns = Namespace(subject="AMD", cross=None, direction="either", move=None, filing=None, material=0.7, action="brief",
                   task="", project="", task_args="", xmpp=False, repeat=False, owner="biff", kind="market", label="")
    assert C.cmd_watch_trigger_add(ns) == 0 and "AMD · material news (0.7 or more)" in " ".join(capsys.readouterr().out.split())


# ------------------------------------------------------------------ the Clef adapter

def test_clef_backend_builds_the_account_url_and_unwraps_cloudflares_envelope(monkeypatch):
    """source: live Clef's envelope, recorded 2026-10-05 (tests/data/)"""
    from xlii import evaluator as ev

    seen: dict = {}

    class _Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=30):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["payload"] = json.loads(req.data.decode("utf-8"))
        return _Resp(json.dumps({"result": {"answers": {"q": {"type": "noul", "noul": 0.91}},
                                            "usage": {"prompt_tokens": 50, "completion_tokens": 5}},
                                 "success": True, "errors": [], "messages": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct123")
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    clef = ev.get_backend("clef")
    assert isinstance(clef, ev.ClefBackend)
    out = clef.evaluate({"text": "x"}, {"q": {"type": "noul", "instructions": "i", "criteria": {"a": "b"}}})
    assert out["answers"]["q"]["noul"] == 0.91 and out["usage"]["prompt_tokens"] == 50
    assert seen["url"] == "https://api.cloudflare.com/client/v4/accounts/acct123/ai/run/@cf/cloudflare/clef"
    assert seen["auth"] == "Bearer tok" and seen["payload"]["model"] == "clef"   # the URL names it; the body repeats the short name
    # live 2026-10-05: a noul with criteria is HTTP 422 "Extra inputs are not permitted" — folded, never sent
    assert seen["payload"]["questions"]["q"] == {"type": "noul", "instructions": "i Criteria: a — b"}
    # images are Clef's own top-level field; the flash model is a name
    clef.evaluate({"text": "x", "images": ["data:image/png;base64,AAAA"]}, {"q": {"type": "noul"}}, model="clef-flash")
    assert seen["url"].endswith("/@cf/cloudflare/clef-flash") and seen["payload"]["model"] == "clef-flash"
    assert seen["payload"]["images"] == ["data:image/png;base64,AAAA"] and "images" not in seen["payload"]["state"]

    # Cloudflare's own error shape is named, not swallowed
    def bad_urlopen(req, timeout=30):
        return _Resp(json.dumps({"result": None, "success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", bad_urlopen)
    with pytest.raises(ev.EvaluatorError, match="Authentication error"):
        clef.evaluate({"text": "x"}, {"q": {"type": "noul"}})
    # no account id → the error names the slot
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID")
    with pytest.raises(ev.EvaluatorError, match="CLOUDFLARE_ACCOUNT_ID"):
        clef.evaluate({"text": "x"}, {"q": {"type": "noul"}})


def test_the_recorded_clef_envelope_reads_as_jevs(monkeypatch):
    """source: live Clef's envelope, recorded 2026-10-05 (tests/data/)
    Live 2026-10-05 (the owner's token, @cf/cloudflare/clef, 891 input
    tokens): the recorded envelope, byte for byte, through the adapter's
    unwrap and the scorer's readers — the pin the proposal asked for."""
    from pathlib import Path

    from xlii import evaluator as ev
    from xlii import watch_score as WS

    raw = (Path(__file__).parent / "data" / "clef_envelope_2026-10-05.json").read_bytes()

    class _Resp:
        def read(self):
            return raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=30: _Resp())
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct123")
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    entry = {"subject": "NVDA", "label": "Nvidia"}
    rows = [{"title": "Nvidia downgraded to Neutral by Example Research on valuation concerns"},
            {"title": "Nvidia Sea Services launches a new ferry route to the islands"}]
    out = ev.get_backend("clef").evaluate(WS._state(entry, rows), WS._questions(entry, rows))
    assert out["model"] == "clef" and set(out) == {"model", "answers", "usage"}
    a = out["answers"]
    assert a["rel0"] == {"type": "noul", "noul": 0.9606} and a["rel1"]["noul"] == 0.0798       # the namesake is not the subject
    assert a["mat0"]["type"] == "score" and a["mat0"]["score"] == 2.6514 and a["mat0"]["probabilities"]["3"] == 0.8103
    assert set(a["mat0"]) == {"type", "score", "legend", "probabilities", "confidence"}
    assert a["kind0"] == {"type": "choice", "choice": "analyst",
                          "probabilities": {"earnings": 0.006, "analyst": 0.9812, "legal": 0.0047, "other": 0.0081},
                          "confidence": 0.9506}
    assert out["usage"] == {"input_tokens": 891, "output_tokens": 0}
    # the scorer's readers on the real thing: the downgrade is material, the ferry is not
    (r0, m0), (r1, m1) = WS._verdicts(out, 2)
    assert (r0, round(m0, 4)) == (0.9606, 0.8838) and m0 >= WS.MATERIAL_AT
    assert (r1, round(m1, 4)) == (0.0798, 0.4603) and r1 < WS.RELEVANT_AT
    spend = WS._spend_lines(out, "clef", now=1_791_300_000.0)
    assert spend and spend[0]["in"] == 891 and spend[0]["out"] == 0 and spend[0]["model"] == "clef"
    assert json.loads(raw)["success"] is True


# ------------------------------------------------------------------ the review of the pin (2026-10-05)

def test_clef_questions_fold_every_criteria_shape_and_never_mutate_the_caller():
    """source: invariant clef questions fold every criteria shape and never mutate the caller"""
    from xlii.evaluator import clef_questions

    qs = {"s": {"type": "noul", "instructions": "i", "criteria": "be strict"},
          "d": {"type": "noul", "instructions": "i", "criteria": {"a": {"deep": 1}, "b": "plain", "c": ""}},
          "l": {"type": "noul", "instructions": "i", "criteria": ["x", {"y": 2}]},
          "e": {"type": "noul", "instructions": "i", "criteria": {}},
          "k": {"type": "choice", "instructions": "i", "criteria": {"a": "b"}},
          "m": {"type": "score", "instructions": "i", "criteria": ["lo", "hi"]}}
    before = json.dumps(qs, sort_keys=True)
    out = clef_questions(qs)
    assert out["s"] == {"type": "noul", "instructions": "i Criteria: be strict"}         # a string is kept, not dropped
    assert out["d"]["instructions"] == 'i Criteria: a — {"deep": 1}; b — plain; c'       # JSON, never a Python repr
    assert out["l"]["instructions"] == 'i Criteria: x; {"y": 2}'
    assert out["e"] == {"type": "noul", "instructions": "i"}
    assert all("criteria" not in out[k] for k in ("s", "d", "l", "e"))
    assert out["k"] is qs["k"] and out["m"] is qs["m"]                                   # choice and score untouched
    assert json.dumps(qs, sort_keys=True) == before


def test_clef_images_lift_every_shape_and_refuse_more_than_four(monkeypatch):
    """source: shape"""
    from xlii import evaluator as ev

    sent: list = []

    class _Resp:
        def read(self):
            return json.dumps({"result": {"answers": {"q": {"type": "noul", "noul": 0.5}}}, "success": True}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=30: sent.append(json.loads(req.data)) or _Resp())
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    clef = ev.ClefBackend()
    q = {"q": {"type": "noul", "instructions": "i"}}
    clef.evaluate({"t": "x", "images": ("a", "b")}, q)                                   # a tuple lifts
    assert sent[-1]["images"] == ["a", "b"] and "images" not in sent[-1]["state"]
    clef.evaluate({"t": "x", "images": "data:image/png;base64,AAAA"}, q)                 # a bare string lifts
    assert sent[-1]["images"] == ["data:image/png;base64,AAAA"]
    clef.evaluate({"t": "x", "images": []}, q)                                          # empty: stripped, no field
    assert "images" not in sent[-1] and sent[-1]["state"] == {"t": "x"}
    clef.evaluate("plain text", q)                                                      # a non-dict state is left alone
    assert sent[-1]["state"] == "plain text" and "images" not in sent[-1]
    n = len(sent)
    with pytest.raises(ev.EvaluatorError, match="5 images exceeds Clef's per-call cap of 4"):
        clef.evaluate({"t": "x", "images": ["1", "2", "3", "4", "5"]}, q)
    assert len(sent) == n                                                               # nothing was sent
    # the question-count law holds in the backend and at the seam
    many = {f"q{i}": {"type": "noul", "instructions": "i"} for i in range(65)}
    with pytest.raises(ev.EvaluatorError, match="65 questions exceeds the per-call cap of 64"):
        clef.evaluate({"t": "x"}, many)
    ev.register_backend("clefx", clef)
    with pytest.raises(ev.EvaluatorError, match="exceeds the per-call cap"):
        ev.evaluate({"t": "x"}, many, backend="clefx")
    assert len(sent) == n
    assert WS.BATCH * 2 <= ev.MAX_RANK_ITEMS                                            # the scorer's batches fit


def test_clef_errors_as_strings_are_still_an_evaluator_error(monkeypatch):
    """source: spec proposals/watch-engine.md E3"""
    from xlii import evaluator as ev

    class _Resp:
        def read(self):
            return json.dumps({"success": False, "errors": ["boom", {"message": "and this"}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=30: _Resp())
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    with pytest.raises(ev.EvaluatorError, match="clef error: boom; and this"):
        ev.ClefBackend().evaluate({"t": "x"}, {"q": {"type": "noul"}})


def test_score_cap_zero_means_no_judge_calls_and_a_second_runner_skips(env, monkeypatch):
    """source: spec proposals/watch-engine.md E3"""
    import fcntl
    import os

    from xlii import evaluator as ev

    calls: list = []

    class Judge:
        def evaluate(self, state, questions, **k):
            calls.append(1)
            return {"answers": {}}

    ev.register_backend("paidjudge", Judge())
    env.cfg.watch = {"evaluator": "paidjudge", "score_cap": 0}
    WE.add_subject("NVDA", label="Nvidia", now=T0)
    headlines("NVDA", DAY_OF_HEADLINES, T0 + 60)
    rep = WS.score_new(env.cfg, now=T0 + 120)
    assert calls == [] and rep["scored"] == len(DAY_OF_HEADLINES) and rep["capped"] is True and rep["backend"] == "keyword"
    assert all(r["backend"] == "keyword" for r in WE.read_observations("NVDA", kind="score"))
    # a runner mid-pass holds scores/.lock: the other one skips, judges nothing, writes nothing
    env.cfg.watch = {"evaluator": "paidjudge", "score_cap": 50}
    headlines("NVDA", DAY_OF_HEADLINES[:2], T0 + 200, source="wire")
    fd = os.open(WS.scores_dir(None) / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        rep = WS.score_new(env.cfg, now=T0 + 260)
        assert rep["skipped"] is True and rep["scored"] == 0 and calls == []
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    rep = WS.score_new(env.cfg, now=T0 + 320)
    assert rep["skipped"] is False and calls == [1] and rep["scored"] == 2
    # a stamp that cannot be written is reported, never silent
    monkeypatch.setattr(WS, "_save_stamp", lambda stamp, base: False)
    headlines("NVDA", DAY_OF_HEADLINES[2:3], T0 + 400, source="late")
    rep = WS.score_new(env.cfg, now=T0 + 460)
    assert any("stamp.json not written" in e for e in rep["errors"])
