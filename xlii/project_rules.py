"""Glob-scoped project rules (terminal-native-toolkit Phase 5).

Rules live at ``.xlii/rules/*.md`` with optional frontmatter ``globs:``. A rule
with no ``globs`` always applies; otherwise it is inlined only when a file in
the session scope matches. Scope is the union of locker attachments and paths
touched this session (``dirty_paths``).

Antigravity's workspace rules, ``.agents/rules/*.md``, are read after xlii's own
(proposals/antigravity-google-parity.md §1.3); a stem already taken by an
``.xlii/rules`` file is skipped, so xlii's copy wins. Their frontmatter
``trigger:`` is honoured (antigravity.google/docs/rules):

- ``always_on`` — inlined every turn.
- ``glob`` — inlined when a file in scope matches ``globs:`` (or ``glob:``), a
  YAML list or comma-separated patterns; with no pattern it never applies.
- ``model_decision`` — one index line (name, ``description:``, the file's path)
  instead of the body; the seat opens the file with ``read_file`` when the
  description fits the task.
- ``manual`` — skipped, unless the rule's own file is in the session scope (the
  locker: ``/locker add .agents/rules/<name>.md``) — the same way a
  ``model_decision`` rule is inlined in full.

A rule there with no ``trigger:`` follows xlii's convention (``globs:`` → glob,
else always); an unknown trigger is treated as ``manual``, and so is a file whose
frontmatter opens with ``---`` and never closes. A leading UTF-8 BOM is dropped
before the frontmatter is read, in both folders.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from xlii.frontmatter import parse_frontmatter


# Antigravity's rule triggers (frontmatter ``trigger:``).
ALWAYS_ON = "always_on"
GLOB = "glob"
MODEL_DECISION = "model_decision"
MANUAL = "manual"
TRIGGERS = frozenset({ALWAYS_ON, GLOB, MODEL_DECISION, MANUAL})

AGENTS_RULES_REL = ".agents/rules"


@dataclass(frozen=True)
class ProjectRule:
    name: str
    globs: tuple[str, ...]  # empty → always apply (when trigger is "")
    body: str
    path: Path
    # Set only on an ``.agents/rules`` rule; an ``.xlii/rules`` rule keeps "" and
    # the globs-only rule above.
    trigger: str = ""
    description: str = ""
    rel_path: str = ""  # project-relative, e.g. ".agents/rules/style.md"


def rules_dir(xli_dir: Path) -> Path:
    return Path(xli_dir) / "rules"


def agents_rules_dir(project_root: Path) -> Path:
    """Antigravity's workspace rules: ``<project>/.agents/rules/``."""
    return Path(project_root) / ".agents" / "rules"


def to_project_relative(path: str | Path, project_root: Path) -> Optional[str]:
    """Normalize a path to a project-root-relative posix string, or None."""
    root = project_root.resolve()
    p = Path(path)
    try:
        if p.is_absolute():
            return p.resolve().relative_to(root).as_posix()
        return (root / p).resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def _glob_pattern_to_regex(pattern: str) -> str:
    """Convert a path glob (with ``**``) to a full-path regex."""
    out: list[str] = ["^"]
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                if i + 2 < len(pattern) and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append("$")
    return "".join(out)


def path_matches_glob(rel_path: str, pattern: str) -> bool:
    """Match a project-relative path against a glob pattern."""
    rel = rel_path.replace("\\", "/")
    pat = pattern.replace("\\", "/")
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if not prefix:
            return True
        return rel == prefix or rel.startswith(prefix + "/")
    if "/" not in pat:
        return fnmatch.fnmatchcase(PurePosixPath(rel).name, pat)
    return re.match(_glob_pattern_to_regex(pat), rel) is not None


def _parse_globs(meta: dict) -> tuple[str, ...]:
    raw = meta.get("globs")
    if raw is None:
        return ()
    if isinstance(raw, list):
        return tuple(str(g).strip() for g in raw if str(g).strip())
    if isinstance(raw, str) and raw.strip():
        return (raw.strip(),)
    return ()


def _unquote(v: str) -> str:
    """One layer of YAML quoting off — the flat frontmatter parser keeps it."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1].strip()
    return v


def _meta_text(meta: dict, key: str) -> str:
    """A string field, unquoted; "" for a missing one or one the flat parser
    read as a list (a key left empty)."""
    raw = meta.get(key)
    return _unquote(raw) if isinstance(raw, str) else ""


def _parse_agents_globs(meta: dict) -> tuple[str, ...]:
    """Antigravity's ``globs:`` (or ``glob:``): a YAML list, or one string of
    comma-separated patterns (antigravity.google/docs/rules)."""
    raw = meta.get("globs")
    if raw is None:
        raw = meta.get("glob")
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    return tuple(g for g in (_unquote(str(i)) for i in items) if g)


def _unterminated_frontmatter(text: str) -> bool:
    """An opening ``---`` line with no closing one — parse_frontmatter then
    returns no metadata and the raw text as the body."""
    lines = text.splitlines()
    return bool(lines) and lines[0].strip() == "---" and not any(
        ln.strip() == "---" for ln in lines[1:])


def _load_agents_rules(project_root: Path) -> list[ProjectRule]:
    """Every ``.md`` rule under ``.agents/rules/`` (sorted by name), its trigger
    resolved; nested folders are not read (Antigravity reads them only when
    ``.agents/rules.json`` registers them)."""
    dir_ = agents_rules_dir(project_root)
    if not dir_.is_dir():
        return []
    out: list[ProjectRule] = []
    for path in sorted(dir_.glob("*.md")):
        if path.name.upper() == "README.MD" or not path.is_file():
            continue
        try:
            # utf-8-sig: a BOM before the opening ``---`` would hide the frontmatter
            # and turn a manual rule into an always-on one. A file that is not
            # UTF-8 (a cloned repo's) is skipped, never a failed prompt build.
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        meta, body = parse_frontmatter(text)
        content = body.strip()
        if not content:
            continue
        globs = _parse_agents_globs(meta)
        trigger = _meta_text(meta, "trigger").lower()
        if not trigger and _unterminated_frontmatter(text):
            trigger = MANUAL  # the trigger it meant to carry is unreadable
        elif not trigger:
            trigger = GLOB if globs else ALWAYS_ON
        elif trigger not in TRIGGERS:
            trigger = MANUAL
        out.append(
            ProjectRule(
                name=path.stem,
                globs=globs if trigger == GLOB else (),
                body=content,
                path=path,
                trigger=trigger,
                description=" ".join(_meta_text(meta, "description").split()),
                rel_path=f"{AGENTS_RULES_REL}/{path.name}",
            )
        )
    return out


def _project_root_of(xli_dir: Path) -> Optional[Path]:
    """The project root a ``.xlii`` dir sits in; None for any other state dir
    (``xlii code`` preview points xli_dir at a throwaway folder)."""
    from xlii.config import PROJECT_DIR_NAME

    p = Path(xli_dir)
    return p.parent if p.name == PROJECT_DIR_NAME else None


def load_rules(xli_dir: Path, project_root: Optional[Path] = None) -> list[ProjectRule]:
    """Load every ``.md`` rule under ``.xlii/rules/`` (sorted by name), then the
    ``.agents/rules/`` rules whose stem xlii's own do not already hold.
    ``project_root`` defaults to the folder the ``.xlii`` dir sits in."""
    own = _load_xlii_rules(xli_dir)
    root = project_root if project_root is not None else _project_root_of(xli_dir)
    if root is None:
        return own
    taken = {r.name for r in own}
    return own + [r for r in _load_agents_rules(root) if r.name not in taken]


def _load_xlii_rules(xli_dir: Path) -> list[ProjectRule]:
    dir_ = rules_dir(xli_dir)
    if not dir_.is_dir():
        return []
    out: list[ProjectRule] = []
    for path in sorted(dir_.glob("*.md")):
        if path.name.upper() == "README.MD":
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        meta, body = parse_frontmatter(text)
        content = body.strip()
        if not content:
            continue
        out.append(
            ProjectRule(
                name=path.stem,
                globs=_parse_globs(meta),
                body=content,
                path=path,
            )
        )
    return out


def test_path_matches_glob_zero_directory_match() -> None:
    assert path_matches_glob("src/file.py", "src/**/file.py")


def test_path_matches_glob_nested_directory_match() -> None:
    assert path_matches_glob("src/a/b/file.py", "src/**/file.py")


def test_path_matches_glob_trailing_double_star() -> None:
    assert path_matches_glob("src", "src/**")
    assert path_matches_glob("src/pkg/mod.py", "src/**")
    assert not path_matches_glob("src2/pkg/mod.py", "src/**")


def test_path_matches_glob_basename_only_pattern() -> None:
    assert path_matches_glob("pkg/mod.py", "*.py")
    assert not path_matches_glob("pkg/mod.txt", "*.py")


def test_to_project_relative_outside_project_path() -> None:
    root = Path("/project")
    assert to_project_relative("/elsewhere/file.py", root) is None


def rule_applies(rule: ProjectRule, scope_paths: set[str]) -> bool:
    """Whether a rule is inlined in full this turn."""
    if rule.trigger in (MANUAL, MODEL_DECISION):
        return bool(rule.rel_path) and rule.rel_path in scope_paths
    if rule.trigger == ALWAYS_ON:
        return True
    if rule.trigger == GLOB and not rule.globs:
        return False
    if not rule.globs:
        return True
    if not scope_paths:
        return False
    for path in scope_paths:
        for pattern in rule.globs:
            if path_matches_glob(path, pattern):
                return True
    return False


def matching_rules(rules: Iterable[ProjectRule], scope_paths: set[str]) -> list[ProjectRule]:
    return [r for r in rules if rule_applies(r, scope_paths)]


def indexed_rules(rules: Iterable[ProjectRule], scope_paths: set[str]) -> list[ProjectRule]:
    """``model_decision`` rules not inlined this turn — each gets an index line."""
    return [r for r in rules if r.trigger == MODEL_DECISION and not rule_applies(r, scope_paths)]


def format_rules_addendum(rules: list[ProjectRule], index: Iterable[ProjectRule] = ()) -> str:
    index = list(index)
    if not rules and not index:
        return ""
    lines: list[str] = []
    if rules:
        if any(r.rel_path for r in rules):
            head = ("[RULES] Project rules for files in scope this session (from `.xlii/rules/` "
                    "and `.agents/rules/`; always-apply rules have no `globs:` frontmatter or "
                    "carry `trigger: always_on`):")
        else:
            head = "[RULES] Project rules for files in scope this session (from `.xlii/rules/`; always-apply rules have no `globs:` frontmatter):"
        lines += [head, ""]
        for rule in rules:
            lines.append(f"## {rule.name}")
            lines.append("")
            lines.append(rule.body.rstrip())
            lines.append("")
    if index:
        lines += [
            "[RULES INDEX] Rules that apply only when the task fits their description "
            "(from `.agents/rules/`). Before work one describes, read its file with read_file:",
        ]
        for rule in index:
            lines.append(f"- {rule.name}: {rule.description or '(no description)'} — `{rule.rel_path}`")
    return "\n".join(lines).rstrip()


def rules_addendum(xli_dir: Path, scope_paths: set[str],
                   project_root: Optional[Path] = None) -> str:
    rules = load_rules(xli_dir, project_root=project_root)
    return format_rules_addendum(matching_rules(rules, scope_paths), indexed_rules(rules, scope_paths))


def current_scope_paths(session, project_root: Path) -> set[str]:
    """Session scope: touched paths + enabled locker attachments."""
    paths: set[str] = set(getattr(session, "scope_paths", None) or ())
    for entry in getattr(session, "attached_files", []) or []:
        if not entry.get("enabled"):
            continue
        rel = to_project_relative(entry.get("path", ""), project_root)
        if rel:
            paths.add(rel)
    return paths


def extend_scope_from_dirty(session, dirty: Iterable[str], project_root: Path) -> None:
    """Fold a turn's dirty paths into the session scope for subsequent turns."""
    scope = getattr(session, "scope_paths", None)
    if scope is None:
        session.scope_paths = set()
        scope = session.scope_paths
    for raw in dirty:
        if raw == "__rescan__":
            continue
        rel = to_project_relative(raw, project_root)
        if rel:
            scope.add(rel)


# Top-level agent guides imported on init: (file, its copy in .xlii/rules/).
_GUIDE_IMPORTS = (("AGENTS.md", "agents.md"), ("GEMINI.md", "gemini.md"))


def _same_guide(a: Path, b: Path) -> bool:
    """One guide under two names (a symlink, or the same bytes) — imported once."""
    try:
        return a.samefile(b) or a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def scaffold_rules(project_root: Path, xli_dir: Path) -> list[str]:
    """Create ``.xlii/rules/`` on init; import ``AGENTS.md`` and ``GEMINI.md``
    when present (GEMINI.md is skipped when it is the same file as AGENTS.md).

    Returns human-readable notes for the init banner (empty when nothing new)."""
    dir_ = rules_dir(xli_dir)
    notes: list[str] = []
    created_dir = not dir_.is_dir()
    dir_.mkdir(parents=True, exist_ok=True)

    readme = dir_ / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Project rules\n\n"
            "Add `*.md` files here. Optional YAML frontmatter:\n\n"
            "```yaml\n"
            "---\n"
            "globs: [frontend/**, src/**/*.tsx]\n"
            "---\n"
            "```\n\n"
            "Rules without `globs:` always apply. Rules with `globs:` are injected "
            "only when a matching file is attached or touched this session.\n\n"
            "Antigravity rules in `.agents/rules/*.md` are read too, their `trigger:` "
            "honoured; a rule here wins over one of the same name there.\n",
            encoding="utf-8",
        )
        notes.append("rules: scaffolded .xlii/rules/")

    seen: list[Path] = []  # guides present, imported now or on an earlier init
    for guide, copy in _GUIDE_IMPORTS:
        src = project_root / guide
        dest = dir_ / copy
        if not src.is_file() or dest.exists():
            if src.is_file():
                seen.append(src)
            continue
        if any(_same_guide(src, prior) for prior in seen):
            continue
        seen.append(src)
        text = src.read_text(encoding="utf-8")
        has_frontmatter = bool(re.match(r"^\ufeff?\s*---\s*\n", text))
        if has_frontmatter:
            dest.write_text(text, encoding="utf-8")
        else:
            dest.write_text(
                f"---\n# Imported from {guide} on xlii init\n---\n\n"
                f"{text.strip()}\n",
                encoding="utf-8",
            )
        notes.append(f"rules: imported {guide} → .xlii/rules/{copy}")
    if created_dir and not notes:
        notes.append("rules: scaffolded .xlii/rules/")
    return notes
