"""The reflex — Mojo's spinal cord for the three system agents.

Stage 1 of Mojo's front door: a cheap, closed decision whether a message is
plainly one of three lanes, so it can be handed straight to a system agent
with its lens already focused:

    howto  → howie   how to use or change xlii
    broken → doctor  xlii's OWN operation is failing (keys, auth, config…)
    newbot → stork   make a new house agent

Everything else — and anything uncertain — is stage 2: Mojo reasons with the
whole context (and can still hand off by judgment, via assign_seat).

The bar is HIGH on purpose. A missed reflex is cheap (Mojo handles it); a
wrong one seizes a conversation that wasn't the agent's. So:

* SUBJECT BEFORE CATEGORY. A category ("how do I", "broken", "make a bot")
  means nothing unless the subject is xlii itself.
* Desk-aware, not folder-aware. On a PROJECT desk the default subject is the
  project: a reflex needs a STRICT xlii signal (xlii by name, a real slash
  command, a system agent's name, seat/roster/vault/daemon…). On HOME (no
  project) a FEATURE noun (project, remote, plugin, key…) is enough.
* Mid-thread, a strict signal is required anywhere — a follow-up like
  "still broken" stays with the conversation it belongs to. And a system
  agent's name only seizes a thread when the owner is TALKING to it
  ("howie, …", "ask howie", "@howie"): "do we get sarah or howie to build
  it?" is a question to Mojo that mentions howie (2026-11-17).
* doctor never takes a code bug; two lanes matching, or a long message,
  means no reflex.

Pure: no model, no I/O — works with no key at all. Jev may later break ties
on what this leaves, never override it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

# Lane → the system agent that owns it.
LANE_SEAT = {"howto": "howie", "broken": "doctor", "newbot": "stork"}
LANE_LABEL = {"howto": "how-to", "broken": "xlii health", "newbot": "new agent"}

# A long message is a request to think, not a reflex.
MAX_REFLEX_CHARS = 280

_W = re.IGNORECASE

# --- categories ------------------------------------------------------------ #

_HOWTO = re.compile(
    r"^\s*(?:how\s+(?:do|can|would|should)\s+i|how\s+to|how\s+does|"
    r"where\s+(?:do|can)\s+i|where\s+is\s+the|"
    r"what(?:'s|\s+is)\s+the\s+(?:command|way|setting)|"
    r"is\s+there\s+a\s+(?:command|way|setting)|can\s+xlii|does\s+xlii|"
    r"can\s+i\s+(?:make|get|set|use|connect|change))\b", _W)

_BROKEN = re.compile(
    r"\b(?:broken|not\s+working|(?:isn|aren|wasn|weren)'?t\s+working|"
    r"stopped\s+working|doesn'?t\s+work|don'?t\s+work|won'?t\s+"
    r"(?:start|load|open|connect|sync)|can'?t\s+(?:connect|log\s*in|sign\s*in|"
    r"reach|load)|failing|fails|failed|error(?:s|ed)?|crash(?:es|ed|ing)?|"
    r"stuck|hangs?|401|403|unauthori[sz]ed|rejected|invalid\s+(?:key|token))\b", _W)

_NEWBOT = re.compile(
    r"\b(?:make|create|build|set\s+up|add|hire|spin\s+up|need|want|give\s+me)\b"
    r"[\w\s,'-]{0,40}?\b(?:agent|bot|seat|assistant|helper)s?\b", _W)

# A code-bug smell: doctor never takes these, even with an xlii word nearby.
_CODE_BUG = re.compile(
    r"\b(?:traceback|stack\s*trace|exception\s+in|my\s+(?:code|script|function|"
    r"test|tests|build|app)|unit\s+test|tests?\s+(?:fail|failing)|compile|"
    r"segfault|syntax\s+error|type\s*error|import\s*error|null\s+pointer)\b", _W)

# --- subject signals ------------------------------------------------------- #

_SYSTEM_NAMES = re.compile(r"\b(?:xlii|mojo|stork|doctor|howie)\b", _W)
_STRICT_NOUNS = re.compile(
    r"\b(?:seats?|roster|house\s+agents?|system\s+agents?|vault|daemon|"
    r"management\s+key|personas?|jid)\b|on\s+my\s+roster", _W)
# Errors xlii itself produces — naming one is naming xlii.
_XLII_ERRORS = re.compile(
    r"could\s+not\s+init\s+persona|management[- ]api|/auth/teams|"
    r"bearer\s+token|help\s+corpus", _W)
_SLASH = re.compile(r"(?:^|\s)/([a-z][\w-]*)")

_FEATURE = {
    "howto": re.compile(
        r"\b(?:projects?|desks?|remotes?|ssh|sftp|ftp|plugins?|tasks?|alias(?:es)?|"
        r"tiers?|modes?|panes?|panels?|journal|wiki|memory|keys?|agents?|face|"
        r"phone|xmpp|sync|collections?|commands?|config|providers?|models?|"
        r"themes?|shortcuts?|scratch|packs?|lint)\b", _W),
    "broken": re.compile(
        r"\b(?:keys?|auth|log\s*in|sign\s*in|config|providers?|models?|daemon|"
        r"xmpp|vault|sync|collections?|face|phone|install|update|path|version|"
        r"account|team|billing|quota|rate\s*limit)\b", _W),
    "newbot": re.compile(r"\b(?:agents?|bots?|seats?|assistants?|helpers?)\b", _W),
}


@dataclass(frozen=True)
class Reflex:
    lane: str        # howto | broken | newbot
    seat: str        # howie | doctor | stork
    why: str         # the signal that fired (for the log + the handoff line)

    @property
    def label(self) -> str:
        return LANE_LABEL[self.lane]


def _strict_signal(text: str, known_commands: Iterable[str]) -> str:
    m = _SYSTEM_NAMES.search(text) or _STRICT_NOUNS.search(text) or _XLII_ERRORS.search(text)
    if m:
        return m.group(0).strip()
    known = {c.lower().lstrip("/") for c in known_commands}
    for cm in _SLASH.finditer(text):
        if cm.group(1).lower() in known:
            return "/" + cm.group(1)
    return ""


def _addressed(text: str, seat: str) -> bool:
    """True when *text* speaks TO *seat*: it opens with the name ("howie,",
    "hey howie", "@howie") or asks for it ("ask howie", "let howie")."""
    name = re.escape(seat)
    return bool(
        re.match(rf"\s*(?:(?:hey|ok|okay|so|yo)[\s,]+)?@?{name}\b", text, _W)
        or re.search(rf"@{name}\b", text, _W)
        or re.search(rf"\b(?:ask|tell|let|hand\s+(?:it|this)\s+to)\s+{name}\b", text, _W)
    )


def seat_for_lane(lane: str, cfg: Any = None) -> str:
    """The seat a lane hands to. The howto lane is the stock case of panel-hub
    H4's mode → resident-agent binding (``cfg.mode_seats``): an owner who binds
    howto to their own seat is answered by it. broken / newbot stay doctor /
    stork — xlii's own operation is not a personality question."""
    if lane == "howto":
        try:
            from xlii.code_overlay import resident_seat

            bound = resident_seat(cfg, "howto")
            if bound:
                return bound
        except Exception:
            pass  # a broken binding table falls back to the stock lane seat (howie)
    return LANE_SEAT.get(lane, "")


def classify(
    message: str,
    *,
    on_project: bool,
    mid_thread: bool = False,
    known_commands: Iterable[str] = (),
    cfg: Any = None,
) -> Optional[Reflex]:
    """The reflex for *message*, or ``None`` (stage 2 — Mojo reasons).

    ``on_project``: the owner's desk is a real project (not Home/scratch).
    ``mid_thread``: the previous front-door turn was Mojo's own (an ongoing
    conversation) — then only a strict xlii signal may interrupt it.
    ``known_commands``: the live slash registry, so ``/foo`` only counts when
    it is a real xlii command."""
    text = (message or "").strip()
    if not text or len(text) > MAX_REFLEX_CHARS:
        return None

    # A system agent named directly — "ask howie…", "doctor, check my keys".
    # Mid-thread the name has to be addressed, not just mentioned.
    named = [lane for lane, seat in LANE_SEAT.items()
             if (_addressed(text, seat) if mid_thread
                 else re.search(rf"\b{seat}\b", text, _W))]
    cats = []
    if _HOWTO.search(text):
        cats.append("howto")
    if _BROKEN.search(text) and not _CODE_BUG.search(text):
        cats.append("broken")
    if _NEWBOT.search(text):
        cats.append("newbot")
    if len(named) == 1:
        cats = [named[0]]
    # "how do I make an agent?" — stork makes it (and asks what's missing),
    # so how-to + new-agent resolves to stork rather than no reflex.
    if set(cats) == {"howto", "newbot"}:
        cats = ["newbot"]
    if len(cats) != 1:
        return None           # nothing, or two lanes pulling — not a reflex
    lane = cats[0]

    strict = _strict_signal(text, known_commands)
    if strict:
        return Reflex(lane=lane, seat=seat_for_lane(lane, cfg), why=strict)
    if on_project or mid_thread:
        return None           # the project (or the thread) owns the subject
    feat = _FEATURE[lane].search(text)
    if feat:
        return Reflex(lane=lane, seat=seat_for_lane(lane, cfg), why=feat.group(0))
    return None


# A handed-off thread: the last exchanges the seat reads before the question.
THREAD_TURNS = 3
THREAD_CHARS = 700


def handoff_framing(reflex: Reflex, question: str,
                    thread: Iterable[tuple[str, str]] = ()) -> str:
    """The preloaded brief the system agent starts from — its lens focused
    before it reads a word of the question. *thread* is the conversation the
    question came out of, ``(owner, mojo)`` pairs oldest first: a follow-up
    ("what do you think?") means nothing without it (2026-11-17, howie
    answered an old OBS thread instead of the YouTube one)."""
    convo = ""
    pairs = [(u, a) for u, a in thread if (u or "").strip() or (a or "").strip()]
    if pairs:
        lines = []
        for u, a in pairs[-THREAD_TURNS:]:
            lines.append("owner: " + _clip(u))
            lines.append("mojo: " + _clip(a))
        convo = ("\n\nThe conversation this came out of (oldest first) — "
                 "answer the owner's question in THIS context, not an older "
                 "thread of yours:\n" + "\n".join(lines))
    return (
        f"Mojo is handing this to you ({reflex.seat}) as a {reflex.label} "
        f"question — the signal was “{reflex.why}”. If it is NOT your lane, "
        "call hand_back with one line saying why, and stop. Otherwise answer "
        "it directly." + convo + "\n\nThe owner asked:\n" + question.strip()
    )


def _clip(text: str) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= THREAD_CHARS else one[:THREAD_CHARS - 1] + "…"
