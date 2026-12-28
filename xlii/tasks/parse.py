"""Task pipeline parsing, classification, and bind-only substitution."""

from __future__ import annotations

import contextvars
import json
import os
import re
import shlex
from typing import Any, Optional

from .model import (
    EACH_MAX_DEPTH,
    JOIN_POLICIES,
    KIND_AGENT,
    KIND_EACH,
    KIND_OWNER,
    KIND_SHELL,
    KIND_SLASH,
    KIND_WAIT,
    LOOP_MAX,
    PIPE_SEP,
    PREV_TOKEN,
    RAW_TOKEN,
    STEP_ID_RE,
    TASKPLUS_TRAILER_PREFIX,
    Param,
    Pipeline,
    Step,
    TaskParseError,
)

# --------------------------------------------------------------------------- #
#  Parsing & classification
# --------------------------------------------------------------------------- #

def classify_step(raw: str) -> Step:
    """Infer a step's type from its leading prefix (the flip-mode grammar):

    ``?…`` → agent · ``/…`` → slash · anything else → shell.
    """
    s = raw.strip()
    if not s:
        raise TaskParseError("empty step")
    if s.startswith("?"):
        return Step(kind=KIND_AGENT, body=s[1:].strip(), raw=s)
    if s.startswith("/"):
        return Step(kind=KIND_SLASH, body=s, raw=s)
    return Step(kind=KIND_SHELL, body=s, raw=s)


def parse_inline(inline: str, *, name: str = "inline") -> Pipeline:
    """Parse a one-line ``a |> b |> c`` pipe into a :class:`Pipeline`."""
    text = (inline or "").strip()
    if not text:
        raise TaskParseError("no steps — usage: /tasks run 'cmd |> ?prompt |> /slash'")
    steps: list[Step] = []
    for chunk in text.split(PIPE_SEP):
        if chunk.strip() == "":
            raise TaskParseError("empty step in pipeline (check your `|>` separators)")
        steps.append(classify_step(chunk))
    return Pipeline(name=name, steps=steps)


def pipeline_has_branching(pipeline: Pipeline) -> bool:
    """True when a saved pipeline carries Task+ gates, verdict edges, or splits."""
    return bool(pipeline.edges) or any(
        s.on_success or s.on_failure or s.is_split() or s.kind in (KIND_OWNER, KIND_WAIT)
        for s in pipeline.steps
    )


def split_taskplus_trailer(text: str) -> tuple[str, Optional[dict[str, Any]]]:
    """Split human carry from the last-line ``TASK+ {json}`` trailer (if any)."""
    lines = (text or "").rstrip().splitlines()
    if not lines:
        return text or "", None
    last = lines[-1].strip()
    if not last.startswith(TASKPLUS_TRAILER_PREFIX):
        return text, None
    payload = last[len(TASKPLUS_TRAILER_PREFIX):].strip()
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return text, None
    if not isinstance(data, dict):
        return text, None
    human = "\n".join(lines[:-1])
    return human, data


def edges_by_from(pipeline: Pipeline) -> dict[str, dict[str, str]]:
    """``from_id -> {branch label -> to_id}`` for agent verdict routing."""
    out: dict[str, dict[str, str]] = {}
    for edge in pipeline.edges:
        out.setdefault(edge.from_id, {})[edge.branch] = edge.to_id
    return out


def _normalize_step_id(raw: str, *, index: int, where: str) -> str:
    sid = (raw or str(index)).strip()
    if not STEP_ID_RE.match(sid):
        raise TaskParseError(
            f"{where}: step id {sid!r} must match [a-z0-9-] (or omit for index default)"
        )
    return sid


def step_index_maps(pipeline: Pipeline) -> tuple[dict[str, int], list[str]]:
    """Build ``id -> 0-based index`` and the resolved id list (1-based default)."""
    id_to_index: dict[str, int] = {}
    ids: list[str] = []
    for i, step in enumerate(pipeline.steps):
        sid = _normalize_step_id(step.id, index=i + 1, where=f"step {i + 1}")
        if sid in id_to_index:
            raise TaskParseError(f"duplicate step id {sid!r}")
        id_to_index[sid] = i
        ids.append(sid)
    for i, step in enumerate(pipeline.steps, 1):
        for label, target in (("on_success", step.on_success), ("on_failure", step.on_failure)):
            if target and target not in id_to_index:
                raise TaskParseError(f"step {i}: {label} targets unknown id {target!r}")
    seen_branches: dict[str, set[str]] = {}
    # a card param's line reads its cards from the pipeline's own params (G1
    # review M2: after a load the ContextVar is empty, so a rendered plan or a
    # dry run read a paid /play {{c}} line as free and refused its no edge)
    choices = {**LOAD_CARD_CHOICES.get(), **card_choices(pipeline.params)}
    for j, edge in enumerate(pipeline.edges, 1):
        if edge.from_id not in id_to_index:
            raise TaskParseError(f"edge {j}: from {edge.from_id!r} is not a step id")
        if edge.to_id not in id_to_index:
            raise TaskParseError(f"edge {j}: to {edge.to_id!r} is not a step id")
        if not edge.branch:
            raise TaskParseError(f"edge {j}: when.branch is required")
        taken = seen_branches.setdefault(edge.from_id, set())
        if edge.branch in taken:
            raise TaskParseError(
                f"edge {j}: duplicate branch {edge.branch!r} from {edge.from_id!r}"
            )
        taken.add(edge.branch)
        frm = pipeline.steps[id_to_index[edge.from_id]]
        if frm.kind == KIND_SLASH and not frm.route and _plan_play(frm.body, choices):
            # grok-film G3: a durable /play of a plan action takes the owner's no
            if edge.branch != "no":
                raise TaskParseError(
                    f"edge {j}: a paid /play line's branch is no (the owner's no; a yes plays it), "
                    f"not {edge.branch!r}"
                )
            continue
        if (frm.is_split() or frm.kind in (KIND_SHELL, KIND_EACH)
                or (frm.kind == KIND_SLASH and not frm.route)):
            # J5 review (H1): only a step that names a branch may have edges —
            # an agent or a seat (a TASK+ trailer), a jev route, an owner step,
            # a wait step. A shell step branches with on_success / on_failure.
            raise TaskParseError(
                f"edge {j}: {edge.from_id} names no branch "
                f"({'a split' if frm.is_split() else 'a ' + frm.kind + ' step'}; "
                "a shell step branches with on_success / on_failure)"
            )
        if frm.kind == KIND_OWNER and edge.branch not in ("yes", "no"):
            raise TaskParseError(
                f"edge {j}: an owner step's branch is yes or no, not {edge.branch!r}"
            )
        if frm.kind == KIND_WAIT and edge.branch not in (frm.wait.get("until") or []):
            raise TaskParseError(
                f"edge {j}: {edge.branch!r} is not one of {edge.from_id}'s until words "
                f"({', '.join(frm.wait.get('until') or [])})"
            )
    _check_loops(pipeline, id_to_index)
    _check_output_refs(pipeline, id_to_index)
    _check_each_blocks(pipeline, ids)
    # T+P5 typed-verdict (jev) route validation: a routing step must have
    # outgoing edges, and a thresholded route's above/below must name real
    # branches from this step. A `choice` route's keys are dynamic (Jev picks
    # one at run time) so they can't be checked statically — the runtime
    # fail-closed (unmatched branch = routing failure) is their guard.
    for i, step in enumerate(pipeline.steps, 1):
        if not step.has_route():
            continue
        sid = ids[i - 1]
        outs = seen_branches.get(sid, set())
        if not outs:
            raise TaskParseError(
                f"step {i}: a route step needs at least one [[edge]] out of it"
            )
        for side in ("above", "below"):
            target = step.route.get(side)
            if target and target not in outs:
                raise TaskParseError(
                    f"step {i}: route.{side} branch {target!r} has no matching "
                    f"[[edge]] from {sid!r} (edges: {sorted(outs)})"
                )
    # T+P3 split/join validation.
    param_names = {p.name for p in pipeline.params}
    global_branches: set[str] = set()
    all_joins: set[str] = set()
    for i, step in enumerate(pipeline.steps, 1):
        if not step.is_split():
            continue
        if step.policy not in JOIN_POLICIES:
            raise TaskParseError(
                f"step {i}: split policy {step.policy!r} must be one of {sorted(JOIN_POLICIES)}"
            )
        if not step.join:
            raise TaskParseError(f"step {i}: a split step needs a join target")
        if step.join not in id_to_index:
            raise TaskParseError(f"step {i}: join targets unknown id {step.join!r}")
        sid = ids[i - 1]
        if step.join == sid:
            raise TaskParseError(f"step {i}: join {step.join!r} cannot be the split step itself")
        all_joins.add(step.join)
        seen: set[str] = set()
        for bid in step.split:
            if bid not in id_to_index:
                raise TaskParseError(f"step {i}: split branch {bid!r} is not a step id")
            if bid in seen:
                raise TaskParseError(f"step {i}: duplicate split branch {bid!r}")
            seen.add(bid)
            if bid in (sid, step.join):
                raise TaskParseError(
                    f"step {i}: split branch {bid!r} cannot be the split step or its join"
                )
            if bid in global_branches:
                raise TaskParseError(f"step {i}: split branch {bid!r} is used by more than one split")
            if bid == "prev" or bid in param_names:
                raise TaskParseError(
                    f"step {i}: split branch {bid!r} collides with the carry/param name "
                    f"— 'prev' and declared params are reserved binding names"
                )
            global_branches.add(bid)
            branch = pipeline.steps[id_to_index[bid]]
            if branch.kind != KIND_SHELL:
                raise TaskParseError(
                    f"step {i}: split branch {bid!r} must be a shell step "
                    "(agent/slash fan-out is not supported yet)"
                )
            if branch.is_split():
                raise TaskParseError(
                    f"step {i}: split branch {bid!r} cannot itself be a split (no nesting)"
                )
            if branch.on_success or branch.on_failure:
                raise TaskParseError(
                    f"step {i}: split branch {bid!r} may not declare on_success/on_failure "
                    "(a branch runs inside its split, not in linear flow)"
                )
    # A branch id may be reached ONLY by its split — never by a join / on_success /
    # on_failure / edge, or ``_skip_branches`` would swallow that deliberate jump and
    # silently land on the wrong step.
    routing_targets: set[str] = set(all_joins)
    for step in pipeline.steps:
        if step.on_success:
            routing_targets.add(step.on_success)
        if step.on_failure:
            routing_targets.add(step.on_failure)
    for edge in pipeline.edges:
        routing_targets.add(edge.to_id)
    clash = global_branches & routing_targets
    if clash:
        raise TaskParseError(
            f"split branch(es) {sorted(clash)} are also a routing target "
            "(join/on_success/on_failure/edge) — a split branch may be reached only by its split"
        )
    return id_to_index, ids


def _plan_play(line: str, choices: "Optional[dict[str, list[str]]]" = None) -> bool:
    """Whether a slash line is a ``/play`` of a plan action (the owner's line).
    A card param's line (``/play {{engine}} start …``) is one when its cards
    are — every value of the param's enum is read (*choices*, the pipeline's
    :func:`card_choices`; while a task loads, :data:`LOAD_CARD_CHOICES` too;
    they must agree: :func:`card_variants_checked`)."""
    if not str(line or "").lstrip().startswith("/play "):
        return False
    from xlii.instrument_run import owner_line_steps

    variants, _why = card_variants(line, {**LOAD_CARD_CHOICES.get(), **(choices or {})})
    return any(bool(owner_line_steps(v)) for v in (variants or [line]))


# --------------------------------------------------------------------------- #
#  Card params (google-ecosphere G1: the film's engine)
# --------------------------------------------------------------------------- #
#
# A ``/play`` line names its card written out, so the task is checked against
# the card when it loads and a value never changes which card plays. One form
# is let through: the card is exactly ``{{<param>}}`` and that param declares
# an ``enum`` — a closed list of cards, each checked at load as if written out
# (and, for a slash step, all agreeing on whether the line is the owner's).
# When a run is made (``store.new_run``) the bound value — one of the enum,
# else refused — is written into the step's line, so a posted job holds only
# written-out cards and every later check reads it as before.

CARD_PARAM = re.compile(r"^(\s*/play\s+)\{\{([a-z][a-z0-9_-]*)\}\}(?=\s|$)")

# The card params of the task being loaded: {param: [cards]} (store._read_pipeline_toml).
LOAD_CARD_CHOICES: "contextvars.ContextVar[dict[str, list[str]]]" = contextvars.ContextVar(
    "xlii_task_card_choices", default={})


def card_param(line: str) -> str:
    """The param a ``/play {{param}} …`` line names as its card, '' for any other line."""
    m = CARD_PARAM.match(str(line or ""))
    return m.group(2) if m else ""


def card_choices(params: "list[Param]") -> dict[str, list[str]]:
    """``{param: enum}`` for every declared param with an enum — the params a
    ``/play`` line may name as its card."""
    return {p.name: list(p.enum) for p in (params or []) if getattr(p, "enum", None)}


def card_variants(line: str, choices: "dict[str, list[str]]") -> tuple[list[str], str]:
    """*line* once per card its card param may name — ``([line], '')`` when
    the card is written out; ``([], why)`` when it names a param with no enum."""
    m = CARD_PARAM.match(str(line or ""))
    if not m:
        return [line], ""
    name = m.group(2)
    values = (choices or {}).get(name) or []
    if not values:
        return [], (f"the card {{{{{name}}}}} names a param with no enum — a /play line's card is written out, "
                    "or a param whose enum lists the cards it may be")
    from xlii.plugin import is_valid_id

    bad = [v for v in values if not is_valid_id(v)]
    if bad:
        # one value is one card id (G1 review L2: an enum value with spaces
        # wrote a whole /play line in behind a bare "/play {{c}}")
        return [], (f"the card {{{{{name}}}}}: {bad[0][:60]!r} in its enum is not a card id "
                    "(lowercase letters, digits and -)")
    return [line[:m.start(2) - 2] + v + line[m.end(2) + 2:] for v in values], ""


def fill_card_refusal(template: str, resolved: str, choices: "dict[str, list[str]]") -> tuple[str, str]:
    """For a card param's line filled at run time (the engine's ``{{c}}``
    substitution, outside a posted job): ``(the template with the filled card
    written in, '')`` when the filled card is one of the param's enum, else
    ``('', why)``. Any other line: ``(template, '')``."""
    name = card_param(template)
    if not name:
        return template, ""
    words = str(resolved or "").split()
    card = words[1] if len(words) > 1 and words[0] == "/play" else ""
    values = (choices or {}).get(name) or []
    if card not in values:
        return "", (f"the card {{{{{name}}}}} was filled as {card[:60]!r}, not one of its enum "
                    f"({', '.join(values) or 'none declared'})")
    m = CARD_PARAM.match(template)
    return template[:m.start(2) - 2] + card + template[m.end(2) + 2:], ""


def card_variants_checked(line: str, check: Any, *, plan_agrees: bool) -> str:
    """'' when every card *line* may name passes *check* (a refusal function
    of one written-out line) — and, with *plan_agrees*, all of them agree on
    whether it is the owner's line — else why, naming the card."""
    variants, why = card_variants(line, LOAD_CARD_CHOICES.get())
    if why:
        return why
    for v in variants:
        bad = check(v)
        if bad:
            return bad if len(variants) == 1 else f"{bad} (as {v.split()[1]})"
    if plan_agrees and len(variants) > 1:
        from xlii.instrument_run import owner_line_steps

        if len({bool(owner_line_steps(v)) for v in variants}) > 1:
            return (f"the cards {{{{{card_param(line)}}}}} may name disagree on whether this line is the "
                    "owner's (a plan action on one, not on another)")
    return ""


def specialize_card_line(line: str, args: "dict[str, str]", choices: "dict[str, list[str]]") -> str:
    """*line* with its card param's bound value written in as the card (one of
    the param's enum, else :class:`TaskParseError`); any other line unchanged."""
    name = card_param(line)
    if not name:
        return line
    value = str((args or {}).get(name) or "")
    if value not in (choices or {}).get(name, []):
        raise TaskParseError(f"param '{name}' names the card a /play line plays: one of "
                             f"{', '.join((choices or {}).get(name, [])) or '(none declared)'}, got {value!r}")
    m = CARD_PARAM.match(line)
    return line[:m.start(2) - 2] + value + line[m.end(2) + 2:]


def specialize_card_steps(steps: "list[dict]", args: "dict[str, str]",
                          choices: "dict[str, list[str]]") -> "list[dict]":
    """A run's step dicts with every card param written in (a slash body, a
    wait step's poll, an each block's body) — :func:`specialize_card_line`."""
    if not choices:
        return steps
    out = []
    for st in steps:
        st = dict(st)
        if isinstance(st.get("body"), str):
            st["body"] = specialize_card_line(st["body"], args, choices)
        if isinstance(st.get("raw"), str):
            st["raw"] = specialize_card_line(st["raw"], args, choices)
        wait = st.get("wait")
        if isinstance(wait, dict) and isinstance(wait.get("poll"), str):
            st["wait"] = {**wait, "poll": specialize_card_line(wait["poll"], args, choices)}
        if isinstance(st.get("each_steps"), list) and st["each_steps"]:
            st["each_steps"] = specialize_card_steps(st["each_steps"], args, choices)
        out.append(st)
    return out


def _check_loops(pipeline: Pipeline, id_to_index: dict[str, int]) -> None:
    """Durable jobs J5: an edge with ``max`` is a bounded loop — back to this
    step or an earlier one, taken at most ``max`` (1…LOOP_MAX) times. The steps
    it spans run again on every pass, so none of them may be ``once``."""
    for j, edge in enumerate(pipeline.edges, 1):
        if not edge.max:
            continue
        if isinstance(edge.max, bool) or not isinstance(edge.max, int) or not 1 <= edge.max <= LOOP_MAX:
            raise TaskParseError(f"edge {j}: max must be 1 to {LOOP_MAX} (got {edge.max!r})")
        lo, hi = id_to_index[edge.to_id], id_to_index[edge.from_id]
        if lo > hi:
            raise TaskParseError(
                f"edge {j}: max is for an edge back to an earlier step; "
                f"{edge.from_id} → {edge.to_id} goes forward"
            )
        for k in range(lo, hi + 1):
            if pipeline.steps[k].once:
                sid = pipeline.steps[k].id or str(k + 1)
                raise TaskParseError(
                    f"step {k + 1}: once is not valid inside a loop "
                    f"({edge.from_id} → {edge.to_id} runs {sid} again)"
                )


_OUTPUT_REF = re.compile(r"\{\{steps\.([A-Za-z0-9_-]+)\.output(?::raw)?\}\}")
_PREV_ITEM_REF = re.compile(r"\{\{each\.prev\.([A-Za-z0-9_-]+)\.output(?::raw)?\}\}")


def _check_output_refs(pipeline: Pipeline, id_to_index: dict[str, int]) -> None:
    """J5 review (L3): ``{{steps.<id>.output}}`` must name a step of this task
    (inside an each body: of the body or a level around it). J5b:
    ``{{each.prev.<id>.output}}`` names a step of the each body it is in."""
    outer = set(pipeline.outer_ids or [])
    for i, step in enumerate(pipeline.steps, 1):
        texts = [step.body or "", *(str(v) for v in (step.owner or {}).values())]
        if step.kind == KIND_EACH:
            texts.append(str((step.each or {}).get("over") or ""))
            texts.append(str((step.each or {}).get("sha") or ""))
        for text in texts:
            for m in _OUTPUT_REF.finditer(text):
                if m.group(1) not in id_to_index and m.group(1) not in outer:
                    raise TaskParseError(
                        f"step {i}: {{{{steps.{m.group(1)}.output}}}} names no step of this task"
                    )
            for m in _PREV_ITEM_REF.finditer(text):
                if not pipeline.each_depth:
                    raise TaskParseError(
                        f"step {i}: {{{{each.prev.{m.group(1)}.output}}}} is only inside an each block"
                    )
                if m.group(1) not in id_to_index:
                    raise TaskParseError(
                        f"step {i}: {{{{each.prev.{m.group(1)}.output}}}} names no step of this each block"
                    )


# --------------------------------------------------------------------------- #
#  J5b — the each block: its body, checked like a task of its own
# --------------------------------------------------------------------------- #

EACH_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
EACH_FIELD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Names an item may not take: the carry, the step outputs, the previous item, a split arm.
EACH_RESERVED_NAMES = frozenset({"prev", "steps", "each", "arm"})
_ONE_TOKEN = re.compile(r"^\{\{([A-Za-z0-9_.-]+)(:raw)?\}\}$")
_PATH_PARAM = re.compile(r"\{\{([a-z][a-z0-9_-]*)\}\}")


def body_pipeline(parent: Pipeline, step: Step, parent_ids: "list[str]") -> Pipeline:
    """An each block's body as a pipeline of its own: the parent's params, the
    ids of every level around it (``{{steps.<id>.output}}`` may read them),
    one level deeper."""
    return Pipeline(
        name=f"{parent.name}:{step.id}",
        steps=list(step.each_steps),
        edges=list(step.each_edges),
        params=list(parent.params),
        outer_ids=[*parent.outer_ids, *parent_ids],
        each_depth=parent.each_depth + 1,
        each_names=[*parent.each_names, str((step.each or {}).get("as") or "")],
    )


def walk_steps(steps: "list[Step]", prefix: str = "", *, by_id: bool = False) -> "list[tuple[str, Step]]":
    """Every step with a label, an each block's body included: by number,
    ``3`` and ``2.3`` (the plan's numbering), or ``by_id``, ``scenes`` and
    ``scenes/render``."""
    out: list[tuple[str, Step]] = []
    for i, step in enumerate(steps, 1):
        label = f"{prefix}{(step.id or i) if by_id else i}"
        out.append((label, step))
        if step.kind == KIND_EACH:
            out.extend(walk_steps(step.each_steps, f"{label}{'/' if by_id else '.'}", by_id=by_id))
    return out


def each_source_refusal(over: str, *, params: "set[str]", names: "list[str]", depth: int) -> str:
    """Why ``over`` cannot be an each block's list ("" when it can). Either one
    ``{{name}}`` — ``{{steps.<id>.output}}``, ``{{prev}}``, a param, or an
    enclosing item (``{{scene}}`` / ``{{scene.<field>}}``) — holding a JSON
    list, or a relative path under the task's folder to a JSON file (only
    ``{{param}}`` may fill it)."""
    text = str(over or "").strip()
    if not text:
        return "over is the list: one {{name}} holding JSON, or a path to a .json file"
    m = _ONE_TOKEN.match(text)
    if m:
        if m.group(2):
            return f"over {text!r}: the list is read as JSON (no :raw)"
        name = m.group(1)
        root = name.split(".", 1)[0]
        if name == "prev" or name in params:
            return ""
        if name.startswith("steps.") and name.endswith(".output"):
            return ""   # _check_output_refs names a missing step
        if name.startswith("each.prev.") and name.endswith(".output"):
            return "" if depth else f"over {text!r}: each.prev is only inside an each block"
        if root in names and root:
            return ""
        return f"over {text!r} names no output, param or enclosing item"
    return path_refusal(text, params=params)


def path_refusal(path: str, *, params: "Optional[set[str]]" = None) -> str:
    """Why *path* is not a relative path inside the task's folder ("")."""
    text = str(path or "")
    if "\x00" in text or any(ord(c) < 32 for c in text):
        return "over: the path has a control character"
    for m in _PATH_PARAM.finditer(text):
        if params is not None and m.group(1) not in params:
            return f"over: {{{{{m.group(1)}}}}} in the path names no declared param"
    bare = _PATH_PARAM.sub("x", text) if params is not None else text
    if "{{" in bare or "}}" in bare:
        return "over: only a {{param}} may fill a path"
    if bare.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:", bare):
        return f"over {text!r}: the path is relative to the task's folder"
    if any(part == ".." for part in re.split(r"[/\\]", bare)):
        return f"over {text!r}: no .. in the path (it stays inside the task's folder)"
    return ""


def _check_each_blocks(pipeline: Pipeline, ids: "list[str]") -> None:
    """J5b: each block's shape, and its body checked like a task: unique ids
    (none shared with a level around it), its edges, its loops, its refs."""
    params = {p.name for p in pipeline.params}
    every_id = set(ids) | set(pipeline.outer_ids or [])
    for i, step in enumerate(pipeline.steps, 1):
        if step.kind != KIND_EACH:
            continue
        sid = ids[i - 1]
        spec = step.each or {}
        depth = pipeline.each_depth + 1
        if depth > EACH_MAX_DEPTH:
            raise TaskParseError(
                f"step {i}: each blocks nest at most {EACH_MAX_DEPTH} deep ({sid} is {depth} deep)"
            )
        name = str(spec.get("as") or "")
        if not EACH_NAME_RE.match(name):
            raise TaskParseError(f"step {i}: each.as {name!r} must match [a-z][a-z0-9_]* (max 32)")
        if name in EACH_RESERVED_NAMES or name in params or name in (pipeline.each_names or []):
            raise TaskParseError(
                f"step {i}: each.as {name!r} is taken (prev, steps, each, arm, a param, "
                "or an each block around it)"
            )
        why = each_source_refusal(str(spec.get("over") or ""), params=params,
                                  names=list(pipeline.each_names or []), depth=pipeline.each_depth)
        if why:
            raise TaskParseError(f"step {i}: {why}")
        fld = str(spec.get("field") or "")
        if fld and not EACH_FIELD_RE.match(fld):
            raise TaskParseError(f"step {i}: each.field {fld!r} is one key of the JSON object")
        if not step.each_steps:
            raise TaskParseError(f"step {i}: an each block needs [[step.steps]] (its body)")
        body = body_pipeline(pipeline, step, ids)
        try:
            b_index, b_ids = step_index_maps(body)
        except TaskParseError as e:
            raise TaskParseError(f"step {i}: each {sid!r}, body {e}") from None
        # a bare number is a step's default id (its place): only named ids clash
        clash = sorted(x for x in set(b_ids) & every_id if not x.isdigit())
        if clash:
            raise TaskParseError(
                f"step {i}: each {sid!r}, body step id {clash[0]!r} is also a step id outside it "
                "(named ids are unique across the task)"
            )
        pin = str(spec.get("sha") or "")
        if pin and not _ONE_TOKEN.match(pin):
            raise TaskParseError(f"step {i}: each.sha is one {{{{name}}}} holding the list's sha256 "
                                 "(a step that checked the list answers it)")
        collect = str(spec.get("collect") or "")
        if collect and collect not in b_index:
            raise TaskParseError(f"step {i}: each.collect {collect!r} is not a step of its body")
        for j, edge in enumerate(body.edges, 1):
            if b_index[edge.to_id] <= b_index[edge.from_id] and not edge.max:
                raise TaskParseError(
                    f"step {i}: each {sid!r}, body edge {j}: {edge.from_id} → {edge.to_id} goes back to an "
                    f"earlier step; a loop needs max = <times> (at most {LOOP_MAX})"
                )


def loop_edges(pipeline: Pipeline) -> list:
    """The pipeline's loop edges (``max`` set), in file order."""
    return [e for e in pipeline.edges if e.max]


def edge_max(edge: Any, args: "Optional[dict[str, str]]") -> int:
    """A loop edge's ``max`` for this run: the bound value of its
    ``{{param}}`` when the task was given one (1 to LOOP_MAX, else refused by
    name), else the number written (or the param's default)."""
    name = getattr(edge, "max_param", "") or ""
    raw = str((args or {}).get(name, "") or "").strip() if name else ""
    if not raw:
        return int(edge.max)
    if not re.fullmatch(r"\d{1,2}", raw) or not 1 <= int(raw) <= LOOP_MAX:
        raise TaskParseError(f"{name} is a loop's max: a whole number 1 to {LOOP_MAX} (got {raw!r})")
    return int(raw)


def loop_max_refusals(pipeline: Pipeline, args: "Optional[dict[str, str]]") -> list[str]:
    """Every loop ``max = "{{param}}"`` whose bound value is not 1 to LOOP_MAX
    (an each block's body too), by name."""
    out: list[str] = []

    def _walk(steps: list, edges: list) -> None:
        for e in edges:
            try:
                edge_max(e, args)
            except TaskParseError as err:
                if str(err) not in out:
                    out.append(str(err))
        for st in steps:
            if st.kind == KIND_EACH:
                _walk(st.each_steps, st.each_edges)

    _walk(pipeline.steps, pipeline.edges)
    return out


def loop_key(edge: Any) -> str:
    """How a loop edge's count is keyed on the run: ``from>branch``."""
    return f"{edge.from_id}>{edge.branch}"


def split_branch_ids(pipeline: Pipeline) -> set[str]:
    """Every step id that is a branch of some split — these run only *via* their
    split, never in linear order."""
    out: set[str] = set()
    for step in pipeline.steps:
        out.update(step.split)
    return out


# A step template token: ``{{name}}`` or ``{{name:raw}}``. Names bind to values
# from the substitution environment; they never *compute* (no expressions).
_TOKEN_RE = re.compile(r"\{\{([A-Za-z0-9_.-]+)(:raw)?\}\}")


def references_prev(template: str) -> bool:
    return PREV_TOKEN in template or RAW_TOKEN in template


def references(template: str, name: str) -> bool:
    """True when ``template`` uses ``{{name}}`` or ``{{name:raw}}``."""
    return ("{{" + name + "}}") in template or ("{{" + name + ":raw}}") in template


def substitute(template: str, bindings: dict[str, str], *, kind: str) -> str:
    """Substitute a **bind-only** environment into a step template.

    ``bindings`` maps a name to its value; the carry ``{{prev}}`` is simply entry
    #0 of that environment (see :func:`substitute_prev`). For each name,
    ``{{name:raw}}`` inserts the value verbatim, while ``{{name}}`` is
    **shell-quoted** in a shell step (a single token — blunts argument injection)
    and raw in agent/slash steps (no shell parses those). Unknown tokens are left
    untouched, and it is a single pass, so a value can never be re-scanned into
    another binding's token. Names *bind*; they never compute (no expressions).
    """
    def _repl(m: "re.Match[str]") -> str:
        name, raw = m.group(1), m.group(2)
        if name not in bindings:
            return m.group(0)
        value = str(bindings[name])
        if raw:
            return value
        return shlex.quote(value) if kind == KIND_SHELL else value

    return _TOKEN_RE.sub(_repl, template)


def substitute_prev(template: str, carry: str, *, kind: str) -> str:
    """The carry-only case of :func:`substitute` — ``{{prev}}`` is arg #0."""
    return substitute(template, {"prev": carry}, kind=kind)


def bind_task_args(params: "list[Param]", tokens: "list[str]") -> dict[str, str]:
    """Resolve invocation tokens against declared params → ``{name: value}``.

    ``name=value`` (or ``--name=value``) binds by name; a bare token fills the
    next unbound declared param in declaration order. Fail **closed**
    (``TaskParseError``) on an unknown ``--flag``, an extra positional, a missing
    required param, or an enum violation; declared defaults fill the rest. Runs at
    invocation, before the pipeline starts (missing-required fails now, not mid-run).
    """
    by_name = {p.name: p for p in params}
    order = list(params)
    bound: dict[str, str] = {}
    pos = 0
    for tok in tokens:
        if "=" in tok:
            lhs = tok.split("=", 1)[0]
            bare = lhs.lstrip("-")
            if bare in by_name:
                bound[bare] = tok.split("=", 1)[1]
                continue
            if lhs.startswith("--"):
                raise TaskParseError(f"unknown param {lhs!r}")
            # else: a bare positional whose value happens to contain '='
        while pos < len(order) and order[pos].name in bound:
            pos += 1
        if pos >= len(order):
            raise TaskParseError(
                f"unexpected argument {tok!r} (task takes {len(order)} param(s))"
            )
        bound[order[pos].name] = tok
        pos += 1
    for p in params:
        if p.name not in bound and (p.default or not p.required):
            # A declared OPTIONAL param always binds — its default, even the
            # empty one. An unbound {{name}} would otherwise ride into the
            # step literally (jev-rank: json.loads saw the raw '{{levels}}'
            # token because `and p.default` dropped the '' default).
            bound[p.name] = p.default
        if p.name not in bound and p.required:
            hint = f" — {p.help}" if p.help else ""
            raise TaskParseError(f"missing required param '{p.name}'{hint}")
        if p.name in bound and p.enum and bound[p.name] not in p.enum:
            raise TaskParseError(
                f"param '{p.name}' must be one of {', '.join(p.enum)} (got {bound[p.name]!r})"
            )
    return bound


# --------------------------------------------------------------------------- #
#  A posted task's values, checked before anything runs (2026-10-18)
# --------------------------------------------------------------------------- #
#
# The film's first live run was posted with ``track=<silent.wav>`` — a
# placeholder copied from a run line, angle brackets and all. The job was
# posted and claimed, and step 1 found no such file. A value is checked when
# the task is posted, by name, with the param's own help; no job is written.

_ANGLED = re.compile(r"<[^<>\s]{1,80}>")          # <silent.wav>, <path>, <name>
_DOTS = re.compile(r"[.…\s]+")                    # "…", "...", ". . ."
_NUMBER_VALUE = re.compile(r"\d+(\.\d+)?")


def looks_like_placeholder(value: str, kind: str = "") -> bool:
    """Whether *value* is a placeholder, not a value: wrapped in ``<…>``, only
    dots or an ellipsis, or holding ``<…>`` / ``<...>``. For a file or a number
    any ``<word>`` or ``…`` / ``...`` in it counts (a text value — a brief —
    may say "and then..." in its own words)."""
    v = str(value or "").strip()
    if not v:
        return False
    if (v.startswith("<") and v.endswith(">")) or _DOTS.fullmatch(v) or "<…>" in v or "<...>" in v:
        return True
    if kind in ("file", "folder", "number"):
        return bool(_ANGLED.search(v)) or "…" in v or "..." in v
    return False


def _help_of(p: Any) -> str:
    text = " ".join(str(getattr(p, "help", "") or "").split())
    return f"{p.name}: {text}" if text else p.name


def _resolve_file(value: str, base: Optional[str]) -> str:
    """A file param's value as the step reads it: ``~`` expanded, a relative
    path joined to the desk the job runs in (the /play door does the same)."""
    v = os.path.expanduser(value.strip())
    if not os.path.isabs(v) and base:
        v = os.path.join(str(base), v)
    return os.path.normpath(v)


def _new_name_refusals(pipeline: "Pipeline", p: Any, value: str, base: Optional[str]) -> list[str]:
    """A ``kind = "new-name"`` value: a name (FOLDER_NAME_RE, not ``.`` or
    ``..``), and free under each of the param's ``under`` folders on the desk.
    Only looks: nothing is made, moved or removed."""
    from .model import FOLDER_NAME_RE

    name = value.strip()
    if name in (".", "..") or not FOLDER_NAME_RE.fullmatch(name):
        return [f"refused: {p.name}={value} is not a name — letters, digits, . _ - ({_help_of(p)})"]
    root = os.path.expanduser(str(base)) if base else os.getcwd()
    for folder in getattr(p, "under", None) or []:
        rel = f"{folder.rstrip('/')}/{name}"
        if os.path.lexists(os.path.join(root, rel)):
            what = getattr(pipeline, "name", "") or "task"
            return [f"refused: {p.name}={name} is taken — a {what} by that name exists ({rel}/); "
                    "pick another name"]
    return []


def post_refusals(pipeline: "Pipeline", bound: "dict[str, str]", *,
                  base: Optional[str] = None) -> "tuple[list[str], dict[str, str]]":
    """Why *bound* (from :func:`bind_task_args`) may not be posted, and the
    values as they will run. Every refusal names the param and carries its
    help. Checked:

    - a placeholder (:func:`looks_like_placeholder`) for any param;
    - ``kind = "file"``: a readable regular file, read from *base* (the desk)
      when relative, ``~`` expanded — the value runs as that full path;
    - ``kind = "folder"``: a readable folder, resolved like a file
      (productions P1: the film's canon pictures);
    - ``kind = "number"``: a number above zero;
    - ``kind = "new-name"``: letters, digits, ``.`` ``_`` ``-``, and no
      ``<under>/<name>`` already on the desk for any folder of its ``under``
      list (a card refuses to write over a file a job of that name left);
    - ``one_of`` groups: exactly one param of each given a value.

    A value left empty (an optional param not given) is not checked here."""
    out = dict(bound or {})
    refused: list[str] = []
    for p in getattr(pipeline, "params", None) or []:
        raw = out.get(p.name)
        if raw is None or not str(raw).strip():
            continue
        value = str(raw)
        kind = getattr(p, "kind", "") or ""
        if kind == "file":
            path = _resolve_file(value, base)
            if os.path.isfile(path) and os.access(path, os.R_OK):
                out[p.name] = path
                continue
            if looks_like_placeholder(value, kind):
                refused.append(f"refused: {p.name}={value} looks like a placeholder — give the real value "
                               f"({_help_of(p)})")
            elif os.path.isdir(path):
                refused.append(f"refused: {p.name}={value} is a folder, not a file ({path}) — {_help_of(p)}")
            elif os.path.exists(path):
                refused.append(f"refused: {p.name}={value} is not a file this box can read ({path}) — "
                               f"{_help_of(p)}")
            else:
                refused.append(f"refused: {p.name}={value} is not a file on this box ({path}) — {_help_of(p)}")
            continue
        if kind == "folder":
            path = _resolve_file(value, base)
            if os.path.isdir(path) and os.access(path, os.R_OK | os.X_OK):
                out[p.name] = path
                continue
            if looks_like_placeholder(value, kind):
                refused.append(f"refused: {p.name}={value} looks like a placeholder — give the real value "
                               f"({_help_of(p)})")
            elif os.path.isfile(path):
                refused.append(f"refused: {p.name}={value} is a file, not a folder ({path}) — {_help_of(p)}")
            else:
                refused.append(f"refused: {p.name}={value} is not a folder this box can read ({path}) — "
                               f"{_help_of(p)}")
            continue
        if looks_like_placeholder(value, kind):
            refused.append(f"refused: {p.name}={value} looks like a placeholder — give the real value "
                           f"({_help_of(p)})")
            continue
        if kind == "number" and (not _NUMBER_VALUE.fullmatch(value.strip()) or float(value) <= 0):
            refused.append(f"refused: {p.name}={value} is not a number above zero — {_help_of(p)}")
        if kind == "new-name":
            refused.extend(_new_name_refusals(pipeline, p, value, base))
    by_name = {p.name: p for p in (getattr(pipeline, "params", None) or [])}
    for group in getattr(pipeline, "one_of", None) or []:
        given = [n for n in group if str(out.get(n) or "").strip()]
        if len(given) == 1:
            continue
        helps = "; ".join(_help_of(by_name[n]) for n in group if n in by_name)
        names = [f"{n}=" for n in group]
        if given:
            refused.append(f"refused: {' and '.join(f'{n}=' for n in given)} are one or the other — "
                           f"give one of them ({helps})")
        else:
            refused.append(f"refused: give {' or '.join(names)} — one of them ({helps})")
    return refused, out


def truncate_for_inject(carry: str, max_chars: Optional[int]) -> str:
    """Head+tail trim of an over-budget carry before it is injected downstream.

    The full carry is still persisted/returned; only the injected copy shrinks.
    """
    if not max_chars or max_chars <= 0 or len(carry) <= max_chars:
        return carry
    # Avoid degenerate output for tiny budgets (for example max_chars == 1).
    # In that case, a simple hard cut is clearer than head/tail+elision markup.
    if max_chars < 3:
        return carry[:max_chars]
    head = max_chars // 2
    tail = max_chars - head
    if head + tail >= len(carry):
        return carry
    elided = len(carry) - head - tail
    return f"{carry[:head]}\n…[{elided} chars elided]…\n{carry[-tail:]}"


