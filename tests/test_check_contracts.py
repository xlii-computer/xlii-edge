"""Tests for scripts/check_contracts.py — the Stage-0 convergence ratchets
(godzilla-mothra V0a).

Each ratchet is proven in both directions against synthetic trees: green when
only baselined/allowed violations exist, red (with the ``new violation vs
baseline: <file>`` message) on a synthetic NEW violation — so the synthetic
never touches the real tree. The real tree itself is checked once, pinning
the frozen baselines as exact.

The import contract proper is import-linter's job; here we prove the
lint-imports mechanics red/green on a synthetic package (skipped when the
tool isn't installed — CI always has it via the dev extras).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_contracts.py"

_spec = importlib.util.spec_from_file_location("check_contracts", SCRIPT)
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #

def make_tree(tmp_path, files, baseline=None, source_modules=None, pyproject=None):
    """Build a synthetic repo root: xlii/ files, a baseline JSON, and a
    minimal pyproject import contract (source_modules auto-derived unless
    given). Returns (root, baseline_path)."""
    root = tmp_path / "repo"
    (root / "xlii").mkdir(parents=True, exist_ok=True)
    (root / "xlii" / "__init__.py").touch()
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    base = {"path_home": [], "isatty": [], "keyring": []}
    base.update(baseline or {})
    baseline_path = root / "baseline.json"
    baseline_path.write_text(json.dumps(base), encoding="utf-8")

    if pyproject is None:
        if source_modules is None:
            source_modules = sorted(cc.kernel_toplevel_modules(root))
        mods = ", ".join(f'"{m}"' for m in source_modules)
        pyproject = (
            '[tool.importlinter]\nroot_packages = ["xlii"]\n\n'
            "[[tool.importlinter.contracts]]\n"
            'name = "faces import kernel, never the reverse"\n'
            'type = "forbidden"\n'
            'forbidden_modules = ["xlii.tui", "xlii.panes", "xlii.tui_textual"]\n'
            f"source_modules = [{mods}]\n"
            "ignore_imports = []\n"
        )
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root, baseline_path


def run(root, baseline_path, capsys):
    rc = cc.main(["--root", str(root), "--baseline", str(baseline_path)])
    captured = capsys.readouterr()
    return rc, captured.out + captured.err


# --------------------------------------------------------------------------- #
# the real tree: frozen baselines are exact, today's tree is green
# --------------------------------------------------------------------------- #

def test_real_tree_is_green(capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    assert cc.main([]) == 0


# --------------------------------------------------------------------------- #
# path_home ratchet
# --------------------------------------------------------------------------- #

def test_new_path_home_goes_red_with_baseline_message(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path, {"xlii/evil.py": "from pathlib import Path\nX = Path.home() / 'x'\n"}
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/evil.py" in out
    assert "[path_home]" in out


def test_baselined_path_home_stays_green(tmp_path, capsys):
    """source: invariant baselined path home stays green"""
    root, base = make_tree(
        tmp_path,
        {"xlii/old.py": "from pathlib import Path\nX = Path.home()\n"},
        baseline={"path_home": ["xlii/old.py"]},
    )
    assert run(root, base, capsys)[0] == 0


def test_designated_path_module_is_exempt(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path,
        {"xlii/project_paths.py": "from pathlib import Path\nHOME = Path.home()\n"},
    )
    assert run(root, base, capsys)[0] == 0


def test_qualified_pathlib_call_is_caught(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path, {"xlii/evil.py": "import pathlib\nX = pathlib.Path.home()\n"}
    )
    assert run(root, base, capsys)[0] == 1


def test_comment_and_docstring_mentions_do_not_count(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path,
        {
            "xlii/prose.py": (
                '"""Never call Path.home() or isatty here."""\n'
                "# Path.home() and isatty are banned; import keyring is too\n"
                "X = 1\n"
            )
        },
    )
    assert run(root, base, capsys)[0] == 0


def test_one_tokenizing_serves_both_token_scans(tmp_path, capsys):
    """source: invariant the tokens shared across scans and the word pre-filters change no result: both violations in one file are found"""
    text = "import sys\nfrom pathlib import Path\nX = Path.home()\nT = sys.stdin.isatty()\n"
    toks = cc._code_name_op_tokens(text, "x.py")
    assert cc.scan_path_home(text, "x.py", toks) == cc.scan_path_home(text, "x.py") == [3]
    assert cc.scan_isatty(text, "x.py", toks) == cc.scan_isatty(text, "x.py") == [4]
    root, base = make_tree(tmp_path, {"xlii/both.py": text, "xlii/tui/face.py": text})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "xlii/both.py:3 [path_home]" in out and "xlii/both.py:4 [isatty]" in out
    assert "xlii/tui/face.py:3 [path_home]" in out and "xlii/tui/face.py:4" not in out   # isatty allowed in a face


# --------------------------------------------------------------------------- #
# isatty ratchet
# --------------------------------------------------------------------------- #

def test_new_isatty_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path, {"xlii/core_logic.py": "import sys\nTTY = sys.stdout.isatty()\n"}
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/core_logic.py" in out
    assert "[isatty]" in out


def test_isatty_in_face_and_terminal_modules_is_allowed(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path,
        {
            "xlii/tui/__init__.py": "",
            "xlii/tui/chrome.py": "import sys\nTTY = sys.stdout.isatty()\n",
            "xlii/terminal_image.py": "import sys\nTTY = sys.stdout.isatty()\n",
        },
    )
    assert run(root, base, capsys)[0] == 0


# --------------------------------------------------------------------------- #
# keyring ratchet
# --------------------------------------------------------------------------- #

def test_new_keyring_import_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(tmp_path, {"xlii/creds.py": "import keyring\n"})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/creds.py" in out
    assert "[keyring]" in out


def test_keyring_from_import_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path, {"xlii/creds.py": "from keyring.errors import KeyringError\n"}
    )
    assert run(root, base, capsys)[0] == 1


def test_keyring_in_vault_is_allowed(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(tmp_path, {"xlii/vault.py": "import keyring\n"})
    assert run(root, base, capsys)[0] == 0


# --------------------------------------------------------------------------- #
# the ratchet only tightens: stale entries fail too
# --------------------------------------------------------------------------- #

def test_stale_baseline_entry_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path,
        {"xlii/clean.py": "X = 1\n"},
        baseline={"isatty": ["xlii/clean.py"]},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "stale baseline entry: xlii/clean.py" in out


def test_unknown_baseline_key_goes_red(tmp_path, capsys):
    """source: shape"""
    root, base = make_tree(tmp_path, {})
    base.write_text(json.dumps({"path_home": [], "isatty": [], "keyring": [], "typo": []}))
    assert run(root, base, capsys)[0] == 1


# --------------------------------------------------------------------------- #
# import-contract completeness (new kernel modules cannot dodge lint-imports)
# --------------------------------------------------------------------------- #

def test_new_kernel_module_missing_from_source_modules_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path, {"xlii/newborn.py": "X = 1\n"}, source_modules=[]
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/newborn.py" in out
    assert "[import_contract]" in out


def test_stale_source_modules_entry_goes_red(tmp_path, capsys):
    """source: shape"""
    root, base = make_tree(tmp_path, {}, source_modules=["xlii.ghost"])
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "stale source_modules entry: xlii.ghost" in out


def test_py_file_in_namespace_dir_goes_red(tmp_path, capsys):
    # PEP 420 makes xlii/help_data/mod.py importable, but grimp never analyzes
    # it — the completeness check must flag the escape hatch.
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(tmp_path, {"xlii/help_data/mod.py": "X = 1\n"})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/help_data/mod.py" in out
    assert "namespace dir" in out


def test_py_file_under_nested_namespace_dir_goes_red(tmp_path, capsys):
    # The chain check is recursive: cmds/ is a real package here, but the
    # new subdir below it lacks __init__.py.
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(
        tmp_path,
        {
            "xlii/cmds/__init__.py": "",
            "xlii/cmds/newdir/mod.py": "X = 1\n",
        },
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/cmds/newdir/mod.py" in out


def test_root_init_importing_a_face_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(tmp_path, {})
    (root / "xlii" / "__init__.py").write_text("from xlii.tui import console\n")
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/__init__.py" in out


def test_missing_import_contract_goes_red(tmp_path, capsys):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root, base = make_tree(tmp_path, {}, pyproject="[tool.other]\nx = 1\n")
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "import contract missing" in out


# --------------------------------------------------------------------------- #
# lint-imports mechanics, proven on a synthetic package (never the real tree)
# --------------------------------------------------------------------------- #

LINT_IMPORTS = shutil.which("lint-imports")


@pytest.mark.skipif(LINT_IMPORTS is None, reason="import-linter not installed (CI has it)")
def test_lint_imports_goes_red_on_new_kernel_to_face_import_and_green_when_baselined(tmp_path):
    """source: spec docs/ARCHITECTURE.md (the Stage-0 convergence ratchets, scripts/check_contracts.py)"""
    root = tmp_path / "synth"
    (root / "xlii" / "tui").mkdir(parents=True)
    (root / "xlii" / "__init__.py").touch()
    (root / "xlii" / "tui" / "__init__.py").write_text("console = object()\n")
    (root / "xlii" / "kernel_mod.py").write_text("from xlii.tui import console\n")

    contract = (
        '[tool.importlinter]\nroot_packages = ["xlii"]\n\n'
        "[[tool.importlinter.contracts]]\n"
        'name = "faces import kernel, never the reverse"\n'
        'type = "forbidden"\n'
        'source_modules = ["xlii.kernel_mod"]\n'
        'forbidden_modules = ["xlii.tui"]\n'
        "ignore_imports = [{edges}]\n"
    )
    env = {**os.environ, "PYTHONPATH": str(root)}

    (root / "pyproject.toml").write_text(contract.format(edges=""))
    red = subprocess.run(
        [LINT_IMPORTS], cwd=root, env=env, capture_output=True, text=True, timeout=60
    )
    assert red.returncode != 0
    assert "xlii.kernel_mod" in red.stdout

    (root / "pyproject.toml").write_text(
        contract.format(edges='"xlii.kernel_mod -> xlii.tui"')
    )
    green = subprocess.run(
        [LINT_IMPORTS], cwd=root, env=env, capture_output=True, text=True, timeout=60
    )
    assert green.returncode == 0, green.stdout + green.stderr


# --------------------------------------------------------------------------- #
# test_source: a new test with no source line is refused (test-provenance T1)
# --------------------------------------------------------------------------- #

_SOURCED = 'def test_a():\n    """source: shape"""\n    assert True\n'
_UNSOURCED = "def test_b():\n    assert True\n"
_UNSOURCED2 = "def test_c():\n    assert True\n"


def test_unsourced_tests_within_the_baseline_count_stay_green(tmp_path, capsys):
    """source: spec proposals/test-provenance.md T1 — the baseline is today's count, shrink-only"""
    root, base = make_tree(
        tmp_path, {"tests/test_a.py": _SOURCED + _UNSOURCED + _UNSOURCED2},
        baseline={"test_source": {"tests/test_a.py": 2}},
    )
    rc, out = run(root, base, capsys)
    assert rc == 0
    assert "OK test_source: 2 unsourced tests baselined across 1 file(s), 0 new" in out


def test_one_more_unsourced_test_than_the_baseline_goes_red_naming_the_file(tmp_path, capsys):
    """source: spec proposals/test-provenance.md T1 gate — an unsourced new test fails the gate by name"""
    root, base = make_tree(
        tmp_path, {"tests/test_a.py": _SOURCED + _UNSOURCED + _UNSOURCED2},
        baseline={"test_source": {"tests/test_a.py": 1}},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: tests/test_a.py [test_source] 2 unsourced tests, baseline 1" in out
    assert "scripts/list_tests.py --root <file> --mark no-source" in out


def test_a_file_missing_from_the_baseline_with_an_unsourced_test_goes_red(tmp_path, capsys):
    """source: spec proposals/test-provenance.md T1 — a new test file starts at zero"""
    root, base = make_tree(tmp_path, {"tests/test_new.py": _UNSOURCED})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: tests/test_new.py [test_source] 1 unsourced tests, baseline 0" in out


def test_fewer_unsourced_tests_than_the_baseline_is_stale_and_goes_red(tmp_path, capsys):
    """source: spec proposals/test-provenance.md T1 — the ratchet only tightens, so a stale count must be lowered"""
    root, base = make_tree(
        tmp_path, {"tests/test_a.py": _SOURCED}, baseline={"test_source": {"tests/test_a.py": 1}},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "stale baseline entry: tests/test_a.py [test_source] 0 unsourced tests, baseline 1" in out
    assert "or delete the entry" in out


def test_a_baseline_whose_test_source_is_not_a_mapping_goes_red(tmp_path, capsys):
    """source: invariant the baseline's shape is checked before it is trusted"""
    root, base = make_tree(tmp_path, {}, baseline={"test_source": ["tests/test_a.py"]})
    rc, out = run(root, base, capsys)
    assert rc == 1 and "test_source must map test file -> count" in out


def test_a_tree_with_no_tests_dir_and_no_test_source_key_is_green(tmp_path, capsys):
    """source: property synthetic trees without tests/ (every older test in this file) keep passing"""
    root, base = make_tree(tmp_path, {})
    rc, out = run(root, base, capsys)
    assert rc == 0
    assert "OK test_source: 0 unsourced tests baselined across 0 file(s), 0 new" in out


# --------------------------------------------------------------------------- #
# model_seam ratchet (brain posture F0)
# --------------------------------------------------------------------------- #

def test_new_assert_live_sender_goes_red(tmp_path, capsys):
    """source: spec proposals/one-provider.md F0 — a new assert_live caller
    is a model-HTTP sender the brain-posture map does not cover."""
    root, base = make_tree(
        tmp_path, {"xlii/evil.py": "def go():\n    assert_live()\n"}
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/evil.py" in out
    assert "[model_seam]" in out


def test_baselined_assert_live_sender_stays_green(tmp_path, capsys):
    """source: invariant a baselined seam member stays green"""
    root, base = make_tree(
        tmp_path,
        {"xlii/old.py": "def go():\n    assert_live()\n"},
        baseline={"model_seam": ["xlii/old.py"]},
    )
    assert run(root, base, capsys)[0] == 0


def test_assert_live_mentions_do_not_count(tmp_path, capsys):
    """source: spec proposals/one-provider.md F0 — token detection, so a
    comment or string naming assert_live is not a seam member."""
    root, base = make_tree(
        tmp_path,
        {"xlii/talk.py": "# call assert_live() first\nS = 'assert_live()'\n"},
    )
    assert run(root, base, capsys)[0] == 0


def test_assert_live_called_under_another_name_is_a_seam_member(tmp_path, capsys):
    """source: invariant a sender that imports assert_live under another name and calls that is on the seam like any caller"""
    root, base = make_tree(
        tmp_path,
        {"xlii/alias.py": "from xlii.power import assert_live as _live\n\n\ndef go():\n    _live()\n"},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/alias.py" in out
    assert "[model_seam]" in out


# --------------------------------------------------------------------------- #
# model_unmetered: the second list (brain posture F1)
# --------------------------------------------------------------------------- #

def test_sdk_client_that_never_asks_the_meter_goes_red(tmp_path, capsys):
    """source: owner 2026-12-14 "the second list" — a new file that imports a provider SDK and builds a client without assert_live fails the checker"""
    root, base = make_tree(
        tmp_path,
        {"xlii/sneak.py": "import openai\n\n\ndef go(k):\n    return openai.OpenAI(api_key=k).models.list()\n"},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/sneak.py:1 [model_unmetered]" in out


def test_urllib_to_a_model_host_without_the_meter_goes_red(tmp_path, capsys):
    """source: owner 2026-12-14 "the second list" — plain urllib to a MODEL_HOSTS host, no assert_live, fails the checker"""
    root, base = make_tree(
        tmp_path,
        {"xlii/raw.py": (
            "import urllib.request\n\n\n"
            "def go(body):\n"
            "    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=body)\n"
            "    return urllib.request.urlopen(req)\n"
        )},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "xlii/raw.py:5 [model_unmetered]" in out


def test_asking_house_is_dark_instead_of_assert_live_still_goes_red(tmp_path, capsys):
    """source: spec speak-easy #32 review 2026-12-13 23:47 — a sender that asks house_is_dark() itself and then sends is not on the seam"""
    root, base = make_tree(
        tmp_path,
        {"xlii/own_check.py": (
            "from xlii.power import house_is_dark\n\n\n"
            "def go(http):\n"
            "    if house_is_dark():\n"
            "        return None\n"
            "    return http.post('https://api.x.ai/v1/chat/completions')\n"
        )},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "[model_unmetered]" in out


def test_subdomain_and_fstring_hosts_count(tmp_path, capsys):
    """source: property a model host counts as a subdomain and inside an f-string read whole, as power.is_model_url reads it"""
    root, base = make_tree(
        tmp_path,
        {"xlii/sub.py": "R = 'eu'\nURL = f'https://{R}.api.x.ai/v1'\nB = 'us-east.api.openai.com'\n"},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/sub.py:2,3 [model_unmetered]" in out


def test_a_sender_that_calls_assert_live_is_on_the_seam_not_unmetered(tmp_path, capsys):
    """source: spec proposals/one-provider.md decision 8 — the fix for an unmetered sender is assert_live, which puts it on model_seam"""
    files = {"xlii/good.py": (
        "import anthropic\nfrom xlii.power import assert_live\n\n\n"
        "def go(k):\n    assert_live()\n    return anthropic.Anthropic(api_key=k)\n"
    )}
    root, base = make_tree(tmp_path, files)
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "[model_seam]" in out and "[model_unmetered]" not in out
    root, base = make_tree(tmp_path / "listed", files, baseline={"model_seam": ["xlii/good.py"]})
    assert run(root, base, capsys)[0] == 0


def test_docstrings_comments_and_other_hosts_do_not_count(tmp_path, capsys):
    """source: invariant detection is AST based: a docstring or comment naming a model host, or a host that is not a model's, is not a sender"""
    root, base = make_tree(
        tmp_path,
        {"xlii/talk.py": (
            '"""Talks about https://api.openai.com/v1 and import openai."""\n'
            "# openai.OpenAI() at api.x.ai\n"
            "DOCS = 'https://docs.x.ai/docs'\n"
            "MB = 'https://musicbrainz.org/ws/2'\n"
            "NOTX = 'api.x.ai.example.org'\n"
        )},
    )
    assert run(root, base, capsys)[0] == 0


def test_baselined_unmetered_file_stays_green_and_a_fixed_one_must_come_off(tmp_path, capsys):
    """source: invariant model_unmetered is an offender list: a frozen file stays green, and one that stops offending is stale and fails"""
    root, base = make_tree(
        tmp_path,
        {"xlii/old.py": "HOST = 'api.groq.com'\n", "xlii/fixed.py": "X = 1\n"},
        baseline={"model_unmetered": ["xlii/old.py"]},
    )
    assert run(root, base, capsys)[0] == 0
    root, base = make_tree(
        tmp_path / "stale",
        {"xlii/fixed.py": "X = 1\n"},
        baseline={"model_unmetered": ["xlii/fixed.py"]},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "stale baseline entry: xlii/fixed.py [model_unmetered]" in out


def test_model_hosts_are_read_from_power_py_itself(tmp_path):
    """source: invariant the checker's model hosts are power.MODEL_HOSTS, one list, read from the file"""
    from xlii.power import MODEL_HOSTS

    assert cc.model_hosts(REPO_ROOT) == tuple(h.lower() for h in MODEL_HOSTS)
    root = tmp_path / "r"
    (root / "xlii").mkdir(parents=True)
    (root / "xlii" / "power.py").write_text("MODEL_HOSTS = ('api.example-model.test',)\n", encoding="utf-8")
    assert cc.model_hosts(root) == ("api.example-model.test",)


def test_a_model_host_written_in_capitals_counts(tmp_path, capsys):
    """source: property a host is the same host in any letter case, as power.is_model_url reads it: the second list sees 'API.X.AI'"""
    root, base = make_tree(tmp_path, {"xlii/caps.py": "URL = 'https://API.X.AI/v1'\n"})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/caps.py:1 [model_unmetered]" in out


def test_an_sdk_taken_with_from_import_or_by_a_submodule_counts(tmp_path, capsys):
    """source: owner 2026-12-14 "the second list" — a provider SDK imported as `from anthropic import Anthropic`, or by one of its submodules, is the same import"""
    root, base = make_tree(
        tmp_path,
        {"xlii/frm.py": "from anthropic import Anthropic\n\n\ndef go(k):\n    return Anthropic(api_key=k)\n",
         "xlii/part.py": "import openai.types\nfrom xai_sdk.chat import user\n"},
    )
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "xlii/frm.py:1 [model_unmetered]" in out and "xlii/part.py:1,2 [model_unmetered]" in out


def test_the_senders_the_second_list_let_through_are_caught(tmp_path, capsys):
    """source: spec speak-easy #32 review 2026-12-14 15:00 CST ("what still passes: an SDK brought in by name; a host with a port and no scheme; Cloudflare's Workers AI path; a host as bytes; another provider's SDK") — each, one line in a new file, fails the checker on its own line"""
    root, base = make_tree(tmp_path, {"xlii/sly.py": (
        "import importlib\n"
        "a = importlib.import_module('openai')\n"
        "b = __import__('anthropic')\n"
        "c = 'api.openai.com:443'\n"
        "d = f'https://api.cloudflare.com/client/v4/accounts/{a}/ai/run/{b}'\n"
        "e = b'https://api.x.ai/v1'\n"
        "import groq\n"
        "from google import genai\n"
        "f = f'api.anthropic.com:{c}'\n"
    )})
    rc, out = run(root, base, capsys)
    assert rc == 1
    assert "new violation vs baseline: xlii/sly.py:2,3,4,5,6,7,8,9 [model_unmetered]" in out


def test_cloudflare_outside_workers_ai_and_a_word_with_a_colon_do_not_count(tmp_path, capsys):
    """source: invariant only power.MODEL_PATHS' path makes api.cloudflare.com a model host, and a string that only looks like host:port (no digits) is not one"""
    root, base = make_tree(tmp_path, {"xlii/calm.py": (
        "A = 'https://api.cloudflare.com/client/v4/zones'\n"
        "B = 'api.openai.com:latest'\n"
        "import importlib\n"
        "C = importlib.import_module('json')\n"
    )})
    rc, out = run(root, base, capsys)
    assert rc == 0, out


def test_the_checkers_sdks_and_paths_are_read_from_power_py(tmp_path):
    """source: invariant one list: the checker's SDKs and path-bound hosts are power.MODEL_SDKS and power.MODEL_PATHS, read from the file, never fewer SDKs than the checker's floor"""
    import check_contracts as cc

    (tmp_path / "xlii").mkdir()
    (tmp_path / "xlii" / "power.py").write_text(
        "MODEL_HOSTS = ('api.x.ai',)\nMODEL_SDKS = ('sample_eval_ai',)\nMODEL_PATHS = {'gw.example': '/llm/'}\n",
        encoding="utf-8")
    assert cc.model_sdks(tmp_path) == (*cc.MODEL_SDKS, "sample_eval_ai")
    assert cc.model_paths(tmp_path) == {"gw.example": "/llm/"}
    from xlii import power

    assert set(cc.model_sdks(cc.Path(power.__file__).resolve().parent.parent)) >= set(power.MODEL_SDKS)
    assert power.is_model_url("https://api.cloudflare.com/client/v4/accounts/x/ai/run/m")
    assert not power.is_model_url("https://api.cloudflare.com/client/v4/zones")
