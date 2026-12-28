"""Porter's ``hf-intake`` card (2026-10-29): one Hugging Face repo, pinned to
its commit, onto the owner's model shelf on the owner's approve.

Nothing reaches the Hub. ``read_info`` answers from a fake list, and every
``hf download`` is a FAKE ``hf`` first on PATH, which writes the files its box's
``plan.json`` names into ``--local-dir``. The gate is tool-blind, so the real
one is not on PATH there anyway. HOME, the config dir and the shelf are throwaway.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii.instrument_scripts import hf_intake as hf
from xlii.instrument_scripts import transmission as tx

SHA = "f171d7baecaf0123456789abcdef0123456789ab"
REPO = "sample-org/tiny-model"
FILES = [("config.json", 40), ("model.safetensors", 1000), ("tokenizer.json", 30),
         ("pytorch_model.bin", 1000), ("modeling_sample.py", 20), (".gitattributes", 5)]

FAKE_HF = r'''#!{python} -I
import json, os, sys
BOX = {box!r}
args = sys.argv[1:]
plan = json.load(open(os.path.join(BOX, "plan.json")))
json.dump({{"argv": args, "env": {{k: v for k, v in os.environ.items() if k.startswith("HF_")}}}},
          open(os.path.join(BOX, "ran.json"), "w"))
if plan.get("fail"):
    print("ConnectionError: the network dropped", file=sys.stderr)
    sys.exit(1)
out = args[args.index("--local-dir") + 1]
for name, size in plan["write"].items():
    p = os.path.join(out, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(b"x" * size)
os.makedirs(os.path.join(out, ".cache", "huggingface"), exist_ok=True)
print(out)
'''


def _doc(files=FILES, **over) -> dict:
    doc = {"sha": SHA, "gated": False, "cardData": {"license": "apache-2.0"},
           "siblings": [{"rfilename": n, "size": s} for n, s in files]}
    doc.update(over)
    return doc


@pytest.fixture
def hfbox(tmp_path, monkeypatch):
    """A throwaway HOME, config dir and shelf, the house LIVE, the Hub's list
    faked and the fake hf first on PATH."""
    home, cfg, shelf, box, bindir = (tmp_path / n for n in ("home", "cfg", "shelf", "box", "bin"))
    for d in (home, cfg, shelf, box, bindir):
        d.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    (cfg / "config.json").write_text(json.dumps({"hf_models_dir": str(shelf), "porter_adds_per_day": 10}))
    exe = bindir / "hf"
    exe.write_text(FAKE_HF.format(python=sys.executable, box=str(box)))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    state = SimpleNamespace(doc=_doc(), asked=[])

    def fake_info(kind, repo, revision, tok=""):
        state.asked.append((kind, repo, revision))
        return state.doc

    monkeypatch.setattr(hf, "read_info", fake_info)
    monkeypatch.setattr(hf, "token", lambda: "hf_FAKEtokenForTests")
    monkeypatch.setattr(hf, "free_bytes", lambda path: 500 * tx.GB)
    monkeypatch.setattr(tx, "_SECRETS", [])
    posted: list = []
    monkeypatch.setattr(hf, "_post_fetch", lambda iid: posted.append(iid) or " · job posted")
    (box / "plan.json").write_text(json.dumps({"write": {}}))
    yield SimpleNamespace(home=home, cfg=cfg, shelf=shelf, box=box, state=state, posted=posted)


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = hf.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _ledger() -> list[dict]:
    return [json.loads(x) for x in tx.ledger_path().read_text().splitlines()]


def _approve(hfbox, *extra: str) -> str:
    code, out, err = run("download", "--repo", REPO, "--by", "owner", *extra)
    assert code == 0, err
    (iid,) = hfbox.posted
    return iid


def _as_job(monkeypatch, iid: str) -> None:
    monkeypatch.setattr(hf, "_job_authority", lambda a, i: "d-test-job" if i == iid else pytest.fail(i))


# --------------------------------------------------------------------------- #

def test_safe_formats_keep_weights_that_cannot_run_code_and_leave_pickle_and_python_out():
    """source: owner 2026-10-29 "so that porter can download models, and whatnot"
    formats=safe keeps safetensors and the config/tokenizer files; pickle
    weights and the repo's Python are left out, named; all keeps them;
    .gitattributes is never kept."""
    kept, left = hf.select_files(FILES, "safe")
    assert [n for n, _s in kept] == ["config.json", "model.safetensors", "tokenizer.json"]
    assert left == ["pytorch_model.bin", "modeling_sample.py"]
    kept_all, _ = hf.select_files(FILES, "all")
    assert {n for n, _s in kept_all} == {n for n, _s in FILES} - {".gitattributes"}


@pytest.mark.parametrize("bad", ["../escape.json", "/etc/passwd", "a/../../b", "a\\b.json", "ok/\x1b[2J.json",
                                 ".incoming/x.json", "sub/.xlii-intake.json"])
def test_a_hub_file_name_that_would_leave_the_folder_refuses_the_whole_list(bad):
    """source: invariant a file name from the Hub never writes outside the repo's own folder"""
    with pytest.raises(hf.Refusal, match="would leave the folder"):
        hf.manifest_files(_doc(files=[("config.json", 1), (bad, 1)]))


@pytest.mark.parametrize("bad", ["sample-org", "sample-org/x/y", "../sample-org/x", "sample-org/..", "https://huggingface.co/sample-org/x",
                                 "sample-org/x;rm -rf", "-sample-org/x"])
def test_a_repo_is_org_slash_name_and_nothing_else(bad):
    """source: invariant the repo id becomes two folder names on the shelf and never a path or a flag"""
    with pytest.raises(hf.Refusal):
        hf.parse_repo(bad)
    assert hf.parse_repo("Qwen/Qwen3-235B-A22B") == ("Qwen", "Qwen3-235B-A22B")


def test_look_reads_the_list_and_says_whether_it_fits_and_writes_nothing(hfbox):
    """source: owner 2026-10-29 "i have the storage space" — the look says what fits before anything comes in"""
    code, out, err = run("look", "--repo", REPO)
    assert code == 0, err
    assert f"commit {SHA[:12]}" in out and "3 files" in out and "license apache-2.0" in out
    assert "left out 2 pickle/code file(s)" in out and "fits" in out
    assert str(hfbox.shelf / "sample-org" / "tiny-model") in out
    assert os.listdir(hfbox.shelf) == [] and not tx.ledger_path().exists()


def test_download_is_the_owners_approve_and_stages_on_the_shelf_never_in_home(hfbox):
    """source: owner 2026-10-29 "downloading a model to local-dir /mnt/sample_share/models/Qwen … i have the storage space"
    A seat's --by is refused; the owner's approve pins the commit, keeps the
    manifest in porter's area, stages on the shelf and posts the job."""
    code, _out, err = run("download", "--repo", REPO, "--by", "porter")
    assert code == 1 and "owner's approve" in err and hfbox.posted == []
    iid = _approve(hfbox)
    staging = hfbox.shelf / hf.INCOMING / iid
    assert staging.is_dir() and os.listdir(staging) == []
    m = hf.read_manifest(iid)
    assert (m["sha"], m["dest"]) == (SHA, str(hfbox.shelf / "sample-org" / "tiny-model"))
    assert [n for n, _s in m["files"]] == ["config.json", "model.safetensors", "tokenizer.json"]
    (line,) = [e for e in _ledger() if e["verb"] == "hf"]
    assert (line["inbox"], line["repo"], line["sha"], line["size"]) == (iid, REPO, SHA, 1070)
    assert tx.adds_today() == 1                                 # one day cap with porter's other intakes
    assert not (hfbox.home / ".xlii" / "models").exists()


def test_a_repo_that_does_not_fit_the_shelf_or_the_cap_or_lands_on_a_full_folder_is_refused(hfbox, monkeypatch):
    """source: invariant nothing is staged when the shelf cannot hold the repo"""
    monkeypatch.setattr(hf, "free_bytes", lambda path: hf.FREE_MARGIN + 500)
    code, _out, err = run("download", "--repo", REPO, "--by", "owner")
    assert code == 1 and "does not fit" in err
    monkeypatch.setattr(hf, "free_bytes", lambda path: 500 * tx.GB)
    (hfbox.cfg / "config.json").write_text(json.dumps({"hf_models_dir": str(hfbox.shelf),
                                                       "porter_hf_gb_per_add": 0.000001}))
    code, _out, err = run("download", "--repo", REPO, "--by", "owner")
    assert code == 1 and "over the cap porter_hf_gb_per_add" in err
    (hfbox.cfg / "config.json").write_text(json.dumps({"hf_models_dir": str(hfbox.shelf)}))
    (hfbox.shelf / "sample-org" / "tiny-model").mkdir(parents=True)
    (hfbox.shelf / "sample-org" / "tiny-model" / "x").write_text("mine")
    code, _out, err = run("download", "--repo", REPO, "--by", "owner")
    assert code == 1 and "already there" in err
    assert hfbox.posted == [] and not (hfbox.shelf / hf.INCOMING).exists()


def test_the_job_downloads_the_approved_names_at_the_commit_then_shelves_by_rename(hfbox, monkeypatch):
    """source: spec xlii/stock_plugins/hf-intake.md "The download" — the file names, the pinned commit, the token in env only"""
    iid = _approve(hfbox)
    _as_job(monkeypatch, iid)
    (hfbox.box / "plan.json").write_text(json.dumps({"write": {"config.json": 40, "model.safetensors": 1000,
                                                               "tokenizer.json": 30}}))
    code, out, err = run("fetch", "--id", iid, "--by", "job")
    assert code == 0, err
    ran = json.loads((hfbox.box / "ran.json").read_text())
    assert ran["argv"] == ["download", REPO, "config.json", "model.safetensors", "tokenizer.json",
                           "--repo-type", "model", "--revision", SHA,
                           "--local-dir", str(hfbox.shelf / hf.INCOMING / iid), "--quiet"]
    assert ran["env"]["HF_TOKEN"] == "hf_FAKEtokenForTests" and "hf_FAKE" not in " ".join(ran["argv"])
    assert ran["env"]["HF_HUB_DISABLE_TELEMETRY"] == "1"
    dest = hfbox.shelf / "sample-org" / "tiny-model"
    assert sorted(os.listdir(dest)) == [".xlii-intake.json", "config.json", "model.safetensors", "tokenizer.json"]
    receipt = json.loads((dest / hf.RECEIPT).read_text())
    assert (receipt["sha"], receipt["files"], receipt["intake"]) == (SHA, 3, iid)
    assert f"shelved {REPO}" in out
    assert [e["verb"] for e in _ledger() if e.get("inbox") == iid][-1] == "hf-done"


def test_a_wrong_size_or_a_stray_file_holds_the_whole_repo_in_staging(hfbox, monkeypatch):
    """source: invariant a file that is not the one the Hub listed never reaches the shelf"""
    iid = _approve(hfbox)
    _as_job(monkeypatch, iid)
    (hfbox.box / "plan.json").write_text(json.dumps({"write": {"config.json": 40, "model.safetensors": 999,
                                                               "tokenizer.json": 30, "evil.sh": 5}}))
    code, _out, err = run("fetch", "--id", iid, "--by", "job")
    assert code == 1 and "model.safetensors: 999 bytes, the Hub lists 1000" in err
    assert "evil.sh: not in the approved file list" in err
    assert not (hfbox.shelf / "sample-org").exists()
    assert [e["verb"] for e in _ledger() if e.get("inbox") == iid][-1] == "hf-held"


def test_a_dropped_download_asks_the_job_to_try_again(hfbox, monkeypatch):
    """source: owner 2026-10-29 "its at 33%. so dont interupt it" — a long download survives a drop by resuming"""
    iid = _approve(hfbox)
    _as_job(monkeypatch, iid)
    (hfbox.box / "plan.json").write_text(json.dumps({"fail": True, "write": {}}))
    code, out, _err = run("fetch", "--id", iid, "--by", "job")
    assert code == 75 and out.strip().splitlines()[-1] == "xlii: retry 300 transient"
    assert "the network dropped" in out
    from xlii.failure_class import shell_signal
    sig = shell_signal(75, out)
    assert sig is not None and (sig.cls, sig.after) == ("transient", 300)


def test_fetch_runs_only_as_the_job_an_approve_posted(hfbox, monkeypatch):
    """source: invariant only the owner's approve starts a download — a step by hand or another job is refused"""
    iid = _approve(hfbox)
    code, _out, err = run("fetch", "--id", iid, "--by", "owner")
    assert code == 1 and "fetch-hf job" in err
    monkeypatch.setenv(tx.JOB_VAR, "d-not-a-real-job")
    code, _out, err = run("fetch", "--id", iid, "--by", "job")
    assert code == 1 and "is not a fetch-hf job" in err
    assert not (hfbox.box / "ran.json").exists()


def test_porter_proposes_only_a_repo_the_ask_named_and_all_only_when_asked(monkeypatch):
    """source: spec proposals/porter.md guard 7 "only what the owner or an asking seat names"""
    from xlii.tool_handlers.instruments import _propose_hf

    got = _propose_hf(None, "download", {"repo": REPO}, "get me some model please")
    assert getattr(got, "is_error", False) and "not in the ask" in got.content
    line = _propose_hf(None, "download", {"repo": REPO}, f"porter, grab {REPO} for later")
    assert isinstance(line, str) and f"repo={REPO}" in line and "formats" not in line
    got = _propose_hf(None, "download", {"repo": REPO, "formats": "all"}, f"grab {REPO}")
    assert getattr(got, "is_error", False) and "only when the ask said all" in got.content
    line = _propose_hf(None, "download", {"repo": REPO, "formats": "all"}, f"grab {REPO}, all files")
    assert isinstance(line, str) and "formats=all" in line


def test_the_card_is_porters_traffic_card_its_script_is_network_and_it_passes_the_lint():
    """source: spec proposals/porter.md guard 1 (traffic cards are porter's alone)"""
    from xlii import shellgate
    from xlii.plugin import Plugin, lint_plugins
    from xlii.seat_caps import is_traffic_card
    from xlii.stock_seats import STOCK_SEATS

    m = Plugin(id="hf-intake").manifest()
    assert {a.id for a in m.actions} == {"look", "download"}
    assert m.needs_plan(m.get_action("download")) and not m.needs_plan(m.get_action("look"))
    assert is_traffic_card("hf-intake")
    assert "xlii.instrument_scripts.hf_intake" in shellgate.NETWORK_INSTRUMENT_SCRIPTS
    assert "hf-intake" in STOCK_SEATS["porter"].persona_md and "HUGGING FACE" in STOCK_SEATS["porter"].role
    assert "hf" in tx.INTAKE_VERBS
    finding = next(f for f in lint_plugins() if f.plugin_id == "hf-intake" and f.origin == "stock")
    assert finding.problems == []
    assert Path(hf.__file__).parent.parent.joinpath("stock_tasks", "fetch-hf.toml").exists()
