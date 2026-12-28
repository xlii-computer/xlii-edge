"""The self-host kit: Prosody + the xlii node + Caddy on one box
(proposals/xlii-remote.md, Docker — "clone, 2 env vars, up")."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parent.parent / "deploy" / "compose"


def _compose() -> dict:
    return yaml.safe_load((KIT / "compose.yaml").read_text())


def test_the_kit_is_three_services_and_the_state_is_on_volumes():
    """source: spec proposals/xlii-remote.md Docker (compose self-host kit: prosody + xlii-node + caddy; volume = the self)"""
    c = _compose()
    assert set(c["services"]) == {"caddy", "prosody", "xlii"}
    assert {"xlii-data", "prosody-data", "secrets", "caddy-data"} <= set(c["volumes"])
    assert "xlii-data:/data" in c["services"]["xlii"]["volumes"]


def test_the_node_reads_secrets_read_only_and_never_caddys_private_store():
    """source: live 2026-10-24 local trial (the node is not root; it trusts Caddy's CA through the public root Prosody publishes into secrets)"""
    vols = _compose()["services"]["xlii"]["volumes"]
    assert "secrets:/secrets:ro" in vols
    assert not any(v.startswith("caddy-data") for v in vols)


def test_two_env_vars_are_the_whole_setup():
    """source: spec proposals/xlii-remote.md Docker (self-hosting collapses to "clone, 2 env vars, up")"""
    env = (KIT / ".env.example").read_text()
    required = [ln.split("=")[0] for ln in env.splitlines()
                if ln and not ln.startswith("#") and ln.split("#")[0].split("=")[0]
                and env.find("# The two you must set:") < env.find(ln) < env.find("# Optional:")]
    assert required == ["XLII_DOMAIN", "ANTHROPIC_API_KEY"]


def test_a_local_trial_domain_is_not_localhost():
    """source: live 2026-10-24 local trial (c-ares pins *.localhost to 127.0.0.1, so the node never reached Prosody; fabric.test did)"""
    env = (KIT / ".env.example").read_text()
    assert "fabric.test" in env and "not *.localhost" in env


@pytest.mark.parametrize("script", ["prosody/entrypoint.sh", "xlii/entrypoint.sh"])
def test_entrypoints_parse_as_posix_sh(script):
    """source: shape"""
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("no sh on PATH")
    r = subprocess.run([sh, "-n", str(KIT / script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_node_seeds_a_daemon_that_answers_only_the_owner():
    """source: invariant the kit's daemon.toml allows and owns only <owner>@<domain>; other JIDs are guests (co-admin slice 0)"""
    text = (KIT / "xlii" / "entrypoint.sh").read_text()
    assert 'allowed_jids = ["${OWNER}@${XLII_DOMAIN}"]' in text
    assert 'owner_jids = ["${OWNER}@${XLII_DOMAIN}"]' in text
    assert "XLII_DAEMON_KEY" in text                     # keyed launch stays on
