"""The brain test (proposals/mojo-knows-its-house.md K4).

Active services with clean logs do not prove a node's home brain can answer —
a provider can still refuse with HTTP 402 when a credit balance or spending
limit is reached. "Units are running" is not "the box can answer".

A machine tests its own brain: one short ask to its home brain, with its own
key, in its own process (:func:`run_test`). The answer is a class, never the
provider's text:

``ok`` · ``no key`` · ``key refused`` · ``out of credit or at limit`` ·
``throttled`` · ``unreachable`` · ``failed``

The result is kept in ``<config>/house/brain-test.json`` (class, provider,
model, time). The daemon runs the test once a day and on ``/braintest`` (no
elevation; a kept result under a minute old is answered instead of a second
spend). The throne reads a node's kept file with one fixed read-only probe
command (``node_install.PROBE["brain"]``) — it never runs anything with the
node's key — and keeps what it read in ``<config>/house/node-brains.json``.

:func:`sitting_note` is the line Mojo's turn carries when a kept result is
not ``ok``: said once per result, so a brain that still fails after the next
day's test is said again.

The test spends: one short completion, a fraction of a cent. A DARK house
tests nothing.

A kept failure is a result with a time, not the brain's state now (live
2026-12-07: one network error at 16:40 was kept as ``unreachable``, and five
hours and three answered turns later Mojo told the owner "this machine's
brain is failing"). So: a turn the home brain answers replaces a kept failure
with ``ok`` (:func:`turn_answered`, the Agent's ledger hook); a kept
``unreachable`` or ``throttled`` is tested again at the daemon's next hourly
pass instead of a day later (:func:`due`); and the line Mojo carries says the
last test failed, with its time.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

__all__ = [
    "ASK", "CLASSES", "BrainResult", "classify", "designation_results", "due", "keep_node",
    "last_result", "node_results", "parse_kept", "result_words", "run_test", "sitting_note",
    "test_provider", "test_secret", "tick", "turn_answered", "verb_reply",
]

OK = "ok"
NO_KEY = "no key"
KEY_REFUSED = "key refused"
OUT_OF_CREDIT = "out of credit or at limit"
THROTTLED = "throttled"
UNREACHABLE = "unreachable"
FAILED = "failed"
CLASSES = (OK, NO_KEY, KEY_REFUSED, OUT_OF_CREDIT, THROTTLED, UNREACHABLE, FAILED)

ASK = "Reply with the one word: ok"
MAX_TOKENS = 64
TEST_EVERY_S = 86400.0          # once a day
RETRY_S = 1800.0                # a kept unreachable / throttled: the daemon's next hourly pass tests again
RETRY_CLASSES = (UNREACHABLE, THROTTLED)
VIA_TURN = "turn"               # an ok kept because a turn was answered, not because the test ran
FRESH_S = 60.0                  # /braintest answers a kept result this young
STALE_S = 2 * 86400.0           # a kept result older than this is said to be stale
RESULT_FILE = "brain-test.json"
DESIGNATIONS_FILE = "brain-test-designations.json"
NODES_FILE = "node-brains.json"
TOLD_FILE = "brain-told.json"

_NAME = re.compile(r"[^A-Za-z0-9._:/ -]")
_LONG_ID = re.compile(r"[0-9a-fA-F-]{24,}|(?:sk|xai|key)-[A-Za-z0-9_-]{8,}")


@dataclass
class BrainResult:
    cls: str
    provider: str = ""
    model: str = ""
    at: str = ""                # ISO, UTC
    detail: str = ""            # this machine's own one line; never sent to another machine's reader
    via: str = ""               # "" the test · "turn" a turn the brain answered (turn_answered)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["class"] = d.pop("cls")
        if not d["via"]:
            del d["via"]        # a tested result's file is as it always was
        return d


def _house_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "house"


def _now_iso(now: Optional[float] = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(iso: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data: Any) -> None:
    from xlii.atomicio import write_text_atomic

    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=1, sort_keys=True))


# ------------------------------------------------------------------- classify


def classify(exc: BaseException) -> tuple[str, str]:
    """``(class, one line)`` for what the ask raised. The line is this
    machine's own (ids and key-shaped words cut)."""
    line = _LONG_ID.sub("<id>", " ".join(f"{type(exc).__name__}: {exc}".split()))[:160]
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        name = type(cur).__name__
        text = str(cur).lower()
        fc = str(getattr(cur, "failure_class", "") or "")
        status = getattr(cur, "status_code", None)
        if not fc and isinstance(status, int):
            # a provider SDK's own status error (an xAI home's turn raises
            # openai.APIStatusError untyped): typed here as a gig's is
            try:
                from xlii.chat_backend import gig_status_error

                typed = gig_status_error("", status, str(cur), getattr(getattr(cur, "response", None), "headers", None),
                                         code=str(getattr(cur, "code", "") or ""))
                fc = str(getattr(typed, "failure_class", "") or "")
            except Exception:  # noqa: BLE001 — unread: the other causes decide
                fc = ""
        if fc == "quota":
            return OUT_OF_CREDIT, line
        if fc == "auth":
            return KEY_REFUSED, line
        if fc == "throttled":
            return THROTTLED, line
        if name in ("MissingCredentials", "VaultError", "KeyringLocked", "KeyringError", "NoKeyringError",
                    "InitError") or (name == "GigError" and "no key" in text):
            return NO_KEY, line
        if name in ("APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout", "ReadTimeout",
                    "TimeoutError", "ConnectionError", "ConnectionRefusedError", "gaierror"):
            return UNREACHABLE, line
        cur = cur.__cause__ or cur.__context__
    return FAILED, line


# ----------------------------------------------------------------------- test


def _home_names(cfg: Any) -> tuple[str, str]:
    try:
        from xlii.chat_backend import home_model, home_provider_name

        provider = home_provider_name(cfg, raw=True)   # the machine's own brain, past the posture
        resolved = ""
        try:
            from xlii.agent import resolve_orchestrator_model

            resolved = resolve_orchestrator_model(cfg=cfg, conversational=True)[0]
        except Exception:  # noqa: BLE001 — the name is for the record; the ask finds its own model
            resolved = ""
        return str(provider or ""), str(home_model(cfg, resolved, raw=True) or "")
    except Exception:  # noqa: BLE001
        return "", ""


def _send_home(cfg: Any, model: str) -> None:
    """One short ask to this machine's home brain; raises what the brain raised.
    Asked by name, past the brain posture: under one-brain the test still
    reports the home it was set up to test, not the designated provider
    once per row (proposals/one-provider.md decision 7)."""
    from xlii.chat_backend import RESERVED_HOME, HomeBackend, home_provider_name, mint_gig_backend

    name = home_provider_name(cfg, raw=True)
    backend = None if name == RESERVED_HOME else mint_gig_backend(cfg, name)
    if backend is None:                          # an xAI home: the pool's own client
        from xlii.pool import ClientPool

        backend = HomeBackend(ClientPool.from_config(cfg, require_management=False).primary())
    use = model or str(getattr(backend, "model", "") or "")
    messages = [{"role": "user", "content": ASK}]
    try:
        backend.create(model=use, messages=messages, max_tokens=MAX_TOKENS)
    except Exception as e:  # noqa: BLE001
        if classify(e)[0] != FAILED:
            raise
        # a brain that refuses the small cap is asked once more without it
        backend.create(model=use, messages=messages)


def _send_provider(cfg: Any, provider: str, model: str = "") -> str:
    """One short ask to *provider* by name, past the brain posture (decision 7).
    Returns the model id that answered."""
    from xlii.chat_backend import RESERVED_HOME, HomeBackend, mint_gig_backend

    if provider == RESERVED_HOME:
        from xlii.pool import ClientPool

        backend: Any = HomeBackend(ClientPool.from_config(cfg, require_management=False).primary())
        use = model
        if not use:
            try:
                from xlii.agent import resolve_orchestrator_model

                use = resolve_orchestrator_model(cfg=cfg, conversational=True)[0]
            except Exception:  # noqa: BLE001
                use = ""
    else:
        backend = mint_gig_backend(cfg, provider)
        use = model or str(getattr(backend, "model", "") or "")
    messages = [{"role": "user", "content": ASK}]
    try:
        backend.create(model=use, messages=messages, max_tokens=MAX_TOKENS)
    except Exception as e:  # noqa: BLE001
        if classify(e)[0] != FAILED:
            raise
        backend.create(model=use, messages=messages)
    return str(use or "")


def test_provider(
    cfg: Any,
    provider: str,
    *,
    model: str = "",
    send: Optional[Callable[[Any, str, str], Any]] = None,
    now: Optional[float] = None,
) -> Optional[BrainResult]:
    """Test one named provider (for designated ``one`` / ``paranoid`` failsafes,
    F2) past the brain posture. Returns None when the house is DARK."""
    try:
        from xlii.power import house_is_dark

        if house_is_dark():
            return None
    except Exception:  # noqa: BLE001
        pass
    try:
        used_model = (send or _send_provider)(cfg, provider, model)
        return BrainResult(OK, provider, str(used_model or model), _now_iso(now))
    except Exception as e:  # noqa: BLE001 — the failure IS the result
        cls, line = classify(e)
        return BrainResult(cls, provider, str(model or ""), _now_iso(now), line)


test_provider.__test__ = False      # a function of the brain test, not a pytest test


def designation_results() -> dict[str, BrainResult]:
    """Kept test results for designated brain-posture providers (``one``, ``paranoid``)."""
    data = _read(_house_dir() / DESIGNATIONS_FILE)
    if not isinstance(data, dict):
        return {}
    out: dict[str, BrainResult] = {}
    for pos in ("one", "paranoid"):
        parsed = parse_kept(data.get(pos))
        if parsed is not None:
            out[pos] = parsed
    return out


def _save_designation_results(results: dict[str, BrainResult]) -> None:
    try:
        _write(_house_dir() / DESIGNATIONS_FILE, {k: v.to_dict() for k, v in results.items()})
    except OSError:
        pass


def run_test(cfg: Any = None, *, send: Optional[Callable[[Any, str], None]] = None,
             now: Optional[float] = None) -> Optional[BrainResult]:
    """Test this machine's home brain and keep the result. None when the
    house is DARK (nothing was asked, the kept result stands). Never raises."""
    try:
        from xlii.power import house_is_dark

        if house_is_dark():
            return None
    except Exception:  # noqa: BLE001 — no meter: live
        pass
    try:
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        provider, model = _home_names(cfg)
        (send or _send_home)(cfg, model)
        result = BrainResult(OK, provider, model, _now_iso(now))
    except Exception as e:  # noqa: BLE001 — the failure IS the result
        cls, line = classify(e)
        names = _home_names(cfg) if cfg is not None else ("", "")
        result = BrainResult(cls, names[0], names[1], _now_iso(now), line)
    try:
        _write(_house_dir() / RESULT_FILE, result.to_dict())
    except OSError:
        pass  # the result is still returned; the next test keeps it
    return result


def _send_secret(cfg: Any, secret: str, model: str) -> None:
    """One short ask to xAI with *secret* itself (a key not yet in any pool)."""
    from xlii.chat_backend import HomeBackend
    from xlii.client import Clients
    from xlii.config import KeyPair

    region = cfg.api_region() if hasattr(cfg, "api_region") else None
    clients = Clients.from_keypair(KeyPair(api_key=secret, label="key under test"),
                                   require_management=False, region=region)
    backend = HomeBackend(clients)
    messages = [{"role": "user", "content": ASK}]
    try:
        backend.create(model=model, messages=messages, max_tokens=MAX_TOKENS)
    except Exception as e:  # noqa: BLE001
        if classify(e)[0] != FAILED:
            raise
        backend.create(model=model, messages=messages)


def test_secret(cfg: Any, secret: str, *, send: Optional[Callable[[Any, str, str], None]] = None,
                now: Optional[float] = None) -> BrainResult:
    """Whether one xAI key answers, as a class — for a key just minted and not
    yet handed on (node_keys.swap_child). Nothing is kept and the secret is in
    no part of the result. Never raises."""
    model = ""
    try:
        from xlii.agent import resolve_orchestrator_model

        model = resolve_orchestrator_model(cfg=cfg, conversational=True)[0]
    except Exception:  # noqa: BLE001 — the ask says which model it lacked
        model = ""
    try:
        (send or _send_secret)(cfg, secret, model)
        return BrainResult(OK, "xai", model, _now_iso(now))
    except Exception as e:  # noqa: BLE001 — the failure IS the result
        cls, line = classify(e)
        return BrainResult(cls, "xai", model, _now_iso(now), line.replace(secret, "<key>") if secret else line)


test_secret.__test__ = False        # a function of the brain test, not a test for pytest to collect


def test_designation(cfg: Any, provider: str) -> str:
    """One short ask to *provider*, by name, past the posture (proposals/one-provider.md,
    decision 7; shared by ``xlii brain designate`` and the Config picker).

    Returns a single plain line (never the provider's raw text): says
    ``not tested: the house is DARK`` when DARK and
    ``not tested: the house is paranoid; the daily brain test asks it once paranoid is off``
    when the house is in paranoid (sending nothing while the brake is on).
    """
    from xlii import brain_posture as bp
    from xlii.chat_backend import RESERVED_HOME, HomeBackend, mint_gig_backend
    from xlii.power import house_is_dark

    if house_is_dark():
        return "not tested: the house is DARK"
    if bp.brain_posture() == bp.PARANOID:
        return "not tested: the house is paranoid; the daily brain test asks it once paranoid is off"
    try:
        if provider == RESERVED_HOME:
            from xlii.pool import ClientPool

            backend = HomeBackend(ClientPool.from_config(cfg, require_management=False).primary())
            backend.model = cfg.get_model_for_role("chat")
        else:
            backend = mint_gig_backend(cfg, provider)
        backend.create(
            model=backend.model,
            messages=[{"role": "user", "content": ASK}],
            max_tokens=MAX_TOKENS,
        )
    except Exception as e:  # noqa: BLE001 — said in one line, never the provider's text
        return f"tested: {classify(e)[0]} ({type(e).__name__})"
    return "tested: answered"


test_designation.__test__ = False    # a function of the brain test, not a test for pytest to collect


def parse_kept(data: Any) -> Optional[BrainResult]:
    """A kept result as read from a file — this machine's or a node's. Only a
    known class and a readable time make one; the names are cut to name
    characters, and a node's ``detail`` is dropped by the caller."""
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    cls = str(data.get("class") or "")
    at = str(data.get("at") or "")
    if cls not in CLASSES or _epoch(at) is None:
        return None
    return BrainResult(cls, _NAME.sub("", str(data.get("provider") or ""))[:40],
                       _NAME.sub("", str(data.get("model") or ""))[:60], at[:32],
                       " ".join(str(data.get("detail") or "").split())[:160],
                       VIA_TURN if data.get("via") == VIA_TURN else "")


def last_result() -> Optional[BrainResult]:
    """This machine's kept result."""
    return parse_kept(_read(_house_dir() / RESULT_FILE))


def due(now: Optional[float] = None, *, every: float = TEST_EVERY_S) -> bool:
    """Whether a test is owed: none kept, or the kept one is *every* old. A
    kept ``unreachable`` or ``throttled`` is owed after :data:`RETRY_S`: both
    pass by themselves, and a day is too long to keep saying one."""
    return _owed(last_result(), now, every=every)


def _owed(kept: Optional[BrainResult], now: Optional[float] = None, *, every: float = TEST_EVERY_S) -> bool:
    """:func:`due`'s rule for one kept result, whoever's it is."""
    then = _epoch(kept.at) if kept is not None else None
    if kept is not None and kept.cls in RETRY_CLASSES:
        every = min(every, RETRY_S)
    return then is None or (time.time() if now is None else now) - then >= every


def turn_answered(cfg: Any, spec: str, model: str = "", *, now: Optional[float] = None) -> bool:
    """A turn this machine's home brain just answered: a kept failure of that
    provider is replaced by ``ok`` (``via`` turn). True when one was replaced.

    *spec* is the brain the turn ran on (``brains.backend_brain``): ``home``
    is the home provider's own backend and ``model:<id>`` the xAI pool. A gig
    is another key and proves nothing about the home brain; so does a second
    brain's answer (``home.then``: its provider is not the kept one). A kept
    ``failed`` has no class, so it may be the model's own: only the same
    model's answer replaces it.

    One small read per turn, a write only when a failure is replaced; an
    ``ok`` is left as it is, so the daily test keeps its own clock. Never
    raises."""
    try:
        kept = last_result()
        if kept is None or kept.cls == OK:
            return False
        from xlii.chat_backend import RESERVED_HOME, home_provider_name

        spec = str(spec or "")
        from xlii.brain_posture import forced_home_name

        if forced_home_name(cfg):
            return False                 # a forced turn proves the designated brain, not this one
        if spec == "home":
            provider = home_provider_name(cfg)
        elif spec.startswith("model:"):
            provider = RESERVED_HOME
        else:
            return False
        if not provider or provider != kept.provider:
            return False
        if kept.cls == FAILED and str(model or "") != kept.model:
            return False
        _write(_house_dir() / RESULT_FILE,
               BrainResult(OK, provider, str(model or kept.model), _now_iso(now), via=VIA_TURN).to_dict())
        return True
    except Exception:  # noqa: BLE001 — the turn is recorded without it; the next test decides
        return False


# ---------------------------------------------------------------------- words


def _ago(then: Optional[float], now: Optional[float] = None) -> str:
    if then is None:
        return "?"
    d = max(0.0, (time.time() if now is None else now) - then)
    if d < 90:
        return "just now"
    if d < 5400:
        return f"{d / 60:.0f} min ago"
    if d < 129600:
        return f"{d / 3600:.0f} h ago"
    return f"{d / 86400:.0f} d ago"


_SAID = {
    OK: "brain ok",
    NO_KEY: "brain has no key",
    KEY_REFUSED: "brain refused: the key was refused",
    OUT_OF_CREDIT: "brain refused: out of credit or at limit",
    THROTTLED: "brain throttled: too many requests",
    UNREACHABLE: "brain unreachable: the provider did not answer",
    FAILED: "brain test failed",
}


def result_words(result: Optional[BrainResult], now: Optional[float] = None) -> str:
    """One kept result in words: what, on which brain, when."""
    if result is None:
        return "brain never tested"
    who = " · ".join(x for x in (result.provider, result.model) if x)
    then = _epoch(result.at)
    when = "answered a turn" if result.via == VIA_TURN else "tested"
    line = _SAID.get(result.cls, "brain test failed") + (f" ({who})" if who else "") + f" · {when} {_ago(then, now)}"
    if then is not None and (time.time() if now is None else now) - then > STALE_S:
        line += " (stale: no test since)"
    return line


def verb_reply(node: str, cfg: Any = None) -> str:
    """The daemon's answer to ``/braintest``: can this node's home brain
    answer, as a class. A kept result under :data:`FRESH_S` old is answered
    as it is; otherwise one short ask is made now. Never the provider's own
    text, never an id; never raises."""
    who = (node or "").strip() or "(unnamed node)"
    try:
        if due(every=FRESH_S):
            if cfg is None:
                from xlii.config import GlobalConfig

                cfg = GlobalConfig.load()
            if run_test(cfg) is None:
                return f"[node] {who} · the house is DARK: no test was made · {result_words(last_result())}"
        return f"[node] {who} · {result_words(last_result())}"
    except Exception as e:  # noqa: BLE001 — a verb answers, it never raises into the daemon's loop
        return f"[node] {who} · brain test could not run ({type(e).__name__})"


# ---------------------------------------------------------------- the throne


def keep_node(name: str, result: Optional[BrainResult], *, now: Optional[float] = None) -> None:
    """Keep what a node's own file said, as read just now. Never raises."""
    try:
        path = _house_dir() / NODES_FILE
        data = _read(path)
        data = data if isinstance(data, dict) else {}
        if result is None:
            data[str(name)] = {"read_at": _now_iso(now)}
        else:
            row = result.to_dict()
            row.pop("detail", None)             # the node's own line stays on the node
            data[str(name)] = {**row, "read_at": _now_iso(now)}
        _write(path, data)
    except OSError:
        pass


def node_results() -> dict[str, Optional[BrainResult]]:
    """Each node's kept result as this machine last read it (None: the node
    had none)."""
    data = _read(_house_dir() / NODES_FILE)
    return {str(k): parse_kept(v) for k, v in data.items()} if isinstance(data, dict) else {}


def read_node(remote: str, timeout: float = 12.0) -> Optional[BrainResult]:
    """A node's kept result over one throwaway connection: one fixed
    read-only command. Raises when the node does not answer."""
    from xlii.node_install import PROBE
    from xlii.remotefs import RemoteFsConnection, _vault_secret, manager

    spec = manager.spec(remote)
    if not isinstance(spec, dict):
        raise RuntimeError(f"no remote named {remote}")
    conn = RemoteFsConnection(remote, {**spec, "timeout": timeout}, secret=_vault_secret(spec.get("vault_ref")))
    try:
        conn.connect()
        return parse_kept(conn.run(PROBE["brain"]).decode("utf-8", "replace"))
    finally:
        conn.close()


def tick(
    cfg: Any = None,
    *,
    now: Optional[float] = None,
    send: Optional[Callable[[Any, str], None]] = None,
    send_provider: Optional[Callable[[Any, str, str], Any]] = None,
    read: Optional[Callable[[str, float], Optional[BrainResult]]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Optional[BrainResult]:
    """The daily pass: test this machine's brain and designated failsafe
    providers when a day has gone by, and on a machine with roster nodes read
    each node's kept result.

    Under ``paranoid`` (proposals/one-provider.md, settled 2026-12-13 #5),
    background runs skip providers other than the designated paranoid provider,
    emitting a plain skip line; person-started runs (:func:`run_test`,
    :func:`verb_reply`) still go out. Never raises."""
    if not due(now):
        return None
    if cfg is None:
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001
            return None

    from loguru import logger
    from xlii import brain_posture as bp

    emit = log or (lambda line: logger.info("{}", line))
    posture = bp.brain_posture()
    home_prov, home_mod = _home_names(cfg)
    kept_des = designation_results()

    if posture == bp.PARANOID:
        par = bp.current(cfg, bp.PARANOID)
        par_prov = par.provider if par is not None else ""
        result: Optional[BrainResult] = None
        if par is not None and par_prov == home_prov and not par.model:
            result = run_test(cfg, send=send, now=now)
            if result is not None:
                kept_des[bp.PARANOID] = result
        else:
            kept = kept_des.get(bp.PARANOID)
            if par is not None and kept is not None and kept.provider == par_prov and not _owed(kept, now):
                # the home's kept result is not renewed while its test is skipped, so by it a test
                # is owed at every hourly pass: the paranoid provider's own result says when
                return None
            emit(
                f"brain test: house is paranoid — skipping background test of home ({home_prov or 'unknown'})"
                + (f" (only paranoid provider {par_prov} is tested)" if par_prov else " (no paranoid provider designated)")
            )
            if par is not None:
                par_res = test_provider(cfg, par.provider, model=par.model, send=send_provider, now=now)
                if par_res is not None:
                    kept_des[bp.PARANOID] = par_res
                    result = par_res
        one_d = bp.designation(cfg, bp.ONE)
        if one_d is not None and one_d.provider != par_prov:
            emit(
                f"brain test: house is paranoid — skipping background test of one-brain ({one_d.provider})"
            )
        if kept_des:
            _save_designation_results(kept_des)
        return result

    result = run_test(cfg, send=send, now=now)
    if result is None:
        return None

    # Test designated failsafe providers (one, paranoid) so a dead failsafe is
    # caught before a flip needs it (decision 7, F2).
    new_des: dict[str, BrainResult] = {}
    for pos in (bp.ONE, bp.PARANOID):
        d = bp.designation(cfg, pos)
        if d is None:
            continue
        if d.provider == home_prov and (not d.model or d.model == home_mod):
            new_des[pos] = result
        else:
            res = test_provider(cfg, d.provider, model=d.model, send=send_provider, now=now)
            if res is not None:
                new_des[pos] = res
    _save_designation_results(new_des)

    nodes = getattr(cfg, "fabric_nodes", None) or {}
    for name in sorted(nodes):
        remote = str((nodes[name] or {}).get("remote") or "") if isinstance(nodes[name], dict) else ""
        if not remote:
            continue
        try:
            keep_node(name, (read or read_node)(remote, 12.0), now=now)
        except Exception:  # noqa: BLE001 — an unreachable node keeps its last read
            continue
    return result


def failing(now: Optional[float] = None) -> list[tuple[str, BrainResult]]:
    """``(machine_or_designation, result)`` for every kept result that is not
    ok: this machine's home first, then designated failsafe providers, then
    the nodes by name."""
    out: list[tuple[str, BrainResult]] = []
    own = last_result()
    if own is not None and own.cls != OK:
        out.append(("this machine", own))
    for pos, result in sorted(designation_results().items()):
        if result is not None and result.cls != OK:
            label = f"{pos}-brain ({result.provider})" if result.provider else f"{pos}-brain"
            out.append((label, result))
    for name, result in sorted(node_results().items()):
        if result is not None and result.cls != OK:
            out.append((name, result))
    return out


def sitting_note(now: Optional[float] = None, *, mark: bool = True) -> str:
    """The line Mojo's turn carries when a machine's last brain test failed,
    said once per kept result ('' when every brain is ok or each failure was
    said). It is a test result with its time, and the words say so: the turn
    that carries it is itself being answered by a brain. Reads two small
    local files; never a network call, never raises."""
    try:
        told_path = _house_dir() / TOLD_FILE
        told = _read(told_path)
        told = told if isinstance(told, dict) else {}
        fresh = [(who, r) for who, r in failing(now) if told.get(who) != r.at]
        if not fresh:
            return ""
        bits = [f"{who}: {result_words(r, now)}" for who, r in fresh]
        if mark:
            _write(told_path, {**told, **{who: r.at for who, r in fresh}})
        return ("[house] A machine's last brain test failed. Tell the owner this first, before you answer, "
                "in one plain sentence each, as a test result with its time: " + " · ".join(bits) + ". Say "
                "only what the test found: a brain that failed a test may answer now. house_look view=nodes "
                "shows the machines, view=account the credit and limit.\n")
    except Exception:  # noqa: BLE001 — the turn runs without the note
        return ""
