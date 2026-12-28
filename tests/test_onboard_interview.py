"""The onboarding interview (proposals/onboard-lifecycle.md P2, I0): it looks
at the machine first, asks about what it found, writes each answer before
the next question, and does not finish without a brain."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from xlii import onboard_interview as OI


# Questions a script answers "later" unless it opts in; the face card (how xlii
# opens, owner 2026-11-08) joined these so the older scripts keep their order.
I1_IDS = {"more_keys", "evaluator", "box", "nodes", "ssh_keys", "launch_face"}


class Script(OI.Runner):
    """Answers in order; records what was said and asked, and what the config
    held at each question (every answer is written before the next). The I1
    questions answer "later" unless ``i1_later`` is off."""

    def __init__(self, answers, cfg_path=None, i1_later=True):
        self.answers = list(answers)
        self.i1_later = i1_later
        self.said: list[str] = []
        self.asked: list = []
        self.cfg_at: dict[str, dict] = {}
        self.cfg_path = cfg_path

    def say(self, lines):
        self.said += lines

    def ask(self, q):
        self.asked.append(q)
        if self.cfg_path is not None and self.cfg_path.exists():
            self.cfg_at[q.id] = json.loads(self.cfg_path.read_text())
        if self.i1_later and q.id in I1_IDS:
            return OI.LATER
        return self.answers.pop(0) if self.answers else OI.LATER          # past the script: "later"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    for env in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    import xlii.config as C
    from xlii.config import GlobalConfig

    (tmp_path / "cfg").mkdir(exist_ok=True)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "cfg" / "config.json")   # one config per test
    GlobalConfig.load().save()
    return GlobalConfig


def _bare(**kw):
    return OI.Look(**kw)


def test_the_hello_then_the_brain_and_the_brain_takes_no_later(cfg, monkeypatch):
    """source: owner 2026-10-25 "AI is needed for an AI assisted substrate.. so we cant let em answer later or no for everything" — opening "welcome to... [the XLII block letters] .." and "the version number under the block. and the astrological sign" — then the pasted layout: block indented under "Welcome to", " v0.26276.7050" on its last row, the signs under it """
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    r = Script(["none", "gemini", "AIza-FAKE-key-for-tests-0001", "yes", "none"])
    OI.run(r, cfg_load=cfg.load, seen=_bare())
    banner = [f"  {row}" for row in OI.BANNER]
    assert r.said[0] == "Welcome to" and r.said[1:6] == banner[:-1] and any("local first" in s for s in r.said)
    import xlii

    assert r.said[6].startswith(banner[-1] + f" v{xlii.__version__}")      # the version rides the block's last row
    assert r.said[7].startswith("  ") and xlii.version_season_line() in r.said[7]   # the signs, indented, under it
    home_q = next(q for q in r.asked if q.id == "home")
    assert home_q.later is False and {v for v, _ in home_q.options} == {"xai", "anthropic", "openai", "gemini", "ollama"}
    assert next(q for q in r.asked if q.id == "subscriptions").later is True
    c = cfg.load()
    assert (c.home or {}).get("provider") == "gemini" and c.system_brain == "home"
    from xlii.chat_backend import resolve_gig_key

    assert resolve_gig_key("gemini", "GEMINI_API_KEY") == "AIza-FAKE-key-for-tests-0001"   # in the vault


def test_a_brain_that_is_not_ready_is_asked_again_until_one_is(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I0 gate (the run does not end without a home brain whose key is set, or a local model that answers)"""
    calls = iter([(False, "401 bad key"), (True, "")])
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: next(calls))
    monkeypatch.setattr(OI, "_ollama_models", lambda timeout=1.5: (False, []))
    r = Script(["none", "ollama", "anthropic", "sk-ant-FAKE-1", "anthropic", "sk-ant-FAKE-2", "no", "none"])
    OI.run(r, cfg_load=cfg.load, seen=_bare())
    assert any("Ollama isn't running here" in s for s in r.said)
    assert any("That key didn't answer: 401 bad key" in s for s in r.said)
    assert (cfg.load().home or {}).get("provider") == "anthropic"
    assert sum(1 for q in r.asked if q.id == "home") == 3


def test_a_local_brain_uses_a_model_this_machine_has(cfg, monkeypatch):
    """source: owner 2026-10-25 "the local first, yes" — a local home speaks with a model this box has pulled"""
    r = Script(["none", "ollama", "later", "none"])
    OI.run(r, cfg_load=cfg.load, seen=_bare(ollama_up=True, ollama=["qwen2.5:7b"]))
    c = cfg.load()
    assert (c.home or {}).get("provider") == "ollama"
    assert c.gigwork["providers"]["ollama"]["model"] == "qwen2.5:7b"


def test_every_answer_is_written_before_the_next_question(cfg, monkeypatch, tmp_path):
    """source: spec proposals/onboard-lifecycle.md I0 gate (every answer is in config before the next question; later leaves config untouched)"""
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    import xlii.config as C

    path = C.GLOBAL_CONFIG_FILE
    r = Script(["claude,cursor", "anthropic", "sk-ant-FAKE-3", "later", "none"], cfg_path=path)
    OI.run(r, cfg_load=cfg.load, seen=_bare())
    assert r.cfg_at["home"]["onboard"]["subscriptions"] == ["claude", "cursor"]
    assert (r.cfg_at["house_brain"].get("home") or {}).get("provider") == "anthropic"
    # "later" wrote nothing at that question (the config as the next one opened)…
    assert r.cfg_at["launch_face"].get("system_brain") != "home"
    # …and the house step (jam-brains J4) never leaves a Claude-only machine on
    # an xAI standard brain it cannot reach
    assert cfg.load().system_brain == "home"


def test_it_offers_the_agents_whose_hands_fit_what_it_found(cfg, monkeypatch):
    """source: owner 2026-10-25 "an onboard that really finds out if or how all 15 or 20 stock agents could be used. and introduce them in a quick way that preconfigures" """
    installed: list = []
    monkeypatch.setattr("xlii.stock_seats.install_stock_seat", lambda name, **kw: installed.append(name) or (True, f"installed {name}"))
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)
    seen = _bare(xai_keys=True, music="/home/me/Music", programs={"mpv": ["mpv"], "gimp": ["gimp"]})
    r = Script(["none", "xai", "later", "all"])
    OI.run(r, cfg_load=cfg.load, seen=seen)
    intro = "\n".join(r.said)
    assert "dj — plays your music and runs a radio for your own devices (found: your music in /home/me/Music)" in intro
    assert "iris — pictures and design (found: gimp)" in intro
    assert "porter" not in intro.split("Also on the roster")[0]                # no torrent client: not offered
    assert "Also on the roster, ready in Config" in intro
    assert installed == ["dj", "iris"]
    bare = Script(["none", "xai", "later", "none"])
    OI.run(bare, cfg_load=cfg.load, seen=_bare(xai_keys=True))
    assert "dj —" not in "\n".join(bare.said)


def test_the_console_runner_takes_later_where_allowed_and_hides_a_key():
    """source: invariant a blank answer is "later" only where later is offered, a choice must be one of the options, and a key is read without echo"""
    out: list = []
    reads = iter(["", "maybe", "yes"])
    secrets: list = []
    r = OI.ConsoleRunner(out=out.append, read=lambda p: next(reads), secret=lambda p: secrets.append(p) or "k")
    assert r.ask(OI.Question("a", "pick", (("yes", "y"),))) == OI.LATER
    assert r.ask(OI.Question("b", "pick", (("yes", "y"),), later=False)) == "yes"       # blank refused, then a bad word
    assert r.ask(OI.Question("k", "key", later=False, secret=True)) == "k" and secrets


def test_the_look_names_programs_from_the_cards_own_probe_lines():
    """source: spec proposals/onboard-lifecycle.md P2 (Doctor looks first; every question is about what it found)"""
    progs = OI.card_programs()
    assert "mpv" in progs and "mpv" in progs["mpv"] and "gimp" in progs
    seen = OI.look(NS(key_pairs=lambda: []), which=lambda n: "/usr/bin/" + n if n in ("mpv", "claude") else None)
    assert seen.programs.get("mpv") == ["mpv"] and "claude" in seen.harnesses and "gimp" not in seen.programs


def test_the_look_sees_antigravity_and_the_gemini_cli():
    """source: spec proposals/antigravity-google-parity.md §1.1 (an installed agy binary is discovered on first run)"""
    seen = OI.look(NS(key_pairs=lambda: []), which=lambda n: "/usr/bin/" + n if n in ("agy", "gemini") else None)
    assert {"agy", "gemini"} <= set(seen.harnesses) and "claude" not in seen.harnesses
    uses = {k: (label, use) for k, label, use in OI.SUBSCRIPTIONS}
    assert "Antigravity" in uses["gemini"][0] and "`agy`" in uses["gemini"][1]


I1 = (OI.Step("keys", OI.step_keys), OI.Step("box", OI.step_box), OI.Step("reach", OI.step_reach))


def _vault(ns, env):
    from xlii.vault import Vault

    return Vault.unlock(create_if_missing=False).get(ns).get(env)


def test_a_key_typed_goes_into_the_vault_and_is_never_said_or_kept(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I1 gate (a key typed is stored in the vault and never echoed)"""
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    r = Script(["openai", "sk-FAKE-openai-0007", "typesafe", "ts-FAKE-jev-0008", "later"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare())
    assert _vault("gig", "OPENAI_API_KEY") == "sk-FAKE-openai-0007"
    assert _vault("jev", "TYPESAFE_API_KEY") == "ts-FAKE-jev-0008"
    assert cfg.load().watch.get("evaluator") == "typesafe"
    assert all(q.secret for q in r.asked if q.id.startswith("key_"))
    blob = "\n".join(r.said) + repr(ctx.answers)
    assert "sk-FAKE-openai-0007" not in blob and "ts-FAKE-jev-0008" not in blob


def test_keywords_need_no_key_and_a_ready_evaluator_asks_for_none(cfg):
    """source: spec proposals/onboard-lifecycle.md P2 step 3 (the evaluator: a Jev or Cloudflare key, or the offline default)"""
    r = Script(["none", "keyword", "later"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare())
    assert cfg.load().watch.get("evaluator") == "keyword" and not any(q.secret for q in r.asked)
    ready = Script(["none", "clef", "later"], i1_later=False)
    OI.run(ready, cfg_load=cfg.load, steps=I1, seen=_bare(evaluators={"clef": True}))
    assert cfg.load().watch.get("evaluator") == "clef" and not any(q.secret for q in ready.asked)
    assert any(v == "clef" and label.endswith("ready") for q in ready.asked if q.id == "evaluator" for v, label in q.options)


def test_a_gemini_key_offers_the_gemini_judge_and_picking_it_sets_the_grid_and_the_watch(cfg):
    """source: spec proposals/antigravity-google-parity.md §3.3 (Newton's /panel grid and watch scoring work for any user with a Gemini key)"""
    r = Script(["none", "gemini", "later"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare(evaluators={"gemini": True}))
    (q,) = [q for q in r.asked if q.id == "evaluator"]
    assert ("gemini", "Gemini Flash-Lite on your Gemini key — ready") in q.options
    c = cfg.load()
    assert c.watch.get("evaluator") == "gemini" and c.evaluator_backend == "gemini"
    assert not any(q.secret for q in r.asked)                                  # the key was there: none asked

def test_keywords_after_an_interview_judge_put_the_grid_back_but_keep_a_judge_set_by_hand(cfg):
    """source: invariant picking "keywords only: nothing spent" never leaves a paid judge the interview itself set"""
    OI.run(Script(["none", "gemini", "later"], i1_later=False), cfg_load=cfg.load, steps=I1,
           seen=_bare(evaluators={"gemini": True}))
    assert cfg.load().evaluator_backend == "gemini"
    OI.run(Script(["none", "keyword", "later"], i1_later=False), cfg_load=cfg.load, steps=I1, seen=_bare())
    assert cfg.load().watch.get("evaluator") == "keyword" and cfg.load().evaluator_backend == ""
    c = cfg.load()
    c.watch = {**(c.watch or {}), "evaluator": "gemini"}
    c.evaluator_backend = "clef"                                               # the owner's own choice
    c.save()
    OI.run(Script(["none", "keyword", "later"], i1_later=False), cfg_load=cfg.load, steps=I1, seen=_bare())
    assert cfg.load().watch.get("evaluator") == "keyword" and cfg.load().evaluator_backend == "clef"


def test_a_gemini_home_then_the_gemini_judge_asks_for_no_second_key(cfg, monkeypatch):
    """source: invariant the gemini judge reads the gig slot's GEMINI_API_KEY, so a key stored earlier in the same run makes it ready and is never asked for or replaced"""
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    steps = (OI.Step("brain", OI.step_brain), OI.Step("keys", OI.step_keys))
    r = Script(["none", "gemini", "AIza-FAKE-home-0011", "later", "none", "gemini", "AIza-FAKE-second-0012"],
               i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=steps, seen=_bare())
    (q,) = [q for q in r.asked if q.id == "evaluator"]
    assert ("gemini", "Gemini Flash-Lite on your Gemini key — ready") in q.options
    after = r.asked[r.asked.index(q) + 1:]
    assert not any(a.secret for a in after)                                   # no second paste asked
    assert _vault("gig", "GEMINI_API_KEY") == "AIza-FAKE-home-0011"          # the home brain's checked key stays
    assert ctx.done.count("stored GEMINI_API_KEY in the vault") == 1
    c = cfg.load()
    assert c.watch.get("evaluator") == "gemini" and c.evaluator_backend == "gemini"


def test_a_gemini_key_that_did_not_answer_leaves_the_judge_asking_for_it(cfg, monkeypatch):
    """source: invariant a gig key counts as held for the judge only when it is stored and, where it can be checked, answers"""
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (False, "401"))
    r = Script(["gemini", "AIza-FAKE-bad-0014", "gemini", "AIza-FAKE-good-0015", "later"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=(OI.Step("keys", OI.step_keys),), seen=_bare())
    (q,) = [q for q in r.asked if q.id == "evaluator"]
    assert ("gemini", "Gemini Flash-Lite on your Gemini key — ready") not in q.options
    assert _vault("gig", "GEMINI_API_KEY") == "AIza-FAKE-good-0015"           # the judge's paste replaced the bad one
    assert ctx.look.evaluators.get("gemini") is True


def test_a_gemini_judge_key_typed_once_counts_for_the_gemini_preset_too(cfg):
    """source: invariant one key slot, one fact: the GEMINI_API_KEY the judge stores is the gig gemini key the rest of the run reads"""
    r = Script(["none", "gemini", "AIza-FAKE-judge-0013"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=(OI.Step("keys", OI.step_keys),), seen=_bare())
    assert _vault("gig", "GEMINI_API_KEY") == "AIza-FAKE-judge-0013"
    assert ctx.look.gig_keys.get("gemini") is True and ctx.look.evaluators.get("gemini") is True


def test_a_second_interview_leaves_a_judge_set_by_hand_and_names_one_it_changes(cfg):
    """source: invariant the interview writes evaluator_backend only when it is unset or still the judge an earlier interview set; a change is named in Done"""
    c = cfg.load()
    c.evaluator_backend = "clef"                                               # the owner's own choice
    c.save()
    r = Script(["none", "gemini", "later"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare(evaluators={"gemini": True}))
    c = cfg.load()
    assert c.watch.get("evaluator") == "gemini" and c.evaluator_backend == "clef"
    assert not any(d.startswith("evaluator_backend") for d in ctx.done)
    assert any("evaluator_backend stays clef" in s for s in r.said)
    c.evaluator_backend = ""
    c.save()
    first = OI.run(Script(["none", "gemini", "later"], i1_later=False), cfg_load=cfg.load, steps=I1,
                   seen=_bare(evaluators={"gemini": True}))
    assert cfg.load().evaluator_backend == "gemini" and "evaluator_backend: gemini" in first.done
    again = OI.run(Script(["none", "typesafe", "later"], i1_later=False), cfg_load=cfg.load, steps=I1,
                   seen=_bare(evaluators={"typesafe": True}))
    assert cfg.load().evaluator_backend == "typesafe" and "evaluator_backend: typesafe" in again.done
    same = OI.run(Script(["none", "typesafe", "later"], i1_later=False), cfg_load=cfg.load, steps=I1,
                  seen=_bare(evaluators={"typesafe": True}))
    assert not any(d.startswith("evaluator_backend") for d in same.done)       # nothing changed, nothing named


def test_a_throne_with_more_machines_picks_ssh_keys_by_name_only(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I1 gate (SSH keys are listed by name only; Tailscale is never installed by xlii, its command is shown)"""
    import subprocess

    def refuse(*a, **kw):
        raise AssertionError(f"the interview ran a program: {a!r}")

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    r = Script(["none", "keyword", "throne", "yes", "id_ed25519_xlii_laptop"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare(ssh_keys=["id_ed25519", "id_ed25519_xlii_laptop"]))
    meta = cfg.load().onboard
    assert meta["role"] == "throne" and meta["nodes_planned"] is True and meta["ssh_keys"] == ["id_ed25519_xlii_laptop"]
    ssh_q = next(q for q in r.asked if q.id == "ssh_keys")
    assert {v for v, _ in ssh_q.options} == {"id_ed25519", "id_ed25519_xlii_laptop", "none"}
    said = "\n".join(r.said)
    assert OI.TAILSCALE_INSTALL in said and "xlii does not install it" in said and "`xlii node setup`" in said


def test_one_machine_is_not_asked_about_ssh_keys(cfg):
    """source: spec proposals/onboard-lifecycle.md P2 (a question with nothing found behind it is not asked)"""
    r = Script(["none", "keyword", "throne", "no"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I1, seen=_bare(ssh_keys=["id_ed25519"], tailscale="up"))
    assert "ssh_keys" not in {q.id for q in r.asked} and any("Tailscale is up" in s for s in r.said)
    node = Script(["none", "keyword", "node", "none"], i1_later=False)
    OI.run(node, cfg_load=cfg.load, steps=I1, seen=_bare(ssh_keys=["id_ed25519"]))
    assert cfg.load().onboard["role"] == "node" and "nodes" not in {q.id for q in node.asked}
    assert cfg.load().onboard["ssh_keys"] == []


def test_the_look_lists_ssh_keys_by_file_name_without_reading_them(tmp_path, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I1 gate (SSH keys are listed by name only)"""
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    for name in ("id_ed25519", "id_ed25519.pub", "work_key", "work_key.pub", "known_hosts", "orphan.pub"):
        (ssh / name).write_text("x")
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: tmp_path)
    assert OI._ssh_keys() == ["id_ed25519", "work_key"]


EXTRAS_RUN = (OI.Step("box", OI.step_box), OI.Step("reach", OI.step_reach), OI.Step("extras", OI.step_extras))


def test_the_extras_the_answers_need_install_in_one_line_on_a_yes(cfg, monkeypatch):
    """source: owner 2026-10-25 "install on a yes" — daemon for other machines, remote for SSH shares, one install into xlii's own Python"""
    ran: list = []
    monkeypatch.setattr(OI, "_run_install", lambda argv: ran.append(argv) or (True, ""))
    seen = _bare(ssh_keys=["id_x"], extras={"daemon": False, "remote": False, "mcp": False})
    r = Script(["throne", "yes", "id_x", "all"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=EXTRAS_RUN, seen=seen)
    assert len(ran) == 1 and {"slixmpp-omemo>=2", "paramiko>=3"} <= set(ran[0]) and "mcp>=1.0" not in ran[0]
    assert "installed daemon, remote" in ctx.done and seen.extras["daemon"] is True
    said = "\n".join(r.said)
    assert "daemon — the XMPP/OMEMO fabric" in said and "Installing: " in said


def test_no_yes_installs_nothing_and_a_present_extra_is_not_offered(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md P2 (nothing is installed without a yes on that exact line; a question with nothing behind it is not asked)"""
    ran: list = []
    monkeypatch.setattr(OI, "_run_install", lambda argv: ran.append(argv) or (True, ""))
    r = Script(["node", "none"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=EXTRAS_RUN, seen=_bare(extras={"daemon": False}))
    assert ran == [] and any(q.id == "extras" for q in r.asked)
    present = Script(["node"], i1_later=False)
    OI.run(present, cfg_load=cfg.load, steps=EXTRAS_RUN, seen=_bare(extras={"daemon": True}))
    assert "extras" not in {q.id for q in present.asked}


def test_a_failed_install_says_so_and_records_nothing(cfg, monkeypatch):
    """source: invariant a failed install is said with its last line, and the run does not claim it"""
    monkeypatch.setattr(OI, "_run_install", lambda argv: (False, "ERROR: No matching distribution"))
    seen = _bare(extras={"daemon": False})
    r = Script(["node", "daemon"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=EXTRAS_RUN, seen=seen)
    assert any("didn't finish: ERROR: No matching distribution" in s for s in r.said)
    assert seen.extras["daemon"] is False and not any(d.startswith("installed") for d in ctx.done)


def test_the_install_line_carries_every_picked_extra_once():
    """source: invariant several extras are one install line into xlii's own interpreter, each requirement once"""
    from xlii.instruments import install_argv

    argv, why = install_argv("tui", "web", python="/venv/bin/python")
    assert not why and argv.count("textual>=0.60") == 1 and "textual-serve>=1.1" in argv
    assert install_argv("tui", "nope")[0] == []


_BARE_RUN = r'''
import sys
from xlii.instruments import EXTRAS

BLOCKED = {m for _n, m, _s, _w in EXTRAS} - {"requests"} | {"textual_serve", "textual_image", "slixmpp", "qrcode"}


class Bare:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("not on a base install: " + name)
        return None


sys.meta_path.insert(0, Bare())
from xlii import onboard_interview as OI
from xlii.config import GlobalConfig

OI.check_key = lambda ctx, home: (True, "")
ANSWERS = {"subscriptions": "none", "home": "gemini", "key_gemini": "AIza-FAKE-bare-0009"}


class ById(OI.Runner):
    def say(self, lines):
        pass

    def ask(self, q):
        if q.id in ANSWERS:
            return ANSWERS[q.id]
        assert q.later, q.id
        return OI.LATER


GlobalConfig.load().save()
ctx = OI.run(ById(), cfg_load=GlobalConfig.load)
assert not [m for m, mod in sys.modules.items() if mod is not None and m.split(".")[0] in BLOCKED]   # None = marked missing
print("bare ok", (GlobalConfig.load().home or {}).get("provider"))
'''


def test_the_interview_runs_on_a_base_install_with_no_extras(tmp_path):
    """source: invariant the interview runs whole on a base install — it offers the extras, so it can never need one"""
    import os
    import subprocess
    import sys

    (tmp_path / "cfg").mkdir()
    env = {**os.environ, "XLII_CONFIG_DIR": str(tmp_path / "cfg"), "HOME": str(tmp_path)}
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY", "XLII_VAULT_KEY"):
        env.pop(k, None)
    p = subprocess.run([sys.executable, "-c", _BARE_RUN], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    assert "bare ok gemini" in p.stdout


I2 = (OI.Step("agents", OI.step_agents), OI.Step("cards", OI.step_cards))


def _full_box(**kw):
    return _bare(programs={"mpv": ["mpv"], "gimp": ["gimp"], "transmission": ["transmission-daemon"],
                           "poppler": ["pdftotext"]},
                 keys={"alpha-vantage.ALPHA_VANTAGE_KEY"}, evaluators={"typesafe": True}, **kw)


def test_each_offered_seat_names_what_was_found_and_the_rest_share_one_line(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I2 gate (each offered seat names the found thing that fits it; a seat with nothing found is in the one "also" line)"""
    monkeypatch.setattr(OI.shutil, "which", lambda name: "/usr/bin/git" if name == "git" else None)
    r = Script(["none"], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I2, seen=_full_box(harnesses=["claude"]))
    offered = [s for s in r.said if s.startswith("  ") and " — " in s and "/tasks" not in s]
    assert {s.split(" — ")[0].strip() for s in offered} == {"dj", "iris", "porter", "gauge", "sarah", "mason",
                                                            "biff", "paperbot", "newton", "scribe"}
    assert all("(found: " in s for s in offered)
    assert "porter — your torrent client, every add on your word (found: transmission-daemon)" in [s.strip() for s in offered]
    assert any("(found: git and the `claude` CLI)" in s for s in offered)
    also = [s for s in r.said if s.startswith("Also on the roster")]
    assert len(also) == 1 and "courier" in also[0] and "dj" not in also[0]
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)              # no git either: nothing fits
    bare = Script([], i1_later=False)
    OI.run(bare, cfg_load=cfg.load, steps=I2, seen=_bare())
    assert "agents" not in {q.id for q in bare.asked} and any(s.startswith("Also on the roster") for s in bare.said)


def test_a_yes_installs_the_seat_on_the_picked_brain_when_its_own_would_not_answer(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I2 gate (a yes installs it with its loadout on the picked brain)"""
    installed, homed = [], []
    monkeypatch.setattr("xlii.stock_seats.install_stock_seat", lambda name, **kw: installed.append(name) or (True, "seat added"))
    monkeypatch.setattr(OI, "_put_on_home", homed.append)
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)
    r = Script(["dj, porter, scribe"], i1_later=False)
    ctx = OI.run(r, cfg_load=cfg.load, steps=I2[:1], seen=_full_box())         # a Gemini home: no xAI, no meta-muse key
    assert installed == ["dj", "porter", "scribe"] and homed == ["dj", "porter", "scribe"]
    assert "seat dj installed on the home brain" in ctx.done
    porter = next(s for s in r.said if s.startswith("porter: "))
    assert "still needs TRANSMISSION_RPC_PASSWORD" in porter and "Config → Keys" in porter
    c = cfg.load()
    c.system_brain = "home"
    c.save()
    installed.clear(), homed.clear()
    OI.run(Script(["dj"], i1_later=False), cfg_load=cfg.load, steps=I2[:1], seen=_full_box())
    assert installed == ["dj"] and homed == []                                # the house shares the home: pool answers


def test_the_tasks_that_fit_are_named_with_their_run_line_and_nothing_runs(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md P2 step 7 (the cards and tasks, by what is installed)"""
    monkeypatch.setattr(OI.shutil, "which", lambda name: "/usr/bin/git" if name == "git" else None)
    import subprocess

    def refuse(*a, **kw):
        raise AssertionError(f"the interview ran a program: {a!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    r = Script([], i1_later=False)
    OI.run(r, cfg_load=cfg.load, steps=I2[1:], seen=_bare(programs={"mpv": ["mpv"]}, seats={"dj"}))
    said = "\n".join(r.said)
    assert "These cards are ready on this machine, their programs found: mpv." in said
    assert "  /tasks run dj-morning — The morning set" in said and "/tasks run tree-brief" in said
    assert said.count("/tasks run ") == 3


class _Surface:
    """A TUI/face console: ``request_input`` is the surface's prompt (the
    modal, the sheet); ``None`` is a cancelled one."""

    xlii_foreground = True

    def __init__(self, feed):
        self.feed = list(feed)
        self.printed: list[str] = []
        self.prompts: list[tuple[str, bool]] = []

    def print(self, *a, **kw):
        self.printed.append(str(a[0]) if a else "")

    def request_input(self, prompt, *, secret=False):
        self.prompts.append((prompt, secret))
        return self.feed.pop(0) if self.feed else ""


def _quiet_box(monkeypatch):
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)
    monkeypatch.setattr(OI, "_run_install", lambda argv: (True, ""))


def test_the_surface_and_the_terminal_write_the_same_config_from_the_same_answers(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I3 gate (the face and the CLI produce the same config from the same answers: one script, two runners)"""
    _quiet_box(monkeypatch)
    import xlii.config as C

    path = C.GLOBAL_CONFIG_FILE
    fresh = path.read_text()
    typed = ["claude", "anthropic", "sk-ant-FAKE-surface-0009", "yes"]          # the rest: blank, "later"
    feed = list(typed)
    OI.run(OI.ConsoleRunner(out=lambda s: None, read=lambda p: feed.pop(0) if feed else "",
                            secret=lambda p: feed.pop(0)), cfg_load=cfg.load, seen=_bare())
    terminal = json.loads(path.read_text())
    path.write_text(fresh)
    surface = _Surface(typed)
    OI.run(OI.SurfaceRunner(surface), cfg_load=cfg.load, seen=_bare())
    got = json.loads(path.read_text())
    # completed_at is each run's own clock: the two runs straddled a second in
    # CI (2026-11-24, 07:04:31 vs 07:04:32). Both stamp it; the rest is equal.
    assert got["onboard"].pop("completed_at") and dict(terminal["onboard"]).pop("completed_at")
    assert got == dict(terminal, onboard={k: v for k, v in terminal["onboard"].items() if k != "completed_at"})
    assert (terminal.get("home") or {}).get("provider") == "anthropic" and terminal["system_brain"] == "home"
    asked_secret = [p for p, secret in surface.prompts if secret]
    assert len(asked_secret) == 1 and "sk-ant-FAKE" not in "\n".join(surface.printed)   # the key: masked, never on the tape
    assert "Welcome to" in surface.printed


def test_a_cancelled_question_stops_the_run_and_keeps_what_was_answered(cfg, monkeypatch):
    """source: invariant a cancelled prompt on a surface stops the interview; every answer before it stays written and the run records only the steps it finished"""
    _quiet_box(monkeypatch)
    surface = _Surface(["none", "anthropic", "sk-ant-FAKE-surface-0010", None])
    ctx = OI.run(OI.SurfaceRunner(surface), cfg_load=cfg.load, seen=_bare())
    c = cfg.load()
    assert ctx.stopped and (c.home or {}).get("provider") == "anthropic" and c.system_brain != "home"
    assert c.onboard["interview"] == ["hello"]
    assert any(s.startswith("Stopped.") for s in surface.printed)
    # the summary is a list since the cards (owner 2026-11-08), not one "Done: a; b." line
    assert "Done:" in surface.printed and any(s.strip().startswith("✓  home brain: anthropic") for s in surface.printed)


def test_slash_onboard_asks_on_the_surface_and_moves_the_session_to_a_new_home(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I3 (the TUI and the face run the same steps) — a home picked there takes the session over, as /home does"""
    from types import SimpleNamespace

    from xlii.repl_cmds import onboard as cmd

    ran, rebound = [], []

    def fake_run(runner, *, cfg_load, **kw):
        ran.append(type(runner).__name__)
        c = cfg_load()
        c.home = {"provider": "gemini"}
        c.save()

    monkeypatch.setattr(OI, "run", fake_run)
    monkeypatch.setattr("xlii.home_brain.rebind_session", lambda agent, live, state: rebound.append(live.home))
    agent = SimpleNamespace(cfg=SimpleNamespace(home={}, gigwork={}, system_brain=""))
    assert cmd.h_onboard("/onboard", {"console": _Surface([]), "state": SimpleNamespace(agent=agent)})
    assert ran == ["SurfaceRunner"] and rebound == [{"provider": "gemini"}]

    class Captured:                       # a captured console, no prompt: the run is not started
        xlii_foreground = False
        printed: list = []

        def print(self, *a, **kw):
            self.printed.append(str(a[0]))

    quiet = Captured()
    cmd.h_onboard("/onboard", {"console": quiet})
    assert ran == ["SurfaceRunner"] and "xlii onboard --interview" in quiet.printed[0]


def test_the_hint_shows_until_an_interview_is_on_record_or_it_is_hidden(cfg):
    """source: owner 2026-10-26 "yes. if it has not interview on records. this would be the safer of the two i think" — a hint, not a modal; hidden on "not now", never re-asked"""
    from xlii.repl_cmds import onboard as cmd

    assert OI.hint_due(cfg.load())
    ran = cfg.load()
    ran.onboard = {"interview": []}                      # a run that stopped at once is still on record
    assert not OI.hint_due(ran)

    class Plain:
        printed: list = []

        def print(self, *a, **kw):
            self.printed.append(str(a[0]))

    cmd.h_onboard("/onboard hide", {"console": Plain()})
    assert not OI.hint_due(cfg.load()) and "won't show again" in Plain.printed[0]
    from xlii.mode_contract import CHAT_SLASH_COMMANDS

    assert "onboard" in CHAT_SLASH_COMMANDS                # the face opens in chat: the hint's line must run there


def test_a_proposal_row_renders_and_its_not_now_sends_the_hide_line(tmp_path):
    """source: invariant every proposal row renders (J5a's undeclared `question` threw in _on_proposal), and a hint's "not now" sends its dismiss line as the owner's input"""
    import shutil
    import subprocess

    from tests.test_face_assets import ASSETS

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "row.mjs"
    script.write_text(
        r"""
const made = [];
function el(tag) {
  const e = { tag, children: [], dataset: {}, listeners: {}, textContent: "", disabled: false,
              appendChild(c) { this.children.push(c); return c; },
              addEventListener(k, f) { this.listeners[k] = f; } };
  made.push(e);
  return e;
}
globalThis.document = { createElement: el };
const sent = [];
globalThis.window = { __xliiWire: { send: (m) => sent.push(m) } };
const { Transcript } = await import(""" + json.dumps((ASSETS / "js/transcript.js").resolve().as_uri()) + r""");
const rows = [];
const t = Object.create(Transcript.prototype);
t._append = (e) => rows.push(e);
t._on_proposal({ type: "proposal", line: "/seat add scribe", by: "stork" });
if (rows.length !== 1) { console.log("no plain row"); process.exit(2); }
t._on_proposal({ type: "proposal", line: "/onboard", by: "xlii", preview: "asks", dismiss: "/onboard hide" });
const buttons = made.filter((e) => e.tag === "button" && e.textContent === "not now");
if (rows.length !== 2 || buttons.length !== 1) { console.log("no hint row"); process.exit(3); }
buttons[0].listeners.click();
if (sent.length !== 1 || sent[0].type !== "input" || sent[0].text !== "/onboard hide") { console.log(JSON.stringify(sent)); process.exit(4); }
console.log("ok");
""",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout


I4 = (OI.Step("first", OI.step_first_win),)


def test_the_run_ends_with_one_thing_done_and_the_free_ones_come_first(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I4 gate (the run ends with one thing done: radio on, a Mojo answer, a node line)"""
    played = []
    monkeypatch.setattr(OI, "_radio_on", lambda music: played.append(music) or (True, "On the air: http://box:8740/"))
    r = Script(["radio"])
    ctx = OI.run(r, cfg_load=cfg.load, steps=I4, seen=_bare(music="/home/me/Music", programs={"radio": ["ffmpeg"]}))
    q = next(q for q in r.asked if q.id == "first")
    assert [v for v, _ in q.options] == ["radio", "hello", "none"]
    assert "paid" in dict(q.options)["hello"] and "free" in dict(q.options)["radio"]
    assert played == ["/home/me/Music"] and "the radio is on" in ctx.done and "On the air: http://box:8740/" in r.said
    c = cfg.load()
    c.onboard = {"role": "throne", "nodes_planned": True}
    c.save()
    node = Script(["node"])
    ctx = OI.run(node, cfg_load=cfg.load, steps=I4, seen=_bare())
    assert "  xlii node setup   (names it, and prints the line it needs)" in node.said and "the node lines shown" in ctx.done
    assert "radio" not in {v for v, _ in node.asked[0].options}                 # no music: not offered
    c.onboard = {"role": "node"}
    c.save()
    here = Script(["node"])
    OI.run(here, cfg_load=cfg.load, steps=I4, seen=_bare())
    assert here.said[:2] == ["On the throne:", "  xlii node setup   (names this machine, and prints the line to run here)"]


def test_nothing_is_paid_without_the_owners_line(cfg, monkeypatch):
    """source: spec proposals/onboard-lifecycle.md I4 gate (nothing paid without the owner's line)"""
    calls = []
    monkeypatch.setattr(OI, "_brain_complete", lambda c, messages: calls.append(messages) or "Hello. I see mpv here.")
    monkeypatch.setattr(OI, "_radio_on", lambda music: (_ for _ in ()).throw(AssertionError("radio ran")))
    for answer in ("none", "later"):
        OI.run(Script([answer]), cfg_load=cfg.load, steps=I4, seen=_bare(music="/m", programs={"radio": ["ffmpeg"]}))
    assert calls == []
    r = Script(["hello"])
    ctx = OI.run(r, cfg_load=cfg.load, steps=I4, seen=_bare(programs={"mpv": ["mpv"]}, harnesses=["claude"]))
    assert len(calls) == 1 and "Hello. I see mpv here." in r.said and "the home brain said hello" in ctx.done
    told = calls[0][1]["content"]
    assert "mpv" in told and "claude" in told and "KEY" not in told             # the look's names, never a key


def test_a_brain_that_does_not_answer_says_why_and_claims_nothing(cfg, monkeypatch):
    """source: invariant a failed first win is said with its reason and is not claimed done"""
    monkeypatch.setattr(OI, "_brain_complete", lambda c, m: (_ for _ in ()).throw(RuntimeError("401 bad key")))
    monkeypatch.setattr(OI, "_radio_on", lambda music: (False, "ffmpeg exited 1"))
    r = Script(["hello"])
    ctx = OI.run(r, cfg_load=cfg.load, steps=I4, seen=_bare())
    assert any("didn't answer: RuntimeError: 401 bad key" in s for s in r.said) and ctx.done == []
    r = Script(["radio"])
    ctx = OI.run(r, cfg_load=cfg.load, steps=I4, seen=_bare(music="/m", programs={"radio": ["ffmpeg"]}))
    assert any("The radio didn't start: ffmpeg exited 1" in s for s in r.said) and ctx.done == []


def test_the_radio_win_plays_the_stock_radio_cards_start_with_the_owners_folder(monkeypatch):
    """source: invariant the radio first win is the stock radio card's start on the owner's music folder, played as the owner's line — the same as /play radio start folder=… shuffle=yes"""
    seen = []

    def fake_run(manifest, action, params, **kw):
        seen.append((manifest.plugin_id, action.id, dict(params), kw.get("seat")))
        return 0, "On the air.", ""

    monkeypatch.setattr("xlii.instrument_run.run_instrument_action", fake_run)
    ok, said = OI._radio_on("/home/me/Music")
    assert ok and "On the air." in said
    assert seen == [("radio", "start", {"folder": "/home/me/Music", "shuffle": "yes"}, "owner")]


# --------------------------------------------------------------------------- #
#  leaving the interview (owner, 2026-10-27: "the slash command one has no way
#  to exit once you start. cancel doesnt do it")
# --------------------------------------------------------------------------- #

def test_a_stop_word_at_the_brain_question_ends_the_run_with_what_was_answered(cfg, monkeypatch):
    """source: owner 2026-10-27 "the slash command one has no way to exit once you start. cancel doesnt do it" — the brain question takes no later, so a typed "cancel" was asked again forever"""
    surface = _Surface(["none", "cancel"])
    ctx = OI.run(OI.SurfaceRunner(surface), cfg_load=cfg.load, seen=_bare())
    assert ctx.stopped and any(s.startswith("Stopped.") for s in surface.printed)
    asks = [p for p, _secret in surface.prompts]
    assert len(asks) == 2 and asks[1].endswith("[stop]") and asks[0].endswith("[later · stop]")
    assert cfg.load().onboard["subscriptions"] == []                     # what was answered stays written
    for word in ("stop", "QUIT", " exit ", "/cancel"):
        with pytest.raises(OI.Stopped):
            OI.read_answer(OI.Question("home", "?", (("xai", "xai"),), later=False), word)
    key_q = OI.Question("key", "your key", secret=True, later=False)
    assert OI.read_answer(key_q, "stop") == (True, "stop")               # a key could be any word


def test_the_terminal_stops_on_ctrl_d_or_ctrl_c(cfg):
    """source: invariant the CLI interview ends cleanly on EOF or an interrupt at any question, keeping what was answered"""
    def eof(_prompt):
        raise EOFError

    ctx = OI.run(OI.ConsoleRunner(out=lambda s: None, read=eof, secret=eof), cfg_load=cfg.load, seen=_bare())
    assert ctx.stopped


def test_the_face_sends_a_cancel_and_the_server_hands_the_asker_none(tmp_path):
    """source: live 2026-10-27 the face's Stop, Cancel and Esc each sent an empty answer, which the interview read as "later" or asked again — a cancel is None, request_line's own contract"""
    import shutil
    import subprocess

    from xlii.serve_face.server import FaceServer

    got = []
    fake = type("S", (), {"prompt": type("P", (), {"resolve": staticmethod(lambda cid, t: got.append((cid, t)))})()})()
    FaceServer._dispatch_client_message(fake, "prompt", {"id": "p1", "cancel": True}, conn_glass=False, mode="full")
    FaceServer._dispatch_client_message(fake, "prompt", {"id": "p2", "text": "xai"}, conn_glass=False, mode="full")
    FaceServer._dispatch_client_message(fake, "prompt", {"id": "p3", "text": ""}, conn_glass=False, mode="full")
    assert got == [("p1", None), ("p2", "xai"), ("p3", "")]
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    from tests.test_face_assets import ASSETS

    script = tmp_path / "prompt.mjs"
    script.write_text(
        "import { InputBar } from " + json.dumps(str((ASSETS / "js/input.js").resolve())) + ";\n"
        + r"""
const sent = [];
const bar = Object.create(InputBar.prototype);
Object.assign(bar, { wire: { send: (m) => { sent.push(m); return true; } }, els: { promptbar: { hidden: false } } });
bar._promptId = "p9";
bar._cancelPrompt();
if (sent.length !== 1 || sent[0].cancel !== true || sent[0].id !== "p9" || "text" in sent[0]) { console.log(JSON.stringify(sent)); process.exit(2); }
if (!bar.els.promptbar.hidden || bar._promptId !== null) process.exit(3);
bar._cancelPrompt();
if (sent.length !== 1) process.exit(4);
console.log("ok");
""", encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    js = (ASSETS / "js" / "input.js").read_text()
    assert 'this._answerPrompt("")' not in js                               # Stop, Cancel and Esc all cancel


def test_the_cli_menus_first_time_setup_is_the_interview(cfg, monkeypatch):
    """source: owner 2026-10-27 "the '/onboard' and cli onboard are different" — xlii onboard → 1 runs the same interview as /onboard"""
    import argparse

    from xlii.cmds.provision import onboard as cmd

    monkeypatch.setattr(cmd.console, "input", lambda *_a, **_k: "1")
    assert cmd._lifecycle_menu({}) == cmd.MODE_INTERVIEW
    ran = []
    monkeypatch.setattr(OI, "run", lambda runner, **kw: ran.append(type(runner).__name__))
    monkeypatch.setattr(cmd, "_is_interactive", lambda: True)
    monkeypatch.setattr(cmd, "_wants_lifecycle_menu", lambda args: True)
    monkeypatch.setattr(cmd, "_lifecycle_menu", lambda state: cmd.MODE_INTERVIEW)
    parser = argparse.ArgumentParser()
    from xlii.cmds.provision.register import register

    sub = parser.add_subparsers(dest="cmd")
    register(sub)
    args = parser.parse_args(["onboard"])
    # the terminal draws the interview as cards (owner 2026-11-08: "terminal install onboard first")
    assert cmd.cmd_onboard(args) == 0 and ran == ["CardRunner"]
