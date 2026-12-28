"""The each block (durable jobs J5b, proposals/grok-film.md): a body of steps run
once per item of a JSON list, in order — the film's "for each scene".

``each = { over, as, field?, collect? }`` with ``[[step.steps]]`` (the body) and
``[[step.edges]]`` (the body's own edges). Items run one after another, never
in parallel (``split`` is the parallel piece): the next scene needs the last
frame of the one before.

Each item runs the body as a run of its own (a :class:`TaskRun` kept on the
parent run under ``each[<block id>]``), so everything a task can do the body
can do — seat, owner and wait steps, gates, a loop with ``max`` — and its loop
counts start again with every item (a reroll budget per scene). The cursor is
``(block, item, body step)``: a killed runner resumes at that item's body step
and never runs a finished item again. A body step's ask to the owner is bound
to ``<block>.<item>.<step>`` (and the enclosing loops' pass), so a paid line
asks for every item and every pass.

Values taken from items are data: each one fills one token (shell-quoted in a
shell step), never computes, and keeps the taint of where the list came from —
a seat's output, or a file (whoever wrote it).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .model import (
    EACH_MAX_ITEMS,
    EACH_SOURCE_MAX_BYTES,
    KIND_EACH,
    KIND_SLASH,
    Pipeline,
    Step,
    TaskRun,
)
from .parse import (
    _ONE_TOKEN,
    _TOKEN_RE,
    EACH_FIELD_RE,
    body_pipeline,
    path_refusal,
    substitute,
)

__all__ = [
    "EachOutcome",
    "ItemGate",
    "cursor_label",
    "each_progress",
    "ItemSource",
    "item_bindings",
    "pair",
    "resolve_items",
    "run_each",
]


# --------------------------------------------------------------------------- #
#  The items
# --------------------------------------------------------------------------- #

def _text(value: Any) -> str:
    """An item value as the text a token takes: a string as it is, anything
    else as JSON (``null`` → empty)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def item_bindings(name: str, item: Any, index: int, count: int) -> dict[str, str]:
    """``{{scene}}`` (the item), ``{{scene.<field>}}`` for each key of an object
    item, and ``{{scene.index}}`` (1-based) / ``{{scene.count}}`` — those two
    are the block's own and win over an item key of the same name."""
    out = {name: _text(item)}
    if isinstance(item, dict):
        for key, value in item.items():
            if isinstance(key, str) and EACH_FIELD_RE.match(key):
                out[f"{name}.{key}"] = _text(value)
    out[f"{name}.index"] = str(index)
    out[f"{name}.count"] = str(count)
    return out


# A list nested deeper than this is refused by name (a JSON bomb never reaches
# the record, and never the parser's recursion limit).
EACH_MAX_NESTING = 64


def _nesting(value: Any) -> int:
    """How deep a parsed JSON value nests (iteratively: no recursion)."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        v, d = stack.pop()
        if isinstance(v, (list, dict)):
            deepest = max(deepest, d)
            if deepest > EACH_MAX_NESTING:
                return deepest
            stack.extend((c, d + 1) for c in (v.values() if isinstance(v, dict) else v))
    return deepest


def _read_list_file(root: Path, path: str) -> tuple[str, str]:
    """``(text, error)``: *path* under *root*, opened once — its folder
    resolved inside *root*, the file itself never a symlink (``O_NOFOLLOW``),
    a regular file, read up to the cap and no further."""
    target = root / path
    try:
        folder = target.parent.resolve()
    except OSError as e:
        return "", f"{path}: {e}"
    if not folder.is_relative_to(root):
        return "", f"{path} is outside the task's folder"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(folder / target.name, flags)
    except FileNotFoundError:
        return "", f"{path}: no such file"
    except OSError as e:
        return "", f"{path}: {e.strerror or e} (a symlink is not read)"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "", f"{path} is not a regular file"
        if st.st_size > EACH_SOURCE_MAX_BYTES:
            return "", f"{path} is over {EACH_SOURCE_MAX_BYTES} bytes"
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            data = fh.read(EACH_SOURCE_MAX_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > EACH_SOURCE_MAX_BYTES:
        return "", f"{path} is over {EACH_SOURCE_MAX_BYTES} bytes"
    return data.decode("utf-8", errors="replace"), ""


@dataclass
class ItemSource:
    items: list
    taint: str = ""        # whose words the items are ("" = the task's own)
    error: str = ""
    from_file: bool = False
    sha: str = ""          # of the source text: a resume checks it is the same list


def resolve_items(spec: dict, env: dict[str, str], env_taint: dict[str, str],
                  cwd: Optional[str], params: "set[str]") -> ItemSource:
    """The block's list. ``over`` is one ``{{name}}`` whose value is JSON, or a
    relative path (``{{param}}`` filled) to a JSON file inside the task's
    folder. ``field`` names the list in a JSON object (``scenes.json``'s
    ``scenes``). Either source is at most :data:`EACH_SOURCE_MAX_BYTES` and
    nests at most :data:`EACH_MAX_NESTING` deep."""
    over = str(spec.get("over") or "").strip()
    fld = str(spec.get("field") or "")
    m = _ONE_TOKEN.match(over)
    from_file = False
    if m:
        name = m.group(1)
        if name not in env:
            return ItemSource([], error=f"{over} has no value here")
        text, taint, where = env[name], env_taint.get(name, ""), over
        if len(text.encode("utf-8", "surrogatepass")) > EACH_SOURCE_MAX_BYTES:
            return ItemSource([], error=f"{over} is over {EACH_SOURCE_MAX_BYTES} bytes")
    else:
        path = substitute(over, {p: env[p] for p in params if p in env}, kind=KIND_SLASH)
        why = path_refusal(path)
        if why:
            return ItemSource([], error=why)
        if not cwd:
            return ItemSource([], error=f"no folder to read {path} from")
        text, err = _read_list_file(Path(cwd).resolve(), path)
        if err:
            return ItemSource([], error=err)
        # whoever wrote the file, its words are data from outside the task
        taint, where, from_file = f"file {path}", path, True
    sha = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    pin = str(spec.get("sha") or "").strip()
    if pin:
        # grok-film G3 review M1: the list is the one a step checked — its
        # sha256, answered by that step — not one rewritten since
        m_pin = _ONE_TOKEN.match(pin)
        want = str(env.get(m_pin.group(1), "") if m_pin else "").strip().lower()
        if not want:
            return ItemSource([], error=f"{where}: its pin {pin} has no value here")
        if want != sha:
            return ItemSource([], error=f"{where} changed since it was checked "
                                        f"(sha256 {sha[:12]}…, checked {want[:12]}…)")
    try:
        data = json.loads(text)
    except RecursionError:
        return ItemSource([], error=f"{where} nests deeper than {EACH_MAX_NESTING} levels")
    except ValueError as e:
        return ItemSource([], error=f"{where} is not JSON ({getattr(e, 'msg', e)})")
    if _nesting(data) > EACH_MAX_NESTING:
        return ItemSource([], error=f"{where} nests deeper than {EACH_MAX_NESTING} levels")
    if fld:
        if not isinstance(data, dict) or fld not in data:
            return ItemSource([], error=f"{where} has no field {fld!r}")
        data = data[fld]
    elif isinstance(data, dict):
        return ItemSource([], error=f"{where} is an object; name its list with field = \"…\"")
    if not isinstance(data, list):
        return ItemSource([], error=f"{where}{' ' + fld if fld else ''} is not a list")
    return ItemSource(data, taint, "", from_file, sha)


def _all_ids(steps: list[Step]) -> list[str]:
    """Every step id of a body, nested bodies included (a default id is its index)."""
    out: list[str] = []
    for j, st in enumerate(steps, 1):
        out.append(st.id or str(j))
        if st.kind == KIND_EACH:
            out.extend(_all_ids(st.each_steps))
    return out


def _template_names(steps: list[Step]) -> set[str]:
    """Every ``{{name}}`` the body's templates read (nested bodies included)."""
    out: set[str] = set()
    for st in steps:
        texts = [st.body or "", st.seat or "", *(str(v) for v in (st.owner or {}).values()),
                 *(str(v) for v in (st.wait or {}).values() if isinstance(v, str)),
                 str((st.each or {}).get("over") or "")]
        for text in texts:
            out.update(m.group(1) for m in _TOKEN_RE.finditer(text))
        if st.kind == KIND_EACH:
            out |= _template_names(st.each_steps)
    return out


# --------------------------------------------------------------------------- #
#  The owner's answers, per item
# --------------------------------------------------------------------------- #

def pair(a: int, b: int) -> int:
    """One pass number for (the enclosing loops' pass, the pass inside the
    item) — distinct for every pair, 0 for (0, 0)."""
    a, b = max(0, int(a)), max(0, int(b))
    return (a + b) * (a + b + 1) // 2 + b


class ItemGate:
    """The durable owner gate as an item's body sees it: every ask is bound to
    ``<block>.<item>.<step>`` and to the pass of the loops around the block, so
    no approval carries from one item, or one pass, to another."""

    def __init__(self, gate: Any, prefix: str, outer_pass: int) -> None:
        self.gate = gate
        self.prefix = prefix
        self.outer_pass = outer_pass

    def ask(self, step: str, kind: str, command: str, reason: str, *, split: str = "",
            iteration: int = 0) -> Optional[dict]:
        return self.gate.ask(self.prefix + str(step), kind, command, reason,
                             split=(self.prefix + split) if split else "",
                             iteration=pair(self.outer_pass, iteration))

    def question(self, step: str, ask: str, show: str, *,
                 iteration: int = 0) -> tuple[Optional[str], Optional[dict]]:
        return self.gate.question(self.prefix + str(step), ask, show,
                                  iteration=pair(self.outer_pass, iteration))

    def plan(self, step: str, command: str, reason: str, preview: str, *,
             iteration: int = 0, **kw: Any) -> tuple[Optional[str], Optional[dict]]:
        return self.gate.plan(self.prefix + str(step), command, reason, preview,
                              iteration=pair(self.outer_pass, iteration), **kw)


# --------------------------------------------------------------------------- #
#  The cursor, read from a run record
# --------------------------------------------------------------------------- #

def _plain_cursor(run: dict) -> tuple[str, Optional[dict]]:
    steps = run.get("steps") or []
    try:
        cursor = int(run.get("cursor") or 0)
    except (TypeError, ValueError):
        cursor = 0
    if cursor >= len(steps) or not isinstance(steps[cursor], dict):
        return "end", None
    st = steps[cursor]
    sid = str(run.get("cursor_id") or "") or str(st.get("id") or "") or str(cursor + 1)
    return sid, st


def _each_state(run: dict, sid: str, st: Optional[dict]) -> Optional[dict]:
    if not st or st.get("kind") != KIND_EACH:
        return None
    state = (run.get("each") or {}).get(sid)
    return state if isinstance(state, dict) else None


def cursor_label(run: dict) -> str:
    """Where a run is: its step id, and inside an each block
    ``<block>.<item>.<body step>`` (item 1-based; nested blocks chain), or
    ``end``."""
    sid, st = _plain_cursor(run if isinstance(run, dict) else {})
    state = _each_state(run, sid, st)
    if state is None:
        return sid
    try:
        k = int(state.get("item") or 0)
    except (TypeError, ValueError):
        k = 0
    sub = state.get("run")
    if isinstance(sub, dict):
        return f"{sid}.{k + 1}.{cursor_label(sub)}"
    body = st.get("each_steps") or []
    first = (str(body[0].get("id") or "") or "1") if body and isinstance(body[0], dict) else "1"
    if k >= int(state.get("count") or 0):
        first = "end"
    return f"{sid}.{k + 1}.{first}"


def each_progress(run: dict) -> list[dict]:
    """The each blocks the cursor is inside, outermost first: ``{block, item,
    done, total, body_done, body_total}`` — items finished of all, and the
    current item's body steps passed of all."""
    out: list[dict] = []
    while isinstance(run, dict):
        sid, st = _plain_cursor(run)
        state = _each_state(run, sid, st)
        if state is None:
            break
        try:
            k, n = int(state.get("item") or 0), int(state.get("count") or 0)
        except (TypeError, ValueError):
            break
        sub = state.get("run") if isinstance(state.get("run"), dict) else None
        body_total = len(st.get("each_steps") or [])
        body_done = min(int((sub or {}).get("cursor") or 0), body_total)
        out.append({"block": sid, "item": min(k + 1, n), "done": k, "total": n,
                    "body_done": body_done, "body_total": body_total})
        run = sub
    return out


# --------------------------------------------------------------------------- #
#  The runner
# --------------------------------------------------------------------------- #

@dataclass
class EachOutcome:
    ok: bool
    carry: str
    detail: str = ""
    taint: str = ""                   # whose words the block's output is
    untrusted_pending: bool = False
    retry: Optional[dict] = None      # a body step waits: the parent waits at the block
    owner: Optional[dict] = None
    poll: Optional[dict] = None
    stop: bool = False                # fail closed, even under continue_on_error
    completed: bool = False           # every item ran (some may have failed): the output stands


def _qualified(wait: Optional[dict], prefix: str) -> Optional[dict]:
    if not wait:
        return wait
    return {**wait, "step": prefix + str(wait.get("step") or "")}


def run_each(
    *,
    pipeline: Pipeline,
    step: Step,
    step_ids: list[str],
    sid: str,
    run: Optional[TaskRun],
    checkpoint: Callable[[str, str], None],
    ctx: dict[str, Any],
    incoming: str,
    env: dict[str, str],
    env_taint: dict[str, str],
    outer_pass: int,
    task_args: dict[str, str],
    untrusted_pending: bool,
    carry_taint: str,
    cwd: Optional[str],
    keep_going: bool,
    yes: bool,
    confirm_shell: bool,
    carry_max_chars: Optional[int],
    emit: Callable[..., None],
) -> EachOutcome:
    """Run the block's items in order from where the run is (``run.each``).
    ``checkpoint(status, error)`` writes the parent run at this block."""
    from .engine import _run_pipeline_body
    from .store import new_run

    spec = step.each or {}
    name = str(spec.get("as") or "item")
    collect = str(spec.get("collect") or "")
    params = {p.name for p in pipeline.params}
    states = run.each if run is not None else {}
    state = states.get(sid)
    if not isinstance(state, dict) or "items" not in state:
        # the list is fixed when the block starts: a resume runs the same items.
        # A list read from a file is kept on the run (once); one read from the
        # run (a step's output, the carry, a param, an enclosing item) is read
        # from it again and must be the same text.
        src = resolve_items(spec, env, env_taint, cwd, params)
        if src.error:
            return EachOutcome(False, incoming, f"{sid}: {src.error}", stop=True)
        if len(src.items) > EACH_MAX_ITEMS:
            return EachOutcome(False, incoming,
                               f"{sid}: {len(src.items)} items; an each block runs at most {EACH_MAX_ITEMS}",
                               stop=True)
        if isinstance(state, dict):
            if state.get("sha") != src.sha:
                return EachOutcome(False, incoming, f"{sid}: its list changed while the block ran "
                                   "(it is read again on a resume and must be the same)", stop=True)
            items = src.items
        else:
            state = {"item": 0, "count": len(src.items), "taint": src.taint, "sha": src.sha,
                     "results": [], "failed": [], "prev": {}, "prev_taint": {}, "run": None}
            if src.from_file:
                state["items"] = src.items
            states[sid] = state
            checkpoint("active", "")
            items = src.items
    else:
        items = state["items"]
    body = body_pipeline(pipeline, step, step_ids)
    body_ids = [s.id or str(j) for j, s in enumerate(body.steps, 1)]
    # the item's own steps' outputs are read from the item's run, never from
    # the levels around it (which only hold placeholders for them)
    own_outputs = {f"steps.{bid}.output" for bid in _all_ids(body.steps)}
    wanted = _template_names(body.steps)
    n = int(state.get("count") or 0)
    gate = ctx.get("owner_gate")
    while int(state["item"]) < n:
        k = int(state["item"])
        prefix = f"{sid}.{k + 1}."
        label = f"{name} {k + 1} of {n}"
        item = items[k]
        sub = TaskRun.from_dict(state["run"]) if isinstance(state.get("run"), dict) else None
        if sub is None or sub.status != "done":
            bindings = item_bindings(name, item, k + 1, n)
            missing = sorted(w for w in wanted
                             if w.startswith(name + ".") and w not in bindings)
            if missing:
                err = f"{label}: the item has no {missing[0][len(name) + 1:]!r}"
                sub_ok, sub_error = False, err
            else:
                if sub is None:
                    # the incoming carry lives on the parent run: not kept again here
                    sub = new_run(body, carry0="", keep_going=keep_going, args=task_args)
                    sub.carry_untrusted = carry_taint
                    sub.untrusted_pending = untrusted_pending   # every item starts from the same carry
                scope_b = {k2: v for k2, v in env.items() if k2 != "prev" and k2 not in own_outputs}
                scope_t = {k2: v for k2, v in env_taint.items() if k2 != "prev" and k2 not in own_outputs}
                scope_b.update(bindings)
                if state.get("taint"):
                    scope_t.update({b: state["taint"] for b in bindings
                                    if b not in (f"{name}.index", f"{name}.count")})
                for bid in body_ids:
                    # the previous item's output, its closing newline dropped (a path stays a path)
                    scope_b[f"each.prev.{bid}.output"] = str((state.get("prev") or {}).get(bid, "")).rstrip("\n")
                    who = (state.get("prev_taint") or {}).get(bid, "")
                    if who:
                        scope_t[f"each.prev.{bid}.output"] = who
                sub_ctx = dict(ctx)
                if gate is not None:
                    sub_ctx["owner_gate"] = ItemGate(gate, prefix, outer_pass)

                def save(sr: TaskRun, _state: dict = state) -> None:
                    d = sr.to_dict()
                    if not d.get("cursor"):
                        d["carry"] = ""   # at the first step the carry is the parent's incoming
                    _state["run"] = d
                    checkpoint("failed" if sr.status == "failed" else "active", sr.last_error)

                def item_emit(event: str, _label: str = f"{name} {k + 1}/{n}", **d: Any) -> None:
                    if event == "done":
                        return
                    if event == "step_begin":
                        d = {**d, "kind": f"{_label} · {d.get('kind')}"}
                    emit(event, **d)

                out = _run_pipeline_body(
                    body, sub_ctx,
                    carry0=sub.carry if sub.cursor else incoming,
                    start_index=sub.cursor,
                    keep_going=keep_going, yes=yes, confirm_shell=confirm_shell,
                    carry_max_chars=carry_max_chars, emit=item_emit, run=sub,
                    xli_dir=None, args=task_args, on_checkpoint=save,
                    scope={"bindings": scope_b, "taint": scope_t, "keep_all": True,
                           # item values a wait step's look takes as they are (M2)
                           "data": [b for b in bindings if b not in (f"{name}.index", f"{name}.count")]},
                )
                if out.retry or out.owner or out.poll:
                    detail = sub.last_error or "waiting"
                    return EachOutcome(False, incoming, f"{label}: {detail}",
                                       untrusted_pending=sub.untrusted_pending,
                                       retry=_qualified(out.retry, prefix),
                                       owner=out.owner if gate is not None else None,
                                       poll=_qualified(out.poll, prefix), stop=True)
                sub_ok, sub_error = out.ok, (sub.last_error or "failed")
        else:
            sub_ok, sub_error = True, ""   # finished before a restart: never run again
        if sub_ok and sub is not None:
            text = (sub.outputs.get(collect, "") if collect else sub.carry) or ""
            who = (sub.untrusted_outputs.get(collect, "") if collect else sub.carry_untrusted) or ""
            state["results"].append({"ok": True, "output": text.rstrip("\n"), "taint": who})
        else:
            err = sub_error if sub_error.startswith(label) else f"{label}: {sub_error}"
            if not (step.continue_on_error or keep_going):
                return EachOutcome(False, incoming, err,
                                   untrusted_pending=bool(sub and sub.untrusted_pending))
            state["results"].append({"ok": False, "output": None, "error": err})
            state["failed"].append(err)
        if sub_ok and sub is not None:
            # each.prev is the last item that finished: a failed item leaves it as it was
            state["prev"] = dict(sub.outputs)
            state["prev_taint"] = dict(sub.untrusted_outputs)
        state["item"] = k + 1
        state["run"] = None
        checkpoint("active", "")
    results = list(state.get("results") or [])
    carry = json.dumps([r.get("output") for r in results], ensure_ascii=False)
    taint = next((str(r["taint"]) for r in results if r.get("taint")), "")
    failed = list(state.get("failed") or [])
    states.pop(sid, None)   # the block is over: a loop back into it starts again
    if failed:
        detail = f"{len(failed)} of {n} items failed: " + "; ".join(failed)
        return EachOutcome(False, carry, detail[:2000], taint=taint, untrusted_pending=bool(taint),
                           completed=True)
    return EachOutcome(True, carry, "", taint=taint, completed=True,
                       untrusted_pending=bool(taint) or (untrusted_pending and n == 0))
