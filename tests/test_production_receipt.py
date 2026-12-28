"""The delivery receipt (proposals/productions.md P3): a durable job that
finishes lands its last line on the tape once, with any file that line names
inside the project; the film's receipt is that line."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import job_runs as R
from xlii import tasks as T
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import film as F


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    return d


def _post(tmp_path: Path, toml: str, name: str = "job") -> dict:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    return R.post(T.load_pipeline(xli, name), {}, project_root=root, xli_dir=xli, options={"yes": True})


def _server(tmp_path):
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    made: list[Path] = []
    server.send = sent.append
    server.note_made_file = made.append
    return server, sent, made


def test_a_job_that_finishes_lands_its_line_and_its_file_once(tmp_path, cfg_dir):
    """source: spec proposals/productions.md decision 3 ("done" is a receipt: one plain line plus the film's own file card)"""
    server, sent, made = _server(tmp_path)
    assert server._durable_done_tick(force=True) == 0           # the first look: nothing finished yet
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "mkdir -p out && echo x > out/film.mp4 && '
                          'echo made it — out/film.mp4"\n')
    R.run_due()
    assert R.load(rec["id"])["state"] == R.DONE
    assert server._durable_done_tick(force=True) == 1
    (note,) = [e for e in sent if e.get("type") == "meta_message"]
    assert "made it — out/film.mp4" in note["text"] and f"jobs://{rec['id']}" in note["text"]
    assert note["level"] == "success"
    assert made == [(tmp_path / "proj" / "out" / "film.mp4").resolve()]
    assert server._durable_done_tick(force=True) == 0           # once per job


def test_jobs_finished_before_the_face_looked_stay_on_the_board(tmp_path, cfg_dir):
    """source: invariant the tape gets a job's finish once, live; a face that opens later does not replay old jobs"""
    _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo old"\n')
    R.run_due()
    server, sent, _made = _server(tmp_path)
    assert server._durable_done_tick(force=True) == 0
    assert not [e for e in sent if e.get("type") == "meta_message"]


def test_a_named_file_outside_the_project_never_lands(tmp_path):
    """source: invariant a job's last line can only put files from its own project on the tape"""
    root = tmp_path / "proj"
    (root / "out").mkdir(parents=True)
    (root / "out" / "a.mp4").write_bytes(b"x")
    (tmp_path / "secret.txt").write_text("no")
    (root / "out" / "link.txt").symlink_to(tmp_path / "secret.txt")
    rec = {"project_root": str(root), "last": f"made out/a.mp4 ../secret.txt out/link.txt {tmp_path}/secret.txt "
                                               "out/missing.mp4 30.000"}
    assert R.named_files(rec) == [(root / "out" / "a.mp4").resolve()]


def test_a_failed_job_lands_its_error(tmp_path, cfg_dir):
    """source: spec proposals/productions.md decision 3 (a delivery that fails fails the step by name; it never completes silently)"""
    server, sent, _made = _server(tmp_path)
    server._durable_done_tick(force=True)
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo no film here >&2; exit 3"\n')
    R.run_due()
    assert server._durable_done_tick(force=True) == 1
    (note,) = [e for e in sent if e.get("type") == "meta_message"]
    assert note["level"] == "error" and f"· {R.load(rec['id'])['state']} ──" in note["text"]


def test_the_receipt_refuses_by_name_when_there_is_no_film(tmp_path):
    """source: spec proposals/productions.md P3 gate (a failed delivery fails the step by name with the path in the refusal)"""
    desk = tmp_path / "desk"
    desk.mkdir()
    F.production(str(desk), "one", make=True)
    with pytest.raises(Refusal) as e:
        F.v_receipt(SimpleNamespace(desk=str(desk), name="one", pin="cuts:" + "0" * 64 + ",track:none"))
    assert ".xlii/agents/iris/film/one/film.mp4" in str(e.value) and "nothing to deliver" in str(e.value)


def test_the_receipt_counts_set_aside_records_and_intents_apart(tmp_path, monkeypatch):
    """source: invariant spend and rerolls come from the folder's own render records — a set-aside earlier record is not a second render"""
    desk = tmp_path / "desk"
    desk.mkdir()
    folder = F.production(str(desk), "one", make=True)
    home = F.house(str(desk), "one", make=True)
    renders = folder / "renders"
    renders.mkdir()
    for rid in ("r1", "r2"):
        (renders / f"{rid}.json").write_text(json.dumps({"request_id": rid, "model": "", "duration": 8}))
    (renders / "r1.20261024T000000Z.json").write_text(json.dumps({"request_id": "r1", "duration": 8}))
    (renders / ".intent-20261024T000001Z-9.json").write_text("{}")
    (folder / "film.mp4").write_bytes(b"film")
    (home / "takes.json").write_text(json.dumps({"clips": ["renders/r2.mp4"]}))
    (home / "scenes.json").write_text(json.dumps({"engine": "grok-video", "scenes": []}))
    monkeypatch.setattr(F, "pinned_cuts", lambda h, p: {"segments": [{"start": 0.0, "end": 8.0}]})
    monkeypatch.setattr(F, "_read_in", lambda h, rel, what: (h / rel).read_bytes())
    line = F.v_receipt(SimpleNamespace(desk=str(desk), name="one", pin="x"))
    assert line.startswith("film one done — 1 scene · 1 reroll · 2 renders ≈ $")
    assert "1 start(s) may have been sent unrecorded" in line and line.endswith("— .xlii/agents/iris/film/one/film.mp4")
