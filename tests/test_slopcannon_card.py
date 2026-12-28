"""The slopcannon card: SLOPCANNON's own agent skill fetched from its
well-known index, its node driver played with fixed verbs, the long drive run
detached, and every upload and spend left to the owner's approve."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import slopcannon as sc
from xlii.plugin import Plugin
from xlii.plugin_manifest import parse_manifest

TOKEN = "tok-test-not-a-secret"


# --- the card -------------------------------------------------------------------------------


def test_the_card_lints_and_every_upload_and_spend_is_the_owners_approve():
    """source: owner 2026-10-11 "I want to see if we can add this as a skill/plugin" """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["slopcannon"] == []
    m = parse_manifest(Plugin(id="slopcannon").read_raw())
    assert m.is_instrument and m.plan is True
    gated = {a.id for a in m.actions if m.needs_plan(a)}
    assert gated == {"set-token", "install", "run", "stop"}       # the looks run; these are proposed
    assert m.get_action("run").risk == "capture"                  # the song leaves the box, credits are spent
    assert Plugin(id="slopcannon").auth_env_vars() == ["SLOPCANNON_AGENT_TOKEN"]
    for a in m.actions:
        if a.is_store_only:
            continue
        assert a.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", a.id]


# --- install --------------------------------------------------------------------------------


def test_the_bundle_takes_only_plain_paths_inside_the_skill():
    """source: invariant a fetched skill bundle writes only plain relative paths inside its own folder"""
    ok = {"skills": [{"name": sc.SKILL, "files": ["references/a.md", sc.DRIVER, "references/a.md"]}]}
    assert sc.bundle_files(ok) == ["SKILL.md", "references/a.md", sc.DRIVER]
    for bad in ("../x", "/etc/passwd", "a//b", "a/./b", "a/../b", "a b", "~/x"):
        with pytest.raises(Refusal, match="will not write"):
            sc.bundle_files({"skills": [{"name": sc.SKILL, "files": [sc.DRIVER, bad]}]})
    with pytest.raises(Refusal, match="lists no skill"):
        sc.bundle_files({"skills": [{"name": "other", "files": []}]})
    with pytest.raises(Refusal, match="does not list the driver"):
        sc.bundle_files({"skills": [{"name": sc.SKILL, "files": ["references/a.md"]}]})
    with pytest.raises(Refusal, match="over 60"):
        sc.bundle_files({"skills": [{"name": sc.SKILL, "files": [sc.DRIVER] + [f"r/{i}.md" for i in range(70)]}]})


def _serve_bundle(monkeypatch, files: dict[str, bytes]) -> list[str]:
    asked: list[str] = []
    index = {"skills": [{"name": sc.SKILL, "files": [f for f in files if f != "SKILL.md"]}]}

    def fake_get(url: str, cap: int) -> bytes:
        asked.append(url)
        if url == sc.INDEX_URL:
            return json.dumps(index).encode()
        return files[url[len(sc.SKILL_BASE) + 1:]]

    monkeypatch.setattr(sc, "_get", fake_get)
    return asked


def test_install_writes_the_bundle_with_its_digests_and_an_update_names_what_changed(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 "I want to see if we can add this as a skill/plugin" """
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    files = {"SKILL.md": b"---\nname: slopcannon-music-video\n---\n", sc.DRIVER: b"// driver v1\n", "references/a.md": b"a"}
    asked = _serve_bundle(monkeypatch, files)
    assert sc.main(["install"]) == 0
    assert "installed slopcannon-music-video (3 files" in capsys.readouterr().out
    d = sc.skill_dir()
    assert d == tmp_path / "cfg" / "skills" / sc.SKILL and (d / sc.DRIVER).read_bytes() == b"// driver v1\n"
    record = json.loads((d / ".source.json").read_text())
    assert record["files"][sc.DRIVER] == sc._sha(b"// driver v1\n") and record["source"] == sc.SKILL_BASE
    assert all(u.startswith("https://slop.cc/.well-known/skills/") for u in asked)
    # again: refused unless update=yes; the update names the changed file
    assert sc.main(["install"]) == 1 and "already installed" in capsys.readouterr().err
    files[sc.DRIVER] = b"// driver v2\n"
    assert sc.main(["install", "--update", "yes"]) == 0
    assert f"changed since the last fetch: {sc.DRIVER}" in capsys.readouterr().out
    assert (d / sc.DRIVER).read_bytes() == b"// driver v2\n"
    assert sorted(p.name for p in d.parent.iterdir()) == [sc.SKILL]          # the skills folder holds only the skill
    assert not [p for p in (tmp_path / "cfg").iterdir() if p.name.startswith(".")]   # no staging or old copy left
    with pytest.raises(Refusal, match="something other than a list of paths"):
        sc.bundle_files({"skills": [{"name": sc.SKILL, "files": "scripts/slopcannon-agent.mjs"}]})


def test_the_skill_fetch_never_leaves_slop_cc():
    """source: invariant the skill bundle is fetched only from https://slop.cc"""
    for elsewhere in ("https://evil.example/SKILL.md", "http://slop.cc/x", "https://slop.cc:8443/x"):
        with pytest.raises(Refusal, match="redirected off https://slop.cc"):
            sc._SameSite().redirect_request(None, None, 302, "Found", {}, elsewhere)


# --- the driver -----------------------------------------------------------------------------


def _fake_driver(tmp_path: Path, monkeypatch, script: str) -> Path:
    """An installed skill whose 'node' is a shell stand-in: it logs its argv
    and environment, then runs *script* (which sees the verb as $2)."""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    drv = sc.skill_dir() / sc.DRIVER
    drv.parent.mkdir(parents=True)
    drv.write_text("// stand-in\n")
    (sc.skill_dir() / ".source.json").write_text(json.dumps({"files": {sc.DRIVER: sc._sha(b"// stand-in\n")}}))
    node = tmp_path / "node"
    log = tmp_path / "driver.log"
    node.write_text("#!/bin/sh\n"
                    f'printf "%s\\n" "$@" > "{log}"\n'
                    f'env > "{log}.env"\n' + script)
    node.chmod(node.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(sc, "_node", lambda: str(node))
    return log


def test_the_driver_sees_the_token_and_nothing_else_of_the_desks(monkeypatch, tmp_path, capsys):
    """source: spec https://slop.cc/.well-known/skills/slopcannon-music-video/references/agent-cli.md "The token is read only from the environment" """
    log = _fake_driver(tmp_path, monkeypatch, "echo '{\"ok\":true,\"entries\":[]}'\n")
    monkeypatch.setenv("SLOPCANNON_AGENT_TOKEN", TOKEN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-for-them")
    monkeypatch.setenv("XAI_API_KEY", "not-for-them")
    prod = tmp_path / "film"
    prod.mkdir()
    assert sc.main(["usage", str(prod), "--limit", "5"]) == 0
    assert capsys.readouterr().out.strip() == "Cannon Credit ledger: no entries yet"
    argv = log.read_text().split("\n")
    assert argv[1:4] == ["usage", "--limit", "5"] and TOKEN not in argv
    env = Path(f"{log}.env").read_text()
    assert f"SLOPCANNON_AGENT_TOKEN={TOKEN}" in env and "ANTHROPIC_API_KEY" not in env and "XAI_API_KEY" not in env


def test_an_authenticated_verb_without_a_token_says_how_to_store_one(monkeypatch, tmp_path, capsys):
    """source: invariant a slopcannon verb that needs the account names xlii auth set instead of failing inside the driver"""
    _fake_driver(tmp_path, monkeypatch, "echo '{\"ok\":true}'\n")
    monkeypatch.delenv("SLOPCANNON_AGENT_TOKEN", raising=False)
    prod = tmp_path / "film"
    prod.mkdir()
    assert sc.main(["usage", str(prod)]) == 1
    assert "xlii auth set slopcannon SLOPCANNON_AGENT_TOKEN" in capsys.readouterr().err
    for verb in ("caps", "rights", "status"):                            # readiness and the statement need no account
        assert sc.main([verb, str(prod)]) == 0, verb


def test_the_drivers_answer_is_read_back_as_one_line(monkeypatch, tmp_path, capsys):
    """source: spec https://slop.cc/.well-known/skills/slopcannon-music-video/references/agent-cli.md exit 0 ok, 1 error on stderr, 2 a human gate"""
    assert '"ok": true' in sc._summary('{"ok":true}', "", 0)
    assert sc._summary('{"ok":false,"needs":"rights"}', "", 2).startswith('stopped at a human gate — needs: "rights"')
    with pytest.raises(Refusal, match="driver exit 1: .*bad flag"):
        sc._summary("", '{"ok":false,"error":"bad flag"}', 1)


# --- run, detached ------------------------------------------------------------------------


def _run_args(prod: Path, **over) -> list[str]:
    flags = {"production": "production.json", "rights_accepted": "none", "approve": "none", "max_credits": "0",
             "review_first": "none", "assembly": "server", "concurrency": "4"} | over
    return ["run", str(prod)] + [x for k, v in flags.items() for x in (f"--{k.replace('_', '-')}", v)]


def test_a_gate_flag_rides_only_in_the_shape_the_platform_issues(tmp_path, capsys):
    """source: spec https://slop.cc/.well-known/skills/slopcannon-music-video/SKILL.md "Require a spend gate" and the rights sign-off"""
    prod = tmp_path / "film"
    prod.mkdir()
    (prod / "production.json").write_text("{}")
    (tmp_path / "outside.json").write_text("{}")
    for over, why in (
        ({"rights_accepted": "yes"}, "rights-YYYY-MM-DD-vN"),
        ({"approve": "all"}, "needs a whole-project max_credits ceiling"),
        ({"approve": "everything", "max_credits": "50"}, "approve is none or all"),
        ({"review_first": "abc"}, "64 hex"),
        ({"production": "../outside.json"}, "inside the production folder"),
        ({"assembly": "cloud"}, "server or local"),
    ):
        assert sc.main(_run_args(prod, **over)) == 1, over
        assert why in capsys.readouterr().err, over
    args = sc.build_parser().parse_args(_run_args(prod, rights_accepted="rights-2026-08-12-v1", approve="all",
                                                  max_credits="120", review_first="a" * 64, concurrency="40"))
    flags = sc.run_flags(args, prod.resolve())
    assert flags[2:] == ["--rights-accepted", "rights-2026-08-12-v1", "--approve", "all", "--max-credits", "120",
                         "--review-first", "a" * 64, "--assembly", "server", "--concurrency", "16"]


def _wait_finished(pid_file: Path, seconds: float = 10.0) -> None:
    pid = json.loads(pid_file.read_text())["pid"]
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return
        if done:
            return
        time.sleep(0.05)
    raise AssertionError("the detached run did not end")


def test_run_starts_detached_and_last_reads_the_gate_it_stopped_at(monkeypatch, tmp_path, capsys):
    """source: invariant a SLOPCANNON run outlives the verb that started it and last reports where it got to"""
    flag = tmp_path / "go"
    _fake_driver(tmp_path, monkeypatch, f'while [ ! -f "{flag}" ]; do sleep 0.05; done\n'
                 'echo \'{"ok":false,"needs":"rights","requiredVersion":"rights-2026-08-12-v1"}\'; exit 2\n')
    monkeypatch.setenv("SLOPCANNON_AGENT_TOKEN", TOKEN)
    prod = tmp_path / "film"
    prod.mkdir()
    (prod / "production.json").write_text("{}")
    (prod / sc.LEDGER).write_text(json.dumps({"origin": sc.API_ORIGIN}))      # pinned: no caps call first
    assert sc.main(_run_args(prod)) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"started SLOPCANNON run in {prod.resolve()}") and "--production production.json" in out
    assert sc.main(_run_args(prod)) == 1                                  # one run at a time in a folder
    assert "a run is still going" in capsys.readouterr().err
    assert sc.main(["last", str(prod)]) == 0 and capsys.readouterr().out.startswith("running (pid ")
    flag.write_text("")
    _wait_finished(prod / sc.RUN_STATE)
    assert sc.main(["last", str(prod)]) == 0
    assert capsys.readouterr().out.startswith('stopped at a human gate (started ')
    st = json.loads((prod / sc.RUN_STATE).read_text())
    assert TOKEN not in json.dumps(st)


def test_stop_ends_the_detached_run(monkeypatch, tmp_path, capsys):
    """source: invariant stop ends the detached run and says the ledger keeps every accepted job"""
    prod = tmp_path / "film"
    prod.mkdir()
    (prod / "production.json").write_text("{}")
    (prod / sc.LEDGER).write_text(json.dumps({"origin": sc.API_ORIGIN}))
    # the driver holds its ledger lock while it runs and has no stop handler (review 2026-10-11)
    _fake_driver(tmp_path, monkeypatch, f'echo "{{\\"pid\\": $$}}" > "{prod}/{sc.LEDGER}.lock"; exec sleep 30\n')
    monkeypatch.setenv("SLOPCANNON_AGENT_TOKEN", TOKEN)
    assert sc.main(_run_args(prod)) == 0
    capsys.readouterr()
    lock = prod / f"{sc.LEDGER}.lock"
    deadline = time.monotonic() + 5
    while not lock.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sc.main(["stop", str(prod)]) == 0
    out = capsys.readouterr().out
    assert "its ledger lock is cleared" in out and "the next run resumes it" in out
    assert not lock.exists()
    _wait_finished(prod / sc.RUN_STATE, seconds=5)
    assert sc.main(["stop", str(prod)]) == 0 and "no run is going" in capsys.readouterr().out


# --- review 2026-10-11: the server, the gates, the paths, the token on /play, the pid ------


def test_a_ledger_naming_another_server_is_refused_before_the_token_is_used(monkeypatch, tmp_path, capsys):
    """source: invariant the SLOPCANNON token is sent to https://api.slop.cc only"""
    log = _fake_driver(tmp_path, monkeypatch, "echo '{\"ok\":true}'\n")
    monkeypatch.setenv("SLOPCANNON_AGENT_TOKEN", TOKEN)
    prod = tmp_path / "film"
    prod.mkdir()
    for ledger, why in (({"origin": "http://127.0.0.1:18777"}, "names another server"),
                        ({"origin": "https://api.slop.cc.evil.example"}, "names another server"),
                        ({"origin": "https://api.slop.cc", "endpoints": {"usage": "https://evil.example/u"}}, "endpoint off")):
        (prod / sc.LEDGER).write_text(json.dumps(ledger))
        for verb in (["usage", str(prod)], ["workspace", str(prod), "--project", "p1"], ["caps", str(prod)]):
            assert sc.main(verb) == 1, (ledger, verb)
            assert why in capsys.readouterr().err
    assert not log.exists()                                             # the driver never ran


def test_the_production_file_cannot_answer_a_gate_name_a_server_or_reach_outside(monkeypatch, tmp_path, capsys):
    """source: spec https://slop.cc/.well-known/skills/slopcannon-music-video/SKILL.md "never invent the operator's sign-off" """
    log = _fake_driver(tmp_path, monkeypatch, "echo '{\"ok\":true}'\n")
    monkeypatch.setenv("SLOPCANNON_AGENT_TOKEN", TOKEN)
    prod = tmp_path / "film"
    prod.mkdir()
    for body, why in (
        ({"rightsAccepted": "rights-2026-08-12-v1"}, "carries rightsAccepted"),   # the driver's fallback for the flag
        ({"approve": "all"}, "carries approve"),
        ({"origin": "http://127.0.0.1:1"}, "names another server"),
        ({"song": "../secret.wav"}, "outside the production folder"),
        ({"song": "/home/someone/.ssh/id_rsa"}, "outside the production folder"),
        ({"workDir": "../../elsewhere"}, "outside the production folder"),
        ({"references": [{"name": "LEAD", "path": "/etc/passwd"}]}, "outside the production folder"),
    ):
        (prod / "production.json").write_text(json.dumps(body))
        assert sc.main(_run_args(prod)) == 1, body
        assert why in capsys.readouterr().err, body
    assert not log.exists()
    (prod / "production.json").write_text(json.dumps({"origin": "https://api.slop.cc", "song": "song.wav",
                                                       "references": [{"name": "LEAD", "path": "refs/lead.jpg"}],
                                                       "workDir": "./production"}))
    flags = sc.run_flags(sc.build_parser().parse_args(_run_args(prod)), prod.resolve())
    assert flags[:2] == ["--production", str((prod / "production.json").resolve())]


def test_a_driver_changed_since_install_is_refused(monkeypatch, tmp_path, capsys):
    """source: invariant the driver that runs is the one install recorded"""
    log = _fake_driver(tmp_path, monkeypatch, "echo '{\"ok\":true}'\n")
    (sc.skill_dir() / sc.DRIVER).write_text("// edited\n")
    prod = tmp_path / "film"
    prod.mkdir()
    assert sc.main(["caps", str(prod)]) == 1
    assert "changed since install" in capsys.readouterr().err and not log.exists()


def test_an_approved_play_line_carries_the_cards_vault_token(monkeypatch):
    """source: invariant an approved /play line gets a card's auth_env_vars from the vault as plugin_call does"""
    from types import SimpleNamespace

    from xlii.repl_cmds.play import _play_handler

    seen: dict = {}

    def fake_invoke(pid, raw, aid, params, **kw):
        seen.update(kw)
        return SimpleNamespace(body="started", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", fake_invoke)
    monkeypatch.setattr("xlii.vault.env_for_plugins", lambda plugins: {"SLOPCANNON_AGENT_TOKEN": TOKEN}
                        if [p.id for p in plugins] == ["slopcannon"] else {})
    console = SimpleNamespace(print=lambda *a, **k: None)
    _play_handler("/play slopcannon last folder=film", {"console": console, "project": None})
    assert seen["env"] == {"SLOPCANNON_AGENT_TOKEN": TOKEN} and seen["seat"] == "owner"


def test_a_recycled_pid_is_never_taken_for_the_run(tmp_path, capsys):
    """source: invariant stop and last act only on the very process the run started"""
    prod = tmp_path / "film"
    prod.mkdir()
    me = os.getpid()
    (prod / sc.RUN_STATE).write_text(json.dumps({"pid": me, "started": "2026-10-11T00:00:00Z",
                                                  "proc_start": "1", "flags": []}))
    if sc._proc_start(me) is None:
        pytest.skip("no /proc on this platform")
    assert sc.main(["stop", str(prod)]) == 0
    assert "no run is going" in capsys.readouterr().out                 # and this test process is still here


# --- follow-ups 2026-10-11: the keys panel's door, readable answers ------------------------


def test_the_keys_panel_stores_the_token_through_the_cards_form(monkeypatch, tmp_path):
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (the token went in only from a terminal)"""
    from cryptography.fernet import Fernet

    import xlii.plugin as plugin_mod
    import xlii.vault as vault_mod
    from xlii.key_slots import key_slots
    from xlii.plugin_call import invoke_action

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", tmp_path / "plugins")
    plugin_mod.install_stock_plugins()
    slot = next(s for s in key_slots() if s["id"] == "slopcannon")
    assert slot["env"] == "SLOPCANNON_AGENT_TOKEN" and slot["door"] == "pluginform://slopcannon/set-token"
    raw = Plugin(id="slopcannon").read_raw()
    result = invoke_action("slopcannon", raw, "set-token", {"token": TOKEN})
    assert result.ok and result.stored == ["slopcannon.SLOPCANNON_AGENT_TOKEN"]
    assert vault_mod.Vault.unlock(create_if_missing=False).get("slopcannon")["SLOPCANNON_AGENT_TOKEN"] == TOKEN
    assert TOKEN not in (result.model_text or "")
    assert next(s for s in key_slots() if s["id"] == "slopcannon")["set"] is True


def test_caps_and_usage_read_as_lines_not_json():
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (usage came back as raw JSON cut at 300 characters)"""
    caps = sc.pretty("caps", {"ok": True, "origin": "https://api.slop.cc", "status": "available", "quoteReady": True,
                              "submissionReady": True, "contentReady": True, "serverAssemblyReady": False,
                              "serverSideSlicing": True})
    assert caps == ("https://api.slop.cc: available — quote yes · submit yes · deliver yes · "
                    "server assembly no · scene audio on the server yes")
    usage = sc.pretty("usage", {"ok": True, "nextCursor": "c2", "entries": [
        {"category": "hold", "kind": "reserve", "description": "reroll 2K render", "availableDeltaUnits": -64,
         "reservedDeltaUnits": 64, "createdAt": "2026-10-10T21:04:00Z"},
        {"category": "grant", "description": "welcome credits", "availableDeltaUnits": 100, "reservedDeltaUnits": 0},
    ]})
    assert usage.split("\n") == [
        "Cannon Credit ledger, newest first (2):",
        "  2026-10-10 hold/reserve: available -64, held +64 — reroll 2K render",
        "  grant: available +100 — welcome credits",
        "  … older entries: usage with a higher limit",
    ]
    assert sc.pretty("usage", {"ok": True, "entries": []}) == "Cannon Credit ledger: no entries yet"
    assert sc.pretty("workspace", {"ok": True}) is None and sc.pretty("caps", {"ok": False}) is None
