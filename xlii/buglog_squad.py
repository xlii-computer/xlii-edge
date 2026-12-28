"""Howie's read squad — the closed facts as code (proposals/buglog.md B4).

The squad works on **this checkout of xlii** (the tree whose ``tests/`` and
``scripts/`` sit beside the package). Every job is a function and a command
(``xlii buglog cut | card | cite | pair | rule-source``); the stock tasks
``squad-*.toml`` run those commands, and the two reading jobs carry their
prompt in the task file's ``ask`` step — Howie and the owner run one recipe.

- **cut** — the failing node ids sorted into the three buckets: a *shape* whose
  test file is in the drift (the edit's echo, not a bug), a spec / invariant /
  owner / live / property test whose test file is in the drift (for Howie),
  and every red whose test file is outside the drift. No opinion.
- **card** — file and line, the sentence, the source line verbatim, the
  failing assertion copied from the gate log. Unsourced if the line is missing.
- **cite** — where a name lives: each hit with about fifteen lines around it,
  and every test that mentions it with its source class and drift flag.
- **pair** — the doctor's collector against a symptom: a matching finding's
  severity, message and exact command, or the miss. Never applies a fix.
- **rule-source** — a test's source line, the document it cites, and that
  document's text around the sentence, for the rule reading.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

SOURCE_CLASSES = ("owner", "live", "spec", "invariant", "property", "shape")
CITE_MAX_HITS = 12
CITE_CONTEXT = 7
_NODE = re.compile(r"^(?P<file>[\w./\-]+\.py)::(?:(?P<cls>\w+)::)?(?P<name>\w+)")


def checkout_root() -> Optional[Path]:
    """The xlii checkout this install runs from (``tests/`` beside the package)."""
    import xlii

    root = Path(xlii.__file__).resolve().parent.parent
    return root if (root / "tests").is_dir() and (root / "scripts").is_dir() else None


@lru_cache(maxsize=1)
def _lister() -> Any:
    root = checkout_root()
    if root is None:
        raise FileNotFoundError("no xlii checkout here — the squad reads a source tree")
    spec = importlib.util.spec_from_file_location("_xlii_list_tests", root / "scripts" / "list_tests.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    import sys

    sys.modules[spec.name] = mod        # its dataclasses look themselves up here
    spec.loader.exec_module(mod)
    return mod


def source_class(source: str) -> str:
    """``spec`` from ``spec proposals/x.md (…)``; '' for an unsourced test."""
    word = (source or "").strip().split(maxsplit=1)[0].lower() if (source or "").strip() else ""
    return word if word in SOURCE_CLASSES else ""


@dataclass
class TestCard:
    node: str
    file: str
    line: int = 0
    sentence: str = ""
    source: str = ""
    klass: str = ""
    found: bool = True
    assertion: list[str] = field(default_factory=list)


def _row_for(node: str, root: Path) -> TestCard:
    m = _NODE.match(node.strip())
    if not m:
        return TestCard(node=node, file="", found=False)
    rel = m.group("file")
    path = root / rel
    try:
        rows = _lister().rows_from_text(path.read_text(encoding="utf-8"), rel, marks=False)
    except OSError:
        return TestCard(node=node, file=rel, found=False)
    for r in rows:
        if r.name == m.group("name"):
            return TestCard(node=node, file=rel, line=r.line, sentence=r.sentence,
                            source=r.source, klass=source_class(r.source))
    return TestCard(node=node, file=rel, found=False)


def drift_files(root: Path) -> tuple[str, set[str]]:
    """``(state, files)`` — what moved in this tree. An ``alt`` install reads
    divergence(); a git checkout reads its change against ``origin/main`` (or
    HEAD when there is no remote) plus untracked files."""
    try:
        from xlii.alt_version import ALT, divergence

        div = divergence()
        if div.state == ALT:
            return ALT, {d.path for d in div.files}
    except Exception:  # noqa: BLE001
        pass

    def git(*args: str) -> str:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                             timeout=30)
        return out.stdout if out.returncode == 0 else ""

    base = git("merge-base", "HEAD", "origin/main").strip() or "HEAD"
    changed = set(git("diff", "--name-only", base).split())
    changed |= set(git("ls-files", "--others", "--exclude-standard").split())
    return ("dev" if (root / ".git").exists() else "unknown"), changed


def cut(nodes: list[str], *, root: Optional[Path] = None) -> dict[str, Any]:
    root = root or checkout_root()
    if root is None:
        raise FileNotFoundError("no xlii checkout here")
    state, drift = drift_files(root)
    out: dict[str, Any] = {"state": state, "drift_files": len(drift),
                           "shape_in_drift": [], "claim_in_drift": [], "outside_drift": []}
    for node in nodes:
        card = _row_for(node, root)
        in_drift = card.file in drift
        entry = {"node": node, "class": (card.klass or "unsourced") if card.found
                 else "not in this tree"}
        if in_drift and card.klass == "shape":
            out["shape_in_drift"].append(entry)
        elif in_drift:
            out["claim_in_drift"].append(entry)
        else:
            out["outside_drift"].append(entry)
    return out


_FAILURE_HEAD = re.compile(r"^_{3,} (?P<name>\S+) _{3,}$")


def _assertions(log_text: str, name: str) -> list[str]:
    """The ``E`` lines of one test's failure section in a pytest log."""
    lines = log_text.splitlines()
    out: list[str] = []
    inside = False
    for ln in lines:
        m = _FAILURE_HEAD.match(ln.strip())
        if m:
            inside = m.group("name").split("::")[-1].split(".")[-1] == name
            continue
        if inside and ln.startswith("E "):
            out.append(ln[1:].strip())
            if len(out) >= 8:
                break
    return out


def card(nodes: list[str], *, root: Optional[Path] = None, log: Optional[Path] = None) -> list[TestCard]:
    root = root or checkout_root()
    if root is None:
        raise FileNotFoundError("no xlii checkout here")
    log = log or (root / ".git" / "pr-gate.log")
    try:
        log_text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    cards = []
    for node in nodes:
        c = _row_for(node, root)
        m = _NODE.match(node.strip())
        if m and log_text:
            c.assertion = _assertions(log_text, m.group("name"))
        cards.append(c)
    return cards


def cite(name: str, *, root: Optional[Path] = None) -> dict[str, Any]:
    root = root or checkout_root()
    if root is None:
        raise FileNotFoundError("no xlii checkout here")
    word = re.escape(name.strip())
    hits: list[dict[str, Any]] = []
    for path in sorted((root / "xlii").rglob("*.py")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for i, ln in enumerate(lines):
            if re.search(rf"\b(def|class)\s+{word}\b|^{word}\s*=", ln.strip()):
                lo, hi = max(0, i - CITE_CONTEXT), min(len(lines), i + CITE_CONTEXT + 1)
                hits.append({"file": str(path.relative_to(root)), "line": i + 1,
                             "text": "\n".join(lines[lo:hi])})
                if len(hits) >= CITE_MAX_HITS:
                    break
    _, drift = drift_files(root)
    tests: list[dict[str, Any]] = []
    for path in sorted((root / "tests").glob("test_*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if not re.search(rf"\b{word}\b", text):
            continue
        rel = str(path.relative_to(root))
        for r in _lister().rows_from_text(text, rel, marks=False):
            body = "\n".join(text.splitlines()[r.line - 1:r.line + 40])
            if re.search(rf"\b{word}\b", body):
                tests.append({"node": f"{rel}::{r.name}", "class": source_class(r.source) or "unsourced",
                              "in_drift": rel in drift})
    return {"name": name, "definitions": hits, "tests": tests[:40]}


def pair(symptom: str) -> dict[str, Any]:
    """The collector against a symptom. Never applies anything."""
    from xlii.buglog_doctor import PAIR_MIN, pair_score
    from xlii.doctor import collect_doctor_findings

    report = collect_doctor_findings(include_project=False)
    best, score = None, 0.0
    for f in report.findings:
        if f.severity not in ("warn", "bad"):
            continue
        s = pair_score(symptom, f.message)
        if s > score:
            best, score = f, s
    if best is None or score < PAIR_MIN:
        return {"hit": False, "symptom": symptom}
    return {"hit": True, "severity": best.severity, "message": best.message,
            "command": best.runnable_fix or best.fix or "", "score": round(score, 2)}


_CITED_DOC = re.compile(r"((?:proposals|docs)/[\w./\-]+\.md)")


def rule_source(node: str, *, root: Optional[Path] = None) -> dict[str, Any]:
    """A test's source line, the document it cites, and that document's text
    around the quoted words — the material for the rule reading."""
    root = root or checkout_root()
    if root is None:
        raise FileNotFoundError("no xlii checkout here")
    c = _row_for(node, root)
    out: dict[str, Any] = {"node": node, "sentence": c.sentence, "source": c.source,
                           "class": c.klass, "document": "", "excerpt": "", "found": c.found}
    m = _CITED_DOC.search(c.source or "")
    if not m:
        return out
    doc = root / m.group(1)
    out["document"] = m.group(1)
    if not doc.is_file():
        doc = root / "proposals" / "done" / Path(m.group(1)).name
        if not doc.is_file():
            out["excerpt"] = "(the cited document is not in this tree)"
            return out
        out["document"] = str(doc.relative_to(root))
    text = doc.read_text(encoding="utf-8", errors="replace")
    quoted = re.findall(r"\(([^)]{6,})\)", c.source or "")
    probe = quoted[0] if quoted else c.sentence
    keys = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", probe)} - {"with", "that", "this", "from"}
    lines = text.splitlines()
    # the line that names the most of the cited words; the title only if none do
    scores = [sum(1 for k in keys if k in ln.lower()) for ln in lines]
    at = max(range(len(lines)), key=lambda i: (scores[i], -i)) if lines and max(scores, default=0) else 0
    out["excerpt"] = "\n".join(lines[max(0, at - 6):at + 14])
    return out


def render(job: str, result: Any) -> str:
    """Plain text for the command and the packet."""
    if job == "cut":
        lines = [f"state: {result['state']} · {result['drift_files']} file(s) in the drift"]
        for key, title in (("shape_in_drift", "shape, test file in the drift (the edit's echo)"),
                           ("claim_in_drift", "spec / invariant / owner / live, in the drift (for Howie)"),
                           ("outside_drift", "red outside the drift")):
            lines.append(f"{title}: {len(result[key])}")
            lines += [f"  {e['node']} [{e['class']}]" for e in result[key]]
        return "\n".join(lines)
    if job == "card":
        out = []
        for c in result:
            if not c.found:
                out.append(f"{c.node}: not found in this tree")
                continue
            out.append(f"{c.file}:{c.line} — {c.sentence}")
            out.append(f"  source: {c.source or '(unsourced)'}")
            out += [f"  E {a}" for a in c.assertion] or ["  (no failure in the gate log)"]
        return "\n".join(out)
    if job == "cite":
        out = [f"{result['name']}: {len(result['definitions'])} definition(s), "
               f"{len(result['tests'])} test(s)"]
        for h in result["definitions"]:
            out += [f"--- {h['file']}:{h['line']}", h["text"]]
        out += [f"test {t['node']} [{t['class']}]" + (" (in the drift)" if t["in_drift"] else "")
                for t in result["tests"]]
        return "\n".join(out)
    if job == "pair":
        if not result["hit"]:
            return f"miss: no doctor finding names {result['symptom']!r} — keep going with cut"
        return (f"hit [{result['severity']}] {result['message']}\n  command: "
                f"{result['command'] or '(none)'} — the visit is the install; the squad stops")
    if job == "rule-source":
        return (f"{result['node']}\n  sentence: {result['sentence']}\n  source: "
                f"{result['source'] or '(unsourced)'}\n  document: {result['document'] or '(none cited)'}"
                f"\n--- excerpt\n{result['excerpt']}")
    return str(result)


def run_job(argv: list[str]) -> tuple[int, str]:
    """``cut <nodes…> | card <nodes…> | cite <name> | pair <symptom…> |
    rule-source <node>`` — the one entry the commands and debug_squad share."""
    if not argv:
        return 2, "usage: cut|card|cite|pair|rule-source …"
    job, args = argv[0], argv[1:]
    try:
        if job == "cut" and args:
            return 0, render(job, cut(args))
        if job == "card" and args:
            return 0, render(job, card(args))
        if job == "cite" and len(args) == 1:
            return 0, render(job, cite(args[0]))
        if job == "pair" and args:
            return 0, render(job, pair(" ".join(args)))
        if job == "rule-source" and len(args) == 1:
            return 0, render(job, rule_source(args[0]))
    except FileNotFoundError as e:
        return 1, f"squad: {e}"
    return 2, f"usage: {job} needs its argument"
