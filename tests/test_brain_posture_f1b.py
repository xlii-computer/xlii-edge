"""Brain posture F1b (proposals/one-provider.md; the owner's yes of
2026-12-14 on speak-easy #32 to `posture`'s order of 15:02 CST): the doors,
a running process and a new designation, the consult judge by row, and the
judges moving."""

from __future__ import annotations

import pytest

from tests.test_brain_posture import _cfg_with_every_kind, _designate
from xlii import brain_posture as bp


@pytest.fixture()
def posture_file(tmp_path, monkeypatch):
    path = tmp_path / "brain_posture"
    monkeypatch.setattr(bp, "_posture_path", lambda: path)
    return path


def _refusing(posture_file):
    """Paranoid with nothing designated: every pick refuses."""
    posture_file.write_text("paranoid\n", encoding="utf-8")
    return _cfg_with_every_kind()


# --------------------------------------------------------------------------- #
# 1. the doors: a refusal is one line, never a traceback
# --------------------------------------------------------------------------- #

def test_the_session_boot_says_a_refusal_as_the_error_every_door_catches(posture_file):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("five doors turn a refusal into a crash") — boot_session_pool raises the posture's refusal as ForeignHomeBootError, the class the doors catch, with its sentence whole"""
    from xlii.chat_backend import ForeignHomeBootError, PostureRefusal
    from xlii.session_boot import boot_session_pool

    with pytest.raises(ForeignHomeBootError, match="xlii brain designate paranoid") as got:
        boot_session_pool(_refusing(posture_file))
    assert isinstance(got.value.__cause__, PostureRefusal)


def test_the_boot_says_a_foreign_home_with_no_key_the_same_way(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("the tree before F1 does the same for a home whose key is unset") — the older crash of the same class is mended by the same line"""
    from xlii.chat_backend import ForeignHomeBootError
    from xlii.session_boot import boot_session_pool

    monkeypatch.delenv("KIMI_TEST_KEY", raising=False)
    with pytest.raises(ForeignHomeBootError):
        boot_session_pool(_cfg_with_every_kind(home="anthropic_native"))


def test_the_headless_turn_sends_an_error_event_for_a_refusal(posture_file):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("ran the WS door's turn: it raises, with no error event for the client") — the turn booting its own pool, and the turn handed a pool, both send error then turn_done and return 1"""
    from types import SimpleNamespace

    from xlii.agent_dispatch import run_headless_turn

    cfg = _refusing(posture_file)
    for pool in (None, SimpleNamespace()):
        events = []
        code = run_headless_turn(project=None, session_id="s", prompt="hi", sink=events.append,
                                 pool=pool, cfg=cfg)
        assert code == 1
        assert [e["type"] for e in events] == ["error", "turn_done"]
        assert "xlii brain designate paranoid" in events[0]["message"]


def test_a_worker_on_the_home_brain_says_what_refused_it(posture_file, monkeypatch):
    """source: live review 2026-12-14 19:40 CST, a scratch house with the network refused: a worker dispatched with no gig= while the home brain could not be resolved raised UnboundLocalError, because GigError was imported only where gig= is given — the tool answers with the refusal's sentence, for a refusing posture and for a home whose key is gone"""
    from types import SimpleNamespace

    from xlii.agent_dispatch import _ToolDispatchMixin

    def dispatched(cfg):
        me = SimpleNamespace(cfg=cfg, session=SimpleNamespace(lab_project=None, hire="none", seat_room=""),
                             lab_project=None, clients=object(), pool=None)
        return _ToolDispatchMixin._run_worker(me, {"task": "look at the folder"})[0]

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _cfg_with_every_kind(home="openai_compat")
    cfg.home["workers"] = "home"                       # the workers ride the home brain
    posture_file.write_text("paranoid\n", encoding="utf-8")      # nothing designated: every pick refuses
    said = dispatched(cfg)
    assert said.startswith("dispatch_subagent: ") and "xlii brain designate paranoid" in said
    posture_file.write_text("multi\n", encoding="utf-8")
    monkeypatch.delenv("KIMI_TEST_KEY")                # the older crash of the same class: the home's key is gone
    said = dispatched(cfg)
    assert said.startswith("dispatch_subagent: ") and "KIMI_TEST_KEY" in said


def test_xlii_ask_says_a_refusal_in_one_line(posture_file, monkeypatch, capsys):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("ran the real xlii ask hi under a refusing posture: an uncaught PostureRefusal and 25 lines of traceback") — xlii ask exits 1 with the refusal's sentence on stderr"""
    from xlii import config as C
    from xlii.cli import build_parser

    cfg = _refusing(posture_file)
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(C.ProjectConfig, "load", classmethod(lambda cls, root: object()))
    args = build_parser().parse_args(["ask", "hi"])
    assert args.func(args) == 1
    err = capsys.readouterr().err
    assert "xlii brain designate paranoid" in err and "Traceback" not in err


# --------------------------------------------------------------------------- #
# 2. a running process and a new designation, and the rest of that group
# --------------------------------------------------------------------------- #

def _on_disk(monkeypatch, disk):
    from xlii import config as C

    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, *a, **k: disk))


def test_a_process_that_loaded_its_config_before_the_designation_follows_it(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("a process whose config was loaded before the provider was designated refuses ... and says nothing is designated, though something is") — the pick reads the designation and its provider row from config.json and moves; the copy holds them after"""
    from xlii import config as C
    from xlii.chat_backend import resolve_gig_backend

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    running = C.GlobalConfig()                              # booted with no gig rows and no designation
    disk = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    _on_disk(monkeypatch, disk)
    posture_file.write_text("one\n", encoding="utf-8")
    disk.gigwork["providers"]["openai_compat"]["base_url"] = "https://api.moonshot.test/v1"
    backend = resolve_gig_backend(running, "anthropic_native")
    assert backend.label == "openai_compat" and backend.posture_forced["moved"] is True
    assert bp.designation(running, bp.ONE).provider == "openai_compat"
    assert "openai_compat" in running.gigwork["providers"]


def test_a_copy_that_can_use_its_designation_is_never_re_read(posture_file, monkeypatch):
    """source: invariant only the posture file is read on every pick: a process whose own config holds a usable designation does not read config.json"""
    from xlii.chat_backend import resolve_gig_backend

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    reads = []

    def counted(*a, **k):
        # counted, not raised: current() takes any error from the load as "leave the copy as
        # it is", so an AssertionError raised here was swallowed and the test could not fail
        reads.append("config.json")
        return _designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native")

    from xlii import config as C

    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(counted))
    posture_file.write_text("one\n", encoding="utf-8")
    assert resolve_gig_backend(cfg, "anthropic_native").label == "openai_compat"
    assert bp.forced_home_name(cfg) == "openai_compat" and bp.moves(cfg, "gig:anthropic_native")
    assert reads == []


def test_nothing_designated_anywhere_still_refuses(posture_file, monkeypatch):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 1: fail closed) — the fresh read finds nothing either: the refusal stands, and says how to designate"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    _on_disk(monkeypatch, _cfg_with_every_kind())
    posture_file.write_text("one\n", encoding="utf-8")
    with pytest.raises(PostureRefusal, match="xlii brain designate one"):
        resolve_gig_backend(_cfg_with_every_kind(), "anthropic_native")


@pytest.mark.parametrize("lost", ["row", "key"])
def test_a_designated_provider_lost_since_refuses_naming_the_posture(posture_file, monkeypatch, lost):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("the designated provider's row removed, or its key lost ... sentences that do not name the posture") — the flip stands; each pick refuses with a sentence naming the posture, the provider and the fix"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    if lost == "row":
        del cfg.gigwork["providers"]["openai_compat"]
        _on_disk(monkeypatch, cfg)
    else:
        monkeypatch.delenv("KIMI_TEST_KEY", raising=False)
    posture_file.write_text("one\n", encoding="utf-8")
    with pytest.raises(PostureRefusal, match=r"brain posture is one, designated to openai_compat, .*cannot be used"):
        resolve_gig_backend(cfg, "anthropic_native")


@pytest.mark.parametrize("gone", ["row", "key"])
def test_a_lost_designated_provider_names_the_posture_when_it_is_the_brain_asked_for_too(posture_file, monkeypatch, gone):
    """source: live review 2026-12-14 19:50 CST, the real `xlii ask hi` in a scratch house on one-brain whose designated provider had lost its row, then its key: one line, but the plain "unknown gig provider" and "no key" sentences, with no posture in them — a pick that stands (the home's own under a forced house, a seat naming the designated provider) refuses as a moved pick does; under multi-brain the provider's own sentence is unchanged"""
    from xlii.chat_backend import GigError, PostureRefusal, resolve_gig_backend, resolve_home_backend

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    if gone == "row":
        del cfg.gigwork["providers"]["openai_compat"]
        _on_disk(monkeypatch, cfg)
    else:
        monkeypatch.delenv("KIMI_TEST_KEY")
    posture_file.write_text("one\n", encoding="utf-8")
    for pick in (lambda: resolve_gig_backend(cfg, "openai_compat"), lambda: resolve_home_backend(cfg)):
        with pytest.raises(PostureRefusal, match=r"brain posture is one, designated to openai_compat, .*cannot be used"):
            pick()
    posture_file.write_text("multi\n", encoding="utf-8")
    with pytest.raises(GigError) as plain:
        resolve_gig_backend(cfg, "openai_compat")
    assert not isinstance(plain.value, PostureRefusal) and "brain posture" not in str(plain.value)


def test_designate_leaves_a_line_in_the_house_audit(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("designate leaves no audit line") — xlii brain designate writes one audit line naming the position, the provider, the pin and strictness"""
    from xlii import config as C
    from xlii.cli import build_parser
    from xlii.cmds import brain as brain_cli

    cfg = _cfg_with_every_kind()
    cfg.save = lambda: None
    lines = []
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: lines.append(decision))
    monkeypatch.setattr(brain_cli, "_test_once", lambda cfg, provider: "tested")
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    args = build_parser().parse_args(["brain", "designate", "one", "openai_compat", "--model", "m1"])
    assert args.func(args) == 0
    assert lines == ["brain posture designate one openai_compat model m1 strict"]


def test_a_rebind_in_a_seats_room_gives_the_room_its_seats_brain_again(monkeypatch):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("a rebind inside a seat's room puts the home's brain in the room") — after the rebind the room's seat is picked again; outside a room nothing changes"""
    from types import SimpleNamespace

    from xlii.repl_cmds import switch

    seat_brain = object()
    monkeypatch.setattr("xlii.roster.seat_brain_backend", lambda name, cfg, **k: seat_brain)
    home_brain = object()
    agent = SimpleNamespace(chat_backend=home_brain, model_override=None)
    state = SimpleNamespace(persona=SimpleNamespace(name="scribe"), cfg=None, _home_chat_backend=home_brain)
    switch.reseat_after_rebind(state, agent)
    assert agent.chat_backend is seat_brain
    agent.chat_backend = home_brain
    switch.reseat_after_rebind(SimpleNamespace(persona=None), agent)
    assert agent.chat_backend is home_brain


@pytest.mark.parametrize("line", ["/brain one", "/brain multi", "/home anthropic_native --yes"])
def test_brain_and_home_typed_in_a_seats_room_leave_the_room_on_its_seats_brain(posture_file, monkeypatch, line):
    """source: live review 2026-12-14 19:35 CST, the real /brain and /home handlers in a scratch house, typed in a gig seat's room: on dev each left the room on the home's brain, on this branch the room keeps its seat's brain — the handlers themselves are run, rebind and all (the test above calls the reseat alone, and passed with both handlers' calls to it taken out); outside a room the session gets its own brain"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.repl_cmds import file_tab

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    seat_brain = object()
    monkeypatch.setattr("xlii.roster.seat_brain_backend", lambda name, cfg, **k: seat_brain)
    console = SimpleNamespace(print=lambda *a, **k: None)
    typed = brain_cmd.h_brain if line.startswith("/brain") else file_tab._cmd_home
    for persona in (SimpleNamespace(name="scribe"), None):          # in a seat's room, then outside any room
        cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
        cfg.keys = [{"api_key": "xai-test-key", "management_api_key": "mgmt-test-key", "label": "primary"}]
        monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, cfg=cfg: cfg))
        monkeypatch.setattr(cfg, "save", lambda: None, raising=False)
        posture_file.write_text("one\n" if line == "/brain multi" else "multi\n", encoding="utf-8")
        before = object()                               # the brain the session had before the line was typed
        agent = SimpleNamespace(cfg=cfg, pool=None, chat_backend=before, model_override=None)
        state = SimpleNamespace(agent=agent, pool=None, cfg=cfg, persona=persona)
        typed(line, {"console": console, "state": state})
        if persona is not None:
            assert agent.chat_backend is seat_brain
        else:
            assert agent.chat_backend is not seat_brain and agent.chat_backend is not before


def test_a_designated_xai_pin_is_the_model_of_every_role(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md decision 3 (a pin holds every rung) + speak-easy #32 review 2026-12-14 ("a designated xAI with a pinned model: posture's own gap, confirmed") — the agent's and the workers' roles answer the pin while forced, and their own models under multi-brain"""
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "xai", model="grok-pinned")
    before = {r: cfg.get_model_for_role(r) for r in ("chat", "orchestrator", "worker")}
    assert "grok-pinned" not in before.values()
    posture_file.write_text("one\n", encoding="utf-8")
    assert {cfg.get_model_for_role(r) for r in ("chat", "orchestrator", "worker")} == {"grok-pinned"}
    assert cfg.get_model_for_worker_role("general") == "grok-pinned"
    _designate(cfg, bp.ONE, "openai_compat", model="m")       # pinned elsewhere: xAI's roles are not
    assert cfg.get_model_for_role("chat") == before["chat"]


# --------------------------------------------------------------------------- #
# 3. the consult judge: the row decides, never the vendor's name
# --------------------------------------------------------------------------- #

def test_a_judge_named_like_the_designated_row_goes_to_the_row_not_the_vendor(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("paranoid designated to a gigwork row named anthropic that lives at a local address; a judge whose own profile says provider: anthropic went to Anthropic's public host with its own key") — the vendor judge answers on the designated row, its key is never looked up, and it says it was not independent; a gig judge naming the row stays on the row unmarked"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii import secondary_ai
    from xlii.chat_backend import OpenAICompatBackend

    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {"anthropic": {
        "kind": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "model": "llama-local",
        "key_optional": True, "api_key_env": "LOCAL_NO_KEY"}}}
    _designate(cfg, bp.PARANOID, "anthropic")
    posture_file.write_text("paranoid\n", encoding="utf-8")
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(secondary_ai.GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(secondary_ai, "resolve_gig_key",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("the judge's own key was looked up")),
                        raising=False)
    sent = []

    def create(self, **kw):
        sent.append((self.base_url, kw["model"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="verdict"))],
                               usage=SimpleNamespace(prompt_tokens=3, completion_tokens=1))

    monkeypatch.setattr(OpenAICompatBackend, "create", create)
    out = secondary_ai.query_with_profile(None, "is it so?", profile={
        "provider": "anthropic", "model": "claude-x", "api_key_env": "ANTHROPIC_JUDGE_KEY"})
    assert sent == [("http://127.0.0.1:11434/v1", "llama-local")]
    assert "not an independent judge" in out.provider
    import urllib.error

    urls = []

    def urlopen(req, *a, **k):
        urls.append(getattr(req, "full_url", req))
        raise urllib.error.URLError("refused in the test")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(RuntimeError):       # the row's own path, unmoved: it reached the row
        secondary_ai.query_with_profile(None, "is it so?", profile={"gig": "anthropic"})
    assert urls and all(u.startswith("http://127.0.0.1:11434/v1") for u in urls)


# --------------------------------------------------------------------------- #
# 4. the judges move (proposals/one-provider.md decision 5, phase F1b)
# --------------------------------------------------------------------------- #

_QS = {"route": {"type": "choice", "instructions": "who?", "criteria": {"mojo": "Mojo", "scribe": "the scribe"}},
       "hot": {"type": "noul", "instructions": "is it hot?"}}


def _judging(monkeypatch, reply):
    """The designated row answers *reply*; every vendor judge refuses to be asked."""
    from types import SimpleNamespace

    from xlii import evaluator as E
    from xlii.chat_backend import OpenAICompatBackend

    asked = []

    def create(self, **kw):
        asked.append((self.label, kw["messages"][0]["content"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
                               usage=SimpleNamespace(prompt_tokens=40, completion_tokens=9))

    monkeypatch.setattr(OpenAICompatBackend, "create", create)
    for vendor in set(map(type, E._BACKENDS.values())):
        monkeypatch.setattr(vendor, "evaluate",
                            lambda self, *a, **k: (_ for _ in ()).throw(AssertionError("a vendor judge was asked")))
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    return asked


@pytest.mark.parametrize("position", [bp.ONE, bp.PARANOID])
@pytest.mark.parametrize("vendor", ["typesafe", "clef", "gemini"])
def test_every_vendor_judge_answers_on_the_designated_provider(posture_file, monkeypatch, position, vendor):
    """source: spec proposals/one-provider.md decision 5 ("Moves: ... the evaluator") + speak-easy #32 review 2026-12-14 15:00 CST ("ran evaluator.evaluate with the network refused: it tried Jev's host in every posture") — under one-brain and paranoid each vendor's question set goes to the designated provider, read into Jev's shapes, every verdict 'stated', and the blob says who answered"""
    from xlii import evaluator as E

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), position, "openai_compat")
    posture_file.write_text(position + "\n", encoding="utf-8")
    asked = _judging(monkeypatch, '```json\n{"route": {"answer": "scribe", "probabilities": [0.2, 0.8]},'
                                  ' "hot": {"answer": "yes", "probabilities": [0.9, 0.1]}}\n```')
    blob = E.evaluate({"ask": "file it"}, _QS, backend=vendor, cfg=cfg)
    assert [a for a, _ in asked] == ["openai_compat"] and "file it" in asked[0][1]
    assert blob["answers"]["route"]["choice"] == "scribe" and blob["answers"]["hot"] == {"type": "noul", "noul": 0.9}
    assert blob["calibration"] == {"route": "stated", "hot": "stated"}
    assert blob["judge"] == {"asked": f"evaluator:{vendor}", "provider": "openai_compat", "posture": position}
    assert blob["usage"] == {"input_tokens": 40, "output_tokens": 9}


def test_under_multi_brain_the_vendor_judge_is_asked_as_configured(posture_file, monkeypatch):
    """source: invariant multi-brain is the tree before the posture: the evaluator's named vendor is the judge"""
    from xlii import evaluator as E

    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    assert E.get_backend("gemini", cfg=cfg) is E._BACKENDS["gemini"]
    assert E.get_backend("", cfg=cfg) is E._BACKENDS[E.DEFAULT_BACKEND]


def test_the_posture_judge_refuses_pictures_unanswerable_replies_and_an_undesignated_house(posture_file, monkeypatch):
    """source: invariant the posture judge never makes up a verdict: a state with images, a reply that is not the JSON asked for, and a forced house with nothing designated are each an EvaluatorError, and no vendor is asked"""
    from xlii import evaluator as E

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    posture_file.write_text("one\n", encoding="utf-8")
    _judging(monkeypatch, "I think the scribe should take it.")
    with pytest.raises(E.EvaluatorError, match="images"):
        E.evaluate({"images": ["x.png"]}, _QS, backend="clef", cfg=cfg)
    with pytest.raises(E.EvaluatorError, match="non-JSON"):
        E.evaluate({"ask": "x"}, _QS, cfg=cfg)
    posture_file.write_text("paranoid\n", encoding="utf-8")
    _on_disk(monkeypatch, cfg)
    with pytest.raises(E.EvaluatorError, match="xlii brain designate paranoid"):
        E.evaluate({"ask": "x"}, _QS, cfg=cfg)


@pytest.mark.parametrize("position", ["multi", bp.ONE, bp.PARANOID])
def test_onboarding_sees_the_evaluator_keys_in_every_posture(posture_file, monkeypatch, position):
    """source: live review 2026-12-14 19:20 CST, a scratch house with the three vendors' keys set: onboarding's look read every evaluator key as missing under one-brain and paranoid (all three present on dev), because get_backend hands back the posture's judge, which has no key of its own — the look asks the vendor's own backend in every posture, so a key already stored is not asked for again"""
    from xlii import onboard_interview as OI

    for env in ("TYPESAFE_API_KEY", "GEMINI_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        monkeypatch.setenv(env, "test-key")
    posture_file.write_text(position + "\n", encoding="utf-8")
    assert OI._evaluator_keys() == {"typesafe": True, "clef": True, "gemini": True}
    monkeypatch.delenv("GEMINI_API_KEY")                # and a key that is not there still reads as missing
    assert OI._evaluator_keys() == {"typesafe": True, "clef": True, "gemini": False}


def test_the_routing_check_runs_local_under_paranoid_and_moves_under_one_brain(posture_file, monkeypatch):
    """source: spec speak-easy #32 posture 2026-12-14 15:02 CST (the owner's yes of 16:38 CST to that order) — under paranoid a vendor routing judge is the map's own overlap score and nothing is sent; under one-brain it asks the designated provider, and the ledger names who answered"""
    from types import SimpleNamespace

    from xlii import routing_check as R

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"), bp.PARANOID, "openai_compat")
    local = R.Pick(seat="scribe", confidence=0.7, by=R.LOCAL)
    monkeypatch.setattr(R, "local_pick", lambda ask, m: local)
    asked = _judging(monkeypatch, '{"route": {"answer": "mojo", "probabilities": [0.9, 0.1]}}')
    ledger = []
    monkeypatch.setattr("xlii.brain_ledger.append_lines", lambda rows: ledger.extend(rows))
    m = SimpleNamespace(seats=[SimpleNamespace(name="scribe", what="the scribe")])
    monkeypatch.setattr("xlii.house_map.compact", lambda m: {"seats": ["scribe"]})
    posture_file.write_text("paranoid\n", encoding="utf-8")
    assert R.check("file it", m, "typesafe", cfg) is local and asked == []
    posture_file.write_text("one\n", encoding="utf-8")
    pick = R.check("file it", m, "typesafe", cfg)
    assert pick.seat == "mojo" and [a for a, _ in asked] == ["openai_compat"]
    assert ledger and ledger[0]["brain"] == "evaluator:typesafe→openai_compat"


def test_the_watch_scores_by_keyword_under_paranoid_and_keeps_its_judge_otherwise(posture_file):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, answer 5: paranoid skips background work to other providers) — the watch's evaluator pass runs the keyword fallback under paranoid; under one-brain its named judge stands (and moves in evaluator.get_backend)"""
    from types import SimpleNamespace

    from xlii.watch_score import evaluator_name

    cfg = SimpleNamespace(watch={"evaluator": "Jev"})
    assert evaluator_name(cfg) == "jev"
    posture_file.write_text("one\n", encoding="utf-8")
    assert evaluator_name(cfg) == "jev"
    posture_file.write_text("paranoid\n", encoding="utf-8")
    assert evaluator_name(cfg) == ""
