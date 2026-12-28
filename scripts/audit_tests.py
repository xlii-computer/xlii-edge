#!/usr/bin/env python3
"""Foreign eyes on the test suite (test-provenance T2): flags ledgers from a brain of another vendor.

A test written by the same mind as the code pins what that mind understood.
This script hands each area's tests, as sentences, to a hired brain through the
gig seam (``xlii.chat_backend.resolve_gig_backend``) with the owner's rules and
nothing else — ``CLAUDE.md``, the **Now** table of ``proposals/README.md`` and
the head of the proposals whose name carries the area word. No session, no
memory, no PR body. The brain answers one line per test: which source class
the sentence belongs to and whether it reads like a 5. The script writes a
ledger per area and provider under ``proposals/test-audit/`` and **never edits
a test**. A second provider's pass on the same area, merged, ranks the flags
both raised first.

Subcommands::

    packs   [--area A ...|--all] [--rules p.md,q.md] [--out DIR]   write the packs; call nothing
    run     --provider NAME [--area A ...|--all] [--rules ...] [--max-packs N] [--packs 2,3] [--out DIR]
    merge   [--area A ...|--all] [--out DIR]                 rank flags across providers

Every ``run`` request lands in the brain ledger as ``agent: test-audit``. The
house meter gates it like any model HTTP (``xlii.power.assert_live``).
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import list_tests as lt  # noqa: E402 — a sibling script, the one definition of a test's sentence and source

CLASSES = ("owner", "live", "spec", "invariant", "property", "shape", "unknown")
AREA_MIN = 5          # areas with fewer tests fold into one `small` pack
PACK_CAP = 100        # sentences per request; larger areas are chunked (an answer must fit MAX_TOKENS with room to think)
PROPOSAL_HEAD = 8_000   # chars of each matching proposal the rules pack carries
PROPOSALS_MAX = 5       # proposals per pack, name order
NOW_ROWS_MAX = 8        # Now-table rows per pack
MAX_TOKENS = 32_000   # a reasoning model spends part of this thinking before the first answer line
OUT_DEFAULT = "proposals/test-audit"

SYSTEM_PROMPT = """You are reviewing the CLAIMS a test suite makes, not its code. Each input line is one test \
written as a sentence: `file:line | marks | sentence | source: ... | disputed: ...` (source and disputed may be \
absent). The marks are mechanical hints: asserts-source-text (the test asserts over the program's own source \
text), exact-string (pins an exact long string), fake-mirror (fakes the module under test), xai-wire (names an \
xAI wire shape), no-source.

The owner's rules follow the tests. They are the only authority: the house rules file and the owner's own \
proposals. Nothing else counts as a rule.

For EVERY input test write exactly one output line, in input order, in this exact format and nothing else:

file:line | class | ok|flag | one sentence

class is the source the claim rests on: owner (a rule the owner states), live (a recorded real service \
response), spec (a standard or vendor document), invariant (holds whatever the design), property (a general \
property such as a round trip), shape (pins only the current shape or wording), unknown.

flag when the sentence reads like a rule the owner did not state; a design choice pinned as if it were a \
requirement; a contradiction with the rules; an xAI-only wire detail asserted as universal; or an idea that \
looks wrong on its face. Otherwise ok. The one sentence says why, plainly. No headings, no commentary, no \
markdown, no blank lines."""


@dataclass
class Pack:
    area: str
    chunk: int
    rows: list[Any]
    rules_files: list[str] = field(default_factory=list)
    rules_text: str = ""

    @property
    def name(self) -> str:
        return self.area if self.chunk == 1 else f"{self.area}+{self.chunk}"


@dataclass
class Verdict:
    file: str
    line: int
    cls: str
    flag: bool
    why: str


# --------------------------------------------------------------------------- #
#  packs
# --------------------------------------------------------------------------- #

def areas_of(rows: list[Any], *, area_min: int = AREA_MIN) -> dict[str, list[Any]]:
    """Rows grouped by area; areas under *area_min* tests fold into ``small``."""
    groups: dict[str, list[Any]] = {}
    for r in rows:
        groups.setdefault(r.area, []).append(r)
    out: dict[str, list[Any]] = {}
    small: list[Any] = []
    for area in sorted(groups):
        if len(groups[area]) < area_min:
            small.extend(groups[area])
        else:
            out[area] = groups[area]
    if small:
        out["small"] = small
    return out


def _word_in(text: str, words: set[str]) -> bool:
    found = set(re.findall(r"[a-z0-9]+", text.lower()))
    return bool(found & words)


def _now_rows(root: Path, words: set[str]) -> str:
    """The Now register's header and the rows that name one of *words*,
    capped — one file per track under ``proposals/now/`` (scripts/now_rows.py)."""
    import now_rows

    return now_rows.table(now_rows.matching(words, root, limit=NOW_ROWS_MAX))


def rules_pack(root: Path, area: str, words: Optional[set[str]] = None,
               extra: Optional[list[str]] = None) -> tuple[list[str], str]:
    """The owner's rules for *area*: CLAUDE.md, the Now rows that name the
    area's words, the head of the proposals — live, then shipped under
    ``done/`` — whose file name carries one of them as a whole word, and any
    *extra* proposals named outright (``--rules``: an area whose programs are
    named for something else, ``daemon`` under ``fabric``). Reads nothing
    else."""
    words = {w.lower() for w in (words or {area})}
    # an area is the first word of its test files (`panes`), a proposal is named for the thing
    # (`pane-layer-spec`): match the singular and the plural of every word
    base = set(words)
    words |= {w + "s" for w in base} | {w + "es" for w in base}
    words |= {w[:-1] for w in base if w.endswith("s") and len(w) > 3} | {w[:-2] for w in base if w.endswith("es") and len(w) > 4}
    files: list[str] = []
    parts: list[str] = []
    claude = root / "CLAUDE.md"
    if claude.is_file():
        files.append("CLAUDE.md")
        parts.append("### CLAUDE.md\n" + claude.read_text(encoding="utf-8", errors="replace"))
    now = _now_rows(root, words)
    if now:
        files.append("proposals/now/ (Now)")
        parts.append("### proposals/now/ — Now\n" + now)
    heads = 0
    seen: set[Path] = set()
    # named outright first, then the live queue, then the shipped programs under done/
    named = [root / e for e in (extra or []) if (root / e).is_file()]
    candidates = named + sorted((root / "proposals").glob("*.md")) + sorted((root / "proposals" / "done").glob("*.md"))
    for p in candidates:
        if p in seen or p.name == "README.md":
            continue
        if p not in named and not _word_in(p.stem, words):
            continue
        if heads >= PROPOSALS_MAX:
            break
        seen.add(p)
        heads += 1
        rel = p.relative_to(root).as_posix()
        files.append(f"{rel} (head)")
        parts.append(f"### {rel} (head)\n" + p.read_text(encoding="utf-8", errors="replace")[:PROPOSAL_HEAD])
    return files, "\n\n".join(parts)


def sentence_line(r: Any) -> str:
    line = f"{r.file}:{r.line} | {','.join(r.marks) or '-'} | {r.sentence}"
    if r.source:
        line += f" | source: {r.source}"
    if r.disputed:
        line += f" | disputed: {r.disputed}"
    return line


def build_packs(root: Path, areas: Optional[list[str]] = None, *, cap: int = PACK_CAP,
                area_min: int = AREA_MIN, extra_rules: Optional[list[str]] = None) -> list[Pack]:
    rows = lt.scan(root / "tests")
    groups = areas_of(rows, area_min=area_min)
    if areas:
        unknown = sorted(set(areas) - set(groups))
        if unknown:
            raise SystemExit(f"audit_tests: unknown area(s) {unknown}; known: {', '.join(sorted(groups))}")
        groups = {a: groups[a] for a in areas}
    packs: list[Pack] = []
    for area, group in groups.items():
        words = {r.area for r in group} if area == "small" else {area}
        files, text = rules_pack(root, area, words, extra_rules)
        for i in range(0, len(group), cap):
            packs.append(Pack(area=area, chunk=i // cap + 1, rows=group[i:i + cap], rules_files=files, rules_text=text))
    return packs


def messages_for(pack: Pack) -> list[dict[str, str]]:
    tests = "\n".join(sentence_line(r) for r in pack.rows)
    user = (f"## tests — area `{pack.area}` ({len(pack.rows)} lines)\n{tests}\n\n"
            f"## the owner's rules\n{pack.rules_text}\n\n"
            f"Answer with exactly {len(pack.rows)} lines, one per test, in input order.")
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------- #
#  the call and the reply
# --------------------------------------------------------------------------- #

_LINE = re.compile(r"^\s*(?P<file>\S+?):(?P<line>\d+)\s*\|\s*(?P<cls>[a-z]+)\s*\|\s*(?P<ok>ok|flag)\s*\|\s*(?P<why>.*?)\s*$", re.I)


def parse_reply(text: str, known: dict[tuple[str, int], Any]) -> tuple[list[Verdict], list[str], int]:
    """Verdicts for lines naming a real test; the raw lines that name none
    (``unverified``); and how many lines were malformed."""
    verdicts: list[Verdict] = []
    unverified: list[str] = []
    malformed = 0
    for raw in text.splitlines():
        if not raw.strip():
            continue
        m = _LINE.match(raw.replace("`", "").strip().lstrip("-*• ").strip())
        if not m:
            malformed += 1
            continue
        key = (m["file"], int(m["line"]))
        if key not in known:
            unverified.append(raw.strip())
            continue
        cls = m["cls"].lower()
        verdicts.append(Verdict(file=key[0], line=key[1], cls=cls if cls in CLASSES else "unknown",
                                flag=m["ok"].lower() == "flag", why=m["why"].strip()))
    return verdicts, unverified, malformed


def _usage_of(resp: Any) -> dict[str, int]:
    u = getattr(resp, "usage", None)
    details = getattr(u, "prompt_tokens_details", None)
    return {
        "in": int(getattr(u, "prompt_tokens", 0) or 0),
        "out": int(getattr(u, "completion_tokens", 0) or 0),
        "cached": int(getattr(details, "cached_tokens", 0) or 0),
    }


def ask(backend: Any, pack: Pack) -> tuple[str, dict[str, int], str]:
    """The reply text, its usage, and a note on how it ended (finish reason, reasoning present)."""
    resp = backend.create(model=backend.model, messages=messages_for(pack), max_tokens=MAX_TOKENS)
    choice = resp.choices[0]
    msg = choice.message
    text = str(getattr(msg, "content", "") or "")
    finish = str(getattr(choice, "finish_reason", None) or "?")
    reasoning = "present" if getattr(msg, "reasoning_content", None) else "absent"
    return text, _usage_of(resp), f"finish_reason={finish}, reasoning_content {reasoning}"


def spend_line(provider: str, model: str, usage: dict[str, int], now: float) -> dict:
    return {"ts": round(now, 3), "surface": "script", "agent": "test-audit", "brain": f"gig:{provider}",
            "model": model, "role": "judges", "in": usage["in"], "cached": usage["cached"],
            "out": usage["out"], "usd": None}


# --------------------------------------------------------------------------- #
#  ledgers
# --------------------------------------------------------------------------- #

def _show(path: Path, root: Path) -> str:
    """*path* relative to *root* when it is inside it, else as given."""
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _check_out_dir(root: Path, out: Path) -> Path:
    out = out.resolve()
    for forbidden in (root / "tests", root / "xlii"):
        if out == forbidden.resolve() or forbidden.resolve() in out.parents:
            raise SystemExit(f"audit_tests: refusing to write under {forbidden.relative_to(root)}/ — ledgers go to {OUT_DEFAULT}/")
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_ledger(out: Path, area: str, provider: str, model: str, verdicts: list[Verdict], unverified: list[str],
                 *, malformed: int, packs: int, usage: dict[str, int], rules_files: list[str],
                 errors: list[str], when: Optional[float] = None) -> Path:
    path = out / f"{area}.{provider}.md"
    flags = [v for v in verdicts if v.flag]
    day = time.strftime("%Y-%m-%d", time.localtime(when or time.time()))
    lines = [f"# test audit · {area} · {provider} ({model}) · {day}", "",
             f"packs: {packs} · tests answered: {len(verdicts)} · flags: {len(flags)} · unverified: {len(unverified)} · "
             f"malformed: {malformed} · tokens in/out: {usage['in']}/{usage['out']}",
             "rules pack: " + (", ".join(rules_files) or "(none)"), ""]
    if errors:
        lines += ["## errors", *[f"- {e}" for e in errors], ""]
    lines += ["## flags"]
    lines += [f"- {v.file}:{v.line} · {v.cls} · {v.why}" for v in flags] or ["- (none)"]
    lines += ["", "## classes"]
    lines += [f"- {v.file}:{v.line} · {v.cls} · {'flag' if v.flag else 'ok'} · {v.why}" for v in verdicts] or ["- (none)"]
    if unverified:
        lines += ["", "## unverified (named no real test)", *[f"- {u}" for u in unverified]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run(root: Path, provider: str, areas: Optional[list[str]], *, backend: Any, out: Path,
        max_packs: int = 0, only_packs: Optional[list[int]] = None, cap: int = PACK_CAP,
        area_min: int = AREA_MIN, ledger_base: Optional[Path] = None,
        extra_rules: Optional[list[str]] = None, log: Callable[[str], None] = print) -> list[Path]:
    """Ask *backend* about every pack and write one ledger per area. Touches
    nothing under tests/ or xlii/. *only_packs* (1-based, in build order)
    resumes a partial pass — the ledger written covers those packs only."""
    out = _check_out_dir(root, out)
    packs = build_packs(root, areas, cap=cap, area_min=area_min, extra_rules=extra_rules)
    if only_packs:
        packs = [p for i, p in enumerate(packs, 1) if i in only_packs]
    if max_packs:
        packs = packs[:max_packs]
    known = {(r.file, r.line): r for p in packs for r in p.rows}
    per_area: dict[str, dict[str, Any]] = {}
    for pack in packs:
        acc = per_area.setdefault(pack.area, {"verdicts": [], "unverified": [], "malformed": 0, "packs": 0,
                                               "usage": {"in": 0, "out": 0, "cached": 0},
                                               "rules": pack.rules_files, "errors": []})
        acc["packs"] += 1
        log(f"audit_tests: {provider} ← {pack.name} ({len(pack.rows)} tests)")
        try:
            text, usage, ended = ask(backend, pack)
        except Exception as e:  # noqa: BLE001 — a failed pack is recorded, the next one still runs
            acc["errors"].append(f"{pack.name}: {type(e).__name__}: {e}")
            continue
        raw = out / "packs" / f"{pack.name}.{provider}.reply.txt"   # the raw reply, beside the packs (scratch)
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text(text, encoding="utf-8")
        for k in acc["usage"]:
            acc["usage"][k] += usage[k]
        if usage["in"] + usage["out"] > 0:
            from xlii.brain_ledger import append_lines

            append_lines([spend_line(provider, backend.model, usage, time.time())], base=ledger_base)
        verdicts, unverified, malformed = parse_reply(text, known)
        if not verdicts:
            acc["errors"].append(f"{pack.name}: nothing parsed — {ended}, content {len(text)} chars, "
                                 f"raw reply at {_show(raw, root)}")
        acc["verdicts"].extend(verdicts)
        acc["unverified"].extend(unverified)
        acc["malformed"] += malformed
    written: list[Path] = []
    for area, acc in per_area.items():
        if only_packs:
            _fold_existing(out / f"{area}.{provider}.md", acc)
        written.append(write_ledger(out, area, provider, backend.model, acc["verdicts"], acc["unverified"],
                                    malformed=acc["malformed"], packs=acc["packs"], usage=acc["usage"],
                                    rules_files=acc["rules"], errors=acc["errors"]))
    return written


_HEAD = re.compile(r"packs: (?P<packs>\d+) · tests answered: \d+ · flags: \d+ · unverified: \d+ · "
                   r"malformed: (?P<malformed>\d+) · tokens in/out: (?P<tin>\d+)/(?P<tout>\d+)")
_CLASS = re.compile(r"^- (?P<file>\S+?):(?P<line>\d+) · (?P<cls>[a-z]+) · (?P<fl>ok|flag) · (?P<why>.*)$")


def _fold_existing(path: Path, acc: dict[str, Any]) -> None:
    """A resumed pass (``--packs``) keeps what the area's ledger already holds:
    earlier verdicts, unverified lines, errors and counts fold into *acc*, and
    a test answered again takes the newer answer."""
    if not path.is_file():
        return
    section = ""
    old_verdicts: list[Verdict] = []
    old_unverified: list[str] = []
    old_errors: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _HEAD.search(raw)
        if m:
            acc["packs"] += int(m["packs"])
            acc["malformed"] += int(m["malformed"])
            acc["usage"]["in"] += int(m["tin"])
            acc["usage"]["out"] += int(m["tout"])
            continue
        if raw.startswith("## "):
            section = raw[3:].strip()
            continue
        if section == "classes":
            c = _CLASS.match(raw)
            if c:
                old_verdicts.append(Verdict(file=c["file"], line=int(c["line"]), cls=c["cls"],
                                            flag=c["fl"] == "flag", why=c["why"]))
        elif section.startswith("unverified") and raw.startswith("- "):
            old_unverified.append(raw[2:])
        elif section == "errors" and raw.startswith("- "):
            old_errors.append(raw[2:])
    newer = {(v.file, v.line) for v in acc["verdicts"]}
    acc["verdicts"] = [v for v in old_verdicts if (v.file, v.line) not in newer] + acc["verdicts"]
    acc["verdicts"].sort(key=lambda v: (v.file, v.line))
    acc["unverified"] = old_unverified + acc["unverified"]
    acc["errors"] = old_errors + acc["errors"]


# --------------------------------------------------------------------------- #
#  merge
# --------------------------------------------------------------------------- #

_FLAG = re.compile(r"^- (?P<file>\S+?):(?P<line>\d+) · (?P<cls>[a-z]+) · (?P<why>.*)$")


def read_flags(path: Path) -> list[Verdict]:
    out: list[Verdict] = []
    section = ""
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith("## "):
            section = raw[3:].strip()
            continue
        if section != "flags":
            continue
        m = _FLAG.match(raw)
        if m:
            out.append(Verdict(file=m["file"], line=int(m["line"]), cls=m["cls"], flag=True, why=m["why"]))
    return out


def merge(out: Path, area: str) -> Optional[Path]:
    """``<area>.md``: flags raised by the most providers first."""
    ledgers = sorted(p for p in out.glob(f"{area}.*.md") if p.name.count(".") == 2)
    if not ledgers:
        return None
    by_test: dict[tuple[str, int], dict[str, Verdict]] = {}
    for path in ledgers:
        provider = path.name.split(".")[1]
        for v in read_flags(path):
            by_test.setdefault((v.file, v.line), {})[provider] = v
    ranked = sorted(by_test.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    providers = [p.name.split(".")[1] for p in ledgers]
    lines = [f"# test audit · {area} · merged ({', '.join(providers)})", "",
             f"providers: {len(providers)} · tests flagged: {len(by_test)}", ""]
    current = None
    for (file, line), per in ranked:
        if len(per) != current:
            current = len(per)
            lines += [f"## raised by {current} of {len(providers)}", ""]
        lines.append(f"- {file}:{line}")
        for provider, v in sorted(per.items()):
            lines.append(f"  - {provider} · {v.cls} · {v.why}")
    path = out / f"{area}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
#  cli
# --------------------------------------------------------------------------- #

def _areas_arg(args: argparse.Namespace) -> Optional[list[str]]:
    if args.all:
        return None
    if not args.area:
        raise SystemExit("audit_tests: name an area (--area tui) or pass --all")
    return list(args.area)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="foreign eyes on the test suite — flags ledgers, never edits")
    ap.add_argument("--root", default=str(REPO_ROOT), help="repo root (default: this checkout)")
    ap.add_argument("--out", default=None, help=f"ledger directory (default: <root>/{OUT_DEFAULT})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("packs", "run", "merge"):
        sp = sub.add_parser(name)
        sp.add_argument("--area", action="append", default=[])
        sp.add_argument("--all", action="store_true")
        if name in ("packs", "run"):
            sp.add_argument("--rules", default="", help="proposals to put in the pack outright, comma-separated repo paths")
        if name == "run":
            sp.add_argument("--provider", required=True, help="a gigwork provider name (another vendor than the tests' author)")
            sp.add_argument("--max-packs", type=int, default=0, help="stop after N packs (a trial)")
            sp.add_argument("--packs", default="", help="only these packs, 1-based in build order, e.g. 2,3 (resume a pass)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    out = Path(args.out) if args.out else root / OUT_DEFAULT
    areas = _areas_arg(args)

    if args.cmd == "packs":
        out = _check_out_dir(root, out / "packs")
        packs = build_packs(root, areas, extra_rules=[r for r in args.rules.split(",") if r.strip()])
        for pack in packs:
            path = out / f"{pack.name}.md"
            msgs = messages_for(pack)
            path.write_text(f"<!-- system -->\n{msgs[0]['content']}\n\n<!-- user -->\n{msgs[1]['content']}\n", encoding="utf-8")
            print(f"{pack.name:24s} {len(pack.rows):4d} tests  rules: {', '.join(pack.rules_files)}  → {_show(path, root)}")
        chars = sum(len(m["content"]) for pack in packs for m in messages_for(pack))
        print(f"{len(packs)} pack(s), ≈{chars // 4:,} input tokens per provider; nothing was asked")
        return 0

    if args.cmd == "run":
        from xlii.chat_backend import GigError, resolve_gig_backend
        from xlii.config import GlobalConfig

        cfg = GlobalConfig.load()
        try:
            backend = resolve_gig_backend(cfg, args.provider)
        except GigError as e:
            print(f"audit_tests: {e}", file=sys.stderr)
            return 1
        only = [int(x) for x in args.packs.split(",") if x.strip()] if args.packs else None
        written = run(root, args.provider, areas, backend=backend, out=out, max_packs=args.max_packs, only_packs=only,
                      extra_rules=[r for r in args.rules.split(",") if r.strip()])
        for p in written:
            print(_show(p, root))
        return 0

    out = _check_out_dir(root, out)
    names = areas or sorted({p.name.split(".")[0] for p in out.glob("*.*.md") if p.name.count(".") == 2})
    for area in names:
        path = merge(out, area)
        print(_show(path, root) if path else f"{area}: no ledgers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
