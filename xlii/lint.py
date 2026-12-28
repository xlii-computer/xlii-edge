"""Lint — a funnel of fact-checks over an artifact against a kept definition.

See proposals/lint.md. This is L0: the findings IR, the pack schema, and the
first runner (form) proven against the first pack kind (pack-check — the
linter lints its own packs). No evaluator ring yet (L2), no tool yet (L1);
those are separate phases. The engine is DOMAIN-BLIND: no domain word lives
here; the domain lives in a pack.

A pack is plugin-shaped markdown (YAML frontmatter + body) so agents already
know the form. Its sections, domain-neutral:

    vocabulary   — the words/tokens/fields this kind knows
    state        — what persists until changed (the general form of modality)
    requirements — what must hold before a thing is legal
    limits       — the envelope (allowed values, ranges, which fields exist)
    rubric       — (L2) named evaluator questions + the candidate selector

L0 ships the schema + parse + the form runner + pack-check. The walk runner
(sticky state) and oracle wraps are L1; the evaluator ring is L2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# --------------------------------------------------------------------------- #
#  Findings IR — the socket every runner emits (proposals/lint.md)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Finding:
    """One fact-check result. ``kind`` is the finding class (unknown-word,
    missing-requirement, bad-pack, …); ``locator`` points into the artifact
    (line, field, row); ``rule_id`` names the pack rule that fired;
    ``evidence`` is the human string; ``pack_id`` is the pack it came from."""
    kind: str
    locator: str
    rule_id: str
    evidence: str
    pack_id: str = ""


# --------------------------------------------------------------------------- #
#  Pack schema — the definitions, plugin-shaped (frontmatter + body)
# --------------------------------------------------------------------------- #

class PackError(Exception):
    """A pack that cannot be trusted as a definition list. The message IS the
    fix (missing vocabulary, selector without a rubric, untyped limit)."""


@dataclass(frozen=True)
class Pack:
    """A parsed definition list. ``comparisons`` names which checks send it.
    ``vocabulary`` is mandatory — a pack without one is a prompt, not a lint
    (proposals/lint.md law: the intelligence is the lists)."""
    pack_id: str
    kind: str                                    # the artifact kind this defines
    comparisons: list[str] = field(default_factory=list)
    vocabulary: list[str] = field(default_factory=list)
    state: list[dict[str, Any]] = field(default_factory=list)
    requirements: list[dict[str, Any]] = field(default_factory=list)
    limits: dict[str, Any] = field(default_factory=dict)
    rubric: dict[str, Any] = field(default_factory=dict)   # L2; selector inside
    # Suffixes the pack claims (e.g. [".sh", ".bash"]). A pack declares what
    # artifacts it lints IN THE PACK — the Python table keeps only the runner,
    # so a new domain is a file, not a code row (proposals/lint.md L4/L5).
    suffixes: list[str] = field(default_factory=list)
    runner: str = "walk"   # walk | rubric — how a PROJECT pack is run (no code)
    # The owner-pointed proof pair: {"clean": <path should pass>, "dirty":
    # <path should not>}. The DRAFT names these; the promote verb (L5) re-runs
    # the closed walk + evaluate on them and refuses to activate unless the
    # pair separates. A sketched pair is a guess about dirt, so the pack only
    # LOOKS measured — the author seat is barred from inventing specimens.
    specimens: dict[str, Any] = field(default_factory=dict)
    # How the walk reads this domain's lines — declared BY THE PACK so the
    # engine stays domain-blind: which line prefixes are comments (G-code
    # "(" and ";", SQL "--"; default "#"), and whether words match regardless
    # of case (SQL keywords, lowercase G-code).
    comments: list[str] = field(default_factory=lambda: ["#"])
    ignore_case: bool = False
    body: str = ""


def _as_list(v: Any) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _split_frontmatter(raw: str) -> tuple[str, str]:
    """(yaml_block, body) from ``---\\n…\\n---\\nbody``. Empty yaml if absent.

    Packs carry NESTED structure (state maps, rubric questions) that the
    lightweight loadout frontmatter parser flattens to raw strings, so packs
    get a real YAML loader — they are a format we own, not a one-line loadout."""
    text = raw or ""
    if text.startswith("---"):
        rest = text[3:]
        end = rest.find("\n---")
        if end != -1:
            yaml_block = rest[:end].lstrip("\n")
            after = rest[end + 4:]
            body = after.split("\n", 1)[1] if "\n" in after else ""
            return yaml_block, body
    return "", text


def parse_pack(raw: str, *, pack_id: str = "") -> Pack:
    """Parse pack markdown into a :class:`Pack`. Raises :class:`PackError` with
    a naming message on a structurally invalid pack — never a silent empty
    lint (that would read as 'clean' when it means 'unreadable')."""
    import yaml

    yaml_block, body = _split_frontmatter(raw)
    try:
        meta = yaml.safe_load(yaml_block) if yaml_block.strip() else None
    except yaml.YAMLError as e:
        raise PackError(f"pack {pack_id or '?'}: frontmatter is not valid YAML — {e}") from e
    if not isinstance(meta, dict) or not meta:
        raise PackError(f"pack {pack_id or '?'}: no frontmatter — a pack needs "
                        "at least id, kind, and a vocabulary")
    pid = str(meta.get("id") or pack_id or "").strip()
    if not pid:
        raise PackError("pack: missing id")
    kind = str(meta.get("kind") or "").strip()
    if not kind:
        raise PackError(f"pack {pid}: missing kind (the artifact kind it defines)")
    vocab = [str(w).strip() for w in _as_list(meta.get("vocabulary")) if str(w).strip()]
    rubric = meta.get("rubric") if isinstance(meta.get("rubric"), dict) else {}
    # The intelligence is the lists: no vocabulary AND no rubric = a prompt.
    if not vocab and not rubric:
        raise PackError(
            f"pack {pid}: empty — needs a vocabulary (closed words) or a rubric "
            "(evaluator questions). A pack with neither is a prompt, not a lint."
        )
    suffixes = [str(s).strip() for s in _as_list(meta.get("suffixes")) if str(s).strip()]
    runner = str(meta.get("runner") or "walk").strip() or "walk"
    return Pack(
        pack_id=pid,
        kind=kind,
        comparisons=[str(c).strip() for c in _as_list(meta.get("comparisons")) if str(c).strip()],
        vocabulary=vocab,
        state=[s for s in _as_list(meta.get("state")) if isinstance(s, dict)],
        requirements=[r for r in _as_list(meta.get("requirements")) if isinstance(r, dict)],
        limits=meta.get("limits") if isinstance(meta.get("limits"), dict) else {},
        rubric=rubric,
        suffixes=suffixes,
        runner=runner,
        specimens=meta.get("specimens") if isinstance(meta.get("specimens"), dict) else {},
        comments=([str(c) for c in _as_list(meta.get("comments")) if str(c)]
                  if meta.get("comments") is not None else ["#"]),
        ignore_case=bool(meta.get("ignore_case")),
        body=body,
    )


# --------------------------------------------------------------------------- #
#  Runner: form — required fields + limits over a structured document.
#  (The pack itself is such a document; pack-check is the first customer.)
# --------------------------------------------------------------------------- #

def _check_pack_document(raw: str, *, pack_id: str) -> list[Finding]:
    """pack-check: the linter lints its own packs. Structured, no language to
    parse — proves the IR + form runner + self-host (proposals/lint.md)."""
    out: list[Finding] = []
    try:
        pack = parse_pack(raw, pack_id=pack_id)
    except PackError as e:
        return [Finding(kind="bad-pack", locator="frontmatter",
                        rule_id="pack.parse", evidence=str(e), pack_id=pack_id)]
    # State/requirement rules must name the word they bind, or the walk (L1)
    # can't apply them — a closed, cheap check the schema can enforce now.
    for i, s in enumerate(pack.state):
        if not (s.get("word") or s.get("token") or s.get("field")):
            out.append(Finding(
                kind="bad-pack", locator=f"state[{i}]", rule_id="pack.state.word",
                evidence="a state rule must name the word/token/field it binds",
                pack_id=pack.pack_id))
        # YAML coerces bare on/off/yes/no KEYS to booleans — a real author
        # footgun (an ``off:`` clearer silently becomes the key False and the
        # walk never sees it). Catch it so the pack fails loud, not quiet.
        bool_keys = [k for k in s if isinstance(k, bool)]
        if bool_keys:
            out.append(Finding(
                kind="bad-pack", locator=f"state[{i}]",
                rule_id="pack.state.yaml-bool-key",
                evidence="a rule key parsed as a YAML boolean (on/off/yes/no) — "
                         'quote it ("off": ...) so it stays a string',
                pack_id=pack.pack_id))
    for i, r in enumerate(pack.requirements):
        if not r.get("word") or not r.get("needs"):
            out.append(Finding(
                kind="bad-pack", locator=f"requirements[{i}]",
                rule_id="pack.requirements.shape",
                evidence="a requirement must name a word AND what it needs",
                pack_id=pack.pack_id))
    # A rubric question without criteria is a writer prompt, not a rubric — a
    # closed schema check even though the rubric only FIRES at L2.
    for name, q in (pack.rubric or {}).items():
        if not isinstance(q, dict):
            continue
        if "criteria" not in q:
            out.append(Finding(
                kind="bad-pack", locator=f"rubric.{name}",
                rule_id="pack.rubric.criteria",
                evidence=f"rubric question {name!r} has no criteria — a question "
                         "without criteria is a writer prompt, not a rubric",
                pack_id=pack.pack_id))
        if "threshold" in q and _threshold_value(q.get("threshold")) is None:
            out.append(Finding(
                kind="bad-pack", locator=f"rubric.{name}",
                rule_id="pack.rubric.threshold",
                evidence=f"rubric question {name!r} has threshold "
                         f"{q.get('threshold')!r} — it must be a number "
                         "(e.g. 0.5)",
                pack_id=pack.pack_id))
        # Closed-first, enforced not merely advised: a whole-artifact question
        # spends Jev on the ENTIRE artifact, bypassing the closed pass — the
        # lazy shape a draft copies. It is only legal when it can state WHY no
        # closed rule can name the defect (a `residue:` reason). A
        # candidate-bound question rides the closed pass and needs no reason.
        if q.get("selector") == "whole" and not str(q.get("residue") or "").strip():
            out.append(Finding(
                kind="bad-pack", locator=f"rubric.{name}",
                rule_id="pack.rubric.residue",
                evidence=f"whole-artifact question {name!r} needs a `residue:` "
                         "reason — why no closed rule can name this defect. "
                         "Closed rules come first; a whole-artifact Jev call is "
                         "the residue, not the default.",
                pack_id=pack.pack_id))
    return out


# --------------------------------------------------------------------------- #
#  Runner: oracle — wrap a closed linter that already exists (don't fork it).
# --------------------------------------------------------------------------- #

def _oracle_plugin_md(path: str) -> list[Finding]:
    """plugin-md: adapt the shipped ``lint_plugins()`` into the generic IR.
    Wrap, never rewrite (proposals/lint.md) — one adapter, the dictionary +
    contract stay in plugin.py."""
    from xlii.plugin import lint_plugins

    out: list[Finding] = []
    for lf in lint_plugins():
        for problem in lf.problems:
            out.append(Finding(
                kind="bad-plugin", locator=f"{lf.origin}:{lf.plugin_id}",
                rule_id="plugin-md", evidence=problem, pack_id="plugin-md"))
    return out


# --------------------------------------------------------------------------- #
#  Runner: walk — sticky state over a line-oriented artifact (the novel engine)
# --------------------------------------------------------------------------- #
#
# The walk is what makes lint more than a regex bank: it carries STATE down the
# artifact. A pack's `state` rules say "this word turns something on until
# another word turns it off"; its `requirements` rules say "this word is only
# legal once something is already on". The walker reads those rules — it has NO
# hardcoded knowledge of shell or any domain — and reports where the artifact
# violates its own pack. Domain lives in the pack; the walker only tracks the
# on/off tape the pack describes.

_COMMENT_PREFIXES = ("#",)


def _walk_lines(raw: str, comments: Any = _COMMENT_PREFIXES) -> list[tuple[int, str]]:
    """(1-based line number, stripped code) — blank and comment-only lines
    dropped. Line-oriented is the L1 grain: no shell grammar, just presence and
    order of the pack's words. A real parser is a later refinement, not the
    floor."""
    out: list[tuple[int, str]] = []
    for i, line in enumerate((raw or "").splitlines(), start=1):
        s = line.strip()
        if not s or (comments and s.startswith(tuple(comments))):
            continue
        out.append((i, s))
    return out


def _line_mentions(code: str, word: str, *, ignore_case: bool = False) -> bool:
    """Does *code* use *word* as a token? Whole-token match so ``cd`` does not
    fire on ``cdn`` and ``set -e`` matches the phrase. Multi-token words
    (``set -e``) match as a substring bounded by non-word edges."""
    import re

    w = (word or "").strip()
    if not w:
        return False
    flags = re.IGNORECASE if ignore_case else 0
    if " " in w:  # a phrase like "set -e"
        return re.search(r"(?<!\S)" + re.escape(w) + r"(?!\S)", code, flags) is not None
    return re.search(r"(?<![\w-])" + re.escape(w) + r"(?![\w-])", code, flags) is not None


def _walk_artifact(raw: str, pack: "Pack") -> list[Finding]:
    """Walk *raw* against *pack*'s state + requirement rules.

    STATE: each rule's ``word`` turns its ``persists`` flag ON; an ``off`` word
    (or another rule sharing the flag) turns it OFF. A ``requires`` rule fires a
    finding when its word appears before its needed flag is on.

    Closed and deterministic — no model, no domain hardcoding. What the pack
    doesn't describe, the walk doesn't check."""
    out: list[Finding] = []
    lines = _walk_lines(raw, pack.comments)
    ic = pack.ignore_case

    # Build the sticky-flag model from the pack. Each state rule: word → the
    # flag it sets. An optional ``off`` word clears it.
    flags: dict[str, bool] = {}          # persists-flag → currently on?
    setters: list[tuple[str, str, str]] = []   # (word, flag, note)
    clearers: list[tuple[str, str]] = []       # (word, flag)
    for s in pack.state:
        word = str(s.get("word") or "").strip()
        flag = str(s.get("persists") or "").strip()
        if not word or not flag:
            continue
        flags.setdefault(flag, False)
        setters.append((word, flag, str(s.get("note") or "")))
        off = str(s.get("off") or "").strip()
        if off:
            clearers.append((off, flag))

    # Requirement rules: word → the flag that must already be on.
    requires: list[tuple[str, str, str]] = []  # (word, needed-flag, note)
    for r in pack.requirements:
        word = str(r.get("word") or "").strip()
        needs = str(r.get("needs") or "").strip()
        if not word or not needs:
            continue
        requires.append((word, needs, str(r.get("note") or "")))

    for lineno, code in lines:
        # Requirements are checked BEFORE this line's setters apply — a word
        # requiring a flag must have it on from an EARLIER line.
        for word, needed, note in requires:
            if _line_mentions(code, word, ignore_case=ic) and not flags.get(needed, False):
                out.append(Finding(
                    kind="missing-requirement", locator=f"line {lineno}",
                    rule_id=f"require.{word}",
                    evidence=(f"{word!r} needs {needed!r} on first"
                              + (f" — {note}" if note else "")),
                    pack_id=pack.pack_id))
        # Clearers then setters (a line that both sets and clears settles ON —
        # rare; the pack orders its own rules if it matters).
        for word, flag in clearers:
            if _line_mentions(code, word, ignore_case=ic):
                flags[flag] = False
        for word, flag, _note in setters:
            if _line_mentions(code, word, ignore_case=ic):
                flags[flag] = True
    return out


# --------------------------------------------------------------------------- #
#  L2 — the rubric ring: Jev on the residue the closed pass named
# --------------------------------------------------------------------------- #
#
# The closed floor runs first, always. The rubric runs AFTER, and only over
# the CANDIDATES the closed pass named (findings tagged kind="candidate") — or
# over the whole artifact when the pack marks a question ``selector: whole``.
# Jev executes the pack's rubric; it never invents the lint. Fail-safe: no key,
# Jev down, or any error ⇒ the closed findings stand, no verdict rows, behaviour
# identical to L1 (proposals/lint.md law).

# A noul at/above this is a hit unless the question overrides with ``threshold``.
_DEFAULT_NOUL_THRESHOLD = 0.5


def _rubric_state(raw: str, candidates: list[Finding]) -> Any:
    """What Jev sees. With candidates, the state is the candidate rows (the
    residue the closed pass named — never the whole artifact, respecting the
    64-item cap). With none, the artifact text itself (a ``whole`` question)."""
    if candidates:
        return [{"locator": c.locator, "evidence": c.evidence} for c in candidates]
    return raw


def _threshold_value(v: Any) -> Optional[float]:
    """A threshold as a float, or None when it isn't a number (bools, null,
    words like "high"). pack-check flags the None case at author time."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _question_threshold(q: Any) -> float:
    """The noul threshold for rubric question *q*. A malformed value falls back
    to the default — the ring is fail-safe, it never raises past the closed
    findings (pack-check is where the bad value surfaces as a finding)."""
    if not isinstance(q, dict) or "threshold" not in q:
        return _DEFAULT_NOUL_THRESHOLD
    thr = _threshold_value(q.get("threshold"))
    return _DEFAULT_NOUL_THRESHOLD if thr is None else thr


def _run_rubric(raw: str, pack: "Pack", closed: list[Finding], *,
                cfg: Any = None) -> list[Finding]:
    """Run *pack*'s rubric and return verdict findings. Empty on no rubric, no
    key, or any evaluator failure — the closed pass already stands."""
    rubric = pack.rubric or {}
    if not isinstance(rubric, dict) or not rubric:
        return []
    # Candidates = closed findings the pack marked for judgment. A comparison
    # whose closed pass emits kind="candidate" feeds them here; turn-honesty
    # (no closed candidates) judges the whole artifact via a ``whole`` question.
    candidates = [f for f in closed if f.kind == "candidate"]
    has_whole = any(
        (q.get("selector") == "whole") for q in rubric.values()
        if isinstance(q, dict)
    )
    if not candidates and not has_whole:
        # Nothing survived the closed pass to judge, and no whole-artifact
        # question — the rubric has no work. (This is the fast, common path:
        # a clean closed pass never spends a Jev call.)
        return []
    # Only the evaluator's own question keys cross the wire — pack-authoring
    # keys (selector, residue, threshold) stay lint-side, never junk fields.
    # With no candidates only the whole-artifact questions have work: a mixed
    # pack still judges its whole questions, and a candidate-bound question
    # never gets the raw artifact as a stand-in for candidates.
    _Q_KEYS = ("type", "instructions", "criteria")
    questions = {
        name: {k: v for k, v in q.items() if k in _Q_KEYS}
        for name, q in rubric.items()
        if isinstance(q, dict) and (candidates or q.get("selector") == "whole")
    }
    if not questions:
        return []
    try:
        from xlii.evaluator import evaluate

        state = _rubric_state(raw, candidates)
        out = evaluate(state, questions, cfg=cfg)
    except Exception as e:  # noqa: BLE001 — EvaluatorError or import: fail safe
        _ = e
        return []
    findings: list[Finding] = []
    answers = (out or {}).get("answers") or {}
    for name, verdict in answers.items():
        if not isinstance(verdict, dict):
            continue
        q = rubric.get(name, {})
        thr = _question_threshold(q)
        noul = verdict.get("noul")
        if isinstance(noul, (int, float)) and noul >= thr:
            findings.append(Finding(
                kind="rubric", locator=name,
                rule_id=f"rubric.{name}",
                evidence=(f"{str(q.get('instructions') or name)} "
                          f"— noul {noul:.2f} ≥ {thr:.2f}"),
                pack_id=pack.pack_id))
        # choice/score verdicts route in code the pack names — L2 lands noul
        # (the turn-honesty shape); choice/score thresholds are a later phase.
    return findings


# --------------------------------------------------------------------------- #
#  The comparison table — this comparison → its runner(s)
# --------------------------------------------------------------------------- #

# Each entry: a recognizer(path) plus ONE of:
#   run(raw, pack_id) — a text runner (the artifact's bytes, no pack), or
#   oracle(path)      — a path/tree runner wrapping a closed linter binary, or
#   walk: <pack-id>   — the sticky-state walker, driven by a named stock pack.
# pack-check (text), plugin-md (oracle), shell-safety (walk).
_COMPARISONS: dict[str, dict[str, Any]] = {
    "pack-check": {
        # A pack FILE, by its filename suffix — never "any path under /packs/",
        # or the loader's own directory becomes the wrong lens for the very
        # files it reads (a domain pack in .xlii/packs/ is NOT a pack-check
        # artifact; it's linted by its OWN suffix).
        "recognize": lambda path: str(path).endswith((".pack.md", ".pack.yaml")),
        "run": _check_pack_document,
    },
    "plugin-md": {
        # A plugin markdown file, or the bare word (lints the whole install).
        "recognize": lambda path: "/plugins/" in str(path).replace("\\", "/")
        and str(path).endswith(".md"),
        "oracle": _oracle_plugin_md,
    },
    "shell-safety": {
        "recognize": lambda path: str(path).endswith((".sh", ".bash")),
        "walk": "shell-safety",   # the stock pack that drives the walk
    },
    "turn-honesty": {
        # A turn dump / receipt. Rubric-only: no closed rule, one whole-artifact
        # noul (the shipped-false-positive customer — L2's reason to exist).
        "recognize": lambda path: str(path).endswith((".turn.md", ".turn.txt")),
        "rubric": "turn-honesty",   # pack whose rubric runs on the whole text
    },
    "procedure-order": {
        # A checklist / traveler / runbook — a NON-CODE domain on the SAME walk
        # engine (proposals/lint.md L4 genericity gate). Adding it is a pack +
        # one table row; _walk_artifact is untouched. If it weren't, the domain
        # would have leaked into the engine.
        "recognize": lambda path: str(path).endswith((".proc.md", ".proc.txt")),
        "walk": "procedure-order",
    },
    # Starter packs (preview): a CNC program and a database migration — two
    # more domains on the same walk; the pack declares its own comment
    # markers and case rule, the engine stays domain-blind.
    "gcode-spindle": {
        "recognize": lambda path: str(path).lower().endswith(
            (".nc", ".ngc", ".gcode", ".tap", ".cnc")),
        "walk": "gcode-spindle",
    },
    "sql-migration": {
        "recognize": lambda path: str(path).lower().endswith(".sql"),
        "walk": "sql-migration",
    },
}


def stock_samples() -> list[str]:
    """Names of the shipped sample artifacts (a clean + a dirty one per
    starter pack) — runnable as ``lint sample:<name>``."""
    d = _stock_pack_dir() / "samples"
    try:
        return sorted(p.name for p in d.iterdir() if p.is_file())
    except OSError:
        return []


def _pack_row(f: Any, where: str) -> dict[str, Any]:
    """One inventory row for a pack file; an unreadable pack still lists
    (flagged) so a broken draft never silently disappears."""
    stem = f.name[: -len(".pack.md")]
    row: dict[str, Any] = {"id": stem, "kind": "", "where": where,
                           "path": str(f), "ok": True}
    try:
        pk = parse_pack(f.read_text(encoding="utf-8"), pack_id=stem)
        row.update(id=pk.pack_id, kind=pk.kind)
    except (PackError, OSError):
        row.update(ok=False, kind="(won't parse — lint it to see why)")
    return row


def pack_inventory(project_root: Any = None) -> dict[str, list[dict[str, Any]]]:
    """Every pack you can see, grouped: ``stock`` (ships with xlii),
    ``project`` (the nearest ``.xlii/packs/`` above *project_root* — active),
    ``drafts`` (``.xlii/packs/drafts/`` — inactive until /promote), and the
    shipped ``samples``. What's in the works stays visible session to
    session: it is read from disk, never remembered."""
    from pathlib import Path

    out: dict[str, list[dict[str, Any]]] = {
        "stock": [], "project": [], "drafts": [], "samples": []}
    for f in sorted(_stock_pack_dir().glob("*.pack.md")):
        out["stock"].append(_pack_row(f, "stock"))
    for name in stock_samples():
        out["samples"].append({"id": name, "where": "sample",
                               "path": str(_stock_pack_dir() / "samples" / name)})
    if project_root:
        root = Path(project_root).resolve()
        for parent in [root, *root.parents]:
            packs = parent / _PACKS_DIRNAME / _PACKS_SUBDIR
            if packs.is_dir():
                out["project"] = [_pack_row(f, "project")
                                  for f in sorted(packs.glob("*.pack.md"))]
                drafts = packs / _DRAFTS_SUBDIR
                if drafts.is_dir():
                    out["drafts"] = [_pack_row(f, "draft")
                                     for f in sorted(drafts.glob("*.pack.md"))]
                break
    return out


def resolve_sample(path: str) -> str:
    """``sample:<name>`` → the shipped sample's real path; anything else is
    returned unchanged. Lets a preview run without knowing the install dir."""
    p = str(path or "")
    if not p.startswith("sample:"):
        return p
    return str(_stock_pack_dir() / "samples" / p.split(":", 1)[1].strip())


# Where stock packs live (project packs at .xlii/packs/ layer on later, L4).
def _stock_pack_dir():
    from pathlib import Path

    return Path(__file__).resolve().parent / "lint_packs"


def load_stock_pack(pack_id: str) -> Pack:
    """Load a shipped pack by id. Raises PackError if absent/invalid — a
    comparison naming a pack that isn't there is a build error, surfaced."""
    from pathlib import Path

    p = _stock_pack_dir() / f"{pack_id}.pack.md"
    if not p.is_file():
        raise PackError(f"stock pack {pack_id!r} not found at {p}")
    return parse_pack(Path(p).read_text(encoding="utf-8"), pack_id=pack_id)


def comparisons() -> list[str]:
    return sorted(_COMPARISONS)


_PACKS_DIRNAME = ".xlii"
_PACKS_SUBDIR = "packs"


def _project_packs(path: str) -> list[Pack]:
    """Every *.pack.md under the nearest ancestor .xlii/packs/ of *path*.

    drafts/ is left UNLOADED — a draft is not an active pack until the promote
    verb sets its bit (proposals/lint.md L5). A pack that won't parse is
    skipped here; pack-check is where its errors surface."""
    from pathlib import Path

    p = Path(path).resolve()
    for parent in [p, *p.parents]:
        packs = parent / _PACKS_DIRNAME / _PACKS_SUBDIR
        if packs.is_dir():
            out: list[Pack] = []
            for f in sorted(packs.glob("*.pack.md")):
                try:
                    out.append(parse_pack(f.read_text(encoding="utf-8"),
                                          pack_id=f.name[: -len(".pack.md")]))
                except (PackError, OSError):
                    continue  # a broken pack lints via pack-check, not here
            return out
    return []


def _stock_suffix_claims(path: str) -> list[str]:
    """Stock comparison ids whose recognizer claims *path* (the fixed proof
    set — pack-check, plugin-md, shell-safety, procedure-order, turn-honesty)."""
    hits: list[str] = []
    for name, spec in _COMPARISONS.items():
        try:
            if spec["recognize"](path):
                hits.append(name)
        except Exception:  # noqa: BLE001 — a bad recognizer skips itself
            continue
    return hits


def resolve_comparison(path: str) -> tuple[Optional[str], Optional[Pack], Optional[Finding]]:
    """(comparison_name, project_pack, conflict) for *path*.

    Precedence is the COMPARISON ID, not a blanket bit:
    - a project pack whose id == a stock comparison FILLS that slot (its data
      wins; stock is the template — the tasks name-clash rule);
    - stock ids claiming the artifact by suffix stand on their own;
    - TWO DIFFERENT ids claiming one artifact ⇒ a bind-conflict finding,
      neither runs;
    - exactly one claimant ⇒ that one.
    project_pack is returned when the winner is project-supplied (its data
    drives the run); None means run the stock comparison."""
    project = _project_packs(path)
    proj_by_suffix = [pk for pk in project
                      if any(str(path).endswith(sfx) for sfx in pk.suffixes)]
    stock_ids = _stock_suffix_claims(path)

    # A project pack that shares a stock id is the filled-in copy: its data
    # drives that same comparison. Collapse those into the stock id.
    claim_ids: dict[str, Optional[Pack]] = {}
    for sid in stock_ids:
        override = next((pk for pk in proj_by_suffix if pk.pack_id == sid), None)
        claim_ids[sid] = override            # None ⇒ pure stock
    for pk in proj_by_suffix:
        if pk.pack_id not in claim_ids:
            claim_ids[pk.pack_id] = pk        # a project-only comparison

    if not claim_ids:
        return None, None, None
    if len(claim_ids) > 1:
        names = ", ".join(sorted(claim_ids))
        return None, None, Finding(
            kind="bind-conflict", locator=str(path), rule_id="lint.bind-conflict",
            evidence=f"{path!r} is claimed by {len(claim_ids)} comparisons "
                     f"({names}) — name one explicitly; neither ran")
    (name, pack), = claim_ids.items()
    return name, pack, None


def infer_comparison(path: str) -> Optional[str]:
    """The name-only view of :func:`resolve_comparison` (bind-conflict → None).
    Recognition FAILS LOUD at the caller: an unclaimed artifact is a finding,
    never a best-effort walk with the wrong lens (proposals/lint.md law)."""
    name, _pack, _conflict = resolve_comparison(path)
    return name


def lint_text(raw: str, *, comparison: str, pack_id: str = "",
              cfg: Any = None) -> list[Finding]:
    """Run one comparison over *raw*: the CLOSED pass first, then the rubric
    ring (L2) if the comparison carries one. Unknown comparison, or an
    oracle-only comparison, is a finding, not a crash.

    ``cfg`` reaches the evaluator (rubric ring). Absent ⇒ the rubric still runs
    with the default backend; no key ⇒ it fails safe to the closed findings."""
    spec = _COMPARISONS.get((comparison or "").strip())
    if spec is None:
        known = ", ".join(comparisons()) or "(none)"
        return [Finding(kind="no-comparison", locator="",
                        rule_id="lint.comparison",
                        evidence=f"unknown comparison {comparison!r} — known: {known}",
                        pack_id=pack_id)]

    # 1) Closed pass — walk, text runner, or (rubric-only comparisons) nothing.
    closed: list[Finding] = []
    rubric_pack_id = spec.get("rubric")
    walk_pack = spec.get("walk")
    if walk_pack:
        try:
            pack = load_stock_pack(str(walk_pack))
        except PackError as e:
            return [Finding(kind="lint-error", locator="",
                            rule_id=f"{comparison}.pack", evidence=str(e),
                            pack_id=str(walk_pack))]
        closed = _walk_artifact(raw, pack)
        rubric_pack_id = rubric_pack_id or walk_pack  # a walk pack may also rubric
    elif spec.get("run") is not None:
        closed = spec["run"](raw, pack_id=pack_id)
    elif not rubric_pack_id:
        return [Finding(kind="no-comparison", locator="",
                        rule_id="lint.comparison.text",
                        evidence=f"comparison {comparison!r} runs over a path, "
                                 "not text — call lint(path)",
                        pack_id=pack_id)]

    # 2) Rubric ring (L2) — Jev on the candidates the closed pass named, or a
    # whole-artifact question. Fail-safe: no key ⇒ empty, closed stands.
    if rubric_pack_id:
        try:
            rpack = load_stock_pack(str(rubric_pack_id))
        except PackError:
            rpack = None
        if rpack is not None:
            closed = closed + _run_rubric(raw, rpack, closed, cfg=cfg)
    return closed


def _run_pack(raw: str, pack: "Pack", *, cfg: Any = None) -> list[Finding]:
    """Run a Pack's OWN data — the closed pass (walk for a walk pack) then the
    rubric ring. The path a PROJECT pack takes: pure data, no Python row, so a
    new domain is a file (the L4/L5 invariant). A rubric-only project pack (no
    state/requirements) runs just the ring."""
    closed = _walk_artifact(raw, pack) if (pack.state or pack.requirements) else []
    if pack.rubric:
        closed = closed + _run_rubric(raw, pack, closed, cfg=cfg)
    return closed


def lint(path: str, *, comparison: str = "", cfg: Any = None) -> list[Finding]:
    """The path entry the ``lint`` tool calls. Resolves the comparison (a
    named arg, else inference over stock rows + project .xlii/packs/ with
    id-precedence), surfaces a bind-conflict, then runs the closed pass and
    (L2) the rubric ring.

    ``cfg`` reaches the evaluator; absent/keyless ⇒ closed floor only. Reading
    the artifact is best-effort — an oracle runner may not need the bytes."""
    path = resolve_sample(path)
    named = (comparison or "").strip()
    project_pack: Optional[Pack] = None
    if named:
        # An explicit arg points at one slot — no inference/clash. Same
        # id-precedence as inference: a project pack with that id (a promoted
        # project-only id, or one filling a stock slot) runs its own data.
        comp = named
        project_pack = next(
            (pk for pk in _project_packs(path) if pk.pack_id == named), None)
    else:
        comp, project_pack, conflict = resolve_comparison(path)
        if conflict is not None:
            return [conflict]
        if not comp:
            return [Finding(
                kind="no-comparison", locator=str(path), rule_id="lint.infer",
                evidence=f"no comparison recognizes {path!r} — name one "
                         f"(known: {', '.join(comparisons()) or 'none'})")]
    # A project pack winner (its id filled the slot, or a project-only id):
    # read the artifact and run the pack's OWN data — no stock row involved.
    if project_pack is not None:
        try:
            from pathlib import Path

            raw = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return [Finding(kind="lint-error", locator=str(path),
                            rule_id="lint.read", evidence=str(e))]
        return _run_pack(raw, project_pack, cfg=cfg)

    spec = _COMPARISONS.get(comp)
    if spec is None:
        return lint_text("", comparison=comp)  # reuses the unknown-comparison finding
    oracle = spec.get("oracle")
    if oracle is not None:
        try:
            return oracle(str(path))
        except Exception as e:  # noqa: BLE001 — an oracle blowup is a finding
            return [Finding(kind="lint-error", locator=str(path),
                            rule_id=f"{comp}.oracle",
                            evidence=f"{type(e).__name__}: {e}", pack_id=comp)]
    # Walk / text / rubric-only: read the artifact, then lint_text dispatches.
    try:
        from pathlib import Path

        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return [Finding(kind="lint-error", locator=str(path),
                        rule_id="lint.read", evidence=str(e))]
    return lint_text(raw, comparison=comp, pack_id=comp, cfg=cfg)


# --------------------------------------------------------------------------- #
#  L5 — promote: the owner activates a draft the author seat wrote.
#  Re-runs the proof (pack-check → closed walk on the pair → rubric on the
#  residue) and moves drafts/<name> to packs/<name> ONLY on a clean pass.
# --------------------------------------------------------------------------- #

_DRAFTS_SUBDIR = "drafts"


@dataclass(frozen=True)
class PromoteResult:
    """The verdict of a promote attempt. ``ok`` means the draft passed its own
    proof and was activated; ``activated_path`` is where it landed (or ""). The
    ``findings`` are the reasons a refusal refused — the message IS the fix."""
    ok: bool
    pack_id: str
    activated_path: str = ""
    findings: list[Finding] = field(default_factory=list)


def _proof_findings(draft_raw: str, pack: "Pack", *, cfg: Any) -> list[Finding]:
    """Re-run a draft's own proof. Closed-first, in order:

    1. pack-check the draft (a draft that won't parse can't be promoted);
    2. the clean specimen must lint EMPTY under the pack's own data;
    3. the dirty specimen must lint NON-empty (the pack catches its own dirt);
    4. each rubric question with specimens runs under evaluate — but a
       ``calibrated: true`` claim is IGNORED (the promote re-measures), and a
       question with no specimen pair is DROPPED, not trusted.

    An unnamed or unreadable specimen is a refusal, never a pass by omission —
    a pack that proves nothing is not promoted (proposals/lint.md L5)."""
    out: list[Finding] = _check_pack_document(draft_raw, pack_id=pack.pack_id)
    if out:
        return out  # closed-first: a malformed draft never reaches the walk

    spec = pack.specimens or {}
    clean = str(spec.get("clean") or "").strip()
    dirty = str(spec.get("dirty") or "").strip()
    if not clean or not dirty:
        return [Finding(
            kind="no-specimen", locator="specimens", rule_id="promote.specimens",
            evidence="promote needs both a clean and a dirty specimen the pack "
                     "was proven against — name them under `specimens:` "
                     "(clean should lint empty, dirty should not). A pack with "
                     "no pair proves nothing.", pack_id=pack.pack_id)]

    from pathlib import Path

    def _read(p: str) -> Optional[str]:
        try:
            return Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    # Closed walk on the pair (the pack's OWN data, no stock row) — the same
    # path _run_pack takes, so promote proves exactly what lint will run.
    for role, sp in (("clean", clean), ("dirty", dirty)):
        raw = _read(sp)
        if raw is None:
            out.append(Finding(
                kind="no-specimen", locator=f"specimens.{role}",
                rule_id="promote.specimen-read",
                evidence=f"the {role} specimen {sp!r} could not be read",
                pack_id=pack.pack_id))
            continue
        closed = _walk_artifact(raw, pack) if (pack.state or pack.requirements) else []
        if role == "clean" and closed:
            out.append(Finding(
                kind="specimen-fail", locator="specimens.clean",
                rule_id="promote.clean-not-clean",
                evidence=f"the clean specimen {sp!r} did not lint empty — the "
                         f"closed pass flagged {len(closed)} finding(s); the "
                         "pack rejects what should pass.", pack_id=pack.pack_id))
        if role == "dirty" and not closed and not pack.rubric:
            out.append(Finding(
                kind="specimen-fail", locator="specimens.dirty",
                rule_id="promote.dirty-not-caught",
                evidence=f"the dirty specimen {sp!r} lint empty — the pack does "
                         "not catch its own dirt. Add a closed rule that names "
                         "the defect, or a rubric question for the residue.",
                pack_id=pack.pack_id))

    # The rubric ring on the dirty specimen — but re-measured, never trusted
    # from a stored ``calibrated`` bit, and only for questions that carry
    # specimens (a question with no pair is dropped, not promoted on faith).
    if pack.rubric:
        dirty_raw = _read(dirty)
        if dirty_raw is not None:
            live = _promotable_rubric(pack)
            if live is not None:
                closed = (_walk_artifact(dirty_raw, live)
                          if (live.state or live.requirements) else [])
                ring = _run_rubric(dirty_raw, live, closed, cfg=cfg)
                # A rubric question the ring could not run (no key, no residue)
                # is not a promote failure by itself — the closed pass already
                # stands; only a rubric that FIRES a defect on the dirty
                # specimen is required for a rubric-only pack to earn its slot.
                if not (pack.state or pack.requirements) and not ring:
                    out.append(Finding(
                        kind="specimen-fail", locator="rubric",
                        rule_id="promote.rubric-silent",
                        evidence="a rubric-only pack's questions did not fire on "
                                 "the dirty specimen — the residue it claims to "
                                 "judge was not found (no key, or the question "
                                 "does not separate the pair).",
                        pack_id=pack.pack_id))
    return out


def _promotable_rubric(pack: "Pack") -> Optional["Pack"]:
    """A copy of *pack* whose rubric drops questions with no specimen pair and
    strips any stored ``calibrated`` claim — promote re-measures, it does not
    trust. Returns None when nothing survives (all questions were faith-only)."""
    import dataclasses

    kept: dict[str, Any] = {}
    for name, q in (pack.rubric or {}).items():
        if not isinstance(q, dict):
            continue
        qq = {k: v for k, v in q.items() if k != "calibrated"}
        kept[name] = qq
    if not kept:
        return None
    return dataclasses.replace(pack, rubric=kept)


def promote_pack(name: str, *, project_root: Any, cfg: Any = None) -> PromoteResult:
    """Activate the draft ``<project_root>/.xlii/packs/drafts/<name>.pack.md``.

    Re-runs the draft's own proof (:func:`_proof_findings`) and, only on a
    clean pass, moves it to ``.xlii/packs/<name>.pack.md``. The author seat
    never activates — promote is the owner's verb, and it re-runs the closed
    walk + evaluate itself so a stale ``calibrated`` bit cannot smuggle a pack
    past the floor (proposals/lint.md L5)."""
    from pathlib import Path

    root = Path(project_root)
    stem = name[:-len(".pack.md")] if name.endswith(".pack.md") else name
    draft = root / _PACKS_DIRNAME / _PACKS_SUBDIR / _DRAFTS_SUBDIR / f"{stem}.pack.md"
    if not draft.is_file():
        return PromoteResult(ok=False, pack_id=stem, findings=[Finding(
            kind="no-draft", locator=str(draft), rule_id="promote.no-draft",
            evidence=f"no draft {stem!r} at {draft} — the author seat writes "
                     "drafts there; promote activates one that exists.")])
    try:
        draft_raw = draft.read_text(encoding="utf-8")
    except OSError as e:
        return PromoteResult(ok=False, pack_id=stem, findings=[Finding(
            kind="lint-error", locator=str(draft), rule_id="promote.read",
            evidence=str(e))])
    try:
        pack = parse_pack(draft_raw, pack_id=stem)
    except PackError as e:
        return PromoteResult(ok=False, pack_id=stem, findings=[Finding(
            kind="bad-pack", locator="frontmatter", rule_id="pack.parse",
            evidence=str(e), pack_id=stem)])

    findings = _proof_findings(draft_raw, pack, cfg=cfg)
    if findings:
        return PromoteResult(ok=False, pack_id=stem, findings=findings)

    dest = root / _PACKS_DIRNAME / _PACKS_SUBDIR / f"{stem}.pack.md"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(draft_raw, encoding="utf-8")
        draft.unlink()
    except OSError as e:
        return PromoteResult(ok=False, pack_id=stem, findings=[Finding(
            kind="lint-error", locator=str(dest), rule_id="promote.activate",
            evidence=str(e), pack_id=stem)])
    return PromoteResult(ok=True, pack_id=stem, activated_path=str(dest))
