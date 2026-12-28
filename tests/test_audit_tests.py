"""Foreign eyes on the test suite (test-provenance T2): packs, the reply, the ledgers, the merge.

Every call here goes to a fake backend; the one live test runs only when
``XLII_LIVE_AUDIT`` names a gigwork provider on this desk.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "audit_tests.py"
_LIVE = os.environ.get("XLII_LIVE_AUDIT", "")


def _load():
    spec = importlib.util.spec_from_file_location("audit_tests", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeBackend:
    model = "fake-1"
    label = "fakevendor"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                                  prompt_tokens_details=SimpleNamespace(cached_tokens=7)),
        )


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "proposals").mkdir()
    (root / ".claude").mkdir()
    (root / "CLAUDE.md").write_text("# rules\n\nNever send a message for the owner.\n")
    (root / "proposals" / "README.md").write_text("# Proposals\n\n## Now\n\nOne file per track.\n\n## Later\n\nSECRET-LATER\n")
    (root / "proposals" / "now").mkdir()
    (root / "proposals" / "now" / "2026-10-08-watch-engine.md").write_text(
        "| Track | Status | Where |\n|-------|--------|--------|\n| **Watch engine** | BUILT: the radar fades | x |\n"
    )
    (root / "proposals" / "watch-engine.md").write_text("# Watch engine\n\nWatchers are code-only.\n" + "x" * 20_000)
    (root / "proposals" / "other.md").write_text("# Other\n\nOTHER-PROPOSAL\n")
    (root / "proposals" / "done").mkdir()
    (root / "proposals" / "done" / "watch-radar.md").write_text("# Radar\n\nSHIPPED-RADAR-SPEC\n")
    (root / "proposals" / "done" / "other-done.md").write_text("# Other done\n\nOTHER-DONE\n")
    (root / "proposals" / "done" / "watches-log.md").write_text("# Watches\n\nPLURAL-SPEC\n")
    (root / ".claude" / "memory.md").write_text("SESSION-MEMORY\n")
    (root / "PR.md").write_text("PR-BODY\n")
    (root / "tests" / "test_watch_a.py").write_text(
        'def test_one():\n    """source: owner 2026-10-08 "the radar fades"\n    """\n    assert True\n\n\n'
        "def test_two():\n    assert 1 == 1\n\n\ndef test_three():\n    assert 2\n"
    )
    (root / "tests" / "test_watch_b.py").write_text("def test_four():\n    assert 4\n\n\ndef test_five():\n    assert 5\n")
    (root / "tests" / "test_tiny_x.py").write_text("def test_alone():\n    assert 0 == 0\n")
    return root


def _snapshot(path: Path) -> dict:
    return {p: p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}


def test_packs_group_by_area_fold_small_areas_and_chunk_at_the_cap(tree):
    """source: spec proposals/test-provenance.md T2 — one pack per area, chunked; the owner's rules ride with each"""
    mod = _load()
    packs = mod.build_packs(tree, None, cap=3)
    assert [(p.name, len(p.rows)) for p in packs] == [("watch", 3), ("watch+2", 2), ("small", 1)]
    watch = packs[0]
    assert watch.rules_files == ["CLAUDE.md", "proposals/now/ (Now)", "proposals/watch-engine.md (head)",
                                 "proposals/done/watch-radar.md (head)", "proposals/done/watches-log.md (head)"]
    assert packs[2].rules_files == ["CLAUDE.md"]              # `tiny` names no Now row and no proposal
    assert mod.build_packs(tree, ["watch"], cap=10)[0].name == "watch"
    with pytest.raises(SystemExit, match="unknown area"):
        mod.build_packs(tree, ["nope"])


def test_rules_named_outright_ride_first_even_when_no_name_matches(tree):
    """source: live the daemon area, 2026-10-09 — its programs are named fabric, so no name match found them and 105 of 135 were flagged against no spec"""
    mod = _load()
    files, text = mod.rules_pack(tree, "watch", extra=["proposals/other.md", "proposals/nope.md"])
    assert files[2] == "proposals/other.md (head)" and "OTHER-PROPOSAL" in text   # named first, after CLAUDE.md and Now
    assert "nope" not in " ".join(files)                                            # a missing path is skipped
    assert files.count("proposals/other.md (head)") == 1
    pack = mod.build_packs(tree, ["watch"], extra_rules=["proposals/other.md"])[0]
    assert "proposals/other.md (head)" in pack.rules_files


def test_the_rules_pack_reads_the_rules_and_never_a_session_a_memory_or_a_pr_body(tree):
    """source: invariant the brain gets the owner's rules and nothing of the author's reasoning"""
    mod = _load()
    files, text = mod.rules_pack(tree, "watch")
    assert all(f == "CLAUDE.md" or f.startswith("proposals/") for f in files)
    assert "Never send a message" in text and "the radar fades" in text and "Watchers are code-only" in text
    assert "SECRET-LATER" not in text          # only the Now table of the README, and only its rows for the area
    assert "| Track | Status |" in text
    assert "OTHER-PROPOSAL" not in text        # only proposals whose name carries the area word
    assert "SHIPPED-RADAR-SPEC" in text and "OTHER-DONE" not in text   # shipped programs under done/ count too
    assert "PLURAL-SPEC" in text                                        # `watch` finds `watches`, `panes` finds `pane`
    assert "SESSION-MEMORY" not in text and "PR-BODY" not in text
    assert len(text) < 20_000 + 2_000          # a proposal rides as its head, not whole


def test_messages_carry_every_test_as_a_sentence_line_and_the_rules(tree):
    """source: spec proposals/test-provenance.md T2 — one question per sentence, the format fixed in the system prompt"""
    mod = _load()
    pack = mod.build_packs(tree, ["watch"])[0]
    msgs = mod.messages_for(pack)
    assert msgs[0]["role"] == "system" and "file:line | class | ok|flag | one sentence" in msgs[0]["content"]
    user = msgs[1]["content"]
    assert 'tests/test_watch_a.py:1 | - | one | source: owner 2026-10-08 "the radar fades"' in user
    assert "tests/test_watch_a.py:7 | no-source | two" in user
    assert "Answer with exactly 5 lines" in user and "## the owner's rules" in user


def test_a_reply_is_parsed_verified_against_the_pack_and_the_rest_is_counted(tree):
    """source: spec proposals/test-provenance.md T2 gate — every flag names a real test; the rest is counted, never trusted"""
    mod = _load()
    known = {(r.file, r.line): r for r in mod.build_packs(tree, ["watch"])[0].rows}
    reply = "\n".join([
        "tests/test_watch_a.py:1 | owner | ok | the owner said it",
        "- `tests/test_watch_a.py:7` | SHAPE | FLAG | pins wording",
        "tests/test_watch_a.py:99 | shape | flag | no such line",
        "tests/test_nowhere.py:1 | spec | ok | no such file",
        "this is commentary the brain was told not to write",
        "tests/test_watch_b.py:1 | banana | ok | an unknown class reads as unknown",
        "",
    ])
    verdicts, unverified, malformed = mod.parse_reply(reply, known)
    assert [(v.file, v.line, v.cls, v.flag) for v in verdicts] == [
        ("tests/test_watch_a.py", 1, "owner", False),
        ("tests/test_watch_a.py", 7, "shape", True),
        ("tests/test_watch_b.py", 1, "unknown", False),
    ]
    assert len(unverified) == 2 and malformed == 1


def test_run_writes_one_ledger_per_area_a_spend_line_and_touches_nothing_under_tests(tree, tmp_path):
    """source: invariant the audit writes ledgers and spend, never a test"""
    mod = _load()
    packs = mod.build_packs(tree, None, cap=3)
    replies = []
    for pack in packs:
        lines = [f"{r.file}:{r.line} | shape | {'flag' if i == 0 else 'ok'} | {'pins wording' if i == 0 else 'fine'}"
                 for i, r in enumerate(pack.rows)]
        replies.append("\n".join(lines))
    backend = _FakeBackend(replies)
    before = _snapshot(tree / "tests")
    out = tmp_path / "ledgers"
    ledger_base = tmp_path / "ledger"
    written = mod.run(tree, "fakevendor", None, backend=backend, out=out, cap=3, ledger_base=ledger_base, log=lambda s: None)
    assert sorted(p.name for p in written) == ["small.fakevendor.md", "watch.fakevendor.md"]
    assert _snapshot(tree / "tests") == before
    watch = (out / "watch.fakevendor.md").read_text()
    assert "packs: 2 · tests answered: 5 · flags: 2 · unverified: 0 · malformed: 0 · tokens in/out: 200/40" in watch
    assert "- tests/test_watch_a.py:1 · shape · pins wording" in watch.split("## classes")[0]
    assert ("rules pack: CLAUDE.md, proposals/now/ (Now), proposals/watch-engine.md (head), "
            "proposals/done/watch-radar.md (head), proposals/done/watches-log.md (head)") in watch
    assert len(backend.calls) == 3 and backend.calls[0]["model"] == "fake-1"
    assert (out / "packs" / "watch.fakevendor.reply.txt").read_text() == replies[0]   # the raw reply is kept beside the packs
    spend = "".join(p.read_text() for p in ledger_base.rglob("*.jsonl"))
    assert spend.count('"agent":"test-audit"') == 3 and '"brain":"gig:fakevendor"' in spend and '"cached":7' in spend


def test_a_failed_pack_is_recorded_and_the_next_pack_still_runs(tree, tmp_path):
    """source: property one refused request never loses the others; the ledger names it"""
    mod = _load()
    packs = mod.build_packs(tree, ["watch"], cap=3)
    ok = "\n".join(f"{r.file}:{r.line} | shape | ok | fine" for r in packs[1].rows)
    backend = _FakeBackend([RuntimeError("HTTP 429 slow down"), ok])
    (path,) = mod.run(tree, "fakevendor", ["watch"], backend=backend, out=tmp_path / "l", cap=3,
                      ledger_base=tmp_path / "ledger", log=lambda s: None)
    text = path.read_text()
    assert "## errors" in text and "watch: RuntimeError: HTTP 429 slow down" in text
    assert "packs: 2 · tests answered: 2" in text


def test_an_empty_or_cut_off_reply_is_recorded_with_how_it_ended(tree, tmp_path):
    """source: live kimi k3, 2026-10-08 — 8,003 output tokens of thinking, the answer cut at max_tokens, nothing parsed"""
    mod = _load()
    backend = _FakeBackend([""])
    (path,) = mod.run(tree, "fakevendor", ["watch"], backend=backend, out=tmp_path / "l", cap=10,
                      ledger_base=tmp_path / "ledger", log=lambda s: None)
    text = path.read_text()
    assert "## errors" in text
    assert "watch: nothing parsed — finish_reason=?, reasoning_content absent, content 0 chars, raw reply at" in text
    assert "tests answered: 0" in text


def test_only_packs_resumes_a_pass_with_the_named_packs_alone(tree, tmp_path):
    """source: property a pass can be resumed by pack number without paying for the packs already answered"""
    mod = _load()
    packs = mod.build_packs(tree, ["watch"], cap=3)
    assert len(packs) == 2
    second = "\n".join(f"{r.file}:{r.line} | shape | ok | fine" for r in packs[1].rows)
    backend = _FakeBackend([second])
    (path,) = mod.run(tree, "fakevendor", ["watch"], backend=backend, out=tmp_path / "l", cap=3, only_packs=[2],
                      ledger_base=tmp_path / "ledger", log=lambda s: None)
    assert len(backend.calls) == 1 and "packs: 1 · tests answered: 2" in path.read_text()
    # resumed onto an existing ledger: the earlier pack's answers, counts and tokens are kept
    first = "\n".join(f"{r.file}:{r.line} | shape | {'flag' if i == 0 else 'ok'} | first" for i, r in enumerate(packs[0].rows))
    mod.run(tree, "fakevendor", ["watch"], backend=_FakeBackend([first]), out=tmp_path / "l", cap=3, only_packs=[1],
            ledger_base=tmp_path / "ledger", log=lambda s: None)
    text = path.read_text()
    assert "packs: 2 · tests answered: 5 · flags: 1 · unverified: 0 · malformed: 0 · tokens in/out: 200/40" in text
    classes = text.split("## classes")[1]
    assert classes.count("· first") == 3 and classes.count("· fine") == 2 and "· flag · first" in classes


def test_merge_ranks_flags_raised_by_more_providers_first(tmp_path):
    """source: spec proposals/test-provenance.md T2 — a flag both vendors raise ranks first"""
    mod = _load()
    out = tmp_path / "l"
    out.mkdir()
    (out / "watch.alpha.md").write_text("# x\n\n## flags\n- tests/test_a.py:1 · shape · pins wording\n- tests/test_a.py:9 · owner · odd rule\n\n## classes\n- tests/test_a.py:1 · shape · flag · pins wording\n")
    (out / "watch.beta.md").write_text("# x\n\n## flags\n- tests/test_a.py:1 · unknown · reads like a 5\n\n## classes\n")
    (out / "other.alpha.md").write_text("# x\n\n## flags\n- (none)\n")
    path = mod.merge(out, "watch")
    text = path.read_text()
    assert path.name == "watch.md" and "providers: 2 · tests flagged: 2" in text
    first, second = text.split("## raised by 2 of 2")[1].split("## raised by 1 of 2")
    assert "tests/test_a.py:1" in first and "alpha · shape · pins wording" in first and "beta · unknown · reads like a 5" in first
    assert "tests/test_a.py:9" in second and "tests/test_a.py:9" not in first
    assert mod.merge(out, "nothing") is None


def test_the_cli_writes_packs_asks_nothing_and_refuses_an_out_dir_under_tests_or_xlii(tree, tmp_path, capsys):
    """source: invariant ledgers never land where the gate reads tests or the kernel"""
    mod = _load()
    for bad in (tree / "tests" / "audit", tree / "xlii"):
        with pytest.raises(SystemExit, match="refusing to write under"):
            mod.main(["--root", str(tree), "--out", str(bad), "packs", "--all"])
    out = tmp_path / "out"
    assert mod.main(["--root", str(tree), "--out", str(out), "packs", "--all"]) == 0
    printed = capsys.readouterr().out
    assert "2 pack(s), ≈" in printed and "input tokens per provider; nothing was asked" in printed
    assert sorted(p.name for p in (out / "packs").glob("*.md")) == ["small.md", "watch.md"]
    assert "<!-- system -->" in (out / "packs" / "watch.md").read_text()
    with pytest.raises(SystemExit, match="name an area"):
        mod.main(["--root", str(tree), "--out", str(out), "packs"])


@pytest.mark.skipif(not _LIVE, reason="set XLII_LIVE_AUDIT=<gigwork provider> for one live pack")
def test_live_one_pack_on_a_named_provider_writes_a_ledger(tmp_path):
    """source: live one pack against the provider named in XLII_LIVE_AUDIT, on this desk, recorded under tmp"""
    mod = _load()
    out = tmp_path / "live"
    rc = mod.main(["--out", str(out), "run", "--provider", _LIVE, "--area", "small", "--max-packs", "1"])
    assert rc == 0
    ledgers = list(out.glob("*.md"))
    assert ledgers and "## classes" in ledgers[0].read_text()
