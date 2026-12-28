"""Task engine model: errors, dataclasses, and grammar constants."""

from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

# The public surface. The underscore names are imported by name from other
# modules (a package façade, a mixin, a test) — cross-module API in a private
# spelling. Listing them here says so; CodeQL reads __all__.
__all__ = [
    "_CHECKPOINT_UNSET",
    "_CONSOLE_SWAP_LOCK",
    "_TASKS_DEFAULTS",
    "DEFAULT_CARRY_MAX_CHARS",
    "EACH_MAX_DEPTH",
    "EACH_MAX_ITEMS",
    "EACH_SOURCE_MAX_BYTES",
    "Edge",
    "Emitter",
    "FOLDER_NAME_RE",
    "JOIN_POLICIES",
    "KIND_AGENT",
    "KIND_EACH",
    "KIND_OWNER",
    "KIND_SEAT",
    "KIND_SHELL",
    "KIND_SLASH",
    "KIND_WAIT",
    "LOOP_MAX",
    "Param",
    "PARAM_KINDS",
    "PARAM_NAME_RE",
    "PIPE_SEP",
    "Pipeline",
    "PipelineOutcome",
    "PREV_TOKEN",
    "RAW_TOKEN",
    "RESERVED_PARAM_NAMES",
    "RUNS_DIRNAME",
    "Step",
    "STEP_ID_RE",
    "StepOutcome",
    "SYSTEM_TASK_CLASS",
    "TASK_CLASS_RE",
    "TaskError",
    "TaskNotFound",
    "TaskParseError",
    "TASKPLUS_CONTROL_FIELDS",
    "TASKPLUS_NON_GOALS",
    "TASKPLUS_TRAILER_PREFIX",
    "TaskRun",
    "TASKS_DIRNAME",
]

_CONSOLE_SWAP_LOCK = threading.RLock()

# --------------------------------------------------------------------------- #
#  Grammar constants
# --------------------------------------------------------------------------- #

PIPE_SEP = "|>"           # the "fat pipe" — distinct from shell `|` so a step
#                           may itself contain a normal shell pipe unambiguously.
PREV_TOKEN = "{{prev}}"   # safe handle: shell-quoted in shell steps, raw elsewhere.
RAW_TOKEN = "{{prev:raw}}"  # explicit opt-in to raw (word-splitting) substitution.

KIND_SHELL = "shell"
KIND_AGENT = "agent"
KIND_SLASH = "slash"
# Durable jobs J5 (teamwork trees): a seat answers (``seat = "scribe"`` beside
# ``ask``), the owner says yes or no (``owner = { ask, show }``), the runner
# parks and polls an observe-class look (``wait = { poll, until, every, for }``).
KIND_SEAT = "seat"
KIND_OWNER = "owner"
KIND_WAIT = "wait"
# J5b (the film's scenes): an ``each`` block runs its own nested steps once per
# item of a JSON list, in order — ``each = { over, as }`` + ``[[step.steps]]``.
KIND_EACH = "each"

# An each block runs at most this many items (more fails by name at run time),
# nests at most this deep, and reads a list file of at most this size.
EACH_MAX_ITEMS = 200
EACH_MAX_DEPTH = 2
EACH_SOURCE_MAX_BYTES = 1_000_000

# A loop edge (``[[edge]] … max = N``) may be taken at most this many times.
LOOP_MAX = 20

# The Task+ split/join control-flow fields (now live on :class:`Step` as of T+P3).
# T+P1: per-step ``on_success`` / ``on_failure`` + optional ``id`` on :class:`Step`.
# T+P2: :class:`Edge` tables + agent ``TASK+`` trailer routing on :class:`Pipeline`.
# T+P3: ``split`` / ``join`` (+ ``policy``) fan-out/fan-in on :class:`Step`.
# Inline ``|>`` stays linear-only (branching is TOML-only).
TASKPLUS_CONTROL_FIELDS = frozenset({
    "split",
    "join",
})

TASKPLUS_TRAILER_PREFIX = "TASK+ "

# Join policies (T+P3). ``all`` — every branch must succeed (a quality gate);
# ``any`` — succeed if any branch does; ``first_ok`` — succeed if any does and
# carry only the first successful branch.
JOIN_POLICIES = frozenset({"all", "any", "first_ok"})

STEP_ID_RE = re.compile(r"^[a-z0-9-]+$")

# Declared task-param names (TOML ``[params.<name>]``). ``prev`` is reserved: it
# is the implicit carry (arg #0), so a param may not shadow it.
PARAM_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
RESERVED_PARAM_NAMES = frozenset({"prev"})
# Optional TOML ``kind`` on a param (2026-10-18, the film's first live run):
# ``file`` — a local file, refused at post unless it is a readable regular
# file (a relative path read from the desk the job runs in, ``~`` expanded);
# ``number`` — a number above zero. Unset = any text.
# ``new-name`` (2026-10-18, a film re-posted under a used name): a name — letters,
# digits, ``.`` ``_`` ``-`` — refused at post when ``<under>/<name>`` already
# exists for any folder of the param's ``under`` list (desk-relative), so a job
# never starts on a name whose files a card will refuse to write over.
PARAM_KINDS = frozenset({"file", "folder", "number", "new-name"})
# Optional TOML ``class`` on a pipeline. ``system`` is the product/ops class
# (new-folder, later remotes…) — users can set the same on their own copies.
TASK_CLASS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SYSTEM_TASK_CLASS = "system"
FOLDER_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Documented non-goals (T+P0). Kept as data so tests can pin the contract.
TASKPLUS_NON_GOALS = (
    "replace /loop or /rail",
    "visual BPMN editor",
    "cross-project workflow server",
    "implicit AI-chosen edges without trailer/schema",
    "make every stock task a graph",
    "unbounded retries inside a pipe",
    "a back-edge without a max",
)

TASKS_DIRNAME = "tasks"   # under .xlii/
RUNS_DIRNAME = ".runs"    # under .xlii/tasks/

# Default truncate-on-inject budget; the FULL carry is always persisted/returned,
# only what gets injected into the *next* step is trimmed (an agent step handed
# 2 MB of stdout would otherwise blow the context budget).
DEFAULT_CARRY_MAX_CHARS = 20_000

_TASKS_DEFAULTS: dict[str, Any] = {
    "keep_going": False,
    "confirm_shell": True,
    "carry_max_chars": DEFAULT_CARRY_MAX_CHARS,
    "agent_step_model": None,
}


# --------------------------------------------------------------------------- #
#  Errors
# --------------------------------------------------------------------------- #

class TaskError(Exception):
    """Base error for the tasks engine."""


class TaskParseError(TaskError):
    """A pipeline (inline or TOML) is malformed."""


class TaskNotFound(TaskError):
    """A named saved pipeline does not exist."""


# --------------------------------------------------------------------------- #
#  Model
# --------------------------------------------------------------------------- #

@dataclass
class Step:
    """One pipe stage. ``body`` is the executable text:

    - shell → the command line
    - agent → the prompt (no leading ``?``)
    - slash → the full ``/command …`` line
    """

    kind: str
    body: str
    raw: str = ""
    continue_on_error: bool = False
    id: str = ""
    on_success: str = ""
    on_failure: str = ""
    # T+P3 split/join: a split step runs its ``split`` branch ids concurrently,
    # then continues at ``join``. ``policy`` decides success (all/any/first_ok).
    # A step with a non-empty ``split`` executes no body of its own.
    split: list[str] = field(default_factory=list)
    join: str = ""
    policy: str = "all"
    # T+P5 typed-verdict routing (jev): a slash step (a ``jev.*`` plugin call)
    # can route to a branch off its TYPED output — no writer in the loop. The
    # ``route`` map names which answer to read and how to map it to an edge:
    #   {answer}                              — which named answer in Jev's
    #                                            ``answers`` map to route on.
    #   choice answer  → the ``choice`` key IS the branch (name edges to match);
    #                    optional ``min_confidence`` fails closed below it.
    #   noul / score   → ``threshold`` + ``above`` / ``below`` branch names.
    # Deterministic + fail-closed (unresolvable verdict = routing failure, same
    # guarantee as the agent ``TASK+`` trailer). Empty = no typed routing.
    route: dict = field(default_factory=dict)
    # Durable jobs J0: a ``once`` step runs at most once per run. Its output is
    # recorded on the run; a resume reuses it, and a step that started without
    # recording one (killed mid-step) fails by name instead of running again.
    once: bool = False
    # Durable jobs J1: a bounded retry — {"on": [classes], "every": "20m", "for": "24h"}.
    # A shell step that fails with a listed class (exit 75, or a last line
    # ``xlii: retry <s> <class>``) waits and runs again in a durable job; the
    # total wait is capped by ``for``. Empty = no retry.
    retry: dict = field(default_factory=dict)
    # Durable jobs J5: the seat a ``seat`` step asks (a roster name, or one
    # ``{{param}}``); ``body`` is the ask.
    seat: str = ""
    # J5: an owner step — {"ask": "…", "show": "…"}; ``body`` is the ask.
    owner: dict = field(default_factory=dict)
    # J5: a park-and-poll step — {"poll": "/play …", "until": [...], "every", "for"};
    # ``body`` is the poll line.
    wait: dict = field(default_factory=dict)
    # J5 review (M2): False keeps the step's words out of the run — the carry
    # stays what fed it and nothing of the output is kept (porter's tell).
    keep_output: bool = True
    # J5b: an each block — {"over", "as", "field", "collect"}; its body runs
    # once per item, in order (``each_steps`` / ``each_edges``).
    each: dict = field(default_factory=dict)
    each_steps: list = field(default_factory=list)   # list[Step]
    each_edges: list = field(default_factory=list)   # list[Edge]

    def is_split(self) -> bool:
        return bool(self.split)

    def has_route(self) -> bool:
        return bool(self.route)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Step":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        kw = {k: v for k, v in d.items() if k in known}
        kw["each_steps"] = [s if isinstance(s, Step) else Step.from_dict(s)
                            for s in (kw.get("each_steps") or [])]
        kw["each_edges"] = [e if isinstance(e, Edge) else Edge.from_dict(e)
                            for e in (kw.get("each_edges") or [])]
        return cls(**kw)


@dataclass
class Edge:
    """A Task+ branch arm (TOML ``[[edge]]``). An agent, a jev route, an owner
    step (``yes`` / ``no``) or a wait step (its ``until`` word) names the branch.
    ``max`` (J5) makes it a bounded loop: an edge back to an earlier step, taken
    at most ``max`` times in a run; the next time fails the run by name."""

    from_id: str
    branch: str
    to_id: str
    max: int = 0
    # ``max = "{{param}}"`` (grok-film G3: the film's ``max_rerolls``): ``max``
    # holds the param's default, and the value bound when the task is posted wins
    max_param: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Edge":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Param:
    """A declared task parameter (TOML ``[params.<name>]``). A value *binds* into
    a ``{{name}}`` token; it never computes. ``{{prev}}`` is the implicit arg #0."""

    name: str
    required: bool = False
    default: str = ""
    enum: list[str] = field(default_factory=list)
    help: str = ""
    kind: str = ""        # "" | "file" | "number" | "new-name" (PARAM_KINDS), checked when the task is posted
    # ``kind = "new-name"``: the desk-relative folders a name must be free under
    under: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Param":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Pipeline:
    name: str
    steps: list[Step]
    description: str = ""
    edges: list[Edge] = field(default_factory=list)
    params: list[Param] = field(default_factory=list)
    task_class: str = ""  # TOML ``class`` — ``system`` is the product/ops class
    # TOML ``one_of = [["track", "length"]]``: of each group exactly one param is
    # given a value when the task is posted (the film: its track, or its length)
    one_of: list = field(default_factory=list)
    # J5b: set on an each block's body (see :func:`xlii.tasks.parse.body_pipeline`):
    # the ids of the enclosing levels, how deep it is, the enclosing ``as`` names.
    outer_ids: list = field(default_factory=list)
    each_depth: int = 0
    each_names: list = field(default_factory=list)


@dataclass
class StepOutcome:
    index: int            # 1-based
    kind: str
    resolved: str         # the command/prompt actually executed (post-substitution)
    carry: str            # full text output of this step
    ok: bool
    detail: str = ""      # exit/err note when not ok
    blocked: bool = False  # the security gate refused it


@dataclass
class PipelineOutcome:
    steps: list[StepOutcome]
    carry: str
    ok: bool                       # False if a non-continue step failed/blocked
    had_errors: bool = False       # any step not ok (even if --keep-going carried on)
    failed_index: Optional[int] = None  # 0-based index of the stopping step
    # Durable jobs J1: set when the run stopped on a step that asked to be tried
    # later — {"step", "class", "after", "error", "every", "for"} — and a durable
    # runner should wait instead of failing.
    retry: Optional[dict] = None
    # Durable jobs J3: set when the run stopped at a gate that needs the owner —
    # {"step", "kind", "split", "command", "sha", "reason"} — and a durable runner
    # should wait on the owner instead of failing (decision 8). An owner step
    # (J5) sets it too, with kind "question".
    owner: Optional[dict] = None
    # Durable jobs J5: set when a wait step's look did not answer one of its
    # ``until`` words yet — {"step", "poll", "answer", "every", "for"} — and a
    # durable runner should wait ``every`` and look again.
    poll: Optional[dict] = None


@dataclass
class TaskRun:
    """Persisted run state for ``/tasks resume`` (mirrors LoopController.load/save)."""

    version: int = 1
    name: str = "inline"
    run_id: str = ""
    created_at: str = ""
    updated_at: str = ""
    status: str = "active"   # active | done | failed | cancelled
    cursor: int = 0          # 0-based index of the NEXT step to run
    cursor_id: str = ""      # step id at cursor (stable resume anchor; D6)
    carry: str = ""          # carry after the last completed step
    carry0: str = ""
    keep_going: bool = False
    last_error: str = ""
    steps: list[dict] = field(default_factory=list)  # [{kind, body, ...}]
    edges: list[dict] = field(default_factory=list)  # [{from_id, branch, to_id, max}]
    verdict_routed_to: Optional[int] = None  # selected branch arm to stop after on resume
    untrusted_pending: bool = False  # carry came through an agent step; re-gate the next shell/slash on resume
    args: dict = field(default_factory=dict)  # bound task params, restored on resume so {{name}} still resolves
    split_carries: dict = field(default_factory=dict)  # T+P3: per-branch carries ({{arm.<id>}} on resume)
    once: dict = field(default_factory=dict)  # once steps by id: {"started", "output" | "error"}
    split_done: dict = field(default_factory=dict)  # split id -> branch ids already finished ok (J1)
    loops: dict = field(default_factory=dict)  # "from>branch" -> times taken this entry of its enclosing loop (J5)
    loop_passes: dict = field(default_factory=dict)  # "from>branch" -> times taken in the run, never reset (J5)
    outputs: dict = field(default_factory=dict)  # step id -> output, for {{steps.<id>.output}} (J5)
    untrusted_outputs: dict = field(default_factory=dict)  # step id -> whose words its output is (J5 review)
    carry_untrusted: str = ""  # whose words the carry is ("" = trusted) (J5 review)
    each: dict = field(default_factory=dict)  # each block id -> its items and the current item's run (J5b)
    # "<step>@<pass>" -> a paid /play step's stamp: {"state": "started"|"ran",
    # "sha", "again", "at"} — one owner's yes plays it once (grok-film G3 review H1)
    plays: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TaskRun":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})

    def pipeline(self) -> Pipeline:
        # every declared param is bound on the run (a default included), so its
        # names stand in for the declarations: an each block's list and path
        # read {{param}} on resume too (J5b)
        return Pipeline(
            name=self.name,
            steps=[Step.from_dict(s) for s in self.steps],
            edges=[Edge.from_dict(e) for e in self.edges],
            params=[Param(name=str(k)) for k in (self.args or {})],
        )


Emitter = Callable[..., None]


def _noop(*_a: Any, **_k: Any) -> None:
    return None


_CHECKPOINT_UNSET = object()

