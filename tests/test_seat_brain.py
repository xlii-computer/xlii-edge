"""A seat's brain is the brain that answers (2026-10-03).

The owner's flow: news (brain gig:meta-muse) failed with "META_MUSE_API_KEY
unset" while scribe (same brain) "worked" — because talking AS scribe on the
face ran on the home model behind scribe's name, and Doctor's env-only key
check said "export it" for a key the turn looks up in the vault first.
Now a turn spoken as a seat uses the seat's brain (or fails like its job),
and the key check is the turn's own vault-then-environment lookup."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import chat_backend as CB
from xlii.roster import Roster, Seat, seat_brain_backend


def _roster(**seats):
    return Roster(seats={n: Seat(name=n, persona=n, role="r", brain=b) for n, b in seats.items()})


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch):
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {})
    CB.forget_gig_vault_cache()
    yield
    CB.forget_gig_vault_cache()


def test_a_gig_seat_speaks_through_its_provider(monkeypatch):
    """source: spec proposals/brains.md (a seat's brain is the brain that answers)"""
    made: list = []
    monkeypatch.setattr(CB, "resolve_gig_backend", lambda cfg, name: made.append(name) or f"backend:{name}")
    r = _roster(scribe="gig:meta-muse", howie="pool", lab="home")
    assert seat_brain_backend("scribe", None, roster=r) == "backend:meta-muse"
    assert made == ["meta-muse"]
    assert seat_brain_backend("howie", None, roster=r) is None          # pool: the caller's default
    assert seat_brain_backend("mojo", None, roster=r) is None           # not a seat
    monkeypatch.setattr(CB, "resolve_home_backend", lambda cfg: "home-backend")
    assert seat_brain_backend("lab", None, roster=r) == "home-backend"


def test_a_gig_seat_without_its_key_fails_like_its_job(monkeypatch):
    """source: shape"""
    def no_key(cfg, name):
        raise CB.GigError(f"gig provider {name!r}: no key — store META_MUSE_API_KEY on the keys:// pane")

    monkeypatch.setattr(CB, "resolve_gig_backend", no_key)
    with pytest.raises(CB.GigError, match="no key"):
        seat_brain_backend("news", None, roster=_roster(news="gig:meta-muse"))


def test_the_persona_oneshot_and_the_face_use_the_seat_brain():
    """source: shape"""
    import inspect

    from xlii.cmds.sessions import ask
    from xlii.serve_face import input_mixin

    src = inspect.getsource(ask.run_persona_oneshot)
    i_seat = src.index("chat_backend = seat_brain_backend(")
    i_home = src.index("chat_backend = resolve_home_backend(cfg)")
    assert i_seat < i_home                                              # the seat's brain first
    face = inspect.getsource(input_mixin)
    assert "except GigError as e:" in face and '"text": f"{persona.name}: {e}"' in face


def test_key_set_is_the_turns_own_lookup_vault_first(monkeypatch):
    """source: shape"""
    monkeypatch.delenv("META_MUSE_API_KEY", raising=False)
    p = CB.GigProvider(name="meta-muse", kind="openai_compat", base_url="https://x", model="m",
                       api_key_env="META_MUSE_API_KEY")
    assert p.key_set is False
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {"META_MUSE_API_KEY": "sk-vault"})
    assert p.key_set is True                                             # in the vault, not the env
    assert CB.resolve_gig_key("meta-muse", "META_MUSE_API_KEY") == "sk-vault"


def test_the_vault_read_is_cached_and_a_store_clears_it(monkeypatch):
    """source: shape"""
    import xlii.vault as V

    monkeypatch.undo()                                                   # the real _gig_vault_keys
    opened = {"n": 0}

    class FakeVault:
        def get(self, ns):
            return {"K": "v"} if ns == CB.GIG_VAULT_NS else {}

        def set(self, ns, env, value):
            pass

    def unlock(create_if_missing=False):
        opened["n"] += 1
        return FakeVault()

    monkeypatch.setattr(V.Vault, "unlock", staticmethod(unlock))
    CB.forget_gig_vault_cache()
    for _ in range(5):
        assert CB.resolve_gig_key("p", "K") == "v"
    assert opened["n"] == 1                                              # once, not once a row
    from xlii.key_slots import STORE_NS_ALLOW, store_key

    if CB.GIG_VAULT_NS in STORE_NS_ALLOW:
        store_key(CB.GIG_VAULT_NS, "K", "new")
        CB.resolve_gig_key("p", "K")
        assert opened["n"] >= 3                                          # the store's unlock + a fresh read


def test_the_repl_brain_follows_the_surface_and_comes_back(monkeypatch):
    """source: shape"""
    from xlii.repl_cmds import switch as SW

    agent = SimpleNamespace(chat_backend="session-brain")
    state = SimpleNamespace(cfg=None)
    monkeypatch.setattr("xlii.roster.seat_brain_backend",
                        lambda name, cfg: {"scribe": "muse"}.get(name))
    SW._apply_seat_brain(state, agent, SimpleNamespace(name="scribe"))
    assert agent.chat_backend == "muse"
    SW._apply_seat_brain(state, agent, SimpleNamespace(name="howie"))   # a pool seat
    assert agent.chat_backend == "session-brain"
    SW._apply_seat_brain(state, agent, SimpleNamespace(name="scribe"))
    SW._apply_seat_brain(state, agent, None)                           # /code
    assert agent.chat_backend == "session-brain"


def test_the_repl_refuses_a_gig_seat_it_cannot_reach(monkeypatch):
    """source: invariant the repl refuses a gig seat it cannot reach"""
    from xlii.repl_cmds import switch as SW

    def no_key(name, cfg):
        raise CB.GigError("gig provider 'meta-muse': no key")

    monkeypatch.setattr("xlii.roster.seat_brain_backend", no_key)
    printed: list[str] = []
    ctx = {"state": SimpleNamespace(cfg=None, project=None),
           "console": SimpleNamespace(print=lambda *a, **k: printed.append(" ".join(map(str, a))))}
    assert SW.switch_to_persona(ctx, SimpleNamespace(name="news")) is False
    assert any("no key" in p and "staying put" in p for p in printed)


# --- a seat that names an xAI model runs on it or refuses (2026-11-20) -------
# news (brain model:grok-4.20-…) answered a house job on claude-sonnet-5 under a
# foreign home with home.workers = "home": the stub pool had no xAI chat client
# and the larynx fell through to the home backend, receipt `spec: home`.


def _fake_pool(chat="xai-chat"):
    return SimpleNamespace(primary=lambda: SimpleNamespace(chat=chat, xai=None))


def _no_keys(*_a, **_k):
    from xlii.client import MissingCredentials

    raise MissingCredentials("no API keys configured")


def _home_forbidden(*_a, **_k):
    raise AssertionError("a model: seat reached the home backend")


def test_seat_named_model_is_the_seats_own_model_brain():
    """source: shape"""
    from xlii.roster import seat_named_model

    r = _roster(news="model:grok-4.20-0309-non-reasoning", howie="pool", sarah="gig:muse", lab="home")
    assert seat_named_model("news", roster=r) == "model:grok-4.20-0309-non-reasoning"
    assert seat_named_model("howie", roster=r) is None     # pool follows the standard brain
    assert seat_named_model("sarah", roster=r) is None
    assert seat_named_model("lab", roster=r) is None
    assert seat_named_model("mojo", roster=r) is None      # not a seat


def test_a_model_seat_job_with_no_xai_key_fails_naming_its_brain(monkeypatch):
    """source: owner 2026-11-20 "yes build it, hard fail" """
    from xlii import seat_run as SR

    monkeypatch.setattr("xlii.pool.ClientPool.from_config", _no_keys)
    monkeypatch.setattr(CB, "resolve_home_backend", _home_forbidden)
    monkeypatch.setattr("xlii.session_boot.boot_session_pool", _home_forbidden)
    seat = Seat(name="news", persona="news", role="r", brain="model:grok-4.20-0309-non-reasoning")
    with pytest.raises(SR.SeatRunError, match=r"news names model:grok-4\.20.*no xAI key") as e:
        SR.resolve_seat_larynx(SimpleNamespace(), seat, pool=_fake_pool(chat=None))
    assert SR.failure_class_of(e.value) == ("auth", None)  # a missing key, retried like one


def test_a_model_seat_job_runs_on_the_xai_pool_never_the_home_backend(monkeypatch):
    """source: invariant a seat whose brain is model:<id> is answered by the xAI pool"""
    from xlii import seat_run as SR

    booted = _fake_pool()
    monkeypatch.setattr("xlii.pool.ClientPool.from_config", lambda cfg, **k: booted)
    monkeypatch.setattr(CB, "resolve_home_backend", _home_forbidden)
    monkeypatch.setattr("xlii.session_boot.boot_session_pool", _home_forbidden)
    seat = Seat(name="news", persona="news", role="r", brain="model:grok-4.20-0309-non-reasoning")
    pool, backend, _ = SR.resolve_seat_larynx(SimpleNamespace(), seat, pool=_fake_pool(chat=None))
    assert pool is booted and backend is None             # booted from keys[], no larynx
    sitting = _fake_pool()
    pool, backend, _ = SR.resolve_seat_larynx(SimpleNamespace(), seat, pool=sitting)
    assert pool is sitting and backend is None            # a live xAI sitting pool is reused


def test_talking_as_a_model_seat_with_no_xai_key_is_a_gig_error(monkeypatch):
    """source: invariant talking as a model seat with no xai key never answers on home"""
    from xlii.cmds.sessions import ask

    spec = "model:grok-4.20-0309-non-reasoning"
    monkeypatch.setattr("xlii.roster.seat_brain_spec", lambda name, cfg, **k: spec)
    monkeypatch.setattr("xlii.roster.seat_brain_backend", lambda name, cfg, **k: None)
    monkeypatch.setattr("xlii.roster.seat_brain_model", lambda name, cfg, **k: "grok-4.20-0309-non-reasoning")
    monkeypatch.setattr("xlii.roster.seat_named_model", lambda name, **k: spec)
    monkeypatch.setattr("xlii.seat_tier.split_seat_tier", lambda prompt, cfg: (None, prompt))
    monkeypatch.setattr("xlii.pool.ClientPool.from_config", _no_keys)
    monkeypatch.setattr(CB, "resolve_home_backend", _home_forbidden)
    with pytest.raises(CB.GigError, match=r"news names model:grok-4\.20.*no xAI key"):
        ask.run_persona_oneshot(
            SimpleNamespace(name="news", system_prompt=lambda: "x"), "headlines",
            pool=_fake_pool(chat=None), cfg=SimpleNamespace(management_api_key=None),
            console=SimpleNamespace(print=lambda *a, **k: None))


def test_the_repl_refuses_a_model_seat_with_no_xai_client(monkeypatch):
    """source: invariant the repl refuses a model seat with no xai client"""
    from xlii.repl_cmds import switch as SW

    monkeypatch.setattr("xlii.roster.seat_brain_backend", lambda name, cfg: None)
    monkeypatch.setattr("xlii.roster.seat_named_model",
                        lambda name, **k: "model:grok-4.20-0309-non-reasoning" if name == "news" else None)
    printed: list[str] = []
    ctx = {"state": SimpleNamespace(cfg=None, project=None, agent=SimpleNamespace(pool=_fake_pool(chat=None))),
           "console": SimpleNamespace(print=lambda *a, **k: printed.append(" ".join(map(str, a))))}
    assert SW.switch_to_persona(ctx, SimpleNamespace(name="news")) is False
    assert any("model:grok-4.20" in p and "xlii seat run news" in p and "staying put" in p for p in printed)
    assert SW._model_seat_refusal("news", SimpleNamespace(pool=_fake_pool())) == ""   # xAI client: enters
    assert SW._model_seat_refusal("howie", None) == ""                                # not a model seat


def test_the_repl_speaks_as_a_model_seat_on_the_xai_plane(monkeypatch):
    """source: invariant a model seat's room never keeps the home backend"""
    from xlii.repl_cmds import switch as SW

    agent = SimpleNamespace(chat_backend="home-brain", model_override=None)
    state = SimpleNamespace(cfg=None)
    monkeypatch.setattr("xlii.roster.seat_brain_backend", lambda name, cfg: None)
    monkeypatch.setattr("xlii.roster.seat_named_model",
                        lambda name, **k: "model:grok-4.20-0309-non-reasoning" if name == "news" else None)
    monkeypatch.setattr("xlii.roster.seat_brain_model",
                        lambda name, cfg: "grok-4.20-0309-non-reasoning" if name == "news" else None)
    SW._apply_seat_brain(state, agent, SimpleNamespace(name="news"))
    assert agent.chat_backend is None                       # its model, not the home backend's
    assert agent.model_override == "grok-4.20-0309-non-reasoning"
    SW._apply_seat_brain(state, agent, None)                # /code: the session's brain comes back
    assert agent.chat_backend == "home-brain"
