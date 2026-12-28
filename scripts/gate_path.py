#!/usr/bin/env python3
"""Print a PATH with the desk's programs hidden, for the gate's pytest step.

CI's runner has none of the programs the stock instrument cards drive
(ffmpeg, ffprobe, magick, mpv, …); this desk has most of them. A test that
leans on one without saying so is green here and red there: #827 (ffmpeg,
2026-10-11) and #835 (magick, 2026-10-13). The gate runs pytest with this
PATH so the desk looks like the runner.

Every folder on PATH that holds a hidden program is replaced by a shadow
folder under the git dir's ``pr-gate-path/`` holding a link to everything else in it;
folders without one stay as they are, so the shadow PATH finds exactly what
the real one finds, minus the hidden programs. The names come from the stock
cards' ``probe.binary`` lines, so a new card is covered the day it lands, and
from the harness programs ``xlii.harness.detect`` knows (claude, codex,
cursor-agent, …: the runner has none of them either, speak-easy #22), so a new
harness is covered the same way; ``RUNNER_HAS`` keeps what GitHub's ubuntu
runner does carry.

    scripts/gate_path.py            the shadow PATH (built fresh each run)
    scripts/gate_path.py --names    the hidden names, one per line
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / "xlii" / "stock_plugins"


def _git_dir() -> Path:
    """The repo's git dir — ``.git`` in a clone, ``.git/worktrees/<name>`` in a
    worktree (where ``.git`` is a file and nothing can be made under it)."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--absolute-git-dir"],
                             capture_output=True, text=True, timeout=10, check=True).stdout.strip()
        if out:
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return ROOT / ".git"


SHADOW = _git_dir() / "pr-gate-path"

# What the runner has (ubuntu-latest): hiding these here would make the gate
# stricter than CI and red for no reason.
RUNNER_HAS = frozenset({"node", "python", "python3", "git", "bash", "sh"})
# Programs a card runs that its probe line does not name.
ALSO = frozenset({"ffprobe", "identify", "convert", "magick", "aubio"})


def harness_binaries() -> set[str]:
    """External harness CLI binaries registered in ``xlii.harness.detect``.

    CI's runner has none of these (claude, cursor-agent, codex, grok, agy, …)
    while the desk has most. Without hiding them, a test that leans on a
    real harness binary on PATH passes on the desk and fails in CI
    (speak-easy #22, 2026-12-13). Dotted Python module targets (such as
    ``xlii.muse_acp``) are skipped — they are not PATH executables.
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from xlii.harness.detect import HARNESS_SPECS

    out: set[str] = set()
    for spec in HARNESS_SPECS.values():
        for name in spec.binaries:
            if name and "." not in name and "/" not in name:
                out.add(name)
    return out


def hidden_names(cards: Path = CARDS) -> list[str]:
    """Every program a stock instrument card probes for, every external harness
    CLI binary, plus ``ALSO``, minus what the runner has."""
    names: set[str] = set(ALSO) | harness_binaries()
    for card in sorted(cards.glob("*.md")):
        text = card.read_text(encoding="utf-8", errors="replace")
        head = text.split("\n---", 2)[0] if text.startswith("---") else ""
        if not re.search(r"^style:\s*instrument\s*$", head, re.M):
            continue
        for m in re.finditer(r"^\s+binary:\s*(.+?)\s*$", head, re.M):
            raw = m.group(1).strip()
            names.update(n.strip(" '\"") for n in raw.strip("[]").split(",") if n.strip(" '\""))
    return sorted(n for n in names if n and n not in RUNNER_HAS)


def shadow_path(path: str, names: list[str], shadow: Path = SHADOW) -> str:
    """*path* with each folder that holds one of *names* swapped for a shadow
    folder linking everything else in it."""
    if shadow.exists():
        shutil.rmtree(shadow)
    shadow.mkdir(parents=True)
    hide = set(names)
    out: list[str] = []
    for i, entry in enumerate(path.split(os.pathsep)):
        folder = Path(entry)
        try:
            listing = os.listdir(folder) if entry and folder.is_dir() else []
        except OSError:
            listing = []
        if not hide.intersection(listing):
            out.append(entry)
            continue
        mirror = shadow / str(i)
        mirror.mkdir()
        for name in listing:
            if name not in hide:
                os.symlink(folder / name, mirror / name)
        out.append(str(mirror))
    return os.pathsep.join(out)


def main(argv: list[str]) -> int:
    names = hidden_names()
    if argv[1:] == ["--names"]:
        print("\n".join(names))
        return 0
    print(shadow_path(os.environ.get("PATH", ""), names))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
