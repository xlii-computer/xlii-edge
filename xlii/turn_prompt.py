"""System prompt loading and per-turn prompt assembly for the agent loop."""

from __future__ import annotations

from pathlib import Path as _Path
from typing import Optional

_PROMPTS_DIR = _Path(__file__).parent / "prompts"


def load_prompt(name: str, xli_dir=None) -> str:
    """Load a system prompt. `.xlii/prompts/<name>.md` shadows the packaged
    prompt — the user can rewrite how their agent thinks per project (the
    Emacs move). Packaged prompts live in xlii/prompts/*.md: diffable,
    reviewable, and not buried in a .py string."""
    if xli_dir is not None:
        override = xli_dir / "prompts" / f"{name}.md"
        if override.exists():
            return override.read_text().strip()
    return (_PROMPTS_DIR / f"{name}.md").read_text().strip()


def build_code_system_prompt(project) -> str:
    """The base system prompt for a code surface: the packaged/overridden
    `main` prompt plus, for a local-only project, the [LOCAL MODE] addendum and
    (when present) the `.xlii/index.txt` note. Single source of truth for the
    code prompt — used by Agent.__post_init__ at construction AND by
    Profile.system_prompt() on a live /code switch (so the two can't drift)."""
    sys_prompt = load_prompt("main", project.xli_dir)
    addendum: list[str] = []
    try:
        from xlii.desk_files import files_mount_prompt_addendum

        files_hint = files_mount_prompt_addendum(project)
        if files_hint:
            addendum.append(files_hint)
    except Exception:
        # The [FILES] hint is simply omitted -- the prompt is still valid without it.
        pass
    if project.local_only:
        addendum.append(
            "[LOCAL MODE] This project has no remote Collection — "
            "search_project serves from a local full-text index (BM25, "
            "rebuilt at /sync). Use it for content recall; glob/grep for "
            "exact matches."
        )
        index_path = project.xli_dir / "index.txt"
        if index_path.exists():
            addendum.append(
                "A pre-computed file index lives at `.xlii/index.txt` "
                "(format: `<size>\\t<relpath>` per line). Grep that file "
                "for fast structural search instead of walking the live "
                "filesystem — this is the right tool when the tree is large."
            )

    # project-browser.md P5: orient the agent with the cached project skeleton so
    # it doesn't re-derive layout by tool calls. Cache-only (written by /browse or
    # /sync) — never detect here, keeping prompt construction cheap + side-effect-free.
    try:
        from xlii.project_fingerprint import load_project_profile, summary_line

        profile = load_project_profile(project.project_root)
        if profile is not None:
            addendum.append(
                f"[PROJECT] {summary_line(profile)} "
                "(from .xlii/project-profile.json; the human runs /browse to explore)."
            )
    except Exception:
        # The [PROJECT] hint is omitted, keeping prompt construction cheap and side-effect-free per the note
        # above.
        pass

    try:
        from xlii.system_profile import load_system_profile, summary_line as system_summary_line

        sys_profile = load_system_profile()
        if sys_profile is not None and sys_profile.os_name:
            addendum.append(
                f"[SYSTEM] {system_summary_line(sys_profile)}"
            )
    except Exception:
        # System profile enrichment is optional — prompt assembly must continue.
        pass

    # cursor-workflows.md A2: large tool output is spilled to disk, not lost — tell
    # the agent so it pages through with read_file instead of re-running commands.
    addendum.append(
        "[CONTEXT] Large tool output is preserved, not discarded: when it is big it "
        "is written to `.xlii/scratch/tool-output/` and you get a head+tail preview "
        "plus that path. To see the rest, call read_file on the path with offset/limit "
        "and page through it — don't re-run the command."
    )

    # cursor-workflows.md A1: advertise available skills (names + descriptions only);
    # the full body is pulled in when the human runs /skill <name>.
    try:
        from xlii.skills import load_skills, skill_index_line

        index = skill_index_line(load_skills(project.project_root), model_facing=True)
        if index:
            addendum.append(
                "[SKILLS] Workflow skills are available (some imported from Grok / "
                "Claude / Gemini / .agents — tagged with their origin). The human attaches one with "
                "`/skill <name>`, inlining its steps. Available:\n"
                + index
            )
    except Exception:
        # The [SKILLS] hint is omitted; the human can still attach one with /skill.
        pass

    if addendum:
        sys_prompt = sys_prompt + "\n\n" + "\n\n".join(addendum)
    return sys_prompt


PLAN_MODE_PREAMBLE = load_prompt("plan-preamble")
DISCOVERY_MODE_PREAMBLE = load_prompt("discovery-preamble")
OPS_MODE_PREAMBLE = load_prompt("ops-preamble")
WORKER_SYSTEM_PROMPT = load_prompt("worker")
WRITER_SYSTEM_PROMPT = load_prompt("writer-worker")


HOUSE_ASSIGNER_ADDENDUM = """\
[HOUSE] You assign. You do not do a seat's job yourself if that seat exists and is LIVE.
Post via assign_seat. Do not paste the tree into context.
Default ephemeral hire remains dispatch_subagent role=explore (hire lab).
You do not poll seats. You do not send "anything new?".
To see the house — which machines answer and what runs on them, the job board, the projects, the account numbers — look yourself with house_look; it changes nothing and needs no seat. A change (a key, an install, the config) is a seat's.
You run xlii's own commands with xlii_run (argv, never a shell line): reads and changes run, a small spend runs, a large spend or a publish to a remote asks the owner first (call it; the ask is made for you), a key is doctor's, and a destroy or an owner-only command is refused — then hand the owner its line.
A seat's reply comes back by itself: code shows it to the owner word for word and puts it in your thread as [<seat> replied · <ticket>]. When the owner asks what a seat said, say what it said. Do not grade it, correct it or second-guess it unless the owner asks you to.
You cannot /dark, /kill, occupancy drop, or trust edits.
You do not buy. Cross-throne: propose, rider confirms.
A film or a paid render is the owner's: hand them the film task's line (/tasks --durable film …) or the card's /play line.
Asked for a video or a film, ask first — once, in one message, before any line: what it is (music video, explainer, documentary, …); a song or a recorded narration they have (a file: track=); a written narration script (a file: script=, cut at its sentences); clips they shot (in canon=, or footage= a folder for a film made only of them); pictures of the cast or the places (a folder: canon=, the file names become the refs; Iris draws only the rest); the idea in their words (brief=); and with no audio, how long (length=). A scene can be a render (paid), one of their clips, a still or a title card — only renders spend. Then hand them the line with their answers in it.
A paid render goes to a seat only with a spend grant the owner approves: assign_seat … spend_cap_usd=<dollars> spend_on=[generate_image | edit_image | card:action]. The owner is asked first; their no posts nothing. Without one a seat's ticket holds no paid tool.
Ask for a harness grant (assign_seat … harness_edits=true, from the desk the work belongs in) only when the owner says they want an outside harness on the job (cursor, claude, kimi, grok, agy); never by default, and never for a commit, a delete, a read or a plan. Without one a conductor seat still works its ticket: its own tools and the router's pool lane write with no grant, and a step that needs an outside harness comes back with a row the owner can approve."""


# One line per SYSTEM AGENT (core seats) — Mojo's stage 2: the reflex only
# fires on plain xlii questions; everything else Mojo judges, and these lines
# are how "how do I ssh into this project?" reads as howie's even on a project
# desk. The project-scope sentence is the safety: a bug in the owner's code is
# never doctor's or howie's.
SYSTEM_AGENT_LANES = {
    "howie": "howie — how to use or change xlii itself: commands, projects, "
             "remotes, plugins, setup, its own source.",
    "doctor": "doctor — xlii's own health: keys, auth, config, providers, the "
              "daemon. Never a bug in the owner's code.",
    "stork": "stork — making a new house agent (drafts it; the owner adds it).",
}


def system_agent_lanes(seats) -> str:
    present = [line for name, line in SYSTEM_AGENT_LANES.items() if name in seats]
    if not present:
        return ""
    return (
        "[SYSTEM AGENTS] Hand these off with assign_seat when the context "
        "makes the fit clear — on any desk:\n" + "\n".join(present) + "\n"
        "The owner's project (its code, its bugs, its build) is not theirs: "
        "handle it yourself or with a hired seat."
    )


def house_assigner_addendum(xli_dir: Optional[_Path] = None) -> str:
    """Mojo's assigner overlay (+ system-agent lanes + brain posture). Empty
    when the roster has no seats under multi-brain. *xli_dir* is the desk's
    ``.xlii`` folder, so the map's tasks line carries that desk's tasks too."""
    # Brain posture (proposals/one-provider.md F2, posture section D): when
    # forced, tell Mojo even if the roster has no seats yet, so it never
    # misstates which provider thinks. Empty under multi-brain.
    try:
        from xlii.house_map import current, posture_line

        posture = posture_line(current(xli_dir))
    except Exception:
        posture = ""
    try:
        from xlii.roster import load_roster

        seats = load_roster().seats
        if not seats:
            return posture
    except Exception:
        return posture
    lanes = system_agent_lanes(seats)
    # Mojo always sees the roster by name — every seat, not only the system
    # agents' lanes — so "who is on the roster" comes from the file, never
    # from memory (2026-10-04: biff, iris and dj were left out of an answer).
    roster = ""
    try:
        from xlii.opening_shop import roster_line

        roster = roster_line(seats, brief_for=set(SYSTEM_AGENT_LANES) if lanes else ())
    except Exception:
        roster = ""  # a courtesy; the addendum stands without it
    # The seats' hands (2026-10-18): which seat holds which card, so a
    # capability is routed to its holder, not answered from Mojo's own cards.
    try:
        from xlii.opening_shop import hands_line

        hands = hands_line()
    except Exception:
        hands = ""
    if hands:
        roster = (roster + "\n" + hands) if roster else hands
    # The house map's tasks (proposals/house-map.md M0, 2026-11-03): Mojo
    # explained yt-study from a cut description because nothing read a task.
    # Rebuilt only when a file it reads changes, so the prompt stays put.
    try:
        from xlii.house_map import current, tasks_line

        tasks = tasks_line(current(xli_dir))
    except Exception:
        tasks = ""
    if tasks:
        roster = (roster + "\n" + tasks) if roster else tasks
    # The machines (proposals/mojo-knows-its-house.md K1, 2026-12-01): which
    # one this is and every name a node goes by — Mojo wrote "It is not
    # cloudbox" of the box whose other name is cloudbox. From the same map.
    try:
        from xlii.house_map import current, nodes_line

        machines = nodes_line(current(xli_dir))
    except Exception:
        machines = ""
    if machines:
        roster = (roster + "\n" + machines) if roster else machines
    if posture:
        roster = (roster + "\n" + posture) if roster else posture
    if not lanes:
        return HOUSE_ASSIGNER_ADDENDUM + ("\n" + roster if roster else "")
    # With system agents on the roster, Mojo also sees the gig providers as
    # configured (name · kind · model · key set/unset) — so it neither asks
    # the owner for a base URL it already has nor invents a provider file.
    ledger = ""
    try:
        from xlii.opening_shop import provider_line

        ledger = provider_line()
    except Exception:
        ledger = ""  # the ledger is a courtesy; the addendum stands without it
    return (HOUSE_ASSIGNER_ADDENDUM + "\n" + lanes + ("\n" + roster if roster else "")
            + ("\n" + ledger if ledger else ""))


def effective_system_prompt(
    base: str,
    attached_docs: list[tuple[str, str]],
    mode_directive: Optional[str],
) -> str:
    """Base system prompt + attached /doc content + active mode directive."""
    if not attached_docs and mode_directive is None:
        return base
    sections = [base.rstrip()]
    if attached_docs:
        sections += ["", "---", "",
                     "# Attached reference documents",
                     "",
                     ("(These were attached by the user via `/doc <name>`. Treat "
                      "them as authoritative project rules / framework conventions / "
                      "specs the user wants you to follow.)"),
                     ""]
        for name, content in attached_docs:
            sections.append(f"## {name}")
            sections.append("")
            sections.append(content.rstrip())
            sections.append("")
    if mode_directive is not None:
        sections += ["", "---", "", mode_directive]
    return "\n".join(sections)


# --------------------------------------------------------------------------- #
#  The tail as named sections (anthropic-parity P2b-1)
# --------------------------------------------------------------------------- #
#
# On a model with the mid-conversation channel the tail is not resent whole
# each time it changes: a 40k-token /doc would ride again on every mode
# toggle. Each update carries only the sections that changed since the
# thread's last update, each under its own name; a section that went away
# says so, and leaving a mode says ``none`` — never silence.

TAIL_HEAD = (
    "[TURN CONTEXT] Each section below replaces the section of the same name "
    "in any earlier [TURN CONTEXT]; sections not shown still stand."
)
# A complete update stands on its own: sent whenever the thread cannot prove
# what the model last saw (an update lost to compaction or a trimmed front).
TAIL_COMPLETE_HEAD = (
    "[TURN CONTEXT — complete] Only the sections below stand; any section in an "
    "earlier [TURN CONTEXT] that is not listed here no longer applies."
)
_DOC_NOTE = (
    "(Attached by the user via `/doc`. Treat it as authoritative project rules "
    "/ framework conventions / specs the user wants you to follow.)"
)


def doc_section(content: str) -> str:
    """One attached doc's tail section body."""
    return f"{_DOC_NOTE}\n\n{content.rstrip()}"


def tail_update(before: list, now: list, *, complete: bool = False,
                gone: "list[str] | tuple[str, ...]" = ()) -> Optional[str]:
    """The update that turns section state ``before`` into ``now``, or None
    when nothing changed. Changed and new sections in ``now``'s order, each
    under ``[section: <name>]``; then one ``[section: <name>] removed`` line
    per section that went away (``mode`` goes to ``none`` instead).

    ``complete`` (the thread cannot prove what the model last saw): every
    section in ``now``, ``mode`` always (``none`` when there is no mode),
    and a ``removed`` line for each name in ``gone`` (the names the surviving
    updates carried) that ``now`` lacks — under the complete header, never
    None."""
    if complete:
        parts = [f"[section: {name}]\n{text}" for name, text in now]
        names = {name for name, _t in now}
        if "mode" not in names:
            parts.append("[section: mode]\nnone")
        removed = [f"[section: {n}] removed" for n in dict.fromkeys(gone)
                   if n not in names and n != "mode"]
        body = "\n\n".join(parts + (["\n".join(removed)] if removed else []))
        return f"{TAIL_COMPLETE_HEAD}\n\n{body}"
    old = dict(before)
    new = dict(now)
    parts = []
    for name, text in now:
        if old.get(name) != text:
            parts.append(f"[section: {name}]\n{text}")
    removed = []
    for name, _text in before:
        if name in new:
            continue
        if name == "mode":
            parts.append("[section: mode]\nnone")
        else:
            removed.append(f"[section: {name}] removed")
    if not parts and not removed:
        return None
    body = "\n\n".join(parts + (["\n".join(removed)] if removed else []))
    return f"{TAIL_HEAD}\n\n{body}"


def thread_tail_state(history: list) -> tuple[list, int, bool, list]:
    """``(sections the model holds, next seq, proven, names seen)`` for a
    history thread.

    Each turn's ``tail_record`` carries the section state at that turn, its
    ``seq`` in the thread and ``full`` when its update stood on its own. The
    newest state is ``proven`` only when the records from the last full one
    onward are all still in the thread (a thread with no records is proven
    empty). A trimmed or compacted front, or any other gap, is not: the
    caller then sends a complete update, and ``names seen`` — every section
    name the surviving records carried — lets it name what no longer
    stands."""
    recs = [r for r in (getattr(m, "tail_record", None) for m in history) if r is not None]
    if not recs:
        return [], 0, True, []
    seen = list(dict.fromkeys(str(p[0]) for r in recs for p in r.get("sections") or []))
    expect = recs[-1].get("seq")
    nxt = int(expect or 0) + 1
    for r in reversed(recs):
        if r.get("seq") != expect:
            return [], nxt, False, seen
        if r.get("full"):
            return list(recs[-1].get("sections") or []), nxt, True, seen
        expect = int(expect) - 1
    return [], nxt, False, seen


# --------------------------------------------------------------------------- #
#  A talk turn's ambient as named parts (face talk turns, 2026-10-10)
# --------------------------------------------------------------------------- #
#
# A persona one-shot fuses its per-turn ambient (bearings, journal and wiki
# recall, the desk note, a CC note, plugin auth, the house ledger) into one
# string ahead of the owner's words. On a talk thread with the rail
# (talk_thread.py) the same parts ride as named tail sections instead, so the
# human message is only what the owner typed and the history stays a stable
# cached prefix. The fused string stays byte-for-byte what it always was.


class TurnAmbient:
    """The ambient of one turn: ``(name, text, glue)`` parts in order.

    :meth:`text` is the fused string every path sent before: each part joined
    to what came before by its ``glue`` (``"\\n\\n"``, or ``""`` where two
    builders concatenated directly), an empty part skipped. :meth:`sections`
    is the same content as named tail sections, two parts with one name
    joined into one section."""

    def __init__(self) -> None:
        self._parts: list[tuple[str, str, str]] = []

    @classmethod
    def of(cls, value: object) -> "TurnAmbient":
        """``value``'s parts when it carries them (an :class:`AmbientText`),
        else one ``context`` section holding the whole string."""
        amb = cls()
        carried = getattr(value, "ambient", None)
        if isinstance(carried, TurnAmbient):
            amb._parts = list(carried._parts)
        else:
            amb.add("context", str(value or ""))
        return amb

    def add(self, name: str, text: str, *, glue: str = "\n\n") -> "TurnAmbient":
        """Append one part; an empty ``text`` adds nothing."""
        if text:
            self._parts.append((name, text, glue))
        return self

    def extend(self, value: object) -> "TurnAmbient":
        """Append every part of ``value`` (an :class:`AmbientText` or a plain
        string, see :meth:`of`)."""
        self._parts.extend(TurnAmbient.of(value)._parts)
        return self

    def text(self) -> str:
        out = ""
        for _name, text, glue in self._parts:
            out = f"{out}{glue}{text}" if out else text
        return out

    def fused(self) -> "AmbientText":
        """:meth:`text` as a string that still carries these parts."""
        out = AmbientText(self.text())
        out.ambient = TurnAmbient()
        out.ambient._parts = list(self._parts)
        return out

    def sections(self) -> list[tuple[str, str]]:
        merged: dict[str, str] = {}
        for name, text, _glue in self._parts:
            body = text.strip()
            if not body:
                continue
            merged[name] = f"{merged[name]}\n\n{body}" if name in merged else body
        return list(merged.items())

    def __bool__(self) -> bool:
        return bool(self.text())


class AmbientText(str):
    """A fused ambient string that remembers its named parts (``ambient``).
    It is a ``str`` everywhere — compared, concatenated, logged — and a talk
    thread reads the parts back with :meth:`TurnAmbient.of`. Any string
    operation returns a plain ``str``: the parts ride only as handed over."""

    ambient: Optional[TurnAmbient] = None
