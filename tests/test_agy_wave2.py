"""Tests for Antigravity Wave 2 integration (proposals/antigravity-google-parity.md):
- `.agents/skills.json` and `~/.gemini/config/skills.json` (`entries`, `inherits`
  with `include_only` and `exclude` glob filters, disabled entries, cycle guard)
- `export_agy_plugin`, `/agy plugin`, and `xlii agy plugin` exporting
  `.agents/plugins/xlii/` (`plugin.json`, `mcp_config.json`, `hooks.json`,
  `rules/AGENTS.md`).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from tests.helpers import FakeConsole
from xlii.cli import build_parser
from xlii.commands import dispatch_repl_command
from xlii.harness.mcp_context import export_agy_plugin
from xlii.repl_cmds import register_all
from xlii.skills import load_skills

register_all()


def _write_skill(base_dir: Path, name: str, desc: str, body: str = "steps") -> Path:
    d = base_dir / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n", encoding="utf-8"
    )
    return d


# source: spec proposals/antigravity-google-parity.md (.agents/skills.json inherits with include_only and exclude globs)
def test_skills_json_inherits_with_include_only_and_exclude_globs(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    shared = tmp_path / "shared-kit"
    _write_skill(shared / "skills", "release-cut", "Cut a release")
    _write_skill(shared / "skills", "release-deprecated", "Old release flow")
    _write_skill(shared / "skills", "lint-pack", "Lint a pack")
    _write_skill(shared / "skills", "unrelated-tool", "Unrelated")

    proj = tmp_path / "proj"
    (proj / ".agents").mkdir(parents=True)
    (proj / ".agents" / "skills.json").write_text(
        json.dumps(
            {
                "inherits": [
                    {
                        "path": "../shared-kit",
                        "include_only": ["release-*", "lint-*"],
                        "exclude": ["*-deprecated"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    skills = load_skills(proj, import_foreign=True)
    assert "release-cut" in skills and skills["release-cut"].scope == "agents"
    assert "lint-pack" in skills and skills["lint-pack"].scope == "agents"
    assert "release-deprecated" not in skills
    assert "unrelated-tool" not in skills


# source: spec proposals/antigravity-google-parity.md (skills.json entries add/alias skills and disable sibling skills)
def test_skills_json_entries_add_override_and_disable_skills(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    ext = home / "my-kit"
    _write_skill(ext, "raw-skill", "External skill via tilde path", "ext body")

    proj = tmp_path / "proj"
    _write_skill(proj / ".agents" / "skills", "keep-me", "Kept skill")
    _write_skill(proj / ".agents" / "skills", "drop-me", "Disabled skill")

    (proj / ".agents" / "skills.json").write_text(
        json.dumps(
            {
                "entries": {
                    "drop-me": {"enabled": False},
                    "aliased-skill": {"path": "~/my-kit/raw-skill", "enabled": True},
                }
            }
        ),
        encoding="utf-8",
    )

    skills = load_skills(proj, import_foreign=True)
    assert "keep-me" in skills
    assert "drop-me" not in skills
    assert "aliased-skill" in skills
    assert skills["aliased-skill"].description == "External skill via tilde path"
    assert skills["aliased-skill"].scope == "agents"


# source: invariant circular inherits in skills.json terminate without infinite recursion
def test_skills_json_circular_inherits_terminate_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    a = tmp_path / "a"
    b = tmp_path / "b"
    _write_skill(a / "skills", "skill-a", "From A")
    _write_skill(b / "skills", "skill-b", "From B")
    (a / "skills.json").write_text(json.dumps({"inherits": ["../b/skills.json"]}), encoding="utf-8")
    (b / "skills.json").write_text(json.dumps({"inherits": ["../a/skills.json"]}), encoding="utf-8")

    proj = tmp_path / "proj"
    (proj / ".agents").mkdir(parents=True)
    (proj / ".agents" / "skills.json").write_text(
        json.dumps({"inherits": ["../a/skills.json"]}), encoding="utf-8"
    )

    skills = load_skills(proj, import_foreign=True)
    assert "skill-a" in skills and "skill-b" in skills


# source: spec proposals/antigravity-google-parity.md (export_agy_plugin writes .agents/plugins/xlii bundle)
def test_export_agy_plugin_writes_manifest_mcp_hooks_and_rules(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Custom Project Rules\nRun the gate.\n", encoding="utf-8")
    pdir = export_agy_plugin(tmp_path)
    assert pdir == tmp_path / ".agents" / "plugins" / "xlii"

    manifest = json.loads((pdir / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "xlii"
    assert manifest["mcpConfig"] == "mcp_config.json"
    assert manifest["hooks"] == "hooks.json"
    assert manifest["rules"] == ["rules/AGENTS.md"]

    mcp_cfg = json.loads((pdir / "mcp_config.json").read_text(encoding="utf-8"))
    assert "xlii-deep-contexts" in mcp_cfg["mcpServers"]
    ws_mcp = json.loads((tmp_path / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    assert "xlii-deep-contexts" in ws_mcp["mcpServers"]

    hooks = json.loads((pdir / "hooks.json").read_text(encoding="utf-8"))
    pre = hooks["hooks"]["PreToolUse"][0]
    assert "run_command" in pre["matcher"]
    assert pre["hooks"][0]["command"] == "bash scripts/pr_gate_hook.sh"

    rules_txt = (pdir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Custom Project Rules" in rules_txt


# source: spec proposals/antigravity-google-parity.md (/agy plugin and xlii agy plugin export the bundle)
def test_slash_agy_plugin_and_cli_agy_plugin_export_bundle(tmp_path):
    console = FakeConsole()
    state = SimpleNamespace(
        project=SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii"),
        agent=None,
    )
    ctx = {"console": console, "state": state, "command_scope": "code"}
    assert dispatch_repl_command("/agy plugin", ctx) is True
    assert "exported Antigravity plugin bundle" in console.text
    assert (tmp_path / ".agents" / "plugins" / "xlii" / "plugin.json").is_file()

    proj2 = tmp_path / "proj2"
    proj2.mkdir()
    args = build_parser().parse_args(["agy", "plugin", "--project", str(proj2)])
    assert args.func(args) == 0
    assert (proj2 / ".agents" / "plugins" / "xlii" / "plugin.json").is_file()
    assert "xlii-deep-contexts" in (proj2 / ".agents" / "plugins" / "xlii" / "rules" / "AGENTS.md").read_text()
