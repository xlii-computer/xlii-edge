"""Jams (gigwork Phase B / G3): stock presets, gig-slot binding, fan-out,
merge policies, and the /jam command. All offline — brains are faked at the
chat seam (home via fake clients, gigs via a patched resolve_gig_backend)."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from xlii.chat_backend import GigError
from xlii.config import GlobalConfig
from xlii.jam import (
    MAX_MEMBERS,
    jam_specs,
    resolve_jam,
    run_jam,
)
from tests.helpers import make_agent, make_msg


def _resp(msg):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0),
    )


def _scripted_clients(*texts):
    """Home chat that replays one response per create() call (thread-safe enough
    for these tests: each worker makes exactly one call)."""
    replies = [_resp(make_msg(t, None)) for t in texts]
    it = iter(replies)
    completions = SimpleNamespace(create=lambda **kw: next(it))
    return SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
        label="primary",
    )


class _FakeGigBackend:
    def __init__(self, text, *, label="kimi"):
        self._text = text
        self.label = label
        self.model = "fake-gig-model"
        self.capabilities = frozenset({"chat", "tools", "memory"})

    def allows_tool(self, name):
        from xlii.chat_backend import ChatBackend
        return ChatBackend.allows_tool(self, name)

    def create(self, **kwargs):
        return _resp(make_msg(self._text, None))


def _cfg(providers=("kimi",), allow=None, jams=None):
    cfg = GlobalConfig()
    cfg.gigwork = {
        "providers": {
            p: {"kind": "openai_compat", "base_url": "https://x.test/v1",
                "api_key_env": f"{p.upper()}_TEST_KEY", "model": f"{p}-model"}
            for p in providers
        },
        "defaults": {"allow": list(allow or [])},
    }
    if jams is not None:
        cfg.gigwork["jams"] = jams
    cfg.max_worker_iterations = 2
    return cfg


# --------------------------------------------------------------------------- #
#  Specs + resolution
# --------------------------------------------------------------------------- #


def test_stock_jams_are_valid_specs():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    specs = jam_specs(_cfg())
    assert {"second-opinion", "debate", "scout"} <= set(specs)
    so = specs["second-opinion"]
    assert [m.backend for m in so.members] == ["home", "gig"]
    assert so.merge == "synth_conflicts"
    assert specs["scout"].merge == "concat_digest"


def test_gig_slot_binds_allowlist_first_then_sole_provider():
    """source: shape"""
    spec = resolve_jam(_cfg(providers=("kimi", "deepseek"), allow=["deepseek"]),
                          "second-opinion")
    assert spec.members[1].backend == "deepseek"    # allowlist order wins
    spec = resolve_jam(_cfg(providers=("kimi",)), "second-opinion")
    assert spec.members[1].backend == "kimi"        # sole provider binds


def test_gig_slot_without_providers_is_the_fix():
    """source: shape"""
    with pytest.raises(GigError, match="/gigwork add"):
        resolve_jam(_cfg(providers=()), "second-opinion")


def test_unknown_jam_and_unknown_member_backend():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    with pytest.raises(GigError, match="unknown jam 'nope'"):
        resolve_jam(_cfg(), "nope")
    cfg = _cfg(jams={"mine": {"members": [{"backend": "notconfigured"}],
                                 "merge": "concat_digest"}})
    with pytest.raises(GigError, match="not a .*configured gig provider"):
        resolve_jam(cfg, "mine")


def test_config_jam_overrides_and_validates():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    cfg = _cfg(jams={
        "second-opinion": {"members": [{"backend": "kimi", "kit": "explore"}] * 2,
                           "merge": "concat_digest", "max_parallel": 2},
    })
    spec = resolve_jam(cfg, "second-opinion")
    assert spec.merge == "concat_digest"            # config wins over stock

    bad = _cfg(jams={"m": {"members": [{"backend": "kimi", "kit": "pilot"}]}})
    with pytest.raises(GigError, match="kit 'pilot'"):
        jam_specs(bad)
    bad = _cfg(jams={"m": {"members": [{"backend": "kimi"}], "merge": "vote"}})
    with pytest.raises(GigError, match="merge 'vote'"):
        jam_specs(bad)
    bad = _cfg(jams={"m": {"members": [{"backend": "kimi"}] * (MAX_MEMBERS + 1)}})
    with pytest.raises(GigError, match="exceeds the"):
        jam_specs(bad)


# --------------------------------------------------------------------------- #
#  Engine — fan-out + merge
# --------------------------------------------------------------------------- #


def _patch_gig(monkeypatch, text="gig answer"):
    monkeypatch.setattr(
        "xlii.jam.resolve_gig_backend",
        lambda cfg, name: _FakeGigBackend(text, label=name),
    )


def test_second_opinion_runs_both_and_synthesizes(tmp_path, monkeypatch):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    agent = make_agent(tmp_path)
    cfg = _cfg()
    _patch_gig(monkeypatch, "the race is in the sweep loop")
    # Home clients answer the worker pass AND the synth call, in order.
    clients = _scripted_clients(
        "the race is in the drain",                       # home member pass
        "## Agreements\nboth see a race\n## Conflicts\nlocation differs\n## Verdict\ncheck both",
    )
    result = run_jam(
        "second-opinion", "where is the race?",
        cfg=cfg, project=agent.project, clients=clients,
    )
    assert result.ok_count == 2
    assert [r.member.label for r in result.results] == ["home(explore)", "kimi(explore)"]
    assert [r.brain for r in result.results] == ["xai", "kimi"]
    assert "## Agreements" in result.merged and "## Conflicts" in result.merged
    assert result.synth_model                              # synth actually ran


def test_synth_prompt_carries_both_answers(tmp_path, monkeypatch):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    agent = make_agent(tmp_path)
    cfg = _cfg()
    _patch_gig(monkeypatch, "GIG-ANSWER-TOKEN")
    seen = {}

    home_replies = iter([_resp(make_msg("HOME-ANSWER-TOKEN", None))])

    def create(**kw):
        if any("HOME-ANSWER-TOKEN" in str(m.get("content", ""))
               for m in kw.get("messages", [])):
            seen["synth_prompt"] = kw["messages"][0]["content"]
            return _resp(make_msg("synth", None))
        return next(home_replies)

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
        label="primary",
    )
    run_jam("second-opinion", "q?", cfg=cfg, project=agent.project, clients=clients)
    assert "HOME-ANSWER-TOKEN" in seen["synth_prompt"]
    assert "GIG-ANSWER-TOKEN" in seen["synth_prompt"]
    assert "do not add new claims" in seen["synth_prompt"]


def test_scout_concat_digest_makes_no_synth_call(tmp_path, monkeypatch):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    agent = make_agent(tmp_path)
    cfg = _cfg()
    _patch_gig(monkeypatch, "scout report")
    calls = []
    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kw: calls.append(1)))),
        label="primary",
    )
    result = run_jam("scout", "sweep the area", cfg=cfg,
                        project=agent.project, clients=clients)
    assert calls == []                                    # no home chat at all
    assert result.ok_count == 2
    assert "Answer 1 — kimi(explore)" in result.merged
    assert "Answer 2 — kimi(explore)" in result.merged
    assert result.synth_model == ""


def test_an_unreachable_gig_fails_the_jam_by_name_before_any_pass(tmp_path, monkeypatch):
    """source: owner 2026-11-20 "yes build it, hard fail" (jam-brains J0: a member that cannot be reached fails the jam by name, never a jam run with fewer brains than it names)"""
    agent = make_agent(tmp_path)
    cfg = _cfg()

    def boom(cfg_, name):
        raise GigError(f"gig provider {name!r}: no key — store KIMI_TEST_KEY")

    monkeypatch.setattr("xlii.jam.resolve_gig_backend", boom)
    calls = []
    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kw: calls.append(kw)))),
        label="primary",
    )
    with pytest.raises(GigError) as e:
        run_jam("second-opinion", "q?", cfg=cfg, project=agent.project, clients=clients)
    assert "cannot run" in str(e.value) and "kimi(explore)" in str(e.value)
    assert "no key" in str(e.value)
    assert calls == []                      # the home pass was never paid for


def test_a_member_failing_mid_run_survives_and_is_visible(tmp_path, monkeypatch):
    """source: invariant partial failure survives and is visible"""
    agent = make_agent(tmp_path)
    cfg = _cfg()

    class _Down(_FakeGigBackend):
        def create(self, **kwargs):
            raise RuntimeError("endpoint 503")

    monkeypatch.setattr("xlii.jam.resolve_gig_backend", lambda cfg_, name: _Down("x", label=name))
    clients = _scripted_clients(
        "home still answers",
        "## Agreements\n(one member failed)\n## Conflicts\nnone\n## Verdict\nhome only",
    )
    result = run_jam("second-opinion", "q?", cfg=cfg,
                        project=agent.project, clients=clients)
    assert result.ok_count == 1
    failed = [r for r in result.results if not r.ok]
    assert len(failed) == 1 and "503" in failed[0].error


def test_all_members_failing_raises(tmp_path, monkeypatch):
    """source: shape"""
    agent = make_agent(tmp_path)
    cfg = _cfg()

    class _Down(_FakeGigBackend):
        def create(self, **kwargs):
            raise RuntimeError("endpoint down")

    monkeypatch.setattr("xlii.jam.resolve_gig_backend", lambda cfg_, name: _Down("x", label=name))
    with pytest.raises(GigError, match="every member failed"):
        run_jam("scout", "q?", cfg=cfg, project=agent.project,
                   clients=_scripted_clients())


def test_synth_failure_degrades_to_digest(tmp_path, monkeypatch):
    """source: shape"""
    agent = make_agent(tmp_path)
    cfg = _cfg()
    _patch_gig(monkeypatch, "gig answer")

    replies = iter([_resp(make_msg("home answer", None))])

    def create(**kw):
        msgs = kw.get("messages", [])
        if any("home answer" in str(m.get("content", "")) for m in msgs):
            raise RuntimeError("synth endpoint 500")
        return next(replies)

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
        label="primary",
    )
    result = run_jam("second-opinion", "q?", cfg=cfg,
                        project=agent.project, clients=clients)
    assert "synthesis failed" in result.merged
    assert "home answer" in result.merged and "gig answer" in result.merged


def test_home_member_uses_pool_when_present(tmp_path, monkeypatch):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    agent = make_agent(tmp_path)
    cfg = _cfg()
    _patch_gig(monkeypatch, "gig answer")
    pool_clients = _scripted_clients("pooled home answer")
    events = []
    pool = SimpleNamespace(
        acquire=lambda: events.append("acquire") or pool_clients,
        report_success=lambda c: events.append("ok"),
    )
    # agent-level clients handle ONLY the synth call.
    synth_clients = _scripted_clients("## Agreements\nx\n## Conflicts\ny\n## Verdict\nz")
    result = run_jam("second-opinion", "q?", cfg=cfg, project=agent.project,
                        clients=synth_clients, pool=pool)
    assert events == ["acquire", "ok"]
    assert result.ok_count == 2


# --------------------------------------------------------------------------- #
#  jam-brains J0 — home means the home brain, whatever it is
# --------------------------------------------------------------------------- #


class _FakeHomeBackend(_FakeGigBackend):
    """The Claude home's backend: records every call it answers."""

    def __init__(self, replies, *, model="claude-sonnet-5"):
        super().__init__("", label="anthropic")
        self.model = model
        self._replies = iter(replies)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _resp(make_msg(next(self._replies), None))


def _claude_home_cfg():
    cfg = _cfg(providers=("kimi", "anthropic"))
    cfg.home = {"provider": "anthropic", "workers": "home"}
    return cfg


def _no_xai_clients():
    """What a Claude home with home.workers = home holds: a stub, no xAI chat."""
    return SimpleNamespace(label="home", chat=None, xai=None)


def test_on_a_claude_home_the_home_member_and_the_merge_run_on_claude(tmp_path, monkeypatch):
    """source: owner 2026-11-20 "maybe the jam is the better approach in general. cause then it detaches from the xai mental approach" (jam-brains J0 gate: second-opinion's home member and merge name anthropic · claude-sonnet-5)"""
    agent = make_agent(tmp_path)
    cfg = _claude_home_cfg()
    _patch_gig(monkeypatch, "gig view")
    home = _FakeHomeBackend([
        "claude view",
        "## Agreements\na\n## Conflicts\nb\n## Verdict\nc",
    ])
    asked: list[str] = []

    def resolve(cfg_, clients=None, rung=""):
        asked.append(rung)
        return home

    monkeypatch.setattr("xlii.jam.resolve_home_backend", resolve)
    result = run_jam("second-opinion", "q?", cfg=cfg, project=agent.project,
                     clients=_no_xai_clients())
    assert asked == ["", "top"]                 # J2: the member on the row, the merge on top
    assert result.ok_count == 2
    by_label = {r.member.label: r for r in result.results}
    assert set(by_label) == {"home(explore)", "kimi(explore)"}   # the gig slot skips the home row
    assert by_label["home(explore)"].brain == "anthropic"
    assert by_label["home(explore)"].text == "claude view"
    assert by_label["home(explore)"].model == "claude-sonnet-5"
    assert result.synth_label == "anthropic · claude-sonnet-5"
    assert "## Agreements" in result.merged
    assert len(home.calls) == 2                 # one member pass + the merge, both on Claude


def test_the_gig_slot_skips_the_home_row_only_while_another_provider_exists():
    """source: invariant a second opinion is another brain, not the home asked twice — but a lone home row still binds"""
    cfg = _claude_home_cfg()
    assert resolve_jam(cfg, "second-opinion").members[1].backend == "kimi"
    cfg.gigwork["defaults"]["allow"] = ["anthropic", "kimi"]
    assert resolve_jam(cfg, "second-opinion").members[1].backend == "kimi"
    lone = _cfg(providers=("anthropic",))
    lone.home = {"provider": "anthropic"}
    assert resolve_jam(lone, "second-opinion").members[1].backend == "anthropic"


def test_on_a_claude_home_an_xai_member_with_no_xai_key_fails_the_jam_by_name(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J0 ("xai names xAI explicitly and only xAI"; a member that cannot be reached fails by name)"""
    agent = make_agent(tmp_path)
    cfg = _claude_home_cfg()
    cfg.gigwork["jams"] = {"grok-check": {
        "members": [{"backend": "xai"}, {"backend": "home"}], "merge": "concat_digest",
    }}
    home = _FakeHomeBackend(["never called"])
    monkeypatch.setattr("xlii.jam.resolve_home_backend", lambda cfg_, clients=None, rung="": home)
    with pytest.raises(GigError) as e:
        run_jam("grok-check", "q?", cfg=cfg, project=agent.project,
                clients=_no_xai_clients())
    msg = str(e.value)
    assert "xai(explore)" in msg and "no xAI chat client" in msg and "keys[]" in msg
    assert home.calls == []                     # nothing paid before the refusal


def test_on_a_claude_home_with_no_claude_key_the_jam_names_the_home_brain(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J0 (the merge runs on the home brain; one that cannot be reached fails by name, never an xAI merge in its place)"""
    agent = make_agent(tmp_path)
    cfg = _claude_home_cfg()
    _patch_gig(monkeypatch, "gig view")

    def no_key(cfg_, clients=None, rung=""):
        raise GigError("gig provider 'anthropic': no key — store ANTHROPIC_API_KEY")

    monkeypatch.setattr("xlii.jam.resolve_home_backend", no_key)
    with pytest.raises(GigError) as e:
        run_jam("second-opinion", "q?", cfg=cfg, project=agent.project,
                clients=_scripted_clients("an xAI answer nobody asked for"))
    msg = str(e.value)
    assert "home brain (anthropic)" in msg and "the merge" in msg
    assert "ANTHROPIC_API_KEY" in msg


def test_a_scout_jam_needs_no_merge_brain(tmp_path, monkeypatch):
    """source: invariant concat_digest makes no model call, so an unreachable home brain does not stop a gig-only jam"""
    agent = make_agent(tmp_path)
    cfg = _claude_home_cfg()
    _patch_gig(monkeypatch, "scout report")

    def no_key(cfg_, clients=None, rung=""):
        raise GigError("no key")

    monkeypatch.setattr("xlii.jam.resolve_home_backend", no_key)
    result = run_jam("scout", "sweep", cfg=cfg, project=agent.project,
                     clients=_no_xai_clients())
    assert result.ok_count == 2 and result.synth_model == ""


# --------------------------------------------------------------------------- #
#  /jam command
# --------------------------------------------------------------------------- #


class _Console:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *a, **k):
        self.lines.append(" ".join(str(x) for x in a))

    def text(self):
        return "\n".join(self.lines)


def _run_cmd(line, agent):
    from xlii.repl_cmds.jam import _jam_handler
    console = _Console()
    handled = _jam_handler(line, {"console": console, "agent": agent, "state": None})
    return handled, console.text()


def test_jam_command_registered():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    from xlii.commands import iter_repl_commands
    from xlii.repl_cmds import register_all
    register_all()
    cmds = list(iter_repl_commands())
    jam = next(c for c in cmds if c.name == "jam")
    assert jam.aliases == []


def test_jam_ls_shows_stock_and_config(tmp_path):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.cfg = _cfg(jams={"mine": {"members": [{"backend": "kimi"}],
                                       "merge": "concat_digest"}})
    handled, out = _run_cmd("/jam ls", agent)
    assert handled
    assert "second-opinion" in out and "(stock)" in out
    assert "mine" in out and "(config)" in out


def test_jam_run_prints_members_and_merge(tmp_path, monkeypatch):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.cfg = _cfg()
    _patch_gig(monkeypatch, "gig view")
    agent.pool = SimpleNamespace(
        primary=lambda: None,
        acquire=lambda: _scripted_clients("home view"),
        report_success=lambda c: None,
    )
    synth_clients = _scripted_clients("## Agreements\na\n## Conflicts\nb\n## Verdict\nc")
    monkeypatch.setattr(type(agent), "clients", property(lambda self: synth_clients))
    handled, out = _run_cmd("/jam second-opinion which view is right?", agent)
    assert handled
    assert "jam[second-opinion]" in out
    assert "home(explore) · xai" in out and "kimi(explore) · kimi" in out
    assert "## Agreements" in out


def test_jam_usage_and_errors(tmp_path):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    agent = make_agent(tmp_path)
    agent.cfg = _cfg(providers=())
    handled, out = _run_cmd("/jam", agent)
    assert "usage:" in out
    handled, out = _run_cmd("/jam second-opinion", agent)
    assert "pass a question" in out
    handled, out = _run_cmd("/jam second-opinion hi", agent)
    assert "/gigwork add" in out                    # no provider → the fix


def test_member_role_key_gets_rename_error():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)
    The old member key 'role' errors with the fix — 'role' means persona
    loadouts elsewhere; the palette key is 'kit'."""
    cfg = _cfg(jams={"m": {"members": [{"backend": "kimi", "role": "explore"}],
                              "merge": "concat_digest"}})
    with pytest.raises(GigError, match="renamed to 'kit'"):
        jam_specs(cfg)


# --------------------------------------------------------------------------- #
#  Authoring — parse_member_token / add / rm + member @model
# --------------------------------------------------------------------------- #


def test_parse_member_token_forms():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    from xlii.jam import parse_member_token as p

    assert p("kimi") == {"backend": "kimi"}
    assert p("kimi:bash") == {"backend": "kimi", "kit": "bash"}
    assert p("kimi@k2") == {"backend": "kimi", "model": "k2"}
    assert p("ollama:general@llama3:8b") == {
        "backend": "ollama", "kit": "general", "model": "llama3:8b"}  # model keeps its colon
    with pytest.raises(GigError, match="needs a backend"):
        p(":explore")


def test_member_model_key_parses_labels_and_tokens():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    cfg = _cfg(jams={"m": {"members": [{"backend": "kimi", "model": "k9"}],
                              "merge": "concat_digest"}})
    m = jam_specs(cfg)["m"].members[0]
    assert m.model == "k9"
    assert m.label == "kimi(explore)@k9"
    assert m.token == "kimi@k9"                       # round-trips into /jam add


def test_gig_slot_binding_keeps_the_model():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    cfg = _cfg(jams={"m": {"members": [{"backend": "gig", "model": "k9"}],
                              "merge": "concat_digest"}})
    spec = resolve_jam(cfg, "m")
    assert spec.members[0].backend == "kimi" and spec.members[0].model == "k9"


def test_member_model_overrides_the_backend_model(tmp_path, monkeypatch):
    """source: shape"""
    agent = make_agent(tmp_path)
    cfg = _cfg(jams={"m": {"members": [{"backend": "kimi", "model": "CUSTOM-M"}],
                              "merge": "concat_digest"}})
    _patch_gig(monkeypatch, "gig answer")             # fake backend's own model differs
    result = run_jam("m", "q?", cfg=cfg, project=agent.project,
                        clients=_scripted_clients())
    assert result.ok_count == 1
    assert result.results[0].model == "CUSTOM-M"      # @model beat the backend's model


def test_add_jam_to_config_validates_and_writes():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    from xlii.jam import add_jam_to_config

    cfg = _cfg(providers=("kimi",))
    spec = add_jam_to_config(cfg, "trio", ["xai", "kimi:bash@k2", "gig"])
    assert [m.token for m in spec.members] == ["xai", "kimi:bash@k2", "gig"]
    assert spec.max_parallel == 3                      # 0/omitted = all members at once
    raw = cfg.gigwork["jams"]["trio"]
    assert raw["members"][1] == {"backend": "kimi", "kit": "bash", "model": "k2"}
    assert jam_specs(cfg)["trio"].merge == "synth_conflicts"

    with pytest.raises(GigError, match="is a /jam verb"):
        add_jam_to_config(cfg, "ls", ["xai"])
    with pytest.raises(GigError, match="/gigwork add ghost"):
        add_jam_to_config(cfg, "g2", ["ghost"])
    with pytest.raises(GigError, match="exceeds the"):
        add_jam_to_config(cfg, "big", ["xai"] * (MAX_MEMBERS + 1))


def test_remove_jam_semantics():
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    from xlii.jam import add_jam_to_config, remove_jam_from_config

    cfg = _cfg(providers=("kimi",))
    add_jam_to_config(cfg, "mine", ["xai", "kimi"])
    assert remove_jam_from_config(cfg, "mine") == (True, False)
    assert remove_jam_from_config(cfg, "mine") == (False, False)

    add_jam_to_config(cfg, "scout", ["kimi", "kimi"])            # shadows stock
    assert remove_jam_from_config(cfg, "scout") == (True, True)  # stock resurfaces
    with pytest.raises(GigError, match="stock preset"):
        remove_jam_from_config(cfg, "scout")                     # bare stock: refused


def test_jam_add_rm_commands_persist(tmp_path, monkeypatch):
    """source: spec proposals/gigwork.md Phase B / G3 (jams: presets, gig-slot binding, fan-out)"""
    config_mod = sys.modules[GlobalConfig.__module__]

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", tmp_path / "config.json")
    base = GlobalConfig()
    base.gigwork = _cfg().gigwork                     # a kimi provider, persisted
    base.save()

    agent = make_agent(tmp_path)
    agent.cfg = GlobalConfig.load()

    handled, out = _run_cmd(
        "/jam add trio xai kimi:bash@k2 --merge concat_digest --cap 2", agent)
    assert handled and "added" in out and "kimi(bash)@k2" in out
    assert "trio" in GlobalConfig.load().gigwork["jams"]
    assert "trio" in jam_specs(agent.cfg)          # live mirror

    handled, out = _run_cmd("/jam add scout kimi kimi", agent)
    assert "shadows the stock preset" in out
    handled, out = _run_cmd("/jam ls", agent)
    scout_line = next(ln for ln in out.splitlines() if ln.strip().startswith("scout"))
    assert "(config)" in scout_line                   # shadowed origin reads config

    handled, out = _run_cmd("/jam rm trio", agent)
    assert "removed" in out
    assert "trio" not in (GlobalConfig.load().gigwork.get("jams") or {})
    handled, out = _run_cmd("/jam rm trio", agent)
    assert "no configured jam" in out
    handled, out = _run_cmd("/jam rm scout", agent)
    assert "stock preset resurfaces" in out

    handled, out = _run_cmd("/jam add", agent)
    assert "usage" in out
    handled, out = _run_cmd("/jam add crew ghost", agent)
    assert "/gigwork add ghost" in out                # unknown backend → the fix
