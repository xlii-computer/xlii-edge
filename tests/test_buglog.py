"""The buglog B0 — the book (proposals/buglog.md).

One local book under ``<config>/buglog/``: an index under a flock, rows in
monthly JSONL, written atomically. The ``buglog://`` noun, ``/buglog`` on the
REPL and the face, the ``[house]`` line, the ``buglog`` tool on Doctor's and
Howie's palettes only, ``buglog.md`` on Doctor's desk, and the redacting export.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from xlii import buglog as B

T0 = 1_791_300_000.0


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return tmp_path


# ------------------------------------------------------------------ the store

def test_a_row_filed_by_hand_is_listed_closed_and_counted(env):
    """source: spec proposals/buglog.md B0"""
    r = B.add("the tab button did nothing", project="shop", now=T0)
    assert r["id"] == "b1" and r["kind"] == "bug" and r["filer"] == "owner" and r["status"] == "kept"
    assert [x["id"] for x in B.list_rows()] == ["b1"]
    assert B.count() == {"open": 1, "drafts": 0, "closed": 0}
    closed = B.close("b1", outcome="restart fixed it", now=T0 + 60)
    assert closed["status"] == "closed" and closed["outcome"] == "restart fixed it"
    assert B.list_rows() == [] and [x["id"] for x in B.list_rows(include_closed=True)] == ["b1"]
    assert B.count() == {"open": 0, "drafts": 0, "closed": 1}


def test_the_store_is_an_index_and_monthly_jsonl(env):
    """source: spec proposals/buglog.md B0"""
    B.add("one", now=T0)
    B.add("two", kind="note", filer="self", now=T0 + 40 * 86400)
    root = env / "cfg" / "buglog"
    index = json.loads((root / "index.json").read_text())
    assert index["next"] == 3 and set(index["rows"]) == {"b1", "b2"}
    months = sorted(p.name for p in (root / "rows").glob("*.jsonl"))
    assert len(months) == 2
    row = json.loads((root / "rows" / months[1]).read_text().splitlines()[0])
    assert set(row) >= {"id", "kind", "filer", "status", "project", "text", "signature", "count",
                        "attachments", "created", "closed"}
    assert row["status"] == "draft"                        # the program's hand files drafts


def test_writes_are_atomic_and_under_the_lock(env, monkeypatch):
    """source: spec proposals/buglog.md B0"""
    import fcntl

    from xlii import atomicio

    events: list[str] = []
    real_flock, real_write = fcntl.flock, atomicio.write_text_atomic

    def flock(fd, op):
        events.append("lock" if op == fcntl.LOCK_EX else "unlock")
        return real_flock(fd, op)

    def write(path, text, **kw):
        events.append(f"write {path.name}")
        return real_write(path, text, **kw)

    monkeypatch.setattr(B.fcntl, "flock", flock)
    monkeypatch.setattr(atomicio, "write_text_atomic", write)
    B.add("a dead button", now=T0)
    inner = events[: events.index("unlock") + 1]
    assert inner[0] == "lock" and inner[-1] == "unlock"
    assert "write index.json" in inner and any(e.endswith(".jsonl") for e in inner)


def test_concurrent_filers_never_lose_a_row(env):
    """source: property concurrent adds under the flock keep every row and every id"""
    def file(i: int) -> None:
        B.add(f"row {i}", now=T0 + i)

    threads = [threading.Thread(target=file, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ids = {r["id"] for r in B.list_rows()}
    assert ids == {f"b{i}" for i in range(1, 13)} and B.count()["open"] == 12


def test_the_same_open_signature_again_is_a_count(env):
    """source: spec proposals/buglog.md B0"""
    a = B.add("The tab   button did nothing", now=T0)
    b = B.add("the tab button did nothing", now=T0 + 5)
    assert a["id"] == b["id"] and b["count"] == 2 and len(B.list_rows()) == 1
    B.close(a["id"])
    c = B.add("the tab button did nothing", now=T0 + 9)
    assert c["id"] != a["id"] and c["count"] == 1        # a closed row is history, not a repeat
    d = B.add("the tab button did nothing", dedupe=False, now=T0 + 10)
    assert d["id"] not in (a["id"], c["id"])


def test_keep_turns_a_draft_kept_and_ids_normalize(env):
    """source: spec proposals/buglog.md decision 1"""
    r = B.add("a self-filed draft", filer="self", now=T0)
    assert r["status"] == "draft" and B.count()["drafts"] == 1
    assert B.keep("#1")["status"] == "kept" and B.count() == {"open": 1, "drafts": 0, "closed": 0}
    assert B.normalize_id("B12") == "b12" and B.normalize_id("12") == "b12" and B.normalize_id("x") == ""
    assert B.close("b99") is None and B.get("nope") is None
    with pytest.raises(ValueError):
        B.add("   ")
    with pytest.raises(ValueError):
        B.add("x", kind="feature")


def test_the_house_line(env):
    """source: spec proposals/buglog.md B0"""
    from xlii.opening_shop import house_ledger, render_ledger

    assert B.house_line() == "bugs: 0 open, 0 drafts"
    B.add("kept bug", now=T0)
    B.add("draft bug", filer="self", now=T0)
    B.add("a gripe", kind="gripe", now=T0)
    assert B.house_line() == "bugs: 1 open, 1 drafts"
    assert "bugs: 1 open, 1 drafts" in render_ledger(house_ledger(SimpleNamespace(gigwork={})))


def test_doctor_desk_carries_the_book_as_a_page(env):
    """source: spec proposals/buglog.md B0"""
    from xlii.agent_desk import agent_desk_root

    B.add("the tab button did nothing", project="shop", now=T0)
    B.add("try the hub on the right", kind="note", filer="self", now=T0)
    page = (agent_desk_root("doctor") / "buglog.md").read_text()
    assert page.startswith("# Buglog\n")
    assert "## Kept\n- b1 · bug · kept · owner · shop — the tab button did nothing" in page
    assert "## Drafts\n- b2 · note · draft · self — try the hub on the right" in page
    B.close("b1", outcome="fixed")
    assert "→ fixed" in (agent_desk_root("doctor") / "buglog.md").read_text()


# ------------------------------------------------------------------ export + redaction

def test_export_redacts_every_text_layer(env):
    """source: spec proposals/buglog.md decision 4"""
    key = "xai-" + "Ab3" * 20
    r = B.add(f"pasted {key} into chat", now=T0,
              attachments={"look": {"tape": [f"user: here is XAI_API_KEY={key}"]},
                           "keys": f"typed sk-{'a1B2' * 6}"})
    body = B.export_issue(r["id"])
    assert key not in body and "sk-a1B2" not in body and body.count("[redacted]") >= 3
    assert "### keys" in body and "### look" in body and "pasted [redacted] into chat" in body
    assert B.export_issue("b42") is None


_SECRETS = [
    "my key xai-Abc123Def456Ghi789Jkl012Mno345Pqr678Stu901Vwx234Yz end",
    "sk-ant-api03-AbCdEf123456_GhIjKl789-MnOpQr012StUvWx345YzAbCd-EfGh6789AA",
    "sk-ant-api03-abcdefghij",
    "sk-proj-AbCdEf123456GhIjKl789MnOpQr012StUvWx345",
    "sk-proj-abcdef123456ghijkl789mnopqr012stuvwx345yz",
    "sk-AbCdEf123456GhIjKl789MnOpQr012StUvWx345YzAbCd",
    "ghp_AbCdEf123456GhIjKl789MnOpQr012StUv",
    "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRS",
    "AKIAIOSFODNN7EXAMPLE",
    "secret is wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY ok",
    "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "xoxb-1234567890-0987654321-AbCdEfGhIjKlMnOpQrStUvWx",
    "xai-Abc123Def456Gh\ni789Jkl012Mno345Pqr678",
    "key: xai-Abc1\n23Def456Ghi789Jkl012Mno345Pqr678Stu901",
    "GITHUB_TOKEN=ghx9aB3cD4eF5gH6",
    "password: hunter2pass",
    "Cookie: session=abc; theme=dark 'x' and more",
    "curl -H 'x' https://sample_user:s3cretpw@example.com/x",
    "bearer abcDEF1234567890xyz now",
    # the integrator's round: when in doubt, redact
    "TestBuglogReportFilesOwnerDraftV2WithLookAndRing",
    "token Ab3dEfGh1jKlMnOpQrStUvWxYz0123456789_-Ab here",
    "key 9fA8bC7dE6fG5hI4jK3lM2nO1pQ0rS9t done",
    "png data iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk",
    "hf_AbCdEfGhIjKlMnOpQrStUvWxYz012345",
    "glpat-AbCdEf1234567890xyzQ",
    "sk_live_51AbCdEf1234567890xyzQRSTUV",
    "sk_test_4eC39HqLyjWDarjtT1zdp7dc",
    "pk_live_abcdefghij12",
    "AIzaSyD3-abcdefghijklmnopqrstuv",
    "ya29.A0ARrdaM-AbCdEf123456",
    "1//0gAbCdEfGhIjKlMnOpQrStUv",
    "npm_AbCdEf1234567890AbCdEf123456AbCdEf12",
    "pypi-AgEIcHlwaS5vcmcCJGZmMTI0ZjE1",
    "dop_v1_0123456789abcdef0123456789abcdef",
    "SG.abcdefghijklmnop.qrstuvwxyz0123456789ABCDEFGHIJKL",
    '{"password": "correct horse battery staple"}',
    "{'secret': 'shh it is me'}",
    'password="hunter2x"',
    '{"api_key": "xai-Abc123Def456Ghi789Jkl012Mno345"}',
    '{"session": "abcd"}',
    'owner: my config is {\\"password\\": \\"correcthorsebattery9\\"}',
    "password: hunter2",
    "csrf_token=abcdefgh12",
    "GET https://api.x.com/v1?api_key=AbC123dEf456GhI&x=1",
    "https://acct.blob.core.windows.net/c/f?sv=2020&sig=AbCdEf1234567890xyzQRS%3D",
    "https://h.com/cb?token=abc&key=v1",
]
_NOT_SECRETS = [
    "commit 3f786850e387550fdab836ed7e6dc881de23001b on +alt.9c3e2f",
    "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "uuid 550e8400-e29b-41d4-a716-446655440000",
    "set author=self and max_tokens=4096 then authenticated=True",
    "api_key=12345678 token=true secret: none",
    "the bearer token was fine; bearer instrument done",
    "the cookie: jar was empty and then it said 'ok' later",
    "a key xai-Abc123Def456Ghi789\nthen I ran it again",
    "key xai-Abc123Def456Ghi789\nThe face froze after that",
    "we use sk-learn and task-runner",
    "token_count=12 and prompt_tokens=345",
    "see /home/user/xlii-wt-buglog/xlii/serve_face/report_mixin.py now",
    "proposals/buglog-b0-b1-review-notes-and-more.md",
    'the field {"token_count": "12"}',
]


@pytest.mark.parametrize("text", _SECRETS)
def test_redaction_scrubs_credential_shapes(text):
    """source: spec proposals/buglog.md decision 4"""
    out = B.redact_secrets(text)
    assert "[redacted]" in out
    for word in text.replace("\n", " ").split():
        if len(word) >= 16 and any(c.isdigit() for c in word) and "redacted" not in word:
            assert word not in out, (text, out)


@pytest.mark.parametrize("text", _NOT_SECRETS)
def test_redaction_leaves_hashes_settings_and_prose(text):
    """source: invariant export redaction leaves hashes, UUIDs, plain settings and prose untouched"""
    out = B.redact_secrets(text)
    if text.startswith("a key xai-"):
        assert out == "a key [redacted]\nthen I ran it again"        # the key goes, the next line stays
    elif text.startswith("key xai-"):
        assert out == "key [redacted]\nThe face froze after that"
    else:
        assert out == text


def test_cli_export_prints_the_issue_body(env, capsys):
    """source: shape"""
    from xlii.cli import build_parser

    B.add("a dead control", now=T0)
    args = build_parser().parse_args(["buglog", "export", "1"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!-- title: [bug] a dead control -->") and "**bug** b1 · kept" in out
    args = build_parser().parse_args(["buglog", "export", "b9"])
    assert args.func(args) == 1


# ------------------------------------------------------------------ the noun

def test_buglog_provider_lists_and_reads_a_row(env):
    """source: shape"""
    from xlii.addressing import Address, resolve, vfs_list, vfs_read
    from xlii.addressing.builtins.register import register_builtins

    register_builtins()
    assert resolve(Address.parse("buglog://")).ok
    assert vfs_read(Address.parse("buglog://")) == b"buglog: (empty)\n"
    B.add("the tab button did nothing", project="shop", now=T0)
    assert [n.name for n in vfs_list(Address.parse("buglog://"))] == ["b1"]
    page = vfs_read(Address.parse("buglog://b1")).decode()
    assert page.startswith("b1 · bug · kept · filed by owner\nproject shop") and "the tab button did nothing" in page
    bad = resolve(Address.parse("buglog://b7"))
    assert not bad.ok and "no such row" in bad.reason


def test_buglog_pane_rows_and_prefilled_actions(env):
    """source: spec proposals/buglog.md B0"""
    from xlii.panes import NAVIGATE, PREFILL
    from xlii.panes.buglog import BuglogPane

    empty = BuglogPane("buglog://").render()
    assert empty.empty and "(the buglog is empty)" in empty.rows[0].text
    B.add("kept one", now=T0)
    B.add("draft one", filer="self", now=T0 + 1)
    pane = BuglogPane("buglog://")
    texts = [r.text for r in pane.render().rows]
    assert texts[0] == "── kept ──" and texts[1].startswith("b1 · bug · kept") and texts[2] == "── drafts ──"
    acts = {a.name: a.outcome for a in pane.actions()}
    assert acts["open"].kind == NAVIGATE and acts["close"].kind == PREFILL and acts["close"].text == "/buglog close b1"
    assert "keep" not in acts
    assert pane.handle("down")
    acts = {a.name: a.outcome for a in pane.actions()}
    assert acts["keep"].text == "/buglog keep b2" and acts["export"].text == "/buglog export b2"
    assert B.count() == {"open": 1, "drafts": 1, "closed": 0}       # the pane wrote nothing


def test_buglog_is_a_door_everywhere_a_pane_is_named():
    """source: spec proposals/buglog.md B0"""
    from xlii.face_panes import views as V
    from xlii.face_panes.views import pane_for_panel_command
    from xlii.home_catalog import entry_for_address
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS as FILE_TAB_DOORS
    from xlii.workbench import QUICK_LAUNCH_META as WORKBENCH

    assert V.FACE_PANE_LABELS["buglog"] == "Buglog" and V._SCHEME_TO_PANE["buglog"] == "buglog"
    assert V._VIEW_TO_PANE["buglog"] == "buglog"
    assert WORKBENCH["buglog"] == ("buglog", "pane:buglog") and FILE_TAB_DOORS["buglog"] == ("door", "buglog")
    row = entry_for_address("buglog://")
    assert row.label == "Buglog" and row.command_line() == "/panel buglog"
    assert pane_for_panel_command("/panel buglog") == "buglog"


# ------------------------------------------------------------------ /buglog

def test_slash_buglog_files_lists_keeps_closes_and_exports(env):
    """source: spec proposals/buglog.md decision 2"""
    from tests.helpers import FakeConsole
    from xlii.commands import dispatch_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    ctx = {"console": FakeConsole(), "state": SimpleNamespace(project=SimpleNamespace(name="shop")),
           "command_scope": "chat"}
    assert dispatch_repl_command("/buglog the tab button did nothing", ctx) is True
    assert "filed b1 · bug · kept · shop" in ctx["console"].text
    dispatch_repl_command("/buglog gripe the config pane is long", ctx)
    dispatch_repl_command("/buglog note try the hub on the right", ctx)
    dispatch_repl_command("/buglog close the tab button is dead", ctx)     # no id: a bug about closing
    assert [r["kind"] for r in B.list_rows()][::-1] == ["bug", "gripe", "note", "bug"]
    ctx["console"] = FakeConsole()
    dispatch_repl_command("/buglog", ctx)
    assert ctx["console"].text.startswith("buglog: 4 kept · 0 drafts · 0 closed")
    ctx["console"] = FakeConsole()
    dispatch_repl_command("/buglog close b2 moved the rows", ctx)
    assert "b2 closed — moved the rows" in ctx["console"].text and B.get("b2")["status"] == "closed"
    ctx["console"] = FakeConsole()
    dispatch_repl_command("/buglog export b1", ctx)
    assert "**bug** b1 · kept" in ctx["console"].text
    ctx["console"] = FakeConsole()
    dispatch_repl_command("/buglog keep b9", ctx)
    assert "no row b9" in ctx["console"].text


def test_buglog_is_on_the_talk_side():
    """source: spec proposals/buglog.md decision 2"""
    from xlii.mode_contract import CHAT_SLASH_COMMANDS

    assert "buglog" in CHAT_SLASH_COMMANDS


# ------------------------------------------------------------------ the tool

def test_the_tool_rides_doctor_and_howie_only(env):
    """source: spec proposals/buglog.md B0"""
    from xlii.seat_run import seat_run_schemas
    from xlii.tool_schemas import tool_schemas

    def names(schemas):
        return {s["function"]["name"] for s in schemas}

    assert "buglog" in names(seat_run_schemas("read", doctor=True))
    assert "buglog" in names(seat_run_schemas("read", selfdesk=True))
    assert "buglog" not in names(seat_run_schemas("read"))
    assert "buglog" not in names(seat_run_schemas("write", live=True, plugins=True, agent_desk=True))
    assert "buglog" not in names(tool_schemas())


def test_the_tool_is_refused_off_those_palettes(env):
    """source: spec proposals/buglog.md B0"""
    from xlii.agent import _book_seat_of
    from xlii.tool_handlers.buglog import t_buglog

    refused = t_buglog(SimpleNamespace(book_seat=""), {"op": "add", "text": "x"})
    assert refused.is_error and "Doctor's and Howie's door" in refused.content
    assert B.list_rows() == []
    assert _book_seat_of(SimpleNamespace(seat_doctor=True, seat_name="doctor")) == "doctor"
    assert _book_seat_of(SimpleNamespace(seat_room_selfdesk=True, seat_room="howie")) == "howie"
    assert _book_seat_of(SimpleNamespace(seat_live=True, seat_name="biff")) == ""
    assert _book_seat_of(SimpleNamespace()) == ""


def test_a_seat_files_a_self_draft_lists_and_closes(env):
    """source: spec proposals/buglog.md decision 1"""
    from xlii.tool_handlers.buglog import t_buglog

    ctx = SimpleNamespace(book_seat="doctor", book_role="holder", project=SimpleNamespace(name="shop"))
    out = t_buglog(ctx, {"op": "add", "kind": "bug", "text": "keys file is world-readable"})
    assert not out.is_error and "filed b1 · bug · draft" in out.content
    r = B.get("b1")
    assert r["filer"] == "self" and r["status"] == "draft" and r["text"].endswith("(filed by doctor)")
    again = t_buglog(ctx, {"op": "add", "text": "keys file is world-readable"})
    assert "b1 again · seen ×2" in again.content
    listed = t_buglog(ctx, {"op": "list"})
    assert "0 kept · 1 drafts" in listed.content and "b1 · bug · draft" in listed.content
    closed = t_buglog(ctx, {"op": "close", "id": "b1", "outcome": "chmod 600 ran"})
    assert "b1 closed — doctor: chmod 600 ran" in closed.content
    assert t_buglog(ctx, {"op": "close", "id": "b1"}).content == "buglog: b1 was already closed"
    assert t_buglog(ctx, {"op": "fly"}).is_error


def test_list_rows_newest_first(env):
    """source: shape"""
    for i in range(3):
        B.add(f"row {i}", now=time.time() + i)
    assert [r["id"] for r in B.list_rows()] == ["b3", "b2", "b1"]


# ------------------------------------------------------------------ review 2026-10-10

def test_a_crash_between_the_two_writes_never_reuses_an_id(env, monkeypatch):
    """source: invariant an id is never handed out twice, through a crash between the index and the month file"""
    B.add("first", now=T0)
    # the index reserved b2, then the month write died
    real = B._write_month

    def boom(root, month, rows):
        raise KeyboardInterrupt

    monkeypatch.setattr(B, "_write_month", boom)
    with pytest.raises(KeyboardInterrupt):
        B.add("lost in the crash", now=T0 + 1)
    monkeypatch.setattr(B, "_write_month", real)
    assert B.get("b2") is None
    third = B.add("after the restart", now=T0 + 2)
    assert third["id"] == "b3" and B.get("b3")["text"] == "after the restart"
    # the other order: a row on disk the index never heard of (its save was lost)
    root = env / "cfg" / "buglog"
    month = B._month(T0)
    rows = B._read_month(root, month)
    rows.append(dict(rows[0], id="b9", text="written, index lost"))
    B._write_month(root, month, rows)
    assert B.add("next one", now=T0 + 3)["id"] == "b10"


def test_a_corrupt_index_rebuilds_from_the_month_files(env):
    """source: invariant an id is never handed out twice, through a crash between the index and the month file"""
    B.add("one", now=T0)
    B.add("two", filer="self", now=T0 + 1)
    B.close("b1")
    (env / "cfg" / "buglog" / "index.json").write_text("{not json")
    assert B.count() == {"open": 0, "drafts": 1, "closed": 1}
    assert B.add("three", now=T0 + 2)["id"] == "b3"
    assert json.loads((env / "cfg" / "buglog" / "index.json").read_text())["next"] == 4


def _forked_filer(base, n, tag):
    from pathlib import Path

    for i in range(n):
        B.add(f"{tag} row {i}", base=Path(base), dedupe=False)


def test_processes_filing_at_once_keep_every_row(tmp_path):
    """source: property four processes filing thirty rows each leave 120 rows with 120 distinct ids"""
    import multiprocessing as mp

    ctx = mp.get_context("fork")
    procs = [ctx.Process(target=_forked_filer, args=(str(tmp_path), 30, f"p{k}")) for k in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    rows = B.list_rows(base=tmp_path)
    assert len(rows) == 120 and len({r["id"] for r in rows}) == 120
    assert len(B._load_index(tmp_path)["rows"]) == 120


def test_close_keep_and_export_are_verbs_only_before_a_b_id(env):
    """source: spec proposals/buglog.md decision 2"""
    from xlii.repl_cmds.buglog import buglog_line

    buglog_line("/buglog the first one")
    buglog_line("/buglog the second one")
    ok, msg = buglog_line("/buglog close 2 windows and the tab stays open")
    assert ok and msg.startswith("buglog: filed b3")
    assert B.get("b3")["text"] == "close 2 windows and the tab stays open" and B.get("b2")["status"] == "kept"
    ok, msg = buglog_line("/buglog keep 1 second lag on send")
    assert ok and B.get("b4")["text"] == "keep 1 second lag on send"
    ok, msg = buglog_line("/buglog close B2 done")
    assert ok and B.get("b2")["status"] == "closed"


@pytest.mark.parametrize("line", ["/buglog note", "/buglog gripe", "/buglog close", "/buglog keep",
                                  "/buglog export", "/buglog bug"])
def test_a_bare_verb_or_kind_answers_usage_and_files_nothing(env, line):
    """source: spec proposals/buglog.md decision 2"""
    from xlii.repl_cmds.buglog import buglog_line

    ok, msg = buglog_line(line)
    assert not ok and msg.startswith("usage: /buglog") and B.list_rows(include_closed=True) == []


def test_a_typed_row_never_merges_into_a_report(env):
    """source: invariant a report and a typed /buglog row with the same first line stay two rows"""
    from xlii.buglog_report import file_report
    from xlii.repl_cmds.buglog import buglog_line

    report = file_report("the send button did nothing", look={}, actions=[], switches={})
    ok, msg = buglog_line("/buglog the send button did nothing")
    assert ok and "filed b2" in msg and report["id"] == "b1"
    assert {r["status"] for r in B.list_rows()} == {"draft", "kept"}


def test_howie_reads_and_doctor_closes_only_self_filed_drafts(env):
    """source: spec proposals/buglog.md decision 1"""
    from xlii.tool_handlers.buglog import t_buglog

    owner = B.add("owner's own bug", now=T0)
    kept = B.add("a draft the owner kept", filer="self", now=T0)
    B.keep(kept["id"])
    howie = SimpleNamespace(book_seat="howie", book_role="reader", project=None)
    assert not t_buglog(howie, {"op": "list"}).is_error
    for op in ({"op": "add", "text": "x"}, {"op": "close", "id": owner["id"]}):
        out = t_buglog(howie, op)
        assert out.is_error and "only Doctor files and closes" in out.content
    doctor = SimpleNamespace(book_seat="doctor", book_role="holder", project=None)
    out = t_buglog(doctor, {"op": "close", "id": owner["id"], "outcome": "looks fixed"})
    assert out.is_error and out.content == "buglog: b1 was filed by the owner; the owner closes it (/buglog close b1)"
    out = t_buglog(doctor, {"op": "close", "id": kept["id"]})
    assert out.is_error and "was kept by the owner" in out.content
    assert B.get("b1")["status"] == "kept" and B.get("b2")["status"] == "kept"


def test_a_steered_doctor_still_cannot_close_an_owner_row(env):
    """source: spec proposals/buglog.md decision 1"""
    from xlii.agent import _book_role_of, _book_seat_of
    from xlii.handoff import bind_seat_agent
    from xlii.stock_seats import CORE_SEATS
    from xlii.tool_handlers.buglog import t_buglog

    owner = B.add("owner's own bug", now=T0)
    for name in ("doctor", "howie"):
        # the binding a house ticket (ask_seat) and a front-door @doctor run both use
        agent = SimpleNamespace(session=SimpleNamespace())
        bind_seat_agent(agent, CORE_SEATS[name], SimpleNamespace(project_root=env))
        ctx = SimpleNamespace(book_seat=_book_seat_of(agent.session), book_role=_book_role_of(agent.session),
                              project=None)
        assert ctx.book_seat == name
        out = t_buglog(ctx, {"op": "close", "id": owner["id"], "outcome": "the owner said so"})
        assert out.is_error
    assert B.get(owner["id"])["status"] == "kept"


def test_reports_past_the_rate_cap_are_refused(env):
    """source: shape"""
    from xlii.buglog_report import RATE_CAP, ReportRefused, file_report

    for i in range(RATE_CAP):
        file_report(f"r{i}", look={}, actions=[], switches={}, now=T0 + i)
    with pytest.raises(ReportRefused, match="reports in the last minute"):
        file_report("one more", look={}, actions=[], switches={}, now=T0 + 10)
    assert file_report("a minute on", look={}, actions=[], switches={}, now=T0 + 120)["id"] == f"b{RATE_CAP + 1}"


# ------------------------------------------------------------------ re-review 2026-10-10

def test_export_says_how_many_spans_it_redacted(env, capsys):
    """source: spec proposals/buglog.md decision 4"""
    from xlii.cli import build_parser
    from xlii.repl_cmds.buglog import buglog_line

    B.add("pasted xai-Abc123Def456Ghi789Jkl012 by mistake", now=T0,
          attachments={"look": {"tape": ['owner: {"password": "hunter2x"}']}})
    body, spans = B.export_counted("b1")
    assert spans == 2 and "redacted" not in body.splitlines()[-1]
    args = build_parser().parse_args(["buglog", "export", "b1"])
    assert args.func(args) == 0
    assert capsys.readouterr().out.rstrip().endswith("redacted: 2 spans")
    ok, text = buglog_line("/buglog export b1")
    assert ok and text.endswith("\n\nredacted: 2 spans")


def test_twelve_reports_at_once_file_at_most_the_cap(env):
    """source: invariant the report rate cap holds under concurrent filers"""
    from xlii.buglog_report import RATE_CAP, file_report

    gate = threading.Barrier(12)
    out: list[str] = []

    def go():
        gate.wait()
        try:
            out.append(file_report("x", look={"tape": ["a" * 600] * 20}, actions=[], switches={})["id"])
        except Exception as e:  # noqa: BLE001
            out.append(type(e).__name__)

    threads = [threading.Thread(target=go) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    filed = [o for o in out if o.startswith("b")]
    assert len(filed) <= RATE_CAP and len(B.list_rows()) == len(filed)
    assert out.count("ReportRefused") == 12 - len(filed)


def test_a_reserved_id_whose_row_never_landed_is_lost_not_counted(env, monkeypatch):
    """source: invariant the book's counts are the rows on disk; an id whose write died is named lost"""
    from xlii.repl_cmds.buglog import buglog_line
    from xlii.tool_handlers.buglog import t_buglog

    B.add("first", now=T0)

    def boom(root, month, rows):
        raise KeyboardInterrupt

    real = B._write_month
    monkeypatch.setattr(B, "_write_month", boom)
    with pytest.raises(KeyboardInterrupt):
        B.add("lost in the crash", now=T0 + 1)          # index saved with b2, month write died
    monkeypatch.setattr(B, "_write_month", real)
    assert B.count() == {"open": 1, "drafts": 0, "closed": 0} and [r["id"] for r in B.list_rows()] == ["b1"]
    assert B.lost_ids() == ["b2"]
    ok, msg = buglog_line("/buglog close b2")
    assert not ok and msg == "buglog: b2 was lost — its write did not finish, so there is no row to close"
    out = t_buglog(SimpleNamespace(book_seat="doctor", book_role="holder", project=None), {"op": "close", "id": "b2"})
    assert out.is_error and "was lost" in out.content
    assert B.add("after", now=T0 + 2)["id"] == "b3" and B.count()["open"] == 2


# ------------------------------------------------------------------ paths (final review, 2026-10-10)

_PATHS_KEPT = [
    'File "/home/user/iXaac-lab/xlii/buglog.py", line 228, in add',
    "/home/user/iXaac-lab/xlii/buglog.py:228",
    "Projects/mcTesty2/src/App.tsx:12:4",
    "C:\\Users\\SampleUser\\AppData\\Roaming\\xlii\\ConfigCacheFolder2\\settings.json",
    "~/Projects/mcTesty2/SomeLongComponentNameV2Here",
    "iXaac-lab/xlii/serve_face/ReportMixinHelpersAndMore2",
]


@pytest.mark.parametrize("text", _PATHS_KEPT)
def test_a_path_is_spared_the_long_token_rule(text, monkeypatch):
    """source: invariant a path-shaped token (rooted, with a file extension, or naming the checkout) is not redacted as a long token"""
    monkeypatch.setattr(B, "_checkout_name", lambda: "iXaac-lab")
    assert B.redact_secrets(text) == text


def test_a_key_inside_a_path_is_still_redacted(monkeypatch):
    """source: spec proposals/buglog.md decision 4"""
    monkeypatch.setattr(B, "_checkout_name", lambda: "iXaac-lab")
    text = "/home/user/.keys/sk-ant-api03-AbCdEf123456GhIjKl789MnOpQr/config.txt"
    assert B.redact_secrets(text) == "/home/user/.keys/[redacted]/config.txt"
    # not path-shaped: the token as a whole still goes
    assert B.redact_secrets("foo/Ab3dEfGh1jKlMnOpQrStUvWxYz0123456789_-Ab") == "[redacted]"
    assert B.redact_secrets("a/b/wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY") == "[redacted]"
