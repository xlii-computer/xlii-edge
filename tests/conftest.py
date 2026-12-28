"""Test isolation: point xlii's config dir AND $HOME at throwaway directories
BEFORE any xlii module is imported, so tests never read or write the
operator's real ``~/.config/xlii`` or ``~/.xlii`` (persona chat state,
scratch, worktrees, legacy drains).

Do **not** delete anything from the real home from tests — leaked-data
cleanup is operator-only (see proposals/context-memory/test-isolation-pollution.md).
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Stash the operator's real home BEFORE redirecting HOME. Idempotent across a
# second import of this module (pytest plugin load + `import tests.conftest`).
if "XLII_TEST_REAL_HOME" not in os.environ:
    os.environ["XLII_TEST_REAL_HOME"] = str(Path.home())
_REAL_HOME = os.environ["XLII_TEST_REAL_HOME"]

# Mint the throwaway HOME once; reuse on re-import so persona.CHAT_STATE_DIR
# (baked at first xlii import) stays aligned with Path.home().
if "XLII_TEST_HOME" not in os.environ:
    os.environ["XLII_TEST_HOME"] = tempfile.mkdtemp(prefix="xlii-test-home-")
_TEST_HOME = os.environ["XLII_TEST_HOME"]
os.environ["HOME"] = _TEST_HOME

# Path.home() now points at the throwaway dir; Python's user site would follow
# and lose --user installs under the real ~/.local. Keep those on sys.path —
# LAST, so the environment's own packages win as they do in CI (prepended, a
# stale --user anthropic 0.84 shadowed the venv's 1.13 and its httpx2 client;
# 2026-10-10, anthropic-parity P0).
_user_site = (
    Path(_REAL_HOME) / ".local" / "lib"
    / f"python{sys.version_info.major}.{sys.version_info.minor}"
    / "site-packages"
)
if _user_site.is_dir():
    p = str(_user_site)
    if p not in sys.path:
        sys.path.append(p)
os.environ.setdefault("PYTHONUSERBASE", str(Path(_REAL_HOME) / ".local"))

if "XLII_TEST_CONFIG_DIR" not in os.environ:
    os.environ["XLII_TEST_CONFIG_DIR"] = tempfile.mkdtemp(prefix="xlii-test-config-")
_TEST_CONFIG_DIR = os.environ["XLII_TEST_CONFIG_DIR"]
os.environ["XLII_CONFIG_DIR"] = _TEST_CONFIG_DIR

# And the runtime folder. A live xlii on the same desk keeps its sitting copy
# there ($XDG_RUNTIME_DIR/xlii-occupancy.json: whether the phone's turns are `$`
# turns, whether /remote-control asks the /admin code), its pairing windows and
# lockouts (xlii-pairing.json), the face's door (xlii/face.sock) and where the
# owner is (xlii/atlas/here.json). A gate on the desk left a sitting open,
# device "phone", in the live house's own copy, where it stood for hours; one
# run counted on the review laptop, in a stand-in folder, rewrote the file 173
# times and left a sitting open and unlocked (speak-easy #50, 2026-12-14).
# Every test and every process a test starts gets a folder of the run's own;
# the path overrides that would still point at the machine's files are dropped
# (a test that wants one sets it itself).
if "XLII_TEST_REAL_RUNTIME_DIR" not in os.environ:
    os.environ["XLII_TEST_REAL_RUNTIME_DIR"] = os.environ.get("XDG_RUNTIME_DIR", "")
if "XLII_TEST_RUNTIME_DIR" not in os.environ:
    os.environ["XLII_TEST_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="xlii-test-run-")
_TEST_RUNTIME_DIR = os.environ["XLII_TEST_RUNTIME_DIR"]
os.environ["XDG_RUNTIME_DIR"] = _TEST_RUNTIME_DIR
for _var in ("XLII_OCCUPANCY_PATH", "XLII_PAIRING_PATH", "XLII_PAIR_QR_PATH"):
    os.environ.pop(_var, None)

# No test reaches x.ai. Media calls (the grok-video card's script, /imagine,
# video status) take their base URL from this loopback override first, and
# every subprocess a test starts inherits it — a call no test faked lands on a
# dead local port (discard, 9) instead of opening TLS to api.x.ai (grok-film G1
# review). A test that serves a fake API sets its own loopback base.
os.environ["XLII_XAI_BASE"] = "http://127.0.0.1:9/v1"
# The same for Google (the gemini-sandbox card's script): its host is fixed,
# and only a loopback XLII_GEMINI_BASE overrides it — every test process and
# child lands on the dead discard port, never on generativelanguage.googleapis.com.
os.environ["XLII_GEMINI_BASE"] = "http://127.0.0.1:9"
# And for Amazon Bedrock (bedrock_native, bedrock-image, Titan V2 embeddings):
# only a loopback XLII_BEDROCK_BASE overrides it, so no test contacts AWS.
os.environ["XLII_BEDROCK_BASE"] = "http://127.0.0.1:9"
# No test process adopts the desk's login-shell PATH (xlii/login_path.py):
# it would undo the gate's tool-blind PATH (scripts/gate_path.py) and run the
# owner's .bashrc inside the suite.
os.environ["XLII_LOGIN_PATH"] = "off"
# And for OSV.dev (the osv card's script, antigravity-google-parity A4): only a
# loopback XLII_OSV_BASE overrides api.osv.dev, so no test queries the real one.
os.environ["XLII_OSV_BASE"] = "http://127.0.0.1:9"

# No test touches the operator's OS keyring. The vault's master key may live
# there under the REAL service name (`xli`/`vault-master`), and a local
# destroy test ran `keyring.delete_password` on the desktop's Secret Service
# (2026-10-19: the owner's vault was safe only because it unlocks from its key
# file). The fail backend is what CI's runner has; every subprocess a test
# starts inherits it. A test that needs keyring behaviour fakes the module.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"

# CI parity: CI runners never carry the xAI management key, but operator
# shells often do — GlobalConfig.load reads it at call time, so a leaked key
# flips tests onto management-enabled paths that CI never sees. Scrub it once
# here (session-scoped, before any xlii import) instead of relying on every
# runner remembering `env -u XAI_MANAGEMENT_API_KEY`. Tests that exercise the
# management path set it explicitly via monkeypatch.
os.environ.pop("XAI_MANAGEMENT_API_KEY", None)

# Ambient sessions (and this project's profile) often set XLII_SHELL_STYLE=styled.
# That path captures shells + prints rich.Panel for harness answers — which breaks
# hermetic tests that patch subprocess.call or assert on plain console text.
# Force raw unless a test deliberately overrides.
os.environ["XLII_SHELL_STYLE"] = "raw"


def pytest_addoption(parser):
    """`--backend` selects which storage backends the conformance suite runs
    against (tests/test_storage_conformance.py). Repeatable; defaults to the
    always-available `local` backend (plus `collections` when its class and
    credentials are present)."""
    parser.addoption(
        "--backend",
        action="append",
        default=None,
        help="Storage backend(s) for the conformance suite: local, collections, "
             "or one you register. Repeatable. Default: local (+ collections when set up).",
    )


# ---------------------------------------------------------------------------
# Face-server thread reaper. FaceServer's session worker is a 250 ms idle-tick
# loop (`while not self._shutdown`) whose every tick writes the occupancy file
# via chrome_state → live_chrome → mutate_bundle, resolving XLII_OCCUPANCY_PATH
# at write time. A server whose test never sets `_shutdown` therefore keeps
# stamping occupancy into EVERY LATER test's monkeypatched path (and can drain
# stale queued input through face_may_accept → take_mouth("desk") — the
# tailnet-glass mouth flake). test_serve_face.py reaps its own servers with a
# module-local autouse fixture, but `_start_server` is imported cross-module
# (tests/test_tailnet_glass.py), where that fixture does not apply. Reap here,
# suite-wide, so no FaceServer thread ever outlives its test.

import pytest  # noqa: E402  — conftest bootstrap must run before imports above


@pytest.fixture(autouse=True)
def _reset_process_form_hook():
    """A face built in one test registers its form opener for the process
    (tool_handlers.plugins.set_process_form_hook); clear it so a later test's
    hookless seat turn sees no face, as it would outside the desktop app."""
    yield
    try:
        from xlii.tool_handlers import plugins as _plugins

        _plugins.set_process_form_hook(None)
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(autouse=True)
def _no_live_face_door(monkeypatch):
    """No test reaches the owner's open face. The door's default path is the
    real ``$XDG_RUNTIME_DIR/xlii/face.sock``; on a desk with a face open,
    ``_resume_live_face`` asked it to ``show`` (the face popped forward
    mid-gate) and two test_code_tauri tests went red here, green in CI, which
    has no face (2026-11-24). A test that wants a door sets
    ``XLII_FACE_DOOR`` to its own socket, which overrides this."""
    monkeypatch.setenv("XLII_FACE_DOOR", "off")


@pytest.fixture(autouse=True)
def _no_brain_posture_env(monkeypatch):
    """No test inherits the developer's brain posture. ``XLII_BRAIN_POSTURE``
    set in a shell (a debug run under one-brain) would force every resolver
    a test calls, and the suite would read differently on that desk than in
    CI (speak-easy #32, review 2026-12-13: the gate scrubs keys, not this).
    A test that wants a posture sets it itself."""
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)


@pytest.fixture(autouse=True)
def _restore_config_dir_env():
    """Some tests assign os.environ["XLII_CONFIG_DIR"] directly (helpers with
    no monkeypatch, e.g. test_home_provider's _kimi_cfg). Without a restore,
    every later test runs in that test's tmp config — found when a boot-time
    roster seed (stork) surfaced in unrelated tests. Put it back."""
    before = os.environ.get("XLII_CONFIG_DIR")
    yield
    if before is None:
        os.environ.pop("XLII_CONFIG_DIR", None)
    else:
        os.environ["XLII_CONFIG_DIR"] = before


@pytest.fixture(autouse=True)
def _restore_stock_text_memo():
    """``plugin.stock_markdown`` memoizes the stock list the first time it is
    read. A test that swaps ``list_stock_plugins`` for a fake (the lint
    tests) and reads it fills the memo with the fake, and the swap's restore
    leaves the memo behind: every later stock card read as missing (found
    2026-10-26: six test_instrument_run tests red when the file ran alone).
    Put it back."""
    from xlii import plugin

    before = plugin._STOCK_TEXT
    yield
    plugin._STOCK_TEXT = before


@pytest.fixture(autouse=True)
def _restore_shared_roster():
    """The test config dir is session-wide, so a roster written by one test
    (a session boot now seeds the core stork seat) would leak into every later
    test that expects an empty roster. Snapshot + restore roster.json."""
    path = Path(_TEST_CONFIG_DIR) / "roster.json"
    before = path.read_bytes() if path.exists() else None
    yield
    if before is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(before)


@pytest.fixture(autouse=True)
def _restore_job_answer_hooks():
    """A face built in a test binds the durable jobs' process-wide answer
    guard and listener (job_runs); a glass face's guard refuses every answer.
    Left bound, the next test's approve fails "a remote glass sitting cannot
    answer" — found 2026-10-24 when test_face_save ran right before the film
    tests. Put both back."""
    from xlii import job_runs

    guard, listener = job_runs._ANSWER_GUARD, job_runs._ANSWER_LISTENER
    yield
    job_runs._ANSWER_GUARD, job_runs._ANSWER_LISTENER = guard, listener


@pytest.fixture(autouse=True)
def _restore_shared_plugin_dir():
    """The same for the session-wide plugin dir: a stock seat's install writes
    the stock cards on its loadout that are missing there (2026-10-18), so a
    test that installs biff would leave sqlite3 & co. for every later test
    that counts the installed cards. Remove what a test added."""
    path = Path(_TEST_CONFIG_DIR) / "plugins"
    before = {p.name for p in path.iterdir()} if path.is_dir() else None
    yield
    if not path.is_dir():
        return
    for p in path.iterdir():
        if (before is None or p.name not in before) and p.is_file():
            p.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _isolate_mount_table(monkeypatch, request):
    """Tests never read THIS machine's mount table or file-manager bookmarks.
    remote:// now lists the drives mounted right now (the node network,
    2026-09-29), so without this a test listing remote:// saw the owner's NAS
    shares — green in CI, red on a desk with drives mounted. Tests that need
    mounts set _read_mounts / _bookmark_files / network_shares themselves."""
    try:
        import xlii.instruments as _ins
    except Exception:  # noqa: BLE001 — a broken import surfaces in the tests that use it
        yield
        return
    monkeypatch.setattr(_ins, "_read_mounts", lambda: "")
    monkeypatch.setattr(_ins, "_bookmark_files", lambda: [])
    # …nor this machine's tailnet: Network / nodes lists Tailscale peers.
    # test_tailnet tests self_status itself (it stubs the CLI underneath).
    if getattr(request.module, "__name__", "").endswith("test_tailnet"):
        yield
        return
    try:
        import xlii.tailnet as _tn

        monkeypatch.setattr(_tn, "self_status", lambda: None)
    except Exception:  # noqa: BLE001
        pass
    yield


@pytest.fixture(autouse=True)
def _reap_face_server_threads():
    """Shut down every FaceServer a test left running, then make sure the
    process confirm hook is not a dead face's. The serve loop (serve_face.http)
    installs ``server.confirm.ask`` as ``xlii.tools._confirm`` and restores the
    previous hook on its way out — on its own thread, up to 0.5 s after
    ``_shutdown`` is set (the accept timeout), and in start order rather than
    LIFO when two servers overlap. Either leaves a later test's ``tui.confirm``
    waiting CONFIRM_TIMEOUT_S on a wire nobody answers: CI 2026-11-15,
    tests/test_sync_confirm_prompt.py timed out at 30 s, green on the desk."""
    yield
    import threading

    stale = []
    for t in threading.enumerate():
        target = getattr(t, "_target", None)
        owner = getattr(target, "__self__", None)
        if type(owner).__name__ != "FaceServer":
            continue
        shutdown = getattr(owner, "_shutdown", None)
        if shutdown is not None:
            shutdown.set()
            stale.append(t)
    for t in stale:
        t.join(timeout=2.0)
    try:
        from xlii import tools as _tools

        bridge = getattr(_tools._confirm, "__self__", None)
        if type(bridge).__name__ == "_ConfirmBridge":
            _tools._confirm = _tools.stdin_confirm
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture
def agy_cli_login():
    """agy's saved login reads as a non-consumer one, so a test of the CLI
    bridge's mechanics runs past the personal-login refusal (speak-easy #18,
    xlii/harness/agy_login.py). The file goes where the agy CLI keeps it, under
    the throwaway HOME, so a spawned ``python -m xlii.agy_acp`` child reads it
    too; it is removed after the test. The refusal itself is pinned in
    tests/test_agy_login.py."""
    import json as _json

    from xlii.harness import agy_login

    token = agy_login.token_path()
    assert str(token).startswith(_TEST_HOME), token  # never the owner's real agy login
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(_json.dumps({"auth_method": "api_key"}), encoding="utf-8")
    try:
        yield token
    finally:
        token.unlink(missing_ok=True)
