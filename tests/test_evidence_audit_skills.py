"""Evidence-led investigation and CI/test-audit stock skills."""

from types import SimpleNamespace

from xlii.commands import dispatch_repl_command
from xlii.repl_cmds import register_all
from xlii.skills import SKILL_ATTACH_PREFIX, load_skills, stock_skills_dir
from tests.helpers import FakeConsole

register_all()


class _Owner:
    def __init__(self, root):
        self.project = SimpleNamespace(project_root=root)
        self.attached_docs: list[tuple[str, str]] = []
        self.agent = SimpleNamespace(
            model_override=None,
            session=SimpleNamespace(model_pin_stack=[]),
        )

    def attach_doc(self, name, content):
        if not any(n == name for n, _ in self.attached_docs):
            self.attached_docs.append((name, content))

    def detach_doc(self, name):
        before = len(self.attached_docs)
        self.attached_docs = [(n, c) for n, c in self.attached_docs if n != name]
        return len(self.attached_docs) < before


def _ctx(root):
    return {"console": FakeConsole(), "state": _Owner(root), "command_scope": "code"}


def _write_override(base, name, description, body):
    skill_dir = base / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n{body}\n",
        encoding="utf-8",
    )


def test_evidence_led_investigation_stock_discovery():
    """source: spec proposals/evidence-audit-skills.md E1"""
    path = stock_skills_dir() / "evidence-led-investigation" / "SKILL.md"
    assert path.is_file()
    skill = load_skills(import_foreign=False)["evidence-led-investigation"]
    assert skill.scope == "stock"
    assert skill.name == "evidence-led-investigation"
    assert skill.model_invocable
    assert "broad investigations" in skill.description
    assert "runtime corroboration" in skill.description


def test_evidence_led_investigation_attach_detach(tmp_path):
    """source: spec proposals/evidence-audit-skills.md E1"""
    ctx = _ctx(tmp_path)
    ctx["state"].attach_doc("notes", "keep this document")
    attachment = SKILL_ATTACH_PREFIX + "evidence-led-investigation"

    assert dispatch_repl_command("/skill evidence-led-investigation", ctx) is True
    docs = dict(ctx["state"].attached_docs)
    assert "Make a question checklist" in docs[attachment]

    assert dispatch_repl_command("/skill off evidence-led-investigation", ctx) is True
    assert attachment not in dict(ctx["state"].attached_docs)
    assert dict(ctx["state"].attached_docs)["notes"] == "keep this document"


def test_evidence_led_investigation_override_precedence_unchanged(tmp_path, monkeypatch):
    """source: spec proposals/evidence-audit-skills.md E1"""
    name = "evidence-led-investigation"
    config = tmp_path / "config"
    monkeypatch.setenv("XLII_CONFIG_DIR", str(config))
    _write_override(config / "skills", name, "global override", "global body")
    assert load_skills(tmp_path, import_foreign=False)[name].scope == "global"

    _write_override(tmp_path / ".xlii" / "skills", name, "project override", "project body")
    skill = load_skills(tmp_path, import_foreign=False)[name]
    assert skill.scope == "project"
    assert skill.description == "project override"
    assert "project body" in skill.body


def test_investigation_two_question_acceptance_preserves_evidence_gap():
    """source: spec proposals/evidence-audit-skills.md E1
    Procedure acceptance for two questions where one lacks runtime evidence."""
    skill = load_skills(import_foreign=False)["evidence-led-investigation"]
    body = " ".join(skill.body.split())
    for required in (
        "Make a question checklist",
        "Reuse before repeating",
        "Work summary-first",
        "observation + citation · inference · unknowns · search boundary",
        "Static inspection proves static facts, not observed execution",
        "`answered`, `partially answered`, or `unresolved`",
        "never mark it `answered`",
        "Scope and baseline",
        "Question ledger (answered / partially answered / unresolved)",
        "Limits and remaining unknowns",
    ):
        assert required in body


def test_ci_and_test_audit_stock_discovery():
    """source: spec proposals/evidence-audit-skills.md E2"""
    path = stock_skills_dir() / "ci-and-test-audit" / "SKILL.md"
    assert path.is_file()
    skill = load_skills(import_foreign=False)["ci-and-test-audit"]
    assert skill.scope == "stock"
    assert skill.name == "ci-and-test-audit"
    assert skill.model_invocable
    assert "suspicious green tests" in skill.description
    assert "suite-efficiency" in skill.description


def test_ci_and_test_audit_attach_detach(tmp_path):
    """source: spec proposals/evidence-audit-skills.md E2"""
    ctx = _ctx(tmp_path)
    ctx["state"].attach_doc("notes", "keep this document")
    attachment = SKILL_ATTACH_PREFIX + "ci-and-test-audit"

    assert dispatch_repl_command("/skill ci-and-test-audit", ctx) is True
    docs = dict(ctx["state"].attached_docs)
    assert "Trace what really runs" in docs[attachment]

    assert dispatch_repl_command("/skill off ci-and-test-audit", ctx) is True
    assert attachment not in dict(ctx["state"].attached_docs)
    assert dict(ctx["state"].attached_docs)["notes"] == "keep this document"


def test_suspicious_green_acceptance_requires_baseline_trace_and_mutation_authorization():
    """source: spec proposals/evidence-audit-skills.md E2
    Procedure acceptance for a suspicious-green audit with no implicit mutation."""
    skill = load_skills(import_foreign=False)["ci-and-test-audit"]
    body = " ".join(skill.body.split())
    for required in (
        "Establish the executed baseline",
        "Trace what really runs",
        "Controlled mutation is a separate, explicit authorization",
        "Never mutate the owner's live checkout",
        "isolated worktree or copy",
        "public entrypoint it claims to cover",
        "subprocess/checker failures cannot disappear",
        "Baseline: unexecuted",
    ):
        assert required in body


def test_efficiency_acceptance_rejects_removed_assertion_or_negative_path():
    """source: spec proposals/evidence-audit-skills.md E2
    Procedure acceptance for an efficiency claim that drops independent coverage."""
    skill = load_skills(import_foreign=False)["ci-and-test-audit"]
    body = " ".join(skill.body.split())
    for required in (
        "Never suppress failures, add blanket retries, raise timeouts merely to obtain green",
        "remove distinct assertions in the name of speed",
        "A faster run that loses the oracle is not an improvement",
        "equivalent work and retain the required oracles and negative paths",
        "Protection/coverage retained",
        "Recommended smallest correction and validation limits",
    ):
        assert required in body
