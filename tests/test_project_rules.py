"""Tests for glob-scoped project rules (terminal-native-toolkit Phase 5)."""

from __future__ import annotations

from pathlib import Path

from xlii.agent import Agent, SessionState
from xlii.project_rules import (
    current_scope_paths,
    extend_scope_from_dirty,
    load_rules,
    matching_rules,
    path_matches_glob,
    rules_addendum,
    scaffold_rules,
    to_project_relative,
)
from xlii.turn_prompt import effective_system_prompt


def _write_rule(rules_dir: Path, name: str, meta: str, body: str) -> None:
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / f"{name}.md").write_text(f"---\n{meta}\n---\n{body}\n", encoding="utf-8")


def test_path_matches_glob_directory_prefix():
    """source: shape"""
    assert path_matches_glob("frontend/app.tsx", "frontend/**")
    assert path_matches_glob("frontend/deep/x.js", "frontend/**")
    assert not path_matches_glob("backend/app.tsx", "frontend/**")


def test_path_matches_glob_fnmatch():
    """source: spec proposals/done/terminal-native-toolkit.md Phase 5 (glob-scoped project rules)"""
    assert path_matches_glob("src/foo.py", "*.py")
    assert path_matches_glob("src/foo.py", "src/*.py")
    assert not path_matches_glob("src/deep/foo.py", "src/*.py")
    assert not path_matches_glob("nested/src/foo.py", "src/*.py")


def test_path_matches_glob_double_star_cross_dirs():
    """source: spec proposals/done/terminal-native-toolkit.md Phase 5 (glob-scoped project rules)"""
    assert path_matches_glob("src/x.tsx", "src/**/*.tsx")
    assert path_matches_glob("src/a/b.tsx", "src/**/*.tsx")
    assert path_matches_glob("src/a/b/c.tsx", "src/**/*.tsx")
    assert path_matches_glob("c.py", "**/*.py")


def test_to_project_relative_preserves_dotfiles(tmp_path):
    """source: shape"""
    dot = tmp_path / ".github" / "ci.yml"
    dot.parent.mkdir()
    dot.write_text("x", encoding="utf-8")
    rel = to_project_relative(".github/ci.yml", tmp_path)
    assert rel == ".github/ci.yml"
    assert to_project_relative(str(dot), tmp_path) == ".github/ci.yml"
    assert to_project_relative("../outside", tmp_path) is None


def test_agent_effective_prompt_without_project():
    """source: spec proposals/done/terminal-native-toolkit.md Phase 5 (glob-scoped project rules)"""
    agent = Agent.__new__(Agent)
    agent.base_system_prompt = "BASE"
    agent.session = SessionState()
    agent.attached_docs = []
    agent.active_mode = None
    prompt = Agent._effective_system_prompt(agent)
    assert prompt == "BASE"


def test_load_rules_parses_globs_and_body(tmp_path):
    """source: shape"""
    rules = tmp_path / ".xlii" / "rules"
    _write_rule(rules, "fe", "globs: [frontend/**]", "Use React here.")
    _write_rule(rules, "global", "", "Always follow tests.")
    loaded = load_rules(tmp_path / ".xlii")
    by_name = {r.name: r for r in loaded}
    assert by_name["fe"].globs == ("frontend/**",)
    assert "React" in by_name["fe"].body
    assert by_name["global"].globs == ()


def test_matching_rules_respects_globs_and_always_apply(tmp_path):
    """source: shape"""
    rules = tmp_path / ".xlii" / "rules"
    _write_rule(rules, "fe", "globs: [frontend/**]", "fe rule")
    _write_rule(rules, "global", "", "global rule")
    loaded = load_rules(tmp_path / ".xlii")

    none = matching_rules(loaded, set())
    assert [r.name for r in none] == ["global"]

    fe = matching_rules(loaded, {"frontend/app.tsx"})
    assert {r.name for r in fe} == {"fe", "global"}


def test_rules_addendum_format(tmp_path):
    """source: shape"""
    rules = tmp_path / ".xlii" / "rules"
    _write_rule(rules, "global", "", "Ship small diffs.")
    text = rules_addendum(tmp_path / ".xlii", set())
    assert "[RULES]" in text
    assert "## global" in text
    assert "Ship small diffs." in text


def test_scope_paths_from_locker_and_dirty(tmp_path):
    """source: shape"""
    session = SessionState()
    root = tmp_path
    session.attached_files = [
        {"path": str(root / "frontend" / "app.tsx"), "enabled": True},
    ]
    scope = current_scope_paths(session, root)
    assert "frontend/app.tsx" in scope

    extend_scope_from_dirty(session, {"backend/api.py", "__rescan__"}, root)
    assert "backend/api.py" in session.scope_paths


def test_prompt_pipeline_includes_matched_rules(tmp_path):
    """source: spec proposals/done/terminal-native-toolkit.md Phase 5 (glob-scoped project rules)"""
    rules = tmp_path / ".xlii" / "rules"
    _write_rule(rules, "global", "", "Always test.")
    addendum = rules_addendum(tmp_path / ".xlii", set())
    prompt = effective_system_prompt("BASE\n\n" + addendum, [], None)
    assert "BASE" in prompt
    assert "[RULES]" in prompt
    assert "Always test." in prompt


def test_scaffold_rules_imports_agents_md(tmp_path):
    """source: shape"""
    (tmp_path / "AGENTS.md").write_text("# Agent guide\nBe careful.\n", encoding="utf-8")
    xli = tmp_path / ".xlii"
    notes = scaffold_rules(tmp_path, xli)
    assert any("AGENTS.md" in n for n in notes)
    dest = xli / "rules" / "agents.md"
    assert dest.is_file()
    assert "Be careful." in dest.read_text(encoding="utf-8")


def test_scaffold_rules_does_not_overwrite_existing_agents_import(tmp_path):
    """source: shape"""
    (tmp_path / "AGENTS.md").write_text("NEW\n", encoding="utf-8")
    xli = tmp_path / ".xlii"
    rules = xli / "rules"
    rules.mkdir(parents=True)
    (rules / "agents.md").write_text("OLD\n", encoding="utf-8")
    scaffold_rules(tmp_path, xli)
    assert (rules / "agents.md").read_text(encoding="utf-8") == "OLD\n"


def test_scope_unlocks_globbed_rule_on_next_prompt(tmp_path):
    """source: shape"""
    rules = tmp_path / ".xlii" / "rules"
    _write_rule(rules, "fe", "globs: [frontend/**]", "Frontend only.")
    session = SessionState()
    assert "Frontend only." not in rules_addendum(tmp_path / ".xlii", current_scope_paths(session, tmp_path))
    extend_scope_from_dirty(session, {"frontend/index.tsx"}, tmp_path)
    text = rules_addendum(tmp_path / ".xlii", current_scope_paths(session, tmp_path))
    assert "Frontend only." in text


# --------------------------------------------------------------------------- #
#  Antigravity's .agents/rules/*.md (proposals/antigravity-google-parity.md §1.3)
# --------------------------------------------------------------------------- #

def _agents_rules(root: Path) -> Path:
    return root / ".agents" / "rules"


def _four_triggers(root: Path) -> None:
    ag = _agents_rules(root)
    _write_rule(ag, "always", "trigger: always_on", "ALWAYS BODY")
    _write_rule(ag, "web", "trigger: glob\nglobs: *.tsx, src/**/*.ts", "WEB BODY")
    _write_rule(ag, "billing", "trigger: model_decision\ndescription: \"Use when touching invoices\"",
                "BILLING BODY")
    _write_rule(ag, "release", "trigger: manual\ndescription: cut a release", "RELEASE BODY")


def test_load_rules_reads_agents_rules_with_each_trigger(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (A0 gate: load_rules loads .agents/rules/*.md, each trigger handled)"""
    _four_triggers(tmp_path)
    by_name = {r.name: r for r in load_rules(tmp_path / ".xlii")}
    assert {n: r.trigger for n, r in by_name.items()} == {
        "always": "always_on", "web": "glob", "billing": "model_decision", "release": "manual"}
    assert by_name["web"].globs == ("*.tsx", "src/**/*.ts")          # comma-separated, as Antigravity writes them
    assert by_name["billing"].description == "Use when touching invoices"
    assert by_name["billing"].rel_path == ".agents/rules/billing.md"

    text = rules_addendum(tmp_path / ".xlii", set())
    assert "ALWAYS BODY" in text                                     # always_on: every turn
    assert "WEB BODY" not in text                                    # glob: nothing in scope
    assert "RELEASE BODY" not in text and "release" not in text      # manual: not attached
    assert "BILLING BODY" not in text                                # model_decision: index only
    assert "- billing: Use when touching invoices — `.agents/rules/billing.md`" in text
    assert "read_file" in text

    assert "WEB BODY" in rules_addendum(tmp_path / ".xlii", {"app/page.tsx"})
    assert "WEB BODY" in rules_addendum(tmp_path / ".xlii", {"src/a/b.ts"})


def test_attaching_a_rule_file_inlines_a_manual_or_model_decision_rule(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (trigger: manual ignored unless explicitly attached)"""
    _four_triggers(tmp_path)
    session = SessionState()
    session.attached_files = [
        {"path": str(_agents_rules(tmp_path) / "release.md"), "enabled": True},
        {"path": str(_agents_rules(tmp_path) / "billing.md"), "enabled": True},
    ]
    text = rules_addendum(tmp_path / ".xlii", current_scope_paths(session, tmp_path))
    assert "RELEASE BODY" in text and "BILLING BODY" in text
    assert "[RULES INDEX]" not in text                               # read in full: no index line left


def test_an_xlii_rule_wins_its_stem_over_an_agents_rule(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (deduplicated by stem after .xlii/rules/*.md)"""
    _write_rule(tmp_path / ".xlii" / "rules", "style", "", "XLII STYLE")
    _write_rule(_agents_rules(tmp_path), "style", "trigger: always_on", "AGENTS STYLE")
    rules = load_rules(tmp_path / ".xlii")
    assert [(r.name, r.body) for r in rules] == [("style", "XLII STYLE")]


def test_agents_rule_edge_triggers(tmp_path):
    """source: invariant a glob rule with no pattern never applies; an unknown trigger is manual; no trigger follows xlii's convention"""
    ag = _agents_rules(tmp_path)
    _write_rule(ag, "empty-glob", "trigger: glob", "EMPTY GLOB")
    _write_rule(ag, "typo", "trigger: allways", "TYPO BODY")
    _write_rule(ag, "plain", "", "PLAIN BODY")
    _write_rule(ag, "scoped", "globs: [docs/**]", "SCOPED BODY")
    _write_rule(ag, "hollow", "trigger: model_decision\ndescription:", "HOLLOW BODY")
    (ag / "README.md").write_text("---\ntrigger: always_on\n---\nREADME BODY\n", encoding="utf-8")
    by_name = {r.name: r for r in load_rules(tmp_path / ".xlii")}
    assert by_name["typo"].trigger == "manual" and by_name["plain"].trigger == "always_on"
    assert by_name["scoped"].trigger == "glob" and "README" not in by_name
    text = rules_addendum(tmp_path / ".xlii", {"docs/x.md", "a.py"})
    assert "EMPTY GLOB" not in text and "TYPO BODY" not in text
    assert "PLAIN BODY" in text and "SCOPED BODY" in text
    assert "- hollow: (no description) — `.agents/rules/hollow.md`" in text   # an empty key is no text


def test_xlii_only_addendum_is_unchanged(tmp_path):
    """source: invariant a project with no .agents/rules gets the same [RULES] text as before"""
    _write_rule(tmp_path / ".xlii" / "rules", "global", "", "Ship small diffs.")
    assert rules_addendum(tmp_path / ".xlii", set()) == (
        "[RULES] Project rules for files in scope this session (from `.xlii/rules/`; "
        "always-apply rules have no `globs:` frontmatter):\n\n## global\n\nShip small diffs.")


def test_agents_rules_follow_the_project_root_not_the_state_dir(tmp_path):
    """source: invariant .agents/rules is read from the project root, and a state dir that is not <root>/.xlii reads none unless the root is given"""
    _write_rule(_agents_rules(tmp_path), "always", "trigger: always_on", "ALWAYS BODY")
    elsewhere = tmp_path / "preview-state"
    assert load_rules(elsewhere) == []
    assert [r.name for r in load_rules(elsewhere, project_root=tmp_path)] == ["always"]


def test_agent_prompt_carries_agents_rules(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (the rules reach the seat's system prompt)"""
    from types import SimpleNamespace

    _four_triggers(tmp_path)
    agent = Agent.__new__(Agent)
    agent.base_system_prompt = "BASE"
    agent.session = SessionState()
    agent.attached_docs = []
    agent.active_mode = None
    agent.project = SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii")
    prompt = Agent._effective_system_prompt(agent)
    assert prompt.startswith("BASE") and "ALWAYS BODY" in prompt
    assert "`.agents/rules/billing.md`" in prompt and "BILLING BODY" not in prompt


def test_preview_prompt_reads_no_project_rules(tmp_path):
    """source: invariant `xlii code` preview opens a folder without adopting it — neither its .xlii/rules nor its .agents/rules reach the system prompt"""
    import shutil

    from xlii.sync import make_preview_project

    _write_rule(_agents_rules(tmp_path), "always", "trigger: always_on", "AGENTS ALWAYS")
    _write_rule(tmp_path / ".xlii" / "rules", "own", "", "XLII OWN")
    project = make_preview_project(tmp_path)
    try:
        agent = Agent.__new__(Agent)
        agent.base_system_prompt = "BASE"
        agent.session = SessionState()
        agent.attached_docs = []
        agent.active_mode = None
        agent.project = project
        prompt = Agent._effective_system_prompt(agent)
    finally:
        shutil.rmtree(project.state_dir_override, ignore_errors=True)
    assert prompt.startswith("BASE")
    assert "AGENTS ALWAYS" not in prompt and "XLII OWN" not in prompt and "[RULES" not in prompt


def test_a_bom_does_not_hide_a_rules_frontmatter(tmp_path):
    """source: invariant a UTF-8 BOM before the opening --- leaves the trigger and globs as written, in both rule folders"""
    ag = _agents_rules(tmp_path)
    ag.mkdir(parents=True)
    (ag / "bom.md").write_text("\ufeff---\ntrigger: manual\n---\nBOM MANUAL BODY\n", encoding="utf-8")
    own = tmp_path / ".xlii" / "rules"
    own.mkdir(parents=True)
    (own / "web.md").write_text("\ufeff---\nglobs: [web/**]\n---\nBOM WEB BODY\n", encoding="utf-8")
    by_name = {r.name: r for r in load_rules(tmp_path / ".xlii")}
    assert by_name["bom"].trigger == "manual" and by_name["bom"].body == "BOM MANUAL BODY"
    assert by_name["web"].globs == ("web/**",) and by_name["web"].body == "BOM WEB BODY"
    text = rules_addendum(tmp_path / ".xlii", {"a/b.py"})
    assert text == ""                                                # nothing in scope, nothing inlined
    assert "BOM WEB BODY" in rules_addendum(tmp_path / ".xlii", {"web/x.ts"})


def test_an_unreadable_agents_rule_fails_closed(tmp_path):
    """source: invariant an .agents rule whose frontmatter never closes is manual, and a file that is not UTF-8 is skipped rather than breaking the prompt"""
    ag = _agents_rules(tmp_path)
    ag.mkdir(parents=True)
    (ag / "open.md").write_text("---\ntrigger: manual\nOPEN BODY\n", encoding="utf-8")
    (ag / "latin.md").write_bytes(b"---\ntrigger: always_on\n---\nLATIN \xe9 BODY\n")
    _write_rule(ag, "fine", "trigger: always_on", "FINE BODY")
    by_name = {r.name: r for r in load_rules(tmp_path / ".xlii")}
    assert by_name["open"].trigger == "manual" and "latin" not in by_name
    text = rules_addendum(tmp_path / ".xlii", set())
    assert "FINE BODY" in text and "OPEN BODY" not in text and "LATIN" not in text


def test_scaffold_rules_imports_gemini_md(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (scaffold_rules imports GEMINI.md alongside AGENTS.md)"""
    (tmp_path / "AGENTS.md").write_text("Agents guide.\n", encoding="utf-8")
    (tmp_path / "GEMINI.md").write_text("Gemini guide.\n", encoding="utf-8")
    xli = tmp_path / ".xlii"
    notes = scaffold_rules(tmp_path, xli)
    assert "rules: imported GEMINI.md → .xlii/rules/gemini.md" in notes
    assert "Gemini guide." in (xli / "rules" / "gemini.md").read_text(encoding="utf-8")
    assert "Agents guide." in (xli / "rules" / "agents.md").read_text(encoding="utf-8")


def test_scaffold_rules_imports_one_guide_under_two_names_once(tmp_path):
    """source: invariant a GEMINI.md that is the same file as AGENTS.md is not imported twice"""
    (tmp_path / "AGENTS.md").write_text("One guide.\n", encoding="utf-8")
    (tmp_path / "GEMINI.md").symlink_to("AGENTS.md")
    xli = tmp_path / ".xlii"
    notes = scaffold_rules(tmp_path, xli)
    assert not (xli / "rules" / "gemini.md").exists()
    assert [n for n in notes if "imported" in n] == ["rules: imported AGENTS.md → .xlii/rules/agents.md"]


def test_the_index_path_opens_with_read_file(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.3 (a model_decision rule's index line is the seat's way to the full rule)"""
    from xlii import tools
    from tests.helpers import make_tool_ctx

    _four_triggers(tmp_path)
    text = rules_addendum(tmp_path / ".xlii", set())
    rel = text.split("— `", 1)[1].split("`", 1)[0]
    assert rel == ".agents/rules/billing.md"
    got = tools.t_read_file(make_tool_ctx(tmp_path), {"path": rel})
    assert not got.is_error and "BILLING BODY" in got.content
