#!/usr/bin/env python3
"""Ban-grep ratchets for the brain/face convergence (godzilla-mothra V0a).

Six machine-checked contracts, frozen against today's tree:

1. ``Path.home()`` is allowed only in the designated path module
   (``xlii/project_paths.py`` — the shared path-resolution seam). Every
   current offender is frozen in the baseline; new ones fail CI.
2. ``isatty`` is allowed only in face/terminal modules (``xlii/tui/``,
   ``xlii/panes/``, ``xlii/tui_textual.py``, ``xlii/terminal_image.py``,
   ``xlii/console_prompt.py``). Core logic probing the terminal is
   brain-matter-in-faces — frozen baseline, no new entries.
3. ``import keyring`` is allowed only in ``xlii/vault.py``, whose key
   chain is verified env var -> OS keyring -> key file (each layer falls
   through on failure). Anywhere else, keyring would be assumed present
   without that fallback — headless bodies break.
4. The pyproject import-linter contract stays complete: every top-level
   kernel module under ``xlii/`` must appear in ``source_modules`` (so a
   NEW kernel module cannot dodge the faces->kernel import contract), no
   stale entries, and ``xlii/__init__.py`` — uncoverable by the contract
   without dragging in its descendants — must not import faces. Every
   ``.py`` file must also sit under an unbroken ``__init__.py`` chain:
   a module in a PEP 420 namespace dir (e.g. dropped into a data dir
   like ``xlii/help/``) is runtime-importable yet invisible to grimp,
   so lint-imports could never analyze it — flagged here instead.
5. ``assert_live`` call sites are the model-HTTP seam (brain posture
   F0, proposals/one-provider.md): the files that call it are the
   frozen map of request-sending sites the posture layer must cover.
   A NEW file joining the seam fails CI until it is added to the
   baseline in the same change that puts it on the map; a file that
   leaves the seam must come off the list. ``xlii/power.py`` defines
   the seam and is designated. Membership is the enforceable proxy:
   it proves a sender joined the seam, not that no other socket
   exists (the posture's F5 address check is that backstop).
6. A file that talks to a model provider without asking the meter is a
   sender the seam (5) cannot see (brain posture F1, the owner 2026-12-14:
   "the second list"). A file under ``xlii/`` that imports a provider SDK
   (``openai``, ``anthropic``, ``xai_sdk``) or holds a model-host address
   (a string whose host is one of ``power.MODEL_HOSTS``, read from
   ``xlii/power.py`` itself so the two lists are one) and never calls
   ``assert_live`` fails CI. Today's such files are frozen as offenders,
   and this list only shrinks: the fix for a new one is to call
   ``assert_live`` before the request, which puts the file on the seam.
   What it cannot see: a host that comes from config at run time (a
   gigwork row's ``base_url``) and a request built from pieces.

Baselines live in ``scripts/contract_baselines.json`` (exact paths, never
wildcards). The ratchet: no new entries ever; Stage 1 burns them down.
Contract 5 is the exception: its list is a map of the seam, and takes a new
file in the change that adds the sender.
Failure output always includes ``new violation vs baseline: <file>``.

Detection is token/AST-based, not regex-over-text, so mentions in comments
and docstrings do not count — only code does.

Usage: ``python scripts/check_contracts.py [--root DIR] [--baseline FILE]``
(defaults: the repo this script lives in, and the JSON next to it).
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import sys
import tokenize
import tomllib
from pathlib import Path

FACES = ("xlii.tui", "xlii.panes", "xlii.tui_textual")
FACE_TOPLEVEL = {"tui", "panes", "tui_textual"}

PATH_HOME_DESIGNATED = {"xlii/project_paths.py"}
ISATTY_ALLOWED_PREFIXES = ("xlii/tui/", "xlii/panes/")
ISATTY_ALLOWED_FILES = {
    "xlii/tui_textual.py",
    "xlii/terminal_image.py",
    "xlii/console_prompt.py",
}
KEYRING_ALLOWED_FILES = {"xlii/vault.py"}
MODEL_SEAM_DESIGNATED = {"xlii/power.py"}

BASELINE_KEYS = ("path_home", "isatty", "keyring", "model_seam", "model_unmetered", "test_source")
MODEL_SDKS = ("openai", "anthropic", "xai_sdk")   # the floor; power.MODEL_SDKS is the list (model_sdks)

HINTS = {
    "path_home": (
        "Path.home() outside the designated path module "
        "(xlii/project_paths.py) — derive the path from xlii.config's "
        "config-dir seam or route it through the path module"
    ),
    "isatty": (
        "isatty outside face/terminal modules — core logic must not probe "
        "the terminal; take the answer from the face via a parameter"
    ),
    "keyring": (
        "keyring imported outside xlii/vault.py — secrets go through "
        "xlii.vault, whose chain falls back env var -> keyring -> key file"
    ),
    "model_seam": (
        "a new assert_live caller is a new model-HTTP sender the brain-posture "
        "map does not cover (proposals/one-provider.md F0) — put the site on the "
        "map (moves / cannot move / exempt) and add the file to the model_seam "
        "baseline in the same change, or route the call through a site already on it"
    ),
    "model_unmetered": (
        "a file that imports a provider SDK or names a model host (power.MODEL_HOSTS) "
        "and never calls assert_live talks to a model past the house meter and the "
        "brain posture (proposals/one-provider.md F1) — call power.assert_live() "
        "before the request (then list the file under model_seam), or send through "
        "a backend from chat_backend's resolvers"
    ),
    "import_contract": (
        "kernel module not covered by the [tool.importlinter] contract — "
        "add it to source_modules so lint-imports guards it"
    ),
    "test_source": (
        "a test with no source line — every new test carries `source: owner|live|spec|"
        "invariant|property|shape …` as its docstring's first line or a `# source:` "
        "comment above it (CLAUDE.md → Tests); "
        "`python scripts/list_tests.py --root <file> --mark no-source` names them"
    ),
}


def _iter_py(root: Path):
    pkg = root / "xlii"
    for path in sorted(pkg.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield path


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _code_name_op_tokens(text: str, filename: str):
    """NAME/OP tokens only — comments, strings, and layout tokens dropped,
    so prose mentions can't false-positive."""
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.NAME, tokenize.OP):
                out.append(tok)
    except tokenize.TokenError as exc:  # pragma: no cover - unparseable file
        raise SystemExit(f"check_contracts: cannot tokenize {filename}: {exc}")
    return out


def scan_path_home(text: str, filename: str, toks=None) -> list[int]:
    """Lines calling ``Path.home(`` (also matches ``pathlib.Path.home(``).
    *toks*: the file's NAME/OP tokens when the caller already has them."""
    if "home" not in text:          # no token can match without the word: skip the tokenizer
        return []
    toks = _code_name_op_tokens(text, filename) if toks is None else toks
    hits = []
    for i in range(len(toks) - 3):
        if (
            toks[i].type == tokenize.NAME
            and toks[i].string == "Path"
            and toks[i + 1].string == "."
            and toks[i + 2].string == "home"
            and toks[i + 3].string == "("
        ):
            hits.append(toks[i].start[0])
    return hits


def scan_isatty(text: str, filename: str, toks=None) -> list[int]:
    """Lines with an ``isatty`` name token (attribute or bare)."""
    if "isatty" not in text:
        return []
    return [
        tok.start[0]
        for tok in (_code_name_op_tokens(text, filename) if toks is None else toks)
        if tok.type == tokenize.NAME and tok.string == "isatty"
    ]


def scan_keyring(text: str, filename: str) -> list[int]:
    """Lines importing the ``keyring`` module (``import`` or ``from``)."""
    if "keyring" not in text:
        return []
    tree = ast.parse(text, filename=filename)
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name == "keyring" or a.name.startswith("keyring.") for a in node.names):
                hits.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "keyring" or node.module.startswith("keyring."):
                hits.append(node.lineno)
    return hits


def _face_imports(text: str, filename: str, importer_pkg: str = "xlii") -> list[int]:
    """Lines where *filename* imports a face module (absolute or relative)."""
    tree = ast.parse(text, filename=filename)
    hits = []

    def face(mod: str) -> bool:
        return any(mod == f or mod.startswith(f + ".") for f in FACES)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(face(a.name) for a in node.names):
                hits.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level:
                mod = f"{importer_pkg}.{mod}" if mod else importer_pkg
            if face(mod) or any(face(f"{mod}.{a.name}") for a in node.names):
                hits.append(node.lineno)
    return hits


def kernel_toplevel_modules(root: Path) -> set[str]:
    """Every top-level module/package under xlii/ except the faces —
    what the import-linter contract's source_modules must list."""
    pkg = root / "xlii"
    mods = set()
    for p in sorted(pkg.iterdir()):
        if p.name == "__pycache__" or p.stem in FACE_TOPLEVEL:
            continue
        if p.is_dir() and (p / "__init__.py").is_file():
            mods.add(f"xlii.{p.name}")
        elif p.suffix == ".py" and p.stem != "__init__":
            mods.add(f"xlii.{p.stem}")
    return mods


def _lister():
    """``scripts/list_tests.py`` — the one definition of a test's source line."""
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import list_tests  # noqa: E402 — a sibling script, not a package

    return list_tests


def scan_assert_live(text: str, filename: str, toks=None) -> list[int]:
    """Lines calling ``assert_live(`` (bare or as ``power.assert_live(``), or
    importing it under another name (``assert_live as _live``): a call by
    that name is a call of it all the same.
    *toks*: the file's NAME/OP tokens when the caller already has them."""
    if "assert_live" not in text:
        return []
    toks = _code_name_op_tokens(text, filename) if toks is None else toks
    return [
        toks[i].start[0]
        for i in range(len(toks) - 1)
        if toks[i].type == tokenize.NAME and toks[i].string == "assert_live"
        and (
            (toks[i + 1].type == tokenize.OP and toks[i + 1].string == "(")
            or (toks[i + 1].type == tokenize.NAME and toks[i + 1].string == "as")
        )
    ]


def _power_const(root: Path, name: str, *, required: bool = True):
    """A constant as ``xlii/power.py`` under *root* writes it, read by AST
    (the checker imports nothing from ``xlii``); a tree without that file
    (a test's made-up tree) takes this repo's own."""
    power = root / "xlii" / "power.py"
    if not power.is_file():
        power = Path(__file__).resolve().parent.parent / "xlii" / "power.py"
    tree = ast.parse(power.read_text(encoding="utf-8"), str(power))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    if required:
        raise SystemExit(f"check_contracts: no {name} in {power}")
    return None


def model_hosts(root: Path) -> tuple[str, ...]:
    """``power.MODEL_HOSTS``, lowercased."""
    return tuple(str(h).lower() for h in _power_const(root, "MODEL_HOSTS"))


def model_sdks(root: Path) -> tuple[str, ...]:
    """``power.MODEL_SDKS`` (import names), never fewer than :data:`MODEL_SDKS`."""
    listed = _power_const(root, "MODEL_SDKS", required=False) or ()
    return tuple(dict.fromkeys([*MODEL_SDKS, *(str(s) for s in listed)]))


def model_paths(root: Path) -> dict[str, str]:
    """``power.MODEL_PATHS``: a host that is a model API only under one path."""
    got = _power_const(root, "MODEL_PATHS", required=False) or {}
    return {str(h).lower(): str(p) for h, p in got.items()}


def _host_path_of(value: str) -> tuple[str, str]:
    """(host, path) of a URL, or of ``host[:port][/path]`` written with no
    scheme; the port is not part of the host."""
    from urllib.parse import urlsplit

    raw = value.strip()
    if "://" in raw:
        try:
            parts = urlsplit(raw)
            return (parts.hostname or "").lower().rstrip("."), parts.path or ""
        except ValueError:
            return "", ""
    head, _, path = raw.partition("/")
    host = head.rsplit("@", 1)[-1]
    if host.count(":") == 1:
        host, port = host.split(":")
        if not (port.isdigit() or port == "x"):     # "x": an f-string's {port}
            return "", ""
    return host.lower().rstrip("."), "/" + path


def _host_of(value: str) -> str:
    return _host_path_of(value)[0]


def _sdk_named(module: str, sdks: tuple[str, ...]) -> bool:
    module = str(module or "")
    return any(module == s or module.startswith(s + ".") for s in sdks)


def scan_model_unmetered(text: str, filename: str, hosts: tuple[str, ...], *,
                         sdks: tuple[str, ...] = (), paths: dict | None = None) -> list[int]:
    """Lines where a file reaches a model provider: an import of a provider
    SDK (by statement, or by name through ``importlib.import_module`` or
    ``__import__`` with a constant), or a string or bytes (an f-string read
    whole) whose host is a model host or a subdomain of one, with or without
    a scheme or a port, or a path-bound model host (Workers AI) under its
    path. Code only: a docstring that names a host does not count. The
    caller drops files that call ``assert_live``."""
    root = Path(__file__).resolve().parent.parent
    sdks = sdks or model_sdks(root)
    paths = model_paths(root) if paths is None else paths
    lowered = text.lower()               # a host is the same host in any case (_host_of lowers it too)
    if (not any(s.rsplit(".", 1)[-1] in text for s in sdks)
            and not any(h in lowered for h in (*hosts, *paths))):
        return []
    try:
        tree = ast.parse(text, filename)
    except SyntaxError:
        return []
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)
    }
    def model_host(value: str) -> bool:
        host, path = _host_path_of(value)
        if not host:
            return False
        if host in paths:
            return paths[host] in path
        return any(host == h or host.endswith("." + h) for h in hosts)

    in_fstring = {
        id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values
    }
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            # an f-string read whole, each {…} standing as one label: f"https://{r}.api.x.ai"
            whole = "".join(v.value if isinstance(v, ast.Constant) else "x" for v in node.values)
            if len(whole) < 400 and model_host(whole):
                lines.append(node.lineno)
        elif isinstance(node, ast.Import):
            if any(_sdk_named(a.name, sdks) for a in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and (
                    _sdk_named(node.module, sdks)
                    or any(_sdk_named(f"{node.module}.{a.name}", sdks) for a in node.names)):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and node.args:
            # an SDK brought in by name: importlib.import_module("openai"), __import__("anthropic")
            fn = node.func
            called = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
            first = node.args[0]
            if (called in ("import_module", "__import__") and isinstance(first, ast.Constant)
                    and isinstance(first.value, str) and _sdk_named(first.value, sdks)):
                lines.append(node.lineno)
        elif (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))
              and id(node) not in docstrings and id(node) not in in_fstring
              and len(node.value) < 400
              and model_host(node.value if isinstance(node.value, str)
                             else node.value.decode("latin-1"))):
            lines.append(node.lineno)
    return sorted(set(lines))


def unsourced_tests(root: Path) -> dict[str, int]:
    """Per test file under ``tests/``, how many tests carry no source line (zeros omitted)."""
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return {}
    counts: dict[str, int] = {}
    for row in _lister().scan(tests_dir, marks=False):     # only the source line counts here
        if "no-source" in row.marks:
            counts[row.file] = counts.get(row.file, 0) + 1
    return counts


def check_count_ratchet(name, counts, baseline, problems):
    """Per-file counts: more than the baseline -> fail; fewer -> stale, fail (the ratchet only tightens)."""
    for rel in sorted(set(counts) | set(baseline)):
        now, frozen = int(counts.get(rel, 0)), int(baseline.get(rel, 0))
        if now > frozen:
            problems.append(
                f"new violation vs baseline: {rel} [{name}] {now} unsourced tests, baseline {frozen} — {HINTS[name]}"
            )
        elif now < frozen:
            problems.append(
                f"stale baseline entry: {rel} [{name}] {now} unsourced tests, baseline {frozen} — "
                "lower it in scripts/contract_baselines.json (the ratchet only tightens)"
                + (" or delete the entry" if now == 0 else "")
            )


def check_ratchet(name, violations, baseline, problems):
    """Apply the ratchet: new violation -> fail; stale baseline entry -> fail."""
    baseline_set = set(baseline)
    for path in sorted(set(violations) - baseline_set):
        lines = ",".join(str(n) for n in violations[path])
        problems.append(
            f"new violation vs baseline: {path}:{lines} [{name}] {HINTS[name]}"
        )
    for path in sorted(baseline_set - set(violations)):
        problems.append(
            f"stale baseline entry: {path} [{name}] no longer violates — "
            f"delete it from scripts/contract_baselines.json (the ratchet only tightens)"
        )


def namespace_orphans(root: Path) -> list[str]:
    """``.py`` files whose ancestor chain up to ``xlii/`` is missing an
    ``__init__.py`` somewhere — PEP 420 makes them importable, but grimp
    (and therefore lint-imports) never analyzes them, so they would dodge
    the import contract silently."""
    pkg = root / "xlii"
    orphans = []
    for py in _iter_py(root):
        d = py.parent
        while d != pkg.parent:
            if not (d / "__init__.py").is_file():
                orphans.append(_rel(py, root))
                break
            d = d.parent
    return orphans


def check_import_contract(root: Path, problems: list[str]) -> None:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        problems.append("import contract missing: no pyproject.toml at root")
        return
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    contracts = data.get("tool", {}).get("importlinter", {}).get("contracts", [])
    contract = next(
        (
            c
            for c in contracts
            if c.get("type") == "forbidden" and "xlii.tui" in c.get("forbidden_modules", [])
        ),
        None,
    )
    if contract is None:
        problems.append(
            "import contract missing: no [tool.importlinter] forbidden contract "
            "for xlii.tui in pyproject.toml"
        )
        return

    listed = set(contract.get("source_modules", []))
    expected = kernel_toplevel_modules(root)
    for mod in sorted(expected - listed):
        rel = "xlii/" + mod.removeprefix("xlii.")
        rel = rel + ("/" if (root / rel).is_dir() else ".py")
        problems.append(
            f"new violation vs baseline: {rel} [import_contract] {HINTS['import_contract']}"
        )
    for mod in sorted(listed - expected):
        problems.append(
            f"stale source_modules entry: {mod} [import_contract] no such module "
            f"under xlii/ — delete it from the pyproject import-linter contract"
        )

    for rel in namespace_orphans(root):
        problems.append(
            f"new violation vs baseline: {rel} [import_contract] .py file inside "
            f"a namespace dir (missing __init__.py on the path to xlii/) — grimp "
            f"cannot analyze it, so lint-imports would never see its imports; add "
            f"__init__.py and list the package in source_modules"
        )

    init = root / "xlii" / "__init__.py"
    if init.is_file():
        for line in _face_imports(init.read_text(encoding="utf-8"), str(init)):
            problems.append(
                f"new violation vs baseline: xlii/__init__.py:{line} [import_contract] "
                f"the xlii root package must not import faces (it sits outside "
                f"source_modules, so lint-imports cannot guard it)"
            )


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=script_dir.parent, help="repo root to scan")
    ap.add_argument(
        "--baseline",
        type=Path,
        default=script_dir / "contract_baselines.json",
        help="frozen baseline JSON",
    )
    args = ap.parse_args(argv)
    root = args.root.resolve()

    baselines = json.loads(args.baseline.read_text(encoding="utf-8"))
    unknown = set(baselines) - set(BASELINE_KEYS) - {k for k in baselines if k.startswith("_")}
    if unknown:
        print(f"check_contracts: unknown baseline keys: {sorted(unknown)}", file=sys.stderr)
        return 1

    hosts, sdks, paths = model_hosts(root), model_sdks(root), model_paths(root)
    scans = {"path_home": scan_path_home, "isatty": scan_isatty, "keyring": scan_keyring,
             "model_seam": scan_assert_live,
             "model_unmetered": lambda text, rel: scan_model_unmetered(text, rel, hosts, sdks=sdks, paths=paths)}
    allowed = {
        "path_home": lambda rel: rel in PATH_HOME_DESIGNATED,
        "isatty": lambda rel: rel.startswith(ISATTY_ALLOWED_PREFIXES) or rel in ISATTY_ALLOWED_FILES,
        "keyring": lambda rel: rel in KEYRING_ALLOWED_FILES,
        "model_seam": lambda rel: rel in MODEL_SEAM_DESIGNATED,
        "model_unmetered": lambda rel: rel in MODEL_SEAM_DESIGNATED,
    }

    violations: dict[str, dict[str, list[int]]] = {k: {} for k in scans}
    for path in _iter_py(root):
        rel = _rel(path, root)
        text = path.read_text(encoding="utf-8")
        toks = None                      # tokenized once per file, shared by the token scans
        for name, scan in scans.items():
            if allowed[name](rel):
                continue
            if name in ("path_home", "isatty", "model_seam"):
                if toks is None and ("home" in text or "isatty" in text or "assert_live" in text):
                    toks = _code_name_op_tokens(text, rel)
                lines = scan(text, rel, toks)
            elif name == "model_unmetered":
                lines = scan(text, rel)
                if lines and rel in violations["model_seam"]:
                    lines = []               # it asks the meter: on the seam, not past it
            else:
                lines = scan(text, rel)
            if lines:
                violations[name][rel] = lines

    problems: list[str] = []
    for name in scans:
        check_ratchet(name, violations[name], baselines.get(name, []), problems)
    source_baseline = baselines.get("test_source", {})
    if not isinstance(source_baseline, dict):
        print("check_contracts: baseline key test_source must map test file -> count", file=sys.stderr)
        return 1
    source_counts = unsourced_tests(root)
    check_count_ratchet("test_source", source_counts, source_baseline, problems)
    check_import_contract(root, problems)

    if problems:
        for p in problems:
            print(p, file=sys.stderr)
        print(f"check_contracts: FAIL ({len(problems)} problem(s))", file=sys.stderr)
        return 1

    for name in scans:
        print(f"OK {name}: {len(baselines.get(name, []))} baselined, 0 new")
    print(
        f"OK test_source: {sum(source_baseline.values())} unsourced tests baselined across "
        f"{len(source_baseline)} file(s), 0 new"
    )
    print(
        "OK import_contract: source_modules complete, no namespace-dir escapes, "
        "root __init__ face-free"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
