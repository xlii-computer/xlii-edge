"""Task pipeline persistence: saved TOML pipes and run-state JSON."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic

from .model import (
    EACH_MAX_DEPTH,
    FOLDER_NAME_RE,
    KIND_AGENT,
    KIND_EACH,
    KIND_OWNER,
    KIND_SEAT,
    KIND_SHELL,
    KIND_SLASH,
    KIND_WAIT,
    PARAM_KINDS,
    PARAM_NAME_RE,
    RESERVED_PARAM_NAMES,
    RUNS_DIRNAME,
    STEP_ID_RE,
    TASK_CLASS_RE,
    LOOP_MAX,
    TASKS_DIRNAME,
    Edge,
    Param,
    Pipeline,
    Step,
    TaskError,
    TaskNotFound,
    TaskParseError,
    TaskRun,
    _TASKS_DEFAULTS,
)
from .parse import step_index_maps

# --------------------------------------------------------------------------- #
#  Persistence — saved pipelines (.xlii/tasks/*.toml)
# --------------------------------------------------------------------------- #

def tasks_dir(xli_dir: Path | str) -> Path:
    return Path(xli_dir) / TASKS_DIRNAME


def stock_tasks_dir() -> Path:
    """Bundled read-only showcase pipelines (Track E0)."""
    return Path(__file__).resolve().parent.parent / "stock_tasks"


def runs_dir(xli_dir: Path | str) -> Path:
    return tasks_dir(xli_dir) / RUNS_DIRNAME


def pipeline_path(xli_dir: Path | str, name: str) -> Path:
    return tasks_dir(xli_dir) / f"{name}.toml"


def list_pipelines(xli_dir: Path | str) -> list[str]:
    return [name for name, _origin in list_pipeline_entries(xli_dir)]


def list_pipeline_entries(xli_dir: Path | str) -> list[tuple[str, str]]:
    """Sorted ``(name, origin)`` pairs — ``origin`` is ``project`` or ``stock``."""
    project: set[str] = set()
    d = tasks_dir(xli_dir)
    if d.exists():
        project = {p.stem for p in d.glob("*.toml")}
    stock: set[str] = set()
    sdir = stock_tasks_dir()
    if sdir.is_dir():
        stock = {p.stem for p in sdir.glob("*.toml")}
    out: list[tuple[str, str]] = []
    for name in sorted(project):
        out.append((name, "project"))
    for name in sorted(stock - project):
        out.append((name, "stock"))
    return out


def pipeline_origin(xli_dir: Path | str, name: str) -> str:
    if pipeline_path(xli_dir, name).exists():
        return "project"
    if (stock_tasks_dir() / f"{name}.toml").is_file():
        return "stock"
    raise TaskNotFound(f"no saved pipeline named {name!r}")


def _read_pipeline_toml(path: Path, name: str) -> Pipeline:
    """Parse one on-disk pipeline TOML (project or stock)."""
    import tomllib

    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise TaskParseError(f"{name}.toml is not valid TOML: {e}") from e

    raw_steps = data.get("step")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise TaskParseError(f"{name}.toml has no [[step]] blocks")

    # A /play line's card may be a param with an enum of cards (google-ecosphere
    # G1, the film's engine): each card is checked as if written out
    # (parse.card_variants_checked) while the steps are read.
    from .parse import LOAD_CARD_CHOICES

    raw_params = data.get("params")
    choices = {str(k): [str(x) for x in v["enum"]] for k, v in (raw_params or {}).items()
               if isinstance(v, dict) and isinstance(v.get("enum"), list) and v["enum"]} \
        if isinstance(raw_params, dict) else {}
    token = LOAD_CARD_CHOICES.set(choices)
    try:
        return _read_pipeline_body(data, raw_steps, name)
    finally:
        LOAD_CARD_CHOICES.reset(token)


def _read_pipeline_body(data: dict, raw_steps: list, name: str) -> Pipeline:
    steps = _read_steps(raw_steps, f"{name}.toml step", depth=0)
    edges = _read_edges(data.get("edge"), f"{name}.toml edge", f"{name}.toml edge")

    params: list[Param] = []
    raw_params = data.get("params")
    if raw_params is not None:
        if not isinstance(raw_params, dict):
            raise TaskParseError(f"{name}.toml [params] must be a table of param specs")
        for pname, spec in raw_params.items():
            if not PARAM_NAME_RE.match(pname):
                raise TaskParseError(
                    f"{name}.toml param {pname!r}: name must match [a-z][a-z0-9_-]*"
                )
            if pname in RESERVED_PARAM_NAMES:
                raise TaskParseError(f"{name}.toml param {pname!r} is reserved")
            if not isinstance(spec, dict):
                raise TaskParseError(f"{name}.toml [params.{pname}] must be a table")
            enum = spec.get("enum", [])
            if enum and not isinstance(enum, list):
                raise TaskParseError(f"{name}.toml param {pname!r}: enum must be a list")
            kind = str(spec.get("kind", "") or "")
            if kind and kind not in PARAM_KINDS:
                raise TaskParseError(
                    f"{name}.toml param {pname!r}: kind must be one of {', '.join(sorted(PARAM_KINDS))}"
                )
            params.append(Param(
                name=pname,
                required=bool(spec.get("required", False)),
                default=str(spec.get("default", "") or ""),
                enum=[str(x) for x in enum],
                help=str(spec.get("help", "") or ""),
                kind=kind,
                under=_read_under(spec.get("under"), kind, f"{name}.toml param {pname!r}"),
            ))

    _check_once_and_seats(steps, edges, {p.name for p in params}, f"{name}.toml step")
    _bind_edge_params(steps, edges, params, f"{name}.toml edge")
    one_of = _read_one_of(data.get("one_of"), {p.name: p for p in params}, name)

    pipe = Pipeline(
        name=str(data.get("name", name)),
        steps=steps,
        description=str(data.get("description", "")),
        edges=edges,
        params=params,
        task_class=_read_task_class(data, name),
        one_of=one_of,
    )
    id_to_index, _ids = step_index_maps(pipe)
    # J5: a loop is always bounded — an edge back to this step or an earlier
    # one carries ``max`` (step_index_maps checks the count and what it spans;
    # an each body's own edges are checked there too).
    for j, e in enumerate(edges, 1):
        if id_to_index[e.to_id] <= id_to_index[e.from_id] and not e.max:
            raise TaskParseError(
                f"{name}.toml edge {j}: {e.from_id} → {e.to_id} goes back to an earlier step; "
                f"a loop needs max = <times> (at most {LOOP_MAX})"
            )
    return pipe


def _read_under(raw: Any, kind: str, loc: str) -> list[str]:
    """``under = [".xlii/agents/house/film"]`` on a ``kind = "new-name"`` param:
    the desk-relative folders a posted name must be free under. Relative, no
    ``..``, only on a new-name param."""
    if raw is None:
        return []
    if kind != "new-name":
        raise TaskParseError(f'{loc}: under is for a kind = "new-name" param')
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise TaskParseError(f'{loc}: under is a list of desk-relative folders: [".xlii/agents/house/film"]')
    out: list[str] = []
    for folder in raw:
        f = folder.strip().rstrip("/")
        if f.startswith(("/", "~")) or ".." in Path(f).parts:
            raise TaskParseError(f"{loc}: under {folder!r} is a folder inside the desk (relative, no ..)")
        out.append(f)
    return out


def _read_one_of(raw: Any, declared: dict[str, Param], name: str) -> list[list[str]]:
    """``one_of = [["track", "length"]]``: groups of two or more declared,
    optional params, of which a post gives exactly one a value."""
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(g, list) for g in raw):
        raise TaskParseError(f'{name}.toml one_of is a list of param groups: [["a", "b"]]')
    out: list[list[str]] = []
    for g in raw:
        group = [str(x) for x in g]
        if len(group) < 2 or len(set(group)) != len(group):
            raise TaskParseError(f"{name}.toml one_of {group!r}: a group names two or more params, once each")
        for pname in group:
            p = declared.get(pname)
            if p is None:
                raise TaskParseError(f"{name}.toml one_of names no declared param {pname!r}")
            if p.required or p.default:
                raise TaskParseError(f"{name}.toml one_of {pname!r}: a param of a group is optional, with no "
                                     "default (the group says which one is given)")
        out.append(group)
    return out


def _check_once_and_seats(steps: list[Step], edges: list[Edge], params_declared: set[str],
                          loc: str) -> None:
    routed_from = {e.from_id for e in edges}
    branch_ids = {b for s in steps for b in s.split}
    for i, s in enumerate(steps, 1):
        if s.once and s.id and s.id in branch_ids:
            raise TaskParseError(
                f"{loc} {i}: once is not valid on a split step or its branches"
            )
        if s.once and s.id and s.id in routed_from:
            raise TaskParseError(
                f"{loc} {i}: once is not valid on a step that routes by verdict"
            )
        if s.kind == KIND_SEAT and s.seat.startswith("{{"):
            pname = s.seat[2:-2]
            if pname not in params_declared:
                raise TaskParseError(
                    f"{loc} {i}: seat {s.seat} names no declared param"
                )
        if s.kind == KIND_EACH:
            _check_once_and_seats(s.each_steps, s.each_edges, params_declared,
                                  f"{loc} {i}: each {s.id or str(i)!r}, body step")


_MAX_PARAM = re.compile(r"^\{\{([a-z][a-z0-9_-]*)\}\}$")


def _bind_edge_params(steps: list[Step], edges: list[Edge], params: list[Param], loc: str) -> None:
    """``max = "{{param}}"`` (grok-film G3): the param is declared with a
    whole-number default, 1 to LOOP_MAX, which is the loop's ``max`` until the
    task is posted with a value (each bodies' edges too)."""
    declared = {p.name: p for p in params}
    for j, e in enumerate(edges, 1):
        if not e.max_param:
            continue
        p = declared.get(e.max_param)
        if p is None:
            raise TaskParseError(f"{loc} {j}: max {{{{{e.max_param}}}}} names no declared param")
        raw = str(p.default or "").strip()
        if not re.fullmatch(r"\d{1,2}", raw) or not 1 <= int(raw) <= LOOP_MAX:
            raise TaskParseError(f"{loc} {j}: max {{{{{e.max_param}}}}} needs a default of 1 to {LOOP_MAX} "
                                 f"(got {raw!r})")
        e.max = int(raw)
    for i, st in enumerate(steps, 1):
        if st.kind == KIND_EACH:
            _bind_edge_params(st.each_steps, st.each_edges, params, f"{loc.rsplit(' ', 1)[0]} step {i} edge")


def _read_edges(raw_edges: Any, loc: str, what: str) -> list[Edge]:
    """``[[edge]]`` (or an each block's ``[[step.edges]]``) tables."""
    edges: list[Edge] = []
    if raw_edges is None:
        return edges
    if not isinstance(raw_edges, list):
        raise TaskParseError(f"{what} must be a list of tables")
    for j, blk in enumerate(raw_edges, 1):
        if not isinstance(blk, dict):
            raise TaskParseError(f"{loc} {j} is not a table")
        from_id = str(blk.get("from", "") or "").strip()
        to_id = str(blk.get("to", "") or "").strip()
        when = blk.get("when")
        branch = ""
        if isinstance(when, dict):
            branch = str(when.get("branch", "") or "").strip()
        if not from_id or not to_id:
            raise TaskParseError(f"{loc} {j}: from and to are required")
        raw_max = blk.get("max", 0)
        max_param = ""
        if isinstance(raw_max, str):
            m = _MAX_PARAM.match(raw_max.strip())
            if not m:
                raise TaskParseError(f"{loc} {j}: max is a whole number of times, or one {{{{param}}}}")
            max_param, raw_max = m.group(1), 0     # its default is filled once the params are read
        elif isinstance(raw_max, bool) or not isinstance(raw_max, int) or raw_max < 0:
            raise TaskParseError(f"{loc} {j}: max must be a whole number of times")
        edges.append(Edge(from_id=from_id, branch=branch, to_id=to_id, max=raw_max, max_param=max_param))
    return edges


def _read_steps(raw_steps: list, loc: str, *, depth: int) -> list[Step]:
    """``[[step]]`` tables (or an each block's ``[[step.steps]]``, ``depth`` > 0)."""
    steps: list[Step] = []
    for i, blk in enumerate(raw_steps, 1):
        where = f"{loc} {i}"
        if not isinstance(blk, dict):
            raise TaskParseError(f"{where} is not a table")
        if depth and ("split" in blk or "once" in blk):
            raise TaskParseError(
                f"{where}: {'split' if 'split' in blk else 'once'} is not valid inside an each block"
            )
        # J5b: an each block runs its own steps once per item.
        if "each" in blk:
            steps.append(_read_each_step(blk, where, depth))
            continue
        for k in ("steps", "edges", "collect"):
            if k in blk:
                raise TaskParseError(f"{where}: {k} goes with each = {{ over, as }} (an each block)")
        # T+P3: a split step fans out to branch ids and has no body of its own.
        raw_split = blk.get("split")
        if raw_split is not None:
            if not isinstance(raw_split, list) or not raw_split:
                raise TaskParseError(
                    f"{where}: split must be a non-empty list of step ids"
                )
            if any(str(blk.get(k, "")).strip() for k in ("run", "ask", "slash")):
                raise TaskParseError(
                    f"{where}: a split step takes no run/ask/slash body"
                )
            if "retry" in blk:
                raise TaskParseError(
                    f"{where}: retry is not valid on a split step "
                    "(set it on its branch steps)"
                )
            if "once" in blk:
                raise TaskParseError(
                    f"{where}: once is not valid on a split step or its branches"
                )
            branches = [str(b).strip() for b in raw_split]
            steps.append(Step(
                kind=KIND_SHELL,  # nominal; a split executes no body (dispatched via is_split)
                body="",
                raw="split[" + ", ".join(branches) + "]",
                continue_on_error=bool(blk.get("continue_on_error", False)),
                id=str(blk.get("id", "") or "").strip(),
                split=branches,
                join=str(blk.get("join", "") or "").strip(),
                policy=str(blk.get("policy", "all") or "all").strip(),
            ))
            continue
        # Durable jobs J5: an owner step or a wait step has no run/ask/slash.
        teamwork = _read_teamwork_step(blk, where)
        if teamwork is not None:
            steps.append(teamwork)
            continue
        present = [k for k in ("run", "ask", "slash") if str(blk.get(k, "")).strip()]
        if len(present) != 1:
            raise TaskParseError(
                f"{where}: needs exactly one of run/ask/slash "
                f"(found {present or 'none'})"
            )
        key = present[0]
        val = str(blk[key]).strip()
        kind = _TOML_KEY_TO_KIND[key]
        seat = _read_seat(blk, key, where)
        if seat:
            kind = KIND_SEAT   # the ask goes to that seat, not the home brain (J5)
        if kind == KIND_SLASH and not val.startswith("/"):
            raise TaskParseError(f"{where}: slash step must start with '/'")
        if kind == KIND_SLASH and val.startswith("/play "):
            # grok-film G3: a /play line names a card and actions this desk
            # has, written out (only values are templated) — checked here, not
            # at the step (a durable job also wants one action: job_runs.post)
            from xlii.job_steps import play_line_refusal

            from .parse import card_variants_checked

            why = card_variants_checked(val, play_line_refusal, plan_agrees=True)
            if why:
                raise TaskParseError(f"{where}: {why}")
        # T+P5 typed-verdict routing: a [step.route] table on a slash step maps
        # a typed plugin answer (jev) to a branch, no writer in the loop.
        raw_route = blk.get("route")
        route: dict = {}
        if raw_route is not None:
            if not isinstance(raw_route, dict):
                raise TaskParseError(f"{where}: route must be a table")
            if kind != KIND_SLASH:
                raise TaskParseError(
                    f"{where}: route is only valid on a slash step "
                    "(a jev.* plugin call)"
                )
            answer = str(raw_route.get("answer", "") or "").strip()
            if not answer:
                raise TaskParseError(
                    f"{where}: route needs an 'answer' "
                    "(the Jev answer name to route on)"
                )
            route = {"answer": answer}
            if "threshold" in raw_route:
                try:
                    route["threshold"] = float(raw_route["threshold"])
                except (TypeError, ValueError):
                    raise TaskParseError(
                        f"{where}: route.threshold must be a number"
                    )
                for side in ("above", "below"):
                    v = str(raw_route.get(side, "") or "").strip()
                    if not v:
                        raise TaskParseError(
                            f"{where}: a thresholded route needs both "
                            "'above' and 'below' branch names"
                        )
                    route[side] = v
            if "min_confidence" in raw_route:
                try:
                    route["min_confidence"] = float(raw_route["min_confidence"])
                except (TypeError, ValueError):
                    raise TaskParseError(
                        f"{where}: route.min_confidence must be a number"
                    )
        once = blk.get("once", False)
        if not isinstance(once, bool):
            raise TaskParseError(f"{where}: once must be true or false")
        steps.append(Step(
            kind=kind,
            body=val,
            raw=val,
            continue_on_error=bool(blk.get("continue_on_error", False)),
            id=str(blk.get("id", "") or "").strip(),
            on_success=str(blk.get("on_success", "") or "").strip(),
            on_failure=str(blk.get("on_failure", "") or "").strip(),
            route=route,
            once=once,
            retry=_read_retry(blk.get("retry"), where),
            seat=seat,
            keep_output=_read_keep_output(blk, where),
        ))
    return steps


_EACH_KEYS = ("over", "as", "field", "collect", "sha")
_EACH_STEP_KEYS = frozenset({"id", "each", "steps", "edges", "continue_on_error"})


def _read_each_step(blk: dict, where: str, depth: int) -> Step:
    """J5b: ``each = { over, as, field?, collect? }`` with ``[[step.steps]]``
    (its body, run once per item, in order) and ``[[step.edges]]`` (the
    body's own edges: a loop inside an item, ``max`` per item)."""
    extra = sorted(set(blk) - _EACH_STEP_KEYS)
    if extra:
        raise TaskParseError(f"{where}: an each block takes no {', '.join(extra)} "
                             "(its work is in [[step.steps]])")
    raw = blk["each"]
    if not isinstance(raw, dict):
        raise TaskParseError(f'{where}: each must be a table like {{ over = "{{{{steps.plan.output}}}}", '
                             'as = "scene" }')
    unknown = sorted(set(raw) - set(_EACH_KEYS))
    if unknown:
        raise TaskParseError(f"{where}: each has unknown keys: {', '.join(unknown)}")
    for k in ("over", "as"):
        if not isinstance(raw.get(k), str) or not raw[k].strip():
            raise TaskParseError(f"{where}: each needs {k}")
    for k in ("field", "collect", "sha"):
        if k in raw and not isinstance(raw[k], str):
            raise TaskParseError(f"{where}: each.{k} must be text")
    if depth + 1 > EACH_MAX_DEPTH:
        raise TaskParseError(f"{where}: each blocks nest at most {EACH_MAX_DEPTH} deep")
    raw_body = blk.get("steps")
    if not isinstance(raw_body, list) or not raw_body:
        raise TaskParseError(f"{where}: an each block needs [[step.steps]] (its body)")
    coe = blk.get("continue_on_error", False)
    if not isinstance(coe, bool):
        raise TaskParseError(f"{where}: continue_on_error must be true or false")
    spec = {"over": raw["over"].strip(), "as": raw["as"].strip()}
    for k in ("field", "collect", "sha"):
        if str(raw.get(k) or "").strip():
            spec[k] = str(raw[k]).strip()
    sid = str(blk.get("id", "") or "").strip()
    inner = f"{where}: each {sid or where.rsplit(' ', 1)[-1]!r}, body"
    return Step(
        kind=KIND_EACH,
        body="",
        raw=f"each {spec['as']} in {spec['over']}",
        continue_on_error=coe,
        id=sid,
        each=spec,
        each_steps=_read_steps(raw_body, f"{inner} step", depth=depth + 1),
        each_edges=_read_edges(blk.get("edges"), f"{inner} edge", f"{inner} edges"),
    )


# --------------------------------------------------------------------------- #
#  Durable jobs J5 — seat, owner and wait steps
# --------------------------------------------------------------------------- #

_SEAT_TEMPLATE = re.compile(r"^\{\{([a-z][a-z0-9_-]*)\}\}$")
_SEAT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_UNTIL_WORD = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,39}$")
_WAIT_KEYS = ("poll", "until", "every", "for")
_OWNER_KEYS = ("ask", "show")


def _read_seat(blk: dict, key: str, loc: str) -> str:
    """A step's ``seat = "scribe"`` (or one ``{{param}}``), beside ``ask``."""
    raw = blk.get("seat")
    if raw is None:
        return ""
    where = f"{loc}: seat"
    if key != "ask":
        raise TaskParseError(f"{where} goes with ask = \"…\" (the seat answers the ask)")
    seat = str(raw or "").strip()
    if not seat or not (_SEAT_NAME.match(seat) or _SEAT_TEMPLATE.match(seat)):
        raise TaskParseError(f"{where} must be a seat name or one {{{{param}}}}")
    if blk.get("route") is not None:
        raise TaskParseError(f"{loc}: route is only valid on a slash step")
    return seat


def _read_keep_output(blk: dict, loc: str) -> bool:
    raw = blk.get("keep_output", True)
    if not isinstance(raw, bool):
        raise TaskParseError(f"{loc}: keep_output must be true or false")
    return raw


def _read_teamwork_step(blk: dict, where: str) -> Optional[Step]:
    """An ``owner = {ask, show}`` or ``wait = {poll, until, every, for}`` step, or None."""
    has_owner, has_wait = "owner" in blk, "wait" in blk
    if not has_owner and not has_wait:
        return None
    if has_owner and has_wait:
        raise TaskParseError(f"{where}: a step is an owner step or a wait step, not both")
    body_keys = [k for k in ("run", "ask", "slash", "seat") if k in blk]
    if body_keys:
        raise TaskParseError(
            f"{where}: an {'owner' if has_owner else 'wait'} step takes no "
            f"{'/'.join(body_keys)}"
        )
    for k in ("retry", "once", "route", "on_success", "on_failure", "keep_output"):
        if k in blk:
            raise TaskParseError(
                f"{where}: {k} is not valid on an {'owner' if has_owner else 'wait'} step"
            )
    sid = str(blk.get("id", "") or "").strip()
    if has_owner:
        owner = _read_owner(blk["owner"], where)
        return Step(kind=KIND_OWNER, body=owner["ask"], raw=owner["ask"],
                    continue_on_error=bool(blk.get("continue_on_error", False)),
                    id=sid, owner=owner)
    wait = _read_wait(blk["wait"], where)
    return Step(kind=KIND_WAIT, body=wait["poll"], raw=wait["poll"],
                continue_on_error=bool(blk.get("continue_on_error", False)),
                id=sid, wait=wait)


def _read_owner(raw: Any, where: str) -> dict:
    if not isinstance(raw, dict):
        raise TaskParseError(f'{where}: owner must be a table like {{ ask = "Is this right?", show = "{{{{prev}}}}" }}')
    extra = sorted(set(raw) - set(_OWNER_KEYS))
    if extra:
        raise TaskParseError(f"{where}: owner has unknown keys: {', '.join(extra)}")
    ask = raw.get("ask")
    if not isinstance(ask, str) or not ask.strip():
        raise TaskParseError(f"{where}: owner.ask is the question the owner answers yes or no")
    show = raw.get("show", "")
    if not isinstance(show, str):
        raise TaskParseError(f"{where}: owner.show must be text")
    return {"ask": ask.strip(), "show": show}


def _read_wait(raw: Any, where: str) -> dict:
    from xlii.failure_class import parse_duration

    if not isinstance(raw, dict):
        raise TaskParseError(f'{where}: wait must be a table like {{ poll = "/play …", until = ["finished"], every = "2m", for = "6h" }}')
    extra = sorted(set(raw) - set(_WAIT_KEYS))
    if extra:
        raise TaskParseError(f"{where}: wait has unknown keys: {', '.join(extra)}")
    missing = [k for k in _WAIT_KEYS if k not in raw]
    if missing:
        raise TaskParseError(f"{where}: wait needs {', '.join(missing)}")
    poll = raw["poll"]
    if not isinstance(poll, str) or not poll.strip():
        raise TaskParseError(f"{where}: wait.poll is a /play <card> <action> line")
    from xlii.job_steps import poll_refusal

    from .parse import card_variants_checked

    why = card_variants_checked(poll.strip(), poll_refusal, plan_agrees=False)
    if why:
        raise TaskParseError(f"{where}: wait.poll: {why}")
    until = raw["until"]
    if not isinstance(until, list) or not until or not all(isinstance(w, str) for w in until):
        raise TaskParseError(f"{where}: wait.until must be a non-empty list of words")
    words = [w.strip().lower() for w in until]
    bad = [w for w in words if not _UNTIL_WORD.match(w)]
    if bad:
        raise TaskParseError(f"{where}: wait.until: {bad[0]!r} is not one word")
    spans: dict[str, float] = {}
    for key in ("every", "for"):
        try:
            spans[key] = parse_duration(raw[key])
        except ValueError as e:
            raise TaskParseError(f"{where}: wait.{key}: {e}") from None
    if spans["every"] <= 0:
        raise TaskParseError(f"{where}: wait.every must be more than zero")
    if spans["for"] < spans["every"]:
        raise TaskParseError(f"{where}: wait.for must be at least every")
    return {"poll": poll.strip(), "until": list(dict.fromkeys(words)),
            "every": str(raw["every"]).strip(), "for": str(raw["for"]).strip()}


_TOML_KEY_TO_KIND = {"run": KIND_SHELL, "ask": KIND_AGENT, "slash": KIND_SLASH}

_RETRY_KEYS = ("on", "every", "for")


def _read_retry(raw: Any, loc: str) -> dict:
    """A step's ``retry = { on = [...], every = "20m", for = "24h" }``, validated.
    Every key is required: a retry is bounded by ``for``, never open-ended."""
    from xlii.failure_class import RETRY_CLASSES, parse_duration

    if raw is None:
        return {}
    where = f"{loc}: retry"
    if not isinstance(raw, dict):
        raise TaskParseError(f'{where} must be a table like {{ on = ["quota"], every = "20m", for = "24h" }}')
    extra = sorted(set(raw) - set(_RETRY_KEYS))
    if extra:
        raise TaskParseError(f"{where} has unknown keys: {', '.join(extra)}")
    missing = [k for k in _RETRY_KEYS if k not in raw]
    if missing:
        raise TaskParseError(f"{where} needs {', '.join(missing)}")
    on = raw["on"]
    if not isinstance(on, list) or not on or not all(isinstance(c, str) for c in on):
        raise TaskParseError(f"{where}.on must be a non-empty list of classes")
    bad = [c for c in on if c not in RETRY_CLASSES]
    if bad:
        raise TaskParseError(
            f"{where}.on: unknown class {', '.join(bad)} (one of {', '.join(RETRY_CLASSES)})"
        )
    spans: dict[str, float] = {}
    for key in ("every", "for"):
        try:
            spans[key] = parse_duration(raw[key])
        except ValueError as e:
            raise TaskParseError(f"{where}.{key}: {e}") from None
    if spans["every"] <= 0:
        raise TaskParseError(f"{where}.every must be more than zero")
    if spans["for"] < spans["every"]:
        raise TaskParseError(f"{where}.for must be at least every")
    return {"on": list(dict.fromkeys(on)), "every": str(raw["every"]).strip(),
            "for": str(raw["for"]).strip()}


def _read_task_class(data: dict, name: str) -> str:
    raw = str(data.get("class", "") or "").strip()
    if not raw:
        return ""
    if not TASK_CLASS_RE.match(raw):
        raise TaskParseError(
            f"{name}.toml class {raw!r}: must match [a-z][a-z0-9_-]* (max 32)"
        )
    return raw


def peek_task_class(path: Path) -> str:
    """Best-effort ``class`` from a pipeline TOML (empty on missing/bad file)."""
    import tomllib

    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, TypeError, ValueError, tomllib.TOMLDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    raw = str(data.get("class", "") or "").strip()
    return raw if TASK_CLASS_RE.match(raw) else ""


def peek_task_description(path: Path, limit: int = 240) -> str:
    """Best-effort one-line ``description`` from a pipeline TOML ('' on a
    missing or bad file) — the catalog's summary (2026-10-25)."""
    import tomllib

    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, TypeError, ValueError, tomllib.TOMLDecodeError):
        return ""
    raw = " ".join(str((data or {}).get("description", "") or "").split()) if isinstance(data, dict) else ""
    return raw if len(raw) <= limit else raw[: limit - 1] + "…"


def pipeline_file(xli_dir: Path | str, name: str) -> Path:
    """Winning on-disk file for *name* (project copy, else stock)."""
    path = pipeline_path(xli_dir, name)
    if path.exists():
        return path
    return stock_tasks_dir() / f"{name}.toml"


def claim_folder_name(raw: str) -> str:
    """A simple folder name — no path separators, no spaces.

    Used by ``xlii new`` and Project → New project folder (the system task).
    """
    name = (raw or "").strip()
    if not name or name in (".", "..") or not FOLDER_NAME_RE.fullmatch(name):
        raise TaskParseError("need a simple name (letters, digits, . _ -)")
    return name


def new_folder_command(name: str, *, kind: str = "code") -> str:
    """The exact ``/tasks run new-folder …`` line the New-project-folder door submits."""
    safe = claim_folder_name(name)
    stamped = (kind or "code").strip() or "code"
    if stamped not in ("code", "collection"):
        raise TaskParseError(f"unknown kind {stamped!r}")
    bits = ["/tasks", "run", "new-folder", safe]
    if stamped != "code":
        bits.append(f"kind={stamped}")
    bits.append("--yes")
    return " ".join(bits)


def listing_badge(origin: str, task_class: str = "") -> str:
    """Pane / ``/tasks list`` badge. ``system`` wins over ``stock``."""
    klass = (task_class or "").strip()
    if klass:
        return klass
    if origin == "stock":
        return "stock"
    return ""


def load_pipeline(xli_dir: Path | str, name: str) -> Pipeline:
    """Load + validate a saved pipeline (project wins; else bundled stock)."""
    path = pipeline_path(xli_dir, name)
    if path.exists():
        return _read_pipeline_toml(path, name)
    stock_path = stock_tasks_dir() / f"{name}.toml"
    if stock_path.is_file():
        return _read_pipeline_toml(stock_path, name)
    raise TaskNotFound(f"no saved pipeline named {name!r} ({path})")


def load_stock_pipeline(name: str) -> Pipeline:
    """Load + validate the BUNDLED pipeline *name*, never a project copy — for
    code that posts a stock task by name (porter's ``fetch-for``), where a
    desk's own file of that name must not stand in for it."""
    stock_path = stock_tasks_dir() / f"{name}.toml"
    if not stock_path.is_file():
        raise TaskNotFound(f"no stock pipeline named {name!r} ({stock_path})")
    return _read_pipeline_toml(stock_path, name)


# NOTE: filled via ``.replace("%NAME%", name)`` (NOT str.format) so every {{ }}
# token below is emitted verbatim — the scaffold must teach the real substitution
# tokens, not braces mangled by format escaping.
_SKELETON = """# .xlii/tasks/%NAME%.toml — a /tasks pipeline.  Run it with: /tasks run %NAME%
# Full authoring guide: /describe tasks  (or docs/help/commands/tasks.md)
name = "%NAME%"
description = ""
# class = "system"   # optional — product/ops recipes; /tasks list badges it

# Each [[step]] has EXACTLY ONE of: run (shell) | ask (agent) | slash.
# Each step's text output (the "carry") flows into the next. Reference it with
# {{prev}} (shell-quoted in shell steps) or {{prev:raw}} (verbatim).

[[step]]
run = "echo hello"

# [[step]]
# ask = "summarize the previous output in one line"

# [[step]]
# slash = "/doc add notes {{prev}}"

# ── Task+ (add only what you need) ───────────────────────────────────────────
# PARAMS — declare inputs, reference each as {{base}} etc.:
#   [params.base]
#   default = "HEAD~1"
#   [[step]]
#   run = "git diff {{base}}"
#
# BRANCH BY EXIT CODE — give steps an id, route with on_success / on_failure:
#   [[step]]
#   id = "tests"
#   run = "pytest -q"
#   on_failure = "triage"   # one-sided: on failure ALSO run step "triage"
#
# BRANCH BY AGENT VERDICT (clean either/or) — an ask step ends with a FINAL line
# `TASK+ {"branch": "clean"}`, then [[edge]] tables route it:
#   [[edge]]
#   from = "classify"
#   when = { branch = "clean" }
#   to = "clean_step"
#
# PARALLEL FAN-OUT — run shell branch ids concurrently, then join:
#   [[step]]
#   id = "fan"
#   split = ["lint", "types"]
#   join = "report"
#   policy = "all"   # all | any | first_ok
"""


def scaffold_pipeline(xli_dir: Path | str, name: str, *, overwrite: bool = False) -> Path:
    """Write a skeleton ``.toml`` — one live step plus commented Task+ recipes."""
    path = pipeline_path(xli_dir, name)
    if path.exists() and not overwrite:
        raise TaskError(f"{path} already exists — use /tasks edit {name}")
    write_text_atomic(path, _SKELETON.replace("%NAME%", name), mode=0o644)
    return path


def write_pipeline_toml(xli_dir: Path | str, name: str, toml_text: str) -> Path:
    path = pipeline_path(xli_dir, name)
    write_text_atomic(path, toml_text, mode=0o644)
    return path


_KIND_TO_TOML = {KIND_SHELL: "run", KIND_AGENT: "ask", KIND_SLASH: "slash"}


def _toml_str(value: str) -> str:
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def _spec_edges(edges: list[Edge]) -> list[dict[str, Any]]:
    return [
        {"from": e.from_id, "branch": e.branch, "to": e.to_id,
         **({"max": "{{" + e.max_param + "}}"} if e.max_param else {"max": e.max} if e.max else {})}
        for e in edges
    ]


def _spec_steps(steps: list[Step]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in steps:
        if s.is_split():
            out.append({
                "kind": "split",
                "id": s.id,
                "body": "",
                "split": list(s.split),
                "join": s.join,
                "policy": s.policy or "all",
            })
            continue
        if s.kind == KIND_EACH:
            row_each: dict[str, Any] = {"kind": KIND_EACH, "id": s.id, "body": "",
                                        "each": dict(s.each),
                                        "steps": _spec_steps(s.each_steps),
                                        "edges": _spec_edges(s.each_edges)}
            if s.continue_on_error:
                row_each["continue_on_error"] = True
            out.append(row_each)
            continue
        row = {
            "kind": s.kind,
            "id": s.id,
            "body": s.body or s.raw,
            "on_success": s.on_success,
            "on_failure": s.on_failure,
            "once": bool(s.once),
            "retry": dict(s.retry),
        }
        if not s.keep_output:
            row["keep_output"] = False
        if s.continue_on_error:
            row["continue_on_error"] = True
        if s.kind == KIND_SEAT:
            row["seat"] = s.seat
        elif s.kind == KIND_OWNER:
            row["owner"] = dict(s.owner)
        elif s.kind == KIND_WAIT:
            row["wait"] = {**s.wait, "until": list(s.wait.get("until") or [])}
        out.append(row)
    return out


def pipeline_as_spec(pipe: Pipeline) -> dict[str, Any]:
    """JSON-safe view of a pipeline for the task maker."""
    steps = _spec_steps(pipe.steps)
    params = [
        {
            "name": p.name,
            "required": bool(p.required),
            "default": p.default,
            "enum": list(p.enum),
            "help": p.help,
            "kind": p.kind,
            "under": list(p.under or []),
        }
        for p in pipe.params
    ]
    edges = _spec_edges(pipe.edges)
    return {
        "name": pipe.name,
        "description": pipe.description or "",
        "class": pipe.task_class or "",
        "steps": steps,
        "params": params,
        "one_of": [list(g) for g in (pipe.one_of or [])],
        "edges": edges,
    }


def emit_pipeline_toml(spec: dict[str, Any]) -> str:
    """Write the maker's spec back to TOML (name, class, params, steps, edges)."""
    name = str(spec.get("name") or "").strip()
    if not name or name in (".", "..") or not FOLDER_NAME_RE.fullmatch(name):
        raise TaskParseError("task name must be letters, digits, . _ -")
    desc = str(spec.get("description") or "")
    klass = str(spec.get("class") or "").strip()
    if klass and not TASK_CLASS_RE.match(klass):
        raise TaskParseError(f"class {klass!r} is not a valid task class")
    steps = spec.get("steps") or []
    if not steps:
        raise TaskParseError("a task needs at least one step")
    lines = [
        f"name = {_toml_str(name)}",
    ]
    if klass:
        lines.append(f"class = {_toml_str(klass)}")
    if desc:
        lines.append(f"description = {_toml_str(desc)}")
    groups = [[str(x) for x in g] for g in (spec.get("one_of") or []) if isinstance(g, list)]
    if groups:
        inner = ", ".join("[" + ", ".join(_toml_str(x) for x in g) + "]" for g in groups)
        lines.append(f"one_of = [{inner}]")
    lines.append("")
    for p in spec.get("params") or []:
        pname = str(p.get("name") or "").strip()
        if not pname:
            continue
        if not PARAM_NAME_RE.match(pname) or pname in RESERVED_PARAM_NAMES:
            raise TaskParseError(f"bad param name {pname!r}")
        lines.append(f"[params.{pname}]")
        if p.get("required"):
            lines.append("required = true")
        if p.get("default"):
            lines.append(f"default = {_toml_str(str(p.get('default')))}")
        enum = p.get("enum") or []
        if enum:
            inner = ", ".join(_toml_str(str(x)) for x in enum)
            lines.append(f"enum = [{inner}]")
        if p.get("help"):
            lines.append(f"help = {_toml_str(str(p.get('help')))}")
        kind = str(p.get("kind") or "").strip()
        if kind:
            if kind not in PARAM_KINDS:
                raise TaskParseError(f"param {pname!r}: kind must be one of {', '.join(sorted(PARAM_KINDS))}")
            lines.append(f"kind = {_toml_str(kind)}")
        under = [str(x) for x in (p.get("under") or []) if str(x).strip()]
        if under and kind == "new-name":
            under = _read_under(under, kind, f"param {pname!r}")
            lines.append("under = [" + ", ".join(_toml_str(x) for x in under) + "]")
        lines.append("")
    _emit_steps(steps, "step", lines)
    _emit_edges(spec.get("edges") or [], "edge", lines)
    return "\n".join(lines).rstrip() + "\n"


def _emit_steps(rows: list, table: str, lines: list[str]) -> None:
    """Write step rows as ``[[<table>]]`` tables (an each block's body as
    ``[[<table>.steps]]`` and its edges as ``[[<table>.edges]]``)."""
    for i, raw in enumerate(rows, 1):
        kind = str(raw.get("kind") or KIND_SHELL).strip()
        sid = str(raw.get("id") or "").strip()
        lines.append(f"[[{table}]]")
        if sid:
            if not STEP_ID_RE.match(sid):
                raise TaskParseError(f"step {i}: id must be lowercase letters, digits, dashes")
            lines.append(f"id = {_toml_str(sid)}")
        if kind == "split":
            branches = [str(b).strip() for b in (raw.get("split") or []) if str(b).strip()]
            if not branches:
                raise TaskParseError(f"step {i}: split needs branch ids")
            inner = ", ".join(_toml_str(b) for b in branches)
            lines.append(f"split = [{inner}]")
            if raw.get("join"):
                lines.append(f"join = {_toml_str(str(raw.get('join')))}")
            if raw.get("policy"):
                lines.append(f"policy = {_toml_str(str(raw.get('policy')))}")
            lines.append("")
            continue
        if kind == KIND_EACH:
            each = raw.get("each") or {}
            inner = [f"{k} = {_toml_str(str(each[k]))}" for k in ("over", "as", "field", "collect", "sha")
                     if each.get(k)]
            lines.append("each = { " + ", ".join(inner) + " }")
            if raw.get("continue_on_error"):
                lines.append("continue_on_error = true")
            lines.append("")
            body_rows = raw.get("steps") or []
            if not body_rows:
                raise TaskParseError(f"step {i}: an each block needs body steps")
            _emit_steps(body_rows, f"{table}.steps", lines)
            _emit_edges(raw.get("edges") or [], f"{table}.edges", lines)
            continue
        if kind == KIND_OWNER:
            owner = raw.get("owner") or {}
            inner = [f"ask = {_toml_str(str(owner.get('ask') or raw.get('body') or ''))}"]
            if owner.get("show"):
                inner.append(f"show = {_toml_str(str(owner['show']))}")
            lines.append("owner = { " + ", ".join(inner) + " }")
            lines.append("")
            continue
        if kind == KIND_WAIT:
            wait = raw.get("wait") or {}
            until = ", ".join(_toml_str(str(w)) for w in (wait.get("until") or []))
            lines.append(f"wait = {{ poll = {_toml_str(str(wait.get('poll') or raw.get('body') or ''))}, "
                         f"until = [{until}], every = {_toml_str(str(wait.get('every', '')))}, "
                         f"for = {_toml_str(str(wait.get('for', '')))} }}")
            lines.append("")
            continue
        if kind == KIND_SEAT:
            lines.append(f"seat = {_toml_str(str(raw.get('seat') or ''))}")
            kind = KIND_AGENT   # the body is its ask
        key = _KIND_TO_TOML.get(kind)
        if key is None:
            raise TaskParseError(f"step {i}: kind must be shell, slash, ask, seat, owner, wait or each — not {kind!r}")
        body = str(raw.get("body") or "").strip()
        if not body:
            raise TaskParseError(f"step {i}: empty {key}")
        if key == "slash" and not body.startswith("/"):
            raise TaskParseError(f"step {i}: slash must start with /")
        lines.append(f"{key} = {_toml_str(body)}")
        if raw.get("on_success"):
            lines.append(f"on_success = {_toml_str(str(raw.get('on_success')))}")
        if raw.get("on_failure"):
            lines.append(f"on_failure = {_toml_str(str(raw.get('on_failure')))}")
        if raw.get("once"):
            lines.append("once = true")
        if raw.get("continue_on_error"):
            lines.append("continue_on_error = true")
        if raw.get("keep_output") is False:
            lines.append("keep_output = false")
        retry = raw.get("retry")
        if isinstance(retry, dict) and retry.get("on"):
            classes = ", ".join(_toml_str(str(c)) for c in retry["on"])
            lines.append(f"retry = {{ on = [{classes}], every = {_toml_str(str(retry.get('every', '')))}, "
                         f"for = {_toml_str(str(retry.get('for', '')))} }}")
        route = raw.get("route")
        if isinstance(route, dict) and route.get("answer"):
            inner = [f"answer = {_toml_str(str(route['answer']))}"]
            if "threshold" in route:
                inner.append(f"threshold = {float(route['threshold'])}")
                inner.append(f"above = {_toml_str(str(route.get('above', '')))}")
                inner.append(f"below = {_toml_str(str(route.get('below', '')))}")
            if "min_confidence" in route:
                inner.append(f"min_confidence = {float(route['min_confidence'])}")
            lines.append("route = { " + ", ".join(inner) + " }")
        lines.append("")


def _emit_edges(edges: list, table: str, lines: list[str]) -> None:
    for e in edges:
        frm = str(e.get("from") or "").strip()
        to = str(e.get("to") or "").strip()
        if not frm or not to:
            continue
        lines.append(f"[[{table}]]")
        lines.append(f"from = {_toml_str(frm)}")
        branch = str(e.get("branch") or "").strip()
        if branch:
            lines.append(f"when = {{ branch = {_toml_str(branch)} }}")
        lines.append(f"to = {_toml_str(to)}")
        if isinstance(e.get("max"), str) and _MAX_PARAM.match(e["max"].strip()):
            lines.append(f"max = {_toml_str(e['max'].strip())}")
        elif e.get("max"):
            lines.append(f"max = {int(e['max'])}")
        lines.append("")


def write_pipeline_spec(xli_dir: Path | str, spec: dict[str, Any]) -> Path:
    """Persist a maker spec and validate it by loading the result."""
    name = str(spec.get("name") or "").strip()
    text = emit_pipeline_toml(spec)
    path = write_pipeline_toml(xli_dir, name, text)
    load_pipeline(xli_dir, name)
    return path


# --------------------------------------------------------------------------- #
#  Persistence — run state (.xlii/tasks/.runs/*.json)
# --------------------------------------------------------------------------- #

def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "").strip("-")
    return s or "inline"


def new_run(
    pipeline: Pipeline,
    *,
    carry0: str = "",
    keep_going: bool = False,
    args: Optional[dict[str, str]] = None,
) -> TaskRun:
    from .parse import card_choices, specialize_card_steps

    now = datetime.now(timezone.utc)
    # a card param's value written in as the card (google-ecosphere G1): the
    # run holds only written-out /play cards, one of the param's enum
    # (a run made with no args — the panes' SPAWN_JOB — takes the param's default:
    # G1 review L3; a value off the enum is still refused)
    bound = {p.name: p.default for p in (pipeline.params or []) if p.default}
    bound.update(args or {})
    steps = specialize_card_steps([s.to_dict() for s in pipeline.steps], bound, card_choices(pipeline.params))
    return TaskRun(
        name=pipeline.name,
        run_id=now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex,
        created_at=now.isoformat(timespec="seconds"),
        updated_at=now.isoformat(timespec="seconds"),
        status="active",
        cursor=0,
        carry0=carry0,
        keep_going=keep_going,
        steps=steps,
        edges=[e.to_dict() for e in pipeline.edges],
        args=dict(args or {}),
    )


def run_file(xli_dir: Path | str, run: TaskRun) -> Path:
    return runs_dir(xli_dir) / f"{_slug(run.name)}-{run.run_id}.json"


def save_run(xli_dir: Path | str, run: TaskRun) -> Path:
    run.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = run_file(xli_dir, run)
    write_text_atomic(path, json.dumps(run.to_dict(), indent=2) + "\n", mode=0o644)
    return path


def iter_runs(xli_dir: Path | str) -> list[TaskRun]:
    d = runs_dir(xli_dir)
    if not d.exists():
        return []
    runs: list[tuple[float, TaskRun]] = []
    for p in d.glob("*.json"):
        try:
            runs.append((p.stat().st_mtime, TaskRun.from_dict(json.loads(p.read_text()))))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
    runs.sort(key=lambda t: t[0], reverse=True)
    return [r for _, r in runs]


def latest_run(xli_dir: Path | str, *, statuses: Optional[set[str]] = None) -> Optional[TaskRun]:
    for run in iter_runs(xli_dir):
        if statuses is None or run.status in statuses:
            return run
    return None


def prune_runs(xli_dir: Path | str, *, keep: int = 20) -> int:
    """Keep only the ``keep`` most recent run files; return how many were removed."""
    d = runs_dir(xli_dir)
    if not d.exists():
        return 0
    entries: list[tuple[float, Path]] = []
    for p in d.glob("*.json"):
        try:
            entries.append((p.stat().st_mtime, p))
        except OSError:
            continue
    entries.sort(key=lambda t: t[0], reverse=True)
    files = [p for _, p in entries]
    removed = 0
    for p in files[keep:]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            # An unremovable run file is skipped and not counted as removed.
            pass
    return removed


# --------------------------------------------------------------------------- #
#  Config
# --------------------------------------------------------------------------- #

def resolve_tasks_defaults(ctx: dict[str, Any]) -> dict[str, Any]:
    """``tasks_defaults`` resolution (global cfg, then project override).

    Read defensively via ``getattr`` so the engine works whether or not the
    config dataclass carries a ``tasks_defaults`` field yet (that field is added
    out-of-lane); a missing source is simply skipped.
    """
    out = dict(_TASKS_DEFAULTS)
    state = ctx.get("state")
    cfg = getattr(state, "cfg", None) or ctx.get("cfg")
    project = getattr(state, "project", None) or ctx.get("project")
    for src in (cfg, project):
        if src is None:
            continue
        block = getattr(src, "tasks_defaults", None)
        if isinstance(block, dict):
            out.update({k: v for k, v in block.items() if k in out})
    return out

