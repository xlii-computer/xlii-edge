"""The doors of the teamwork-tree steps (durable jobs J5, proposals/durable-jobs.md).

A task step may hand its work to a seat, or look at something outside and wait.
The owner step lives with the owner's other answers (:mod:`xlii.job_runs`);
this module is the other two.

**A seat step** (``seat = "scribe"`` beside ``ask = "…"``) runs the ask as a
house ticket on that seat — its brain, hire, charter, loadout and desk — in its
own process: ``"$XLII_PYTHON" -P -m xlii seat run <seat> --json --stdin``, the
ask on stdin. In a durable job that process is a step like any other: its own
process group recorded in the lease, stopped with the runner, and it inherits
``XLII_JOB_ID``, so every ledger line its brain writes is the job's spend. Its
last stdout line is JSON (:func:`xlii.seat_run.run_seat_json`); the seat's
final reply is the step's output, kept as it is and marked untrusted: a later
shell, slash or split step that reads it asks the owner, and a seat's ask or a
look's line that reads it gets it inside the nonce fence
(:func:`xlii.seat_caps.fence_untrusted`). A seat
that is not on the roster, or a traffic seat (porter: its door is the owner's
``/play`` line, never a task), is refused before anything runs. A seat whose
brain has no key here — the runner's unit cannot open the vault — fails with
class ``auth``, and the step waits like any J1 retry (a seat step without its
own ``retry`` waits on ``auth`` by default: :data:`SEAT_STEP_RETRY`).

**A wait step** (``wait = { poll, until, every, for }``) reads one
observe-class instrument action — ``/play <card> <action> [k=v …]`` — through
the instrument door as the house (never the owner), on a player that is
already running (a look never starts or closes one). The first word of the
answer, lowercased, is matched against ``until``; a look that fails answers
``xlii-unavailable: <why>`` (a reserved word). An action whose answer is
strangers' words (``untrusted_output``), GIMP's Script-Fu session and the
owner's open FreeCAD window are refused as polls. The card and action are written out in the task (only
values may be templated, and a value stays one token), and are checked at load
and again before each look: observe, never a plan action.

**A /play step** (``slash = "/play <card> <action> [k=v …]"``, grok-film G3)
is the one slash line a durable job runs, headless, through the instrument
door — exactly one step of an argv card's action, its card and action written
out (only values are templated, each one token). An observe or act action that
is not a plan action plays as the house (``${XLII_SEAT}`` = ``house``, the
seat-area rules of the door and the card's script apply), its program under
the job's step watch. A plan action (a paid render) is the owner's line: the
engine's gate asks the owner with the exact filled line and the card's
code-rendered preview (the price), bound to the step, the line's sha, the each
item and the loop pass; only after that yes does it play, as the owner's own
``/play`` does (``seat = "owner"``, ``owner_approved``). The owner's no is an
answer: the step's ``no`` edge, or the job ends by name. A value from a
stranger (a seat's reply, a file's items) makes the gate ask, except in a
param the card's shipped script declares ``data: true`` (it parses the value
as data and nothing else). What the step keeps is the answer — marked as the
stranger's words when the line took any — or, when the card's script has a
``task_output`` hook, the one token it names (a request id, a path in the
folder: code's words).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Optional

__all__ = [
    "PlayAnswer",
    "PollAnswer",
    "SEAT_STEP_RETRY",
    "SeatAnswer",
    "UNAVAILABLE",
    "desk_for",
    "first_word",
    "parse_poll",
    "data_params_refusal",
    "parse_seat_answer",
    "play_data_param",
    "play_line_refusal",
    "play_step_refusal",
    "posted_play_refusals",
    "poll_refusal",
    "run_play",
    "run_poll",
    "run_seat_process",
    "seat_argv",
    "seat_refusal",
    "seat_step_refusals",
    "untrusted_look",
]

# A seat step with no ``retry`` of its own still waits for its key: under the
# runner's unit the vault may not open (J2), and that is the ``auth`` class.
SEAT_STEP_RETRY = {"on": ["auth"], "every": "10m", "for": "24h"}

# What a look that failed answers: a reserved word no card's state can be
# (J5 review L1) — ``until`` may name it to mean "until the look fails".
UNAVAILABLE = "xlii-unavailable"

_SEAT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PARAM = re.compile(r"^\{\{([a-z][a-z0-9_-]*)\}\}$")


# --------------------------------------------------------------------------- #
#  The seat step
# --------------------------------------------------------------------------- #

def seat_refusal(name: str) -> str:
    """Why a task may not ask seat *name* ("" when it may)."""
    seat = str(name or "").strip()
    if not _SEAT_NAME.match(seat):
        return f"{seat!r} is not a seat name"
    try:
        from xlii.roster import RosterError, load_roster

        roster = load_roster()
    except RosterError as e:
        return f"the roster can't be read: {e}"
    found = roster.seats.get(seat)
    if found is None:
        return f"no seat {seat!r} on the roster (xlii roster)"
    if getattr(found, "traffic", False):
        return (f"seat {seat} is a traffic seat: a task never asks it — "
                "its door is the owner's /play line")
    return ""


def seat_step_refusals(pipeline: Any, args: Optional[dict] = None) -> list[str]:
    """``step N: …`` for every seat step whose seat may not be asked. A seat
    written as ``{{param}}`` is checked once ``args`` binds it."""
    from xlii.tasks.model import KIND_SEAT
    from xlii.tasks.parse import walk_steps

    out: list[str] = []
    for i, step in walk_steps(pipeline.steps):   # an each block's body too (J5b)
        if step.kind != KIND_SEAT:
            continue
        name = step.seat
        m = _PARAM.match(name or "")
        if m:
            if args is None:
                continue
            name = str(args.get(m.group(1), "") or "")
        why = seat_refusal(name)
        if why:
            out.append(f"step {i}: {why}")
    return out


def seat_argv(seat: str) -> list[str]:
    """The seat step's process: xlii's own interpreter, the ask on stdin."""
    return [sys.executable, "-P", "-m", "xlii", "seat", "run", seat, "--json", "--stdin"]


@dataclass
class SeatAnswer:
    reply: str
    ok: bool
    detail: str = ""
    cls: str = ""                    # a failure class (xlii.failure_class), "" = hard
    after: Optional[float] = None    # the least wait it asked for


def parse_seat_answer(seat: str, out: str, err: str, rc: int) -> SeatAnswer:
    """The seat process's answer: its LAST non-empty stdout line (split on
    ``\\n`` only — ``xlii seat run --json`` writes ASCII JSON, so a reply's
    U+2028 or NEL cannot break the line), and ``done`` only with exit 0. An
    earlier JSON-looking line (a spoof the seat printed before a traceback) is
    never read."""
    from xlii.failure_class import RETRY_CLASSES

    lines = [ln.strip() for ln in (out or "").split("\n") if ln.strip()]
    data: Optional[dict] = None
    if lines:
        try:
            parsed = json.loads(lines[-1])
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and "status" in parsed:
            data = parsed
    if data is None:
        # the last line that is not the run's ``tool <name>`` trail (run_seat_json)
        tail = next((ln.strip() for ln in reversed((err or "").splitlines())
                     if ln.strip() and not ln.startswith("tool ")), "")
        return SeatAnswer("", False, f"seat {seat} answered nothing readable (exit {rc})"
                          + (f": {tail[:300]}" if tail else ""))
    status = str(data.get("status") or "")
    if status == "done" and rc == 0:
        return SeatAnswer(str(data.get("reply") or ""), True)
    if status == "done":
        return SeatAnswer("", False, f"seat {seat} said done but exited {rc}")
    cls = str(data.get("class") or "")
    if cls not in RETRY_CLASSES:
        cls = ""
    try:
        after = float(data["retry_after"]) if data.get("retry_after") is not None else None
    except (TypeError, ValueError):
        after = None
    reason = " ".join(str(data.get("reason") or status or "failed").split())[:400]
    return SeatAnswer("", False, f"seat {seat} {status}: {reason}", cls, after)


def run_seat_process(
    seat: str,
    ask: str,
    cwd: Optional[str],
    watch: Any = None,
    *,
    shared_point: Optional[tuple[float, float]] = None,
    shared_until: Optional[float] = None,
    guest: bool = False,
) -> SeatAnswer:
    """Run the ask on *seat* in its own process (a durable job's ``watch``
    gives it its own process group, recorded in the lease, and the job's env).
    When *shared_point* is given (speak-easy #83), the coordinates travel only
    over the child's stdin pipe — never argv, env, disk, or logs. *guest* says
    the one asking is not the owner; the process and the cards it plays are
    told so (``child_env.guest_turn``)."""
    argv = seat_argv(seat)
    payload = ask
    if shared_point is not None:
        argv = [*argv, "--shared-point-stdin"]
        payload = json.dumps({
            "task": ask,
            "lat": float(shared_point[0]),
            "lon": float(shared_point[1]),
            "until": shared_until,
        })
    try:
        # inside the try: a stopping runner's popen_kwargs refuses (OSError)
        kw: dict[str, Any] = watch.popen_kwargs() if watch is not None else {}
        # The seat process is xlii itself: it opens the vault (the vault key is
        # handed on by name), and nothing else secret is inherited, a DM'd
        # seat from the daemon included (proposals/seat-lanes.md L0).
        from xlii.child_env import GUEST_ENV, scrub_child_env, vault_key_env

        base = kw.get("env") or os.environ
        kw["env"] = {**scrub_child_env(base), **vault_key_env(base)}
        if guest:
            kw["env"][GUEST_ENV] = "1"
        proc = subprocess.Popen(
            argv, cwd=cwd or None,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace", **kw,
        )
    except OSError as e:
        return SeatAnswer("", False, f"seat {seat}: could not start: {e}")
    if watch is not None:
        watch.started(proc.pid)
    try:
        out, err = proc.communicate(input=payload)
    finally:
        if watch is not None:
            watch.finished(proc.pid)
    return parse_seat_answer(seat, out or "", err or "", proc.returncode)


# --------------------------------------------------------------------------- #
#  The wait step
# --------------------------------------------------------------------------- #

def parse_poll(line: str) -> tuple[str, str, dict]:
    """``/play <card> <action> [k=v …]`` → ``(card, action, params)``; one look only."""
    from xlii.instrument_run import parse_play_line

    text = str(line or "").strip()
    if not text.startswith("/play "):
        raise ValueError("a poll is a /play <card> <action> [k=v …] line")
    card, steps = parse_play_line(text[len("/play "):])
    if len(steps) != 1:
        raise ValueError("a poll is one look (no ';')")
    return card, steps[0][0], dict(steps[0][1])


# Parsed cards by their text: a durable /play line is checked at load, at post,
# by every runner pass and before it plays — the YAML is parsed once per text.
_PARSED: dict[str, Any] = {}


def _card(card: str) -> tuple[Any, Any]:
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    plugin = Plugin(id=card)
    if not plugin.exists():
        return plugin, None
    raw = plugin.read_raw()
    if raw not in _PARSED:
        if len(_PARSED) >= 64:
            _PARSED.clear()
        _PARSED[raw] = parse_manifest(raw)
    return plugin, _PARSED[raw]


def poll_refusal(line: str) -> str:
    """Why *line* cannot be a wait step's poll ("" when it can): it must name
    an instrument card's observe action, written out — never an act, a capture
    or a plan action."""
    try:
        card, action_id, _params = parse_poll(line)
    except ValueError as e:
        return str(e)
    if "{{" in card or "{{" in action_id:
        return "the card and the action are written out, not templated"
    try:
        _plugin, manifest = _card(card)
    except Exception as e:  # noqa: BLE001 — an unreadable card is refused by name
        return f"{card}: {type(e).__name__}: {e}"
    if manifest is None or not manifest.is_instrument:
        return f"{card} is not an instrument card here"
    action = manifest.get_action(action_id)
    if action is None:
        return f"{card} has no action {action_id}"
    risk = (action.risk or manifest.risk or "").lower()
    if risk != "observe":
        return f"{card}.{action_id} is {risk or 'not marked'}-class; a poll only reads (an observe action)"
    if manifest.needs_plan(action):
        return f"{card}.{action_id} is the owner's line (a plan action); a poll only reads"
    if getattr(action, "untrusted_output", False):
        # its answer is a stranger's words (a title, a tag): its first word
        # must never pick a branch (J5 review L1); no card declares a state
        # field for such an action yet
        return (f"{card}.{action_id} answers with strangers' words (untrusted_output); "
                "a poll's first word picks the branch, so it reads a state, not a title")
    protocol = str((manifest.transport or {}).get("protocol") or "").lower()
    if protocol == "script-fu":
        # GIMP's session is the sitting's, never a job runner's: a look from
        # the runner could not see it (J5 review L6)
        return f"{card} is GIMP's Script-Fu session; a job runner cannot see it"
    if protocol == "freecad":
        return f"{card} is the owner's open FreeCAD window; a job runner cannot see it"
    return ""


def first_word(answer: str) -> str:
    """The branch a look's answer names: its first word, lowercased, without
    the punctuation around it."""
    words = str(answer or "").split()
    return words[0].strip(".,;:!?\"'`()[]{}<>").lower() if words else ""


def taint_seat(who: str, desk: Optional[str]) -> str:
    """For the seat-area rule, whose a tainted value is (seal review M3): a
    seat step's output (``seat <name>``) is that seat's; a list read from a
    file (``file <path>``) is the seat's whose area holds the file; anything
    else — a look's answer, an agent step, a file outside every seat's area —
    is :data:`seat_caps.UNNAMED_SEAT`, sealed. The house plays the paths in
    the owner's templates; a path a seat or a stranger supplied is checked as
    theirs."""
    from xlii.seat_caps import UNNAMED_SEAT, area_owner

    text = str(who or "").strip()
    if text.startswith("seat "):
        return text[len("seat "):].strip() or UNNAMED_SEAT
    if text.startswith("file "):
        rel = text[len("file "):].strip()
        base = desk or os.getcwd()
        return area_owner(os.path.join(base, os.path.expanduser(rel)), base) or UNNAMED_SEAT
    return UNNAMED_SEAT


def tainted_path_refusal(template: str, resolved: str, tainted: Optional[dict[str, str]],
                         desk: Optional[str]) -> str:
    """'' unless a value a seat or a stranger supplied (*tainted*: binding name
    → whose words) fills a param of this ``/play`` line with a path into a
    seat's area that its source may not open — checked through the door's own
    seal (``instrument_run._seal_refusal``: scheme chains, playlists, a folder
    holding an area) as :func:`taint_seat`. A param the card's script declares
    data is parsed as text and never opened: skipped, as the door skips it."""
    if not tainted:
        return ""
    from xlii.instrument_run import _declared_data, _seal_refusal

    try:
        card, t_steps = _parse_play(template)
        _card_name, r_steps = _parse_play(resolved)
        _plugin, manifest = _card(card)
    except Exception:  # noqa: BLE001 — a line that does not parse is refused elsewhere
        return ""
    if manifest is None:
        return ""
    for (action_id, t_params), (_a, r_params) in zip(t_steps, r_steps):
        action = manifest.get_action(action_id)
        if action is None:
            continue
        for key, t_value in t_params.items():
            whos = [who for name, who in tainted.items()
                    if re.search(r"\{\{" + re.escape(name) + r"(?::raw)?\}\}", str(t_value))]
            value = r_params.get(key)
            if not whos or not isinstance(value, str) or not value.strip():
                continue
            spec = (action.params or {}).get(key)
            if getattr(spec, "data", False) and _declared_data(action, key):
                continue
            kind = getattr(spec, "kind", "") or ""
            if kind == "number":
                continue
            for who in dict.fromkeys(whos):
                why = _seal_refusal(value, kind, desk_root=desk, seat=taint_seat(who, desk))
                if why:
                    return f"{card}.{action_id}: {key}: {why} (a value from {who})"
    return ""


@dataclass
class PollAnswer:
    answer: str              # what the look said (or "unavailable: <why>")
    word: str                # its first word, lowercased
    untrusted: bool = False  # the action's answer is strangers' words (untrusted_output)
    refused: str = ""        # the resolved line is not a look any more: nothing ran


def run_poll(template: str, resolved: str, desk: Optional[str],
             tainted: Optional[dict[str, str]] = None) -> PollAnswer:
    """Look once: *resolved* (the poll with its values filled, each one token)
    must still be *template*'s card and action, and still observe-class. A
    value from *tainted* (binding → whose words) that names a path is checked
    as theirs (:func:`tainted_path_refusal`)."""
    try:
        card, action_id, params = parse_poll(resolved)
        t_card, t_action, _ = parse_poll(template)
    except ValueError as e:
        return PollAnswer("", "", refused=str(e))
    if (card, action_id) != (t_card, t_action):
        return PollAnswer("", "", refused="the filled-in poll names another card or action")
    why = poll_refusal(resolved) or tainted_path_refusal(template, resolved, tainted, desk)
    if why:
        return PollAnswer("", "", refused=why)
    plugin, manifest = _card(card)
    action = manifest.get_action(action_id)
    try:
        from xlii.vault import env_for_plugins

        env = env_for_plugins([plugin]) or None
    except Exception:  # noqa: BLE001 — no vault: look without the card's secret
        env = None
    from xlii.instrument_run import NO_SEAT
    from xlii.plugin_call import invoke_action

    try:
        result = invoke_action(card, plugin.read_raw(), action_id, params, desk=desk,
                               seat=NO_SEAT, env=env, owner_approved=False, attach_only=True)
    except ValueError as e:
        answer = f"{UNAVAILABLE}: {e}"
    else:
        body = (result.body or "").strip()
        answer = body if (body and not result.error) else f"{UNAVAILABLE}: {result.error or 'no answer'}"
    return PollAnswer(answer, first_word(answer), untrusted=bool(getattr(action, "untrusted_output", False)))


# --------------------------------------------------------------------------- #
#  The /play step (grok-film G3)
# --------------------------------------------------------------------------- #

def _parse_play(line: str) -> tuple[str, list[tuple[str, dict]]]:
    from xlii.instrument_run import parse_play_line

    text = str(line or "").strip()
    if not text.startswith("/play "):
        raise ValueError("a /play step is a /play <card> <action> [k=v …] line")
    return parse_play_line(text[len("/play "):])


def play_line_refusal(line: str) -> str:
    """Why a task's ``/play`` slash line cannot load ("" when it can): its card
    is an instrument card here, its actions are the card's, and the card, the
    actions and the param names are written out (only values are templated)."""
    try:
        card, steps = _parse_play(line)
    except ValueError as e:
        return str(e)
    if "{{" in card:
        return "the card is written out, not templated"
    try:
        _plugin, manifest = _card(card)
    except Exception as e:  # noqa: BLE001 — an unreadable card is refused by name
        return f"{card}: {type(e).__name__}: {e}"
    if manifest is None or not manifest.is_instrument:
        return f"{card} is not an instrument card here"
    for action_id, params in steps:
        if "{{" in action_id:
            return "the action is written out, not templated"
        if manifest.get_action(action_id) is None:
            return f"{card} has no action {action_id} ({', '.join(manifest.action_ids)})"
        if any("{{" in key for key in params):
            return "a param's name is written out, not templated"
    return ""


def posted_play_refusals(pipeline: Any, args: "dict[str, str]") -> list[str]:
    """What a top-level ``/play`` step's card refuses in the values a job is
    posted with (G1 review L6: the film's ``model=`` checked against its
    ``engine=`` when it is posted, not at step 1). Only a step every value of
    which the task's own params fill is checked — by its card script's own
    ``check_params``, pure (no file read, nothing sent); one that reads a
    step's output or an item is checked when it plays, as before."""
    from xlii.instrument_run import _script_check
    from xlii.tasks.parse import card_choices, specialize_card_line, substitute

    out: list[str] = []
    for i, step in enumerate(getattr(pipeline, "steps", None) or [], 1):
        body = str(getattr(step, "body", "") or "")
        if getattr(step, "kind", "") != "slash" or not body.lstrip().startswith("/play "):
            continue
        try:
            line = specialize_card_line(body.strip(), args, card_choices(getattr(pipeline, "params", None) or []))
            card, steps = _parse_play(line)
            _plugin, manifest = _card(card)
        except Exception:  # noqa: BLE001 — a line that does not parse is refused elsewhere
            continue
        if manifest is None or len(steps) != 1:
            continue
        action_id, t_params = steps[0]
        action = manifest.get_action(action_id)
        if action is None:
            continue
        params = {k: substitute(v, args, kind="slash") for k, v in t_params.items()}
        if any("{{" in v for v in params.values()):
            continue
        params = {k: v for k, v in params.items() if v != ""}
        try:
            why = _script_check(action, params)
        except Exception:  # noqa: BLE001 — a check that breaks refuses nothing here
            why = ""
        if why:
            out.append(f"step {getattr(step, 'id', '') or i}: {card} {action_id}: {why}")
    return out


def untrusted_look(line: str) -> str:
    """``look <card>`` when the ``/play`` line *line* plays an action whose
    answer is strangers' words (``untrusted_output``: a mailbox, a calendar, a
    transcript) — the mark a session's run puts on that answer, as
    :func:`run_play` puts it on the durable door's, so a seat or an agent step
    reads it fenced and a command that reads it is gated (antigravity A3
    review). "" for any other line, and for one that does not load (refused
    where it is checked)."""
    try:
        card, plays = _parse_play(line)
        _plugin, manifest = _card(card)
    except Exception:  # noqa: BLE001 — a line that does not load is refused elsewhere
        return ""
    if manifest is None:
        return ""
    for action_id, _params in plays:
        action = manifest.get_action(action_id)
        if action is not None and getattr(action, "untrusted_output", False):
            return f"look {card}"
    return ""


def play_step_refusal(line: str) -> str:
    """Why *line* cannot be a durable job's ``/play`` step ("" when it can):
    one step (no ``;``), written out and known (:func:`play_line_refusal`), an
    argv card's action that is not a detached program. A runner never starts or
    drives the owner's player (a wait step looks at one), and GIMP's session is
    the sitting's."""
    why = play_line_refusal(line)
    if why:
        return why
    card, steps = _parse_play(line)
    if len(steps) != 1:
        return "a durable /play step is one action (no ';'): one line, one approval"
    _plugin, manifest = _card(card)
    action = manifest.get_action(steps[0][0])
    kind = str((manifest.transport or {}).get("kind") or "").lower()
    if kind != "argv":
        return (f"{card} plays over {kind or '?'}: a job runner never starts or drives a player "
                "(a wait step looks at one)")
    if getattr(action, "detach", False):
        return f"{card}.{action.id} opens a program for the owner; a job runner never does"
    return data_params_refusal(card, manifest, action)


def data_params_refusal(card: str, manifest: Any, action: Any) -> str:
    """'' unless the card's ``data: true`` params and its script's
    ``DATA_PARAMS`` disagree, or a plan action declares data (grok-film G3
    review L1: the script that parses the value is the one that vouches)."""
    from xlii.instrument_run import script_data_params

    yaml_data = {n for n, sp in (action.params or {}).items() if getattr(sp, "data", False)}
    script = set(script_data_params(action))
    if yaml_data and manifest.needs_plan(action):
        return (f"{card}.{action.id} is the owner's line; a param of a plan action is never data "
                f"({', '.join(sorted(yaml_data))})")
    if yaml_data != script:
        return (f"{card}.{action.id}: the card's data params ({', '.join(sorted(yaml_data)) or 'none'}) "
                f"are not its script's DATA_PARAMS ({', '.join(sorted(script)) or 'none'})")
    return ""


def play_data_param(line: str, name: str) -> bool:
    """Whether the binding ``{{name}}`` fills only params the card declares
    ``data: true`` in this ``/play`` line (on a shipped script's card): a
    stranger's words there are data the script parses, not an ask."""
    from xlii.instrument_run import _declared_data

    try:
        card, steps = _parse_play(line)
        _plugin, manifest = _card(card)
    except Exception:  # noqa: BLE001 — a line that does not parse holds no data param
        return False
    if manifest is None or len(steps) != 1:
        return False
    action = manifest.get_action(steps[0][0])
    if action is None or data_params_refusal(card, manifest, action):
        return False
    token = re.compile(r"\{\{" + re.escape(name) + r"(?::raw)?\}\}")
    filled = [k for k, v in steps[0][1].items() if token.search(str(v))]
    if not filled:
        return False
    return all(_declared_data(action, key) for key in filled)


@dataclass
class PlayAnswer:
    output: str              # what the step keeps (the answer, or the task_output token)
    ok: bool
    detail: str = ""
    kept: bool = False       # the output is the card script's task_output token (code's words)
    fenced_by: str = ""      # an untrusted_output action: whose words, fenced


def run_play(template: str, resolved: str, desk: Optional[str], *, owner: bool,
             watch: Any = None, tainted: Optional[dict[str, str]] = None) -> PlayAnswer:
    """Play one durable ``/play`` step. *resolved* must still be *template*'s
    card and action and pass :func:`play_step_refusal`. A plan action plays
    only with *owner* (the owner's recorded yes to this exact line), as the
    owner's own ``/play`` does; anything else plays as the house — the paths
    in the owner's template; a path a *tainted* value supplied is checked as
    its source's (:func:`tainted_path_refusal`)."""
    try:
        card, steps = _parse_play(resolved)
        t_card, t_steps = _parse_play(template)
    except ValueError as e:
        return PlayAnswer("", False, f"/play step refused: {e}")
    if card != t_card or [a for a, _p in steps] != [a for a, _p in t_steps]:
        return PlayAnswer("", False, "/play step refused: a value changed the line's card or action")
    why = play_step_refusal(resolved) or tainted_path_refusal(template, resolved, tainted, desk)
    if why:
        return PlayAnswer("", False, f"/play step refused: {why}")
    plugin, manifest = _card(card)
    action_id, params = steps[0]
    action = manifest.get_action(action_id)
    plan = manifest.needs_plan(action)
    if plan and not owner:
        from xlii.instrument_run import plan_refusal

        return PlayAnswer("", False, plan_refusal(card, manifest, action, params))
    try:
        from xlii.vault import env_for_plugins

        env = env_for_plugins([plugin]) or None
    except Exception:  # noqa: BLE001 — no vault: play without the card's secret
        env = None
    from xlii.instrument_run import NO_SEAT, step_watched, task_output
    from xlii.plugin_call import invoke_action

    try:
        with step_watched(watch):
            result = invoke_action(card, plugin.read_raw(), action_id, params, desk=desk,
                                   seat="owner" if plan else NO_SEAT, env=env, owner_approved=plan)
    except ValueError as e:
        return PlayAnswer("", False, f"{card}.{action_id}: {e}")
    body = (result.body or "").strip()
    if result.error:
        said = " ".join(body.split())[:300]
        err = " ".join(str(result.error).split())[:300]
        return PlayAnswer("", False, f"{card}.{action_id}: {said or err}")
    kept = task_output(action, body)
    if kept is not None:
        value, why = kept
        if why:
            return PlayAnswer("", False, f"{card}.{action_id}: {why}: {' '.join(body.split())[:200]}")
        return PlayAnswer(value, True, kept=True)
    if getattr(action, "untrusted_output", False):
        from xlii.seat_caps import fence_untrusted

        return PlayAnswer(fence_untrusted(card, body), True, fenced_by=f"look {card}")
    return PlayAnswer(body, True)


def desk_for(ctx: dict) -> Optional[str]:
    """Where a look plays from: the run's project (a brief workplace → Home)."""
    try:
        from xlii.instruments import instrument_desk_root

        state = ctx.get("state")
        project = getattr(state, "project", None) or ctx.get("project")
        return instrument_desk_root(project)
    except Exception:  # noqa: BLE001
        return None
