"""The import names CI's runner does not have, for the gate's pytest step.

CI installs xlii with only the extras `.github/workflows/test.yml` names
(`uv sync --frozen --extra dev --extra tui --extra audio`); a desk's `.venv`
holds every extra. A test that leaned on the daemon extra went green here and
red in CI (2026-10-27, #911: four seat-JID tests imported `omemo`). The gate
runs pytest extras-blind, the way it runs keyless and tool-blind: the modules
of every package that only the other extras bring in are hidden, in pytest
and in every process a test starts (`gate_site/sitecustomize.py` reads them
from `XLII_GATE_HIDE_MODULES`).

    python scripts/gate_extras.py            # comma-separated module names
    python scripts/gate_extras.py --names    # one per line
"""

from __future__ import annotations

import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def ci_extras() -> set[str]:
    """The extras CI's test job installs, read from its `uv sync` line."""
    text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    for line in text.splitlines():
        if "uv sync" in line and "--extra" in line:
            return set(re.findall(r"--extra\s+([A-Za-z0-9_-]+)", line))
    return set()


def _req_name(req: str) -> str:
    m = _NAME.match(req)
    return _norm(m.group(1)) if m else ""


def _closure(names: set[str]) -> set[str]:
    """The installed distributions *names* pull in, following each one's own
    requirements (requirements that only an extra of theirs asks for are not
    followed)."""
    seen: set[str] = set()
    todo = [n for n in names if n]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            reqs = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        for req in reqs:
            if "extra ==" in req.replace("'", '"').replace('"', ""):
                continue
            todo.append(_req_name(req))
    return seen


def hidden_modules() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras: dict[str, list[str]] = project.get("optional-dependencies", {})
    keep = set(ci_extras())
    base = {_req_name(r) for r in project.get("dependencies", [])}
    for extra in keep:
        base |= {_req_name(r) for r in extras.get(extra, [])}
    have = _closure(base) | {_norm(project["name"])}
    others: set[str] = set()
    for extra, reqs in extras.items():
        if extra not in keep:
            others |= {_req_name(r) for r in reqs}
    gone = _closure(others) - have
    modules: set[str] = set()
    for module, dists in metadata.packages_distributions().items():
        if any(_norm(d) in gone for d in dists) and not any(_norm(d) in have for d in dists):
            if module.isidentifier() and not module.startswith("_"):
                modules.add(module)
    return sorted(modules)


def main(argv: list[str]) -> int:
    mods = hidden_modules()
    if "--names" in argv:
        print("\n".join(mods))
    else:
        print(",".join(mods))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
