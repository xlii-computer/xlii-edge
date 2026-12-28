"""Task pipeline dry-run path enumeration and plan rendering."""

from __future__ import annotations

from typing import Optional

from .model import KIND_AGENT, KIND_EACH, KIND_OWNER, KIND_SEAT, KIND_SHELL, KIND_WAIT, Pipeline
from .parse import (
    edges_by_from,
    pipeline_has_branching,
    split_branch_ids,
    step_index_maps,
)

# --------------------------------------------------------------------------- #
#  Rendering (dry-run / show)
# --------------------------------------------------------------------------- #

_END = -1   # a hop that finishes the run (an owner's yes or a look's word past the last step)


def enumerate_paths(pipeline: Pipeline, *, max_paths: int = 64) -> list[str]:
    """Every distinct control-flow route through a branching pipe (T+P4 dry-run
    preview). A hop reads ``a ─label→ b``: a plain ``→`` for linear flow, ``ok`` /
    ``fail`` for a shell rc gate, ``branch=<label>`` for a verdict edge, or
    ``split{a‖b‖c}·policy`` for a fan-out. An owner or wait step's hop past the
    last step ends in ``end``. A route that would revisit a step is cut
    with ``↻`` (the runner fails closed there); ``⊘`` marks a branch that stops.
    Capped at ``max_paths`` (a trailing ``…`` means more routes exist)."""
    id_to_index, step_ids = step_index_maps(pipeline)
    steps = pipeline.steps
    n = len(steps)
    by_from = edges_by_from(pipeline)
    loop_max = {(e.from_id, e.branch): e.max for e in pipeline.edges if e.max}
    branch_indices = {id_to_index[b] for b in split_branch_ids(pipeline)}

    def skip(idx: Optional[int]) -> Optional[int]:
        while idx is not None and idx < n and idx in branch_indices:
            idx += 1
        return idx if (idx is not None and idx < n) else None

    def transitions(i: int, routed: bool) -> list[tuple[Optional[str], Optional[int], bool]]:
        """(label, target, target-is-a-verdict-arm) hops. ``routed`` means this step
        was itself reached by a verdict edge, so it stops after running unless it is
        an agent that re-routes (mirrors the runner's ``stop_after_current``)."""
        step = steps[i]
        sid = step_ids[i]
        if step.is_split():
            return [(f"split{{{'‖'.join(step.split)}}}·{step.policy}", skip(id_to_index[step.join]), False)]
        outs = by_from.get(sid)

        def _arm(b: str, t: str) -> tuple[str, Optional[int], bool]:
            # a loop edge (max) continues in order from its target; any other
            # verdict edge from an agent or a jev route is an arm that stops
            if (sid, b) in loop_max:
                return (f"branch={b} ×{loop_max[(sid, b)]}", skip(id_to_index[t]), False)
            return (f"branch={b}", skip(id_to_index[t]), True)

        if step.kind in (KIND_OWNER, KIND_WAIT):
            # J5: the owner's yes / no, or the look's word. An edge is an arm
            # (it runs, then the run stops) or a loop (back, then on in order);
            # no edge goes on to the next step — except the owner's no, which
            # ends the run by name.
            words = ["yes", "no"] if step.kind == KIND_OWNER else list(step.wait.get("until") or [])
            hops: list[tuple[Optional[str], Optional[int], bool]] = []
            for w in words:
                if outs and w in outs:
                    hops.append(_arm(w, outs[w]))
                elif step.kind == KIND_OWNER and w == "no":
                    hops.append(("branch=no", None, False))
                else:
                    nxt = skip(i + 1)
                    hops.append((f"branch={w}", _END if nxt is None else nxt, False))
            return hops
        if step.kind in (KIND_AGENT, KIND_SEAT) and outs:
            # a seat routes like an agent: its TASK+ trailer picks one arm
            return [_arm(b, t) for b, t in sorted(outs.items())]

        def _fail_target() -> Optional[int]:
            # A shell's failure route: on_failure, else continue_on_error → next,
            # else stop. (--keep-going is a runtime flag, not an authored route.)
            if step.on_failure:
                return skip(id_to_index[step.on_failure])
            return skip(i + 1) if step.continue_on_error else None

        if routed:
            # A verdict arm stops after it runs (stop_after_current) — EXCEPT a shell
            # arm that FAILS still follows on_failure / continue_on_error, because the
            # runner's stop only wins when the arm succeeds.
            if step.kind == KIND_SHELL and (step.on_failure or step.continue_on_error):
                return [("ok", None, False), ("fail", _fail_target(), False)]
            return []
        if step.kind == KIND_SHELL and (step.on_success or step.on_failure):
            succ = skip(id_to_index[step.on_success]) if step.on_success else skip(i + 1)
            return [("ok", succ, False), ("fail", _fail_target(), False)]
        return [(None, skip(i + 1), False)]

    paths: list[str] = []
    truncated = False

    def dfs(i: int, prefix: str, visited: "frozenset[int]", routed: bool, depth: int) -> None:
        nonlocal truncated
        if len(paths) >= max_paths:
            truncated = True
            return
        if depth > 256:  # runner is iterative; bound preview recursion on a huge chain
            paths.append(f"{prefix}…")
            return
        sid = step_ids[i]
        if i in visited:
            paths.append(f"{prefix}{sid} ↻")
            return
        visited = visited | {i}
        node = f"{prefix}{sid}"
        trans = transitions(i, routed)
        if not trans:
            paths.append(node)  # terminal (a routed arm, or a step with no next)
            return
        for label, target, child_routed in trans:
            if len(paths) >= max_paths:
                truncated = True
                return
            arrow = " → " if label is None else f" ─{label}→ "
            if target == _END:
                paths.append(f"{node}{arrow}end")   # the run finishes here (J5 owner/wait)
            elif target is None:
                paths.append(node if label is None else f"{node}{arrow}⊘")
            else:
                dfs(target, f"{node}{arrow}", visited, child_routed, depth + 1)

    start = skip(0)
    if start is None:
        return []
    dfs(start, "", frozenset(), False, 0)
    if truncated:
        paths.append("…")
    return paths


def render_plan(pipeline: Pipeline) -> list[str]:
    lines = [f"pipeline: {pipeline.name} ({len(pipeline.steps)} step"
             f"{'s' if len(pipeline.steps) != 1 else ''})"]
    if pipeline.description:
        lines.append(f"  {pipeline.description}")
    if pipeline.task_class:
        lines.append(f"  class: {pipeline.task_class}")
    if pipeline.params:
        lines.append("  params:")
        for p in pipeline.params:
            bits = []
            if p.required:
                bits.append("required")
            if p.default:
                bits.append(f"default={p.default}")
            if p.enum:
                bits.append("one of " + "|".join(p.enum))
            if getattr(p, "kind", ""):
                if p.kind == "file":
                    bits.append("a file on this box")
                elif p.kind == "folder":
                    bits.append("a folder on this box")
                elif p.kind == "new-name":
                    under = getattr(p, "under", None) or []
                    bits.append("a new name, free under " + ", ".join(under) if under else "a new name")
                else:
                    bits.append(p.kind)
            meta = f" ({', '.join(bits)})" if bits else ""
            desc = f" — {p.help}" if p.help else ""
            lines.append(f"    {{{{{p.name}}}}}{meta}{desc}")
        for group in getattr(pipeline, "one_of", None) or []:
            lines.append("    give exactly one of: " + " or ".join(f"{n}=" for n in group))
    lines.extend(_render_steps(pipeline, "  ", ""))
    return lines


def _render_each(pipeline: Pipeline, s, sid: str, indent: str, number: str, tag: str) -> list[str]:
    """J5b: an each block — its list, what it binds, and its body indented,
    numbered ``<n>.<m>``, with the body's own edges and paths."""
    from .model import EACH_MAX_ITEMS
    from .parse import body_pipeline

    spec = s.each or {}
    name = spec.get("as") or "item"
    over = spec.get("over") or ""
    src = f"{over} (its {spec['field']!r} list)" if spec.get("field") else over
    coe = " (an item that fails is recorded; the next one runs)" if s.continue_on_error else ""
    lines = [f"{indent}{number}.{tag} [each {name}] over {src} — one item at a time, "
             f"in order, at most {EACH_MAX_ITEMS}{coe}"]
    pad = indent + "    "
    out = (f"{{{{steps.{spec['collect']}.output}}}} of each item" if spec.get("collect")
           else "each item's last output")
    lines.append(f"{pad}binds {{{{{name}}}}} · {{{{{name}.<field>}}}} · {{{{{name}.index}}}} · "
                 f"{{{{{name}.count}}}} · {{{{each.prev.<id>.output}}}}")
    lines.append(f"{pad}output: a JSON list of {out}")
    if spec.get("sha"):
        lines.append(f"{pad}pinned: the list's sha256 must be {spec['sha']} (else the block fails by name)")
    _ids = [st.id or str(j) for j, st in enumerate(pipeline.steps, 1)]
    body = body_pipeline(pipeline, s, _ids)
    lines.extend(_render_steps(body, pad, f"{number}."))
    return lines


def _render_steps(pipeline: Pipeline, indent: str, prefix: str) -> list[str]:
    """The step lines (and edges and paths) of a pipeline, or of an each
    block's body (``indent`` deeper, numbered ``prefix<n>``)."""
    lines: list[str] = []
    _id_to_index, step_ids = step_index_maps(pipeline)
    pad = indent + "    "
    for i, s in enumerate(pipeline.steps, 1):
        sid = step_ids[i - 1]
        tag = f" [{sid}]" if sid != str(i) else ""
        num = f"{prefix}{i}"
        if s.is_split():
            lines.append(f"{indent}{num}.{tag} [split] {', '.join(s.split)}")
            lines.append(f"{pad}policy {s.policy} → join {s.join}")
            continue
        if s.kind == KIND_EACH:
            lines.extend(_render_each(pipeline, s, sid, indent, num, tag))
            continue
        once = " (once)" if s.once else ""
        if s.retry:
            once += f" (retry {','.join(s.retry['on'])} every {s.retry['every']} for {s.retry['for']})"
        if s.kind == KIND_SEAT:
            if not s.retry:
                from xlii.job_steps import SEAT_STEP_RETRY as d

                once += f" (retry {','.join(d['on'])} every {d['every']} for {d['for']}, the default)"
            lines.append(f"{indent}{num}.{tag} [seat {s.seat}]{once} receives exactly:")
            lines.extend(f"{pad}│ {ln}" for ln in (s.body or "").splitlines() or [""])
            continue
        if s.kind == KIND_OWNER:
            lines.append(f"{indent}{num}.{tag} [owner] asks you: {s.body}")
            show = (s.owner or {}).get("show") or ""
            if show:
                lines.append(f"{pad}shows you: {show}")
            continue
        if s.kind == KIND_WAIT:
            w = s.wait or {}
            lines.append(f"{indent}{num}.{tag} [wait] looks: {s.body}")
            lines.append(f"{pad}until {'|'.join(w.get('until') or [])} · every {w.get('every')} · for {w.get('for')}")
            continue
        lines.append(f"{indent}{num}.{tag} [{s.kind}]{once} {s.raw or s.body}")
        if s.kind == KIND_SHELL and (s.on_success or s.on_failure):
            succ = s.on_success or "(next)"
            fail = s.on_failure or "(stop)"
            lines.append(f"{pad}on success → {succ} · on failure → {fail}")
    by_from = edges_by_from(pipeline)
    maxes = {(e.from_id, e.branch): (f"{{{{{e.max_param}}}}} (default {e.max})" if e.max_param else e.max)
             for e in pipeline.edges if e.max}
    per = "per item" if pipeline.each_depth else "per entry"   # a body's loop counts start again each item
    for sid in step_ids:
        outs = by_from.get(sid)
        if not outs:
            continue
        arms = ", ".join(f"{branch} → {target}" + (f" (loop, max {maxes[(sid, branch)]} {per})"
                                                    if (sid, branch) in maxes else "")
                         for branch, target in sorted(outs.items()))
        lines.append(f"{pad}verdict edges [{sid}]: {arms}")
    # T+P4 — path preview: the distinct routes control can take (branching pipes).
    if pipeline_has_branching(pipeline):
        routes = enumerate_paths(pipeline)
        if routes:
            shown = [r for r in routes if r != "…"]
            suffix = "+" if routes and routes[-1] == "…" else ""
            lines.append(f"{indent}paths ({len(shown)}{suffix}):")
            for r in routes:
                lines.append(f"{indent}  • {r}")
    return lines
