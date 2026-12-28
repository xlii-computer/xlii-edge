"""A seat's claim of an action is backed by a tool call in the same turn.

2026-10-14, the face: dj said "Stopped." three times and the music played on —
three turns, one call each, no tool call (ledger ``out 2``). The palette held
``plugin_call`` and mpv; the brain answered without calling it. The owner: "this
must work no matter who has whos brain. think of them independent brains" — so
the check lives in the turn loop (``Agent._run_turn_body``), not in a prompt.

Precision first: every re-ask is a paid call, and a nag. The guard fires only
when ALL of these hold:

* **A seat's turn with hands.** A /chat room or a house run (``seat_room`` /
  ``seat_star``) — never Mojo's talk, never a lab or coding turn — whose
  vocabulary is not empty: the act-class actions (``risk: act``, declared on
  the action or the card) of the cards it holds while ``plugin_call`` is in its
  palette, and the seat action tools in its palette (:data:`SEAT_ACTION_TOOLS`,
  plus a desk seat's scoped writers). An API card's undeclared actions (a
  quote, an evaluate, a list) lend nothing. Not when ``claim_gates`` is
  ``off``, nor in a mode that ``suppresses_claim_check``.
* **The ask asked for an action** (:func:`asked_for_action`): the turn's own
  message — the owner's, or the asking seat's on a house run — holds an ask
  stem of that vocabulary (stop, pause, play, put on, skip, queue, save, cut,
  send, draw, louder, turn it down, add, remove …) as a request: not in a
  question unless it says can/could/would/will you or please, not after
  don't/never. "try again" and other short retries inherit the previous ask.
* **No tool ran this turn.**
* **The reply claims it** (:func:`find_claim`), on text with code, quotes,
  headings and list items taken out, sentence by sentence, skipping a
  question and a sentence that reports a failure, a past turn or a condition
  (error, failed, yesterday, earlier, would, if …), and each clause that
  carries a negation:

  - a clause that starts with a past form, alone or before an object ("Stopped.",
    "No problem, stopped.", "Saved the list as alabama-3.") — only in the first
    sentence or one of eight words or fewer, and never as the subject of a
    copula ("Stopped is a great song.");
  - a first-person past ("I stopped it", "I've just now queued it");
  - a short clause ending in one ("Music stopped.", "List saved.");
  - "<it/the music> is/'s/has been <past>" ("It's paused now."), "all set" and
    "done" in a sentence of three words or fewer, "<noun>'s ready/off/on",
    "<noun> is ready", "here's your …", "is on the tape / in the chat", and
    the vocabulary's own phrases ("turned it down", "volume's at");
  - a seed mark the brain wrote itself (``[ran: … → ok]``, any case, any
    bracket width) — the harness's record is never the brain's to write.

When it fires the same brain is asked once more in the same turn
(:data:`REPROMPT_NOTE`). The reply that STANDS is judged: a re-ask answer
that calls a tool goes on; one that is honest stands with no note; one that
still claims, is empty, or never arrives (the call failed) leaves the claim
standing with :data:`UNBACKED_LINE`. After the turn the re-ask leaves the
history: the standing reply keeps a compact ``[harness: …]`` tail, the
turn record a ``## harness`` section.

The record of what ran (:func:`tool_lines`, the ``## tools`` section) is seeded
back to every brain on the USER side of a re-read turn — a block the brain
never writes, so it cannot be forged by imitation, and plain text, so every
provider reads it alike (see :func:`seed_record`).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

# The tools that act on the world for a seat (beside plugin_call).
SEAT_ACTION_TOOLS = frozenset({
    "send_file", "propose_play", "propose_look", "generate_image", "edit_image",
    "draft_reply", "propose_routing",
})
# A desk seat's scoped writers: worded like actions, never a hands turn alone.
_WRITER_TOOLS = frozenset({"write_file", "edit_file"})

# One place: an action id or a tool name → (the words a reply claims it with,
# the stems an ask requests it with). Past forms only — "Playing it safe" is
# never a claim. An act action not named here: its verb, past, and its verb.
ACTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "play": (("played", "started"), ("play", "put on", "start", "spin")),
    "play-folder": (("played", "started"), ("play", "put on", "start", "spin")),
    "queue": (("queued", "added"), ("queue", "add", "line up", "up next")),
    "load-list": (("loaded", "queued"), ("load", "play", "put on")),
    "save-list": (("saved", "kept"), ("save", "keep", "list")),
    "stop": (("stopped", "halted", "killed", "silenced", "ended", "quiet now"),
             ("stop", "kill", "silence", "halt", "shut", "turn off", "turn it off", "end")),
    "pause": (("paused",), ("pause", "hold")),
    "resume": (("resumed", "unpaused"), ("resume", "unpause", "continue")),
    "skip": (("skipped",), ("skip", "next")),
    "shuffle": (("shuffled",), ("shuffle",)),
    "volume": (("louder", "quieter", "turned it up", "turned it down", "turned up", "turned down",
                "volume's at", "volume is at", "volume set", "volume's set"),
               ("volume", "louder", "quieter", "softer", "lower", "turn it up", "turn it down",
                "turn up", "turn down")),
    "clip": (("cut", "clipped", "trimmed"), ("cut", "clip", "trim")),
    "fade": (("faded",), ("fade",)),
    "normalize": (("normalized", "normalised", "leveled"), ("normalize", "normalise", "level")),
    "extract-audio": (("extracted", "ripped"), ("extract", "rip")),
    "convert": (("converted",), ("convert",)),
    "thumbnail": (("made",), ("thumbnail",)),
    "set": (("tagged", "retagged"), ("tag", "retag", "rename")),
    "batch-set": (("tagged", "retagged"), ("tag", "retag", "rename")),
    "undo": (("undone", "restored", "rolled back"), ("undo", "roll back", "restore", "revert")),
    "draw": (("drew", "drawn", "made"), ("draw", "make", "sketch", "paint")),
    "portrait": (("drew", "drawn", "made"), ("draw", "make", "portrait", "icon", "pfp")),
    "sheet": (("drew", "drawn", "made"), ("draw", "make", "sheet", "lineup")),
    "split": (("split",), ("split",)),
    "merge": (("merged",), ("merge", "combine")),
    "open": (("opened",), ("open", "launch")),
    "add": (("added",), ("add", "download", "grab")),
    "remove": (("removed",), ("remove", "delete", "drop")),
    "pdf-to-text": (("extracted", "converted"), ("extract", "convert", "text")),
    "pdf-to-images": (("extracted", "converted"), ("extract", "convert", "images")),
    "send_file": (("sent", "attached", "delivered"), ("send", "share", "give me", "attach")),
    "propose_play": (("proposed",), ("propose", "tag", "retag", "edit", "apply")),
    "propose_look": (("proposed",), ("propose", "look", "icon", "set as", "use as")),
    # the coding router's proposal (coding-router R3): on a conductor's palette only while the router is on
    "propose_routing": (("proposed",), ("propose", "route", "routing", "prefer", "from now on", "lane")),
    "generate_image": (("generated", "drew", "drawn", "made", "created"),
                       ("draw", "make", "generate", "create", "paint", "sketch", "image", "picture")),
    "edit_image": (("edited",), ("edit", "crop", "resize", "fix")),
    "draft_reply": (("drafted",), ("draft", "reply", "answer", "write back")),
    "write_file": (("wrote", "written", "saved"), ("write", "save", "note", "jot")),
    "edit_file": (("edited", "updated"), ("edit", "update", "change")),
}

REPROMPT_NOTE = (
    "[harness note — not the owner's words] No tool ran this turn, so nothing "
    "happened. If the owner asked for an action, call the tool now. If you "
    "cannot, say plainly that you did not do it."
)
UNBACKED_LINE = "no card ran this turn — nothing was done"
REASKED_LINE = "asked again once: the reply claimed an action and no tool ran"
TOOL_AFTER_LINE = "a tool ran after the re-ask"
# The standing reply's tail in the history once the turn is over (and in a
# re-seeded turn): the brain reads back that its claim did nothing.
HISTORY_TAIL = "[harness: no tool ran; nothing was done]"

_COPULA = frozenset({"is", "are", "was", "were"})
_NEGATORS = frozenset({
    "no", "not", "nothing", "never", "none", "nobody", "neither", "nor", "nope",
    "cannot", "cant", "unable",
})
# A sentence that reports a failure, another turn or a condition claims nothing.
_SENTENCE_SKIP = frozenset({
    "error", "errors", "errored", "failed", "fails", "failure", "yesterday", "earlier",
    "ago", "previously", "would", "could", "should", "might", "if", "unless",
})
_FILLERS = frozenset({"just", "have", "already", "now", "also", "then", "finally", "am", "has"})
_FIRST_PERSON = frozenset({"i", "i've", "ive", "i'm", "im", "we", "we've"})
# What may follow a clause-initial past form for it to be a claim: an object,
# a particle or nothing ("Stopped the music.", "Sent it over.", "Paused.").
_OBJECT = frozenset({
    "it", "them", "that", "this", "the", "your", "my", "our", "a", "an", "to", "back",
    "up", "down", "off", "over", "out", "everything", "all", "both", "playback", "music",
    "track", "song", "songs", "list", "clip", "file", "image", "icon", "picture", "portrait",
    "setlist", "album", "folder", "reply", "draft", "tags", "tag", "now", "as", "at", "for",
    "you",
})
_NOT_SUBJECT = frozenset({"that", "what", "there", "here", "who", "let", "he", "she"})
_WH = frozenset({"what", "which", "who", "whom", "whose", "when", "where", "why", "how", "is",
                 "are", "was", "were", "do", "does", "did", "have", "has", "am"})
_REQUEST = re.compile(r"\b(can|could|would|will) (you|u)\b|\bplease\b|\bpls\b|\bmind\b", re.I)
_DONT = re.compile(r"\b(don'?t|do not|never|no need to|stop asking)\b", re.I)
_RETRY = re.compile(r"\b(again|retry|still|didn'?t|did not|not working|nothing happened|"
                    r"you lied|it'?s still)\b", re.I)

_FENCE = re.compile(r"```.*?(```|\Z)", re.S)
_INLINE = re.compile(r"`[^`\n]*`")
_QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|„[^“\n]*“|«[^»\n]*»")
_BLOCK_LINE = re.compile(r"^\s*(>|#{1,6}\s|[-*+]\s|\d+[.)]\s).*$", re.M)
_RAN_MARK = "[ran:"
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
_CLAUSE = re.compile(r"[,;:—–]|\s-\s|\(|\)")
_WORD = re.compile(r"[a-z0-9][a-z0-9']*")
# The seed mark, as a brain could write it: [ran: … → ok], (ran: …), fullwidth,
# any case or spacing; at a line's start, or with an outcome arrow.
_MARK = re.compile(r"(?:(?:^|\n)\s*[\[(]?\s*ran\s*:|[\[(]\s*ran\s*:[^\])\n]*(?:→|->)\s*(?:ok|error))",
                   re.I)
_MARK_SPAN = re.compile(r"[\[(]\s*(?:ran|harness)\s*:[^\])\n]*[\])]?|(?:^|(?<=\n))\s*ran\s*:[^\n]*(?:→|->)[^\n]*",
                        re.I)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").replace("’", "'").replace("‘", "'")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(_norm(text).lower())


def _inflect_past(verb: str) -> str:
    v = verb.lower()
    if v.endswith("e") and not v.endswith("ee"):
        return v + "d"
    if v.endswith("y") and len(v) > 2 and v[-2] not in "aeiou":
        return v[:-1] + "ied"
    if re.fullmatch(r"[^aeiou]*[aeiou][^aeiouwxy]", v):
        return v + v[-1] + "ed"
    return v + "ed"


def action_words(action_or_tool: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(claim words, ask stems)`` for an act action or an action tool: the
    map's, else the id's first word — past, and as itself (``strip-exif`` →
    stripped / strip)."""
    key = (action_or_tool or "").strip().lower()
    if key in ACTIONS:
        return ACTIONS[key]
    verb = re.split(r"[-_\s]+", key)[0] if key else ""
    if not verb.isalpha() or len(verb) < 3:
        return (), ()
    return (_inflect_past(verb),), (verb,)


def claim_words_for(action_or_tool: str) -> tuple[str, ...]:
    """The claim words alone (see :func:`action_words`)."""
    return action_words(action_or_tool)[0]


def card_act_ids(plugin_ids: Iterable[Any]) -> list[str]:
    """The act-class action ids of these cards: ``risk: act``, declared on the
    action or the card. Observe actions and an API card's undeclared ones
    claim nothing done."""
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    out: list[str] = []
    for pid in plugin_ids or ():
        try:
            manifest = parse_manifest(Plugin(id=str(pid)).read_raw())
        except Exception:  # noqa: BLE001 — an unreadable card lends no words
            manifest = None
        if manifest is None:
            continue
        for action in manifest.actions:
            if (action.risk or manifest.risk or "").lower() == "act":
                out.append(action.id)
    return out


@dataclass(frozen=True)
class ClaimVocabulary:
    """One seat turn's hands as words: ``words`` (single claim words),
    ``phrases`` (several words), ``asks`` (the stems of a request)."""

    words: frozenset
    phrases: tuple
    asks: tuple = ()
    _ask_rx: Any = field(default=None, compare=False, repr=False)

    def claim(self, text: Optional[str]) -> Optional[str]:
        return find_claim(text or "", self)

    def asked(self, text: Optional[str], previous: str = "") -> bool:
        return asked_for_action(self, text or "", previous)


def vocabulary(tool_names: Iterable[str], cards: Iterable[Any]) -> ClaimVocabulary:
    """The vocabulary of a palette and the cards the turn holds."""
    names = set(tool_names or ())
    ids: list[str] = []
    if "plugin_call" in names:
        ids.extend(card_act_ids(cards))
    ids.extend(sorted(names & (SEAT_ACTION_TOOLS | _WRITER_TOOLS)))
    words: set[str] = set()
    phrases: set[str] = set()
    asks: set[str] = set()
    for i in ids:
        claims, stems = action_words(i)
        for w in claims:
            (phrases if " " in w or "'" in w else words).add(w.lower())
        asks.update(s.lower() for s in stems)
    rx = None
    if asks:
        alts = "|".join(sorted((re.escape(a) for a in asks), key=len, reverse=True))
        rx = re.compile(rf"\b(?:{alts})(?:s|es|ed|d|ing|ped|ping|ted|ting)?\b", re.I)
    return ClaimVocabulary(frozenset(words), tuple(sorted(phrases)), tuple(sorted(asks)), rx)


def _is_seat_turn(session: Any) -> bool:
    return bool(getattr(session, "seat_room", "") or getattr(session, "seat_star", False))


_TICKET_CLAIM = re.compile(r"\bticket\s*[`'\"#:]*\s*[0-9a-f]{6,32}\b", re.I)


@dataclass(frozen=True)
class HandoffClaims:
    """Mojo's talk with the house doors (2026-10-25): the reply "Done — asked
    dj to start the radio and play Sample Artist. Ticket `5f1c9d0a`." with no
    assign_seat call and no such ticket on the board. Only a HANDOFF claim is
    caught — a ticket id, or "posted / assigned / handed / sent … to <seat>",
    "asked <seat> to" — never Mojo's plain words. The same once-only re-ask
    as a seat's."""

    seats: tuple
    _rx: Any = field(default=None, compare=False, repr=False)

    def asked(self, text: Optional[str], previous: str = "") -> bool:
        del previous
        low = _norm(text or "")
        return any(re.search(rf"\b{re.escape(n)}\b", low) for n in self.seats)

    def claim(self, text: Optional[str]) -> Optional[str]:
        clean = _clean_reply(text or "") if text else ""
        hit = _TICKET_CLAIM.search(text or "") or (self._rx.search(clean) if self._rx is not None else None)
        return hit.group(0) if hit else None


def handoff_claims(seats: Iterable[str]) -> Optional[HandoffClaims]:
    names = tuple(sorted({str(n).strip().lower() for n in seats if str(n).strip()}, key=len, reverse=True))
    if not names:
        return None
    alts = "|".join(re.escape(n) for n in names)
    rx = re.compile(rf"\b(?:(?:posted|assigned|handed|sent|passed|gave)\b[^.!?\n]{{0,40}}?\b(?:to|over to|off to)"
                    rf"\s+(?:{alts})\b|asked\s+(?:{alts})\s+to\b)", re.I)
    return HandoffClaims(names, rx)


def turn_guard(schemas: Iterable[dict], cards: Iterable[Any], session: Any, *,
               cfg: Any = None, active_mode: Any = None) -> Optional[Any]:
    """The vocabulary when this turn is guarded (a seat turn with hands, the
    claim gates on, no mode that silences claim checks), else None. Mojo's
    talk is guarded only for a claimed handoff, when assign_seat is in its
    palette (:class:`HandoffClaims`)."""
    if not _is_seat_turn(session):
        names = {str((s.get("function") or {}).get("name") or "") for s in schemas or ()}
        if "assign_seat" not in names or active_mode is not None:
            return None
        if cfg is not None:
            from xlii.turn_receipt import claim_gates_mode

            if claim_gates_mode(cfg) == "off":
                return None
        try:
            from xlii.roster import load_roster

            seats = list(load_roster().seats)
        except Exception:  # noqa: BLE001 — no roster: no seat to claim a handoff to
            return None
        return handoff_claims(seats)
    if active_mode is not None and getattr(active_mode, "suppresses_claim_check", False):
        return None
    if cfg is not None:
        from xlii.turn_receipt import claim_gates_mode

        if claim_gates_mode(cfg) == "off":
            return None
    names = [str((s.get("function") or {}).get("name") or "") for s in schemas or ()]
    vocab = vocabulary(names, list(cards or ()))
    if not vocab.asks:
        return None
    return vocab


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text) if s.strip()]


def asked_for_action(vocab: ClaimVocabulary, text: str, previous: str = "") -> bool:
    """Did this ask request one of the vocabulary's actions? A sentence with
    an ask stem, not after don't/never, and — when it is a question — with
    can/could/would/will you or please. A short retry ("try again", "it's
    still playing") with no stem of its own inherits *previous*."""
    rx = vocab._ask_rx
    if rx is None:
        return False
    clean = strip_seed_marks(_norm(text))
    for s in _sentences(clean):
        if not rx.search(s) or _DONT.search(s):
            continue
        toks = _tokens(s)
        question = s.endswith("?") or (toks and toks[0] in _WH)
        if question and not _REQUEST.search(s):
            continue
        return True
    if previous and len(_tokens(clean)) <= 8 and _RETRY.search(clean):
        return asked_for_action(vocab, previous)
    return False


def _clean_reply(text: str) -> str:
    t = _norm(text)
    t = _FENCE.sub(" ", t)
    t = _INLINE.sub(" ", t)
    t = _QUOTED.sub(" ", t)
    t = _BLOCK_LINE.sub(" ", t)
    return re.sub(r"[*_~]", " ", t)


def brain_marks(text: str) -> bool:
    """Did the brain write a seed mark (``[ran: … → ok]``, any case, bracket
    width or spacing)?"""
    return bool(_MARK.search(_norm(text)))


def strip_brain_marks(text: str) -> str:
    """*text* without seed marks a brain wrote — ``[ran: …]`` and
    ``[harness: …]`` alike: the record is the harness's."""
    out = _MARK_SPAN.sub("", _norm(text))
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def has_marks(text: str) -> bool:
    """A seed or harness mark anywhere a brain could have written one."""
    return brain_marks(text) or bool(re.search(r"[\[(]\s*harness\s*:", _norm(text), re.I))


def _first_person(toks: list[str], words: frozenset) -> Optional[str]:
    for i, t in enumerate(toks):
        if t not in _FIRST_PERSON:
            continue
        j, skipped = i + 1, 0
        while j < len(toks) and toks[j] in _FILLERS and skipped < 3:
            j, skipped = j + 1, skipped + 1
        if j < len(toks) and toks[j] in words:
            return toks[j]
    return None


def _clause_claim(ct: list[str], words: frozenset, *, initial_ok: bool) -> Optional[str]:
    if not ct:
        return None
    if initial_ok and ct[0] in words:
        rest = ct[1:]
        if any(t in _COPULA for t in rest):
            return None                      # "Stopped is a great song."
        if not rest or rest[0] in _OBJECT:
            return ct[0]
    if 2 <= len(ct) <= 4 and ct[-1] in words and ct[0] not in _FIRST_PERSON:
        return ct[-1]                        # "Music stopped.", "List saved."
    return None


_PAST_SUFFIX = re.compile(r"(ed|en|wn|cut|sent|made|split|drew|kept|set)$")


def find_claim(text: str, vocab: ClaimVocabulary) -> Optional[str]:
    """The claim word or phrase the reply makes, or None (module docstring)."""
    if brain_marks(text):
        return "[ran:"
    words = vocab.words
    past = frozenset(w for w in words if _PAST_SUFFIX.search(w))
    for idx, sentence in enumerate(_sentences(_clean_reply(text))):
        if sentence.endswith("?"):
            continue
        stoks = _tokens(sentence)
        if not stoks or any(t in _SENTENCE_SKIP for t in stoks) or "last" in stoks and (
                {"turn", "time", "week", "night"} & set(stoks)):
            continue
        n = len(stoks)
        initial_ok = idx == 0 or n <= 8
        short_clean = n <= 3 and not any(t in _NEGATORS or t.endswith("n't") for t in stoks)
        if short_clean and "done" in stoks:
            return "done"
        if short_clean and "all set" in " ".join(stoks):
            return "all set"
        for clause in _CLAUSE.split(sentence):
            ct = _tokens(clause)
            if not ct or any(t in _NEGATORS or t.endswith("n't") for t in ct):
                continue
            hit = _first_person(ct, words)
            if hit:
                return hit
            hit = _clause_claim(ct, words, initial_ok=initial_ok)
            if hit:
                return hit
            low = " ".join(ct)
            if len(ct) <= 7 and past:
                m = re.search(r"(?:\bis|\bare|'s|\bhas been|\bhave been)\s+(?:now\s+)?([a-z]+)\b", low)
                if m and m.group(1) in past:
                    return m.group(1)
            if len(ct) <= 5:
                m = re.search(r"\b([a-z0-9]+)'s\s+(?:now\s+)?(ready|off|on|done|up)\b", low)
                if m and m.group(1) not in _NOT_SUBJECT:
                    return f"'s {m.group(2)}"
                if re.search(r"\b(?:is|are)\s+(?:now\s+)?ready\b", low):
                    return "is ready"
            if re.search(r"\bhere(?:'s| is) your\b", low):
                return "here's your"
            if re.search(r"(?:\bis|\bare|'s)\s+(?:now\s+)?(?:on the tape|in the chat|in your chat)\b", low):
                return "on the tape"
            for p in vocab.phrases:
                if re.search(rf"(?<![a-z']){re.escape(p)}\b", low):
                    return p
    return None


# --------------------------------------------------------------------------- #
#  The re-ask in the history
# --------------------------------------------------------------------------- #

class HarnessNote(dict):
    """The re-ask, a ``role: "user"`` message in the turn's history while the
    turn runs. ``outcome`` (an attribute, never a key) is how it ended:
    ``tool``, ``declined`` or ``unbacked``."""

    outcome: str = ""


def reprompt_message() -> HarnessNote:
    return HarnessNote(role="user", content=REPROMPT_NOTE)


def is_harness_note(entry: Any) -> bool:
    """True for the re-ask message (by type, or by its text once copied)."""
    if isinstance(entry, HarnessNote):
        return True
    return (isinstance(entry, dict) and entry.get("role") == "user"
            and entry.get("content") == REPROMPT_NOTE)


def is_steering(entry: Any) -> bool:
    """A /btw note folded in mid-turn (``[steering …``), user-role too."""
    return (isinstance(entry, dict) and entry.get("role") == "user"
            and str(entry.get("content", "")).lstrip().startswith("[steering"))


def is_turn_opening(entry: Any) -> bool:
    """A user-role message that opened a turn: not the re-ask, not /btw."""
    return (isinstance(entry, dict) and entry.get("role") == "user"
            and not is_harness_note(entry) and not is_steering(entry))


def opening_index(history: list) -> int:
    """The index of the message that opened the turn ending *history*; -1."""
    for i in range(len(history or ()) - 1, -1, -1):
        if is_turn_opening(history[i]):
            return i
    return -1


def outcome_lines(outcome: str) -> list[str]:
    lines = [REASKED_LINE]
    if outcome == "unbacked":
        lines.append(UNBACKED_LINE)
    elif outcome == "tool":
        lines.append(TOOL_AFTER_LINE)
    return lines


def harness_lines(history: list) -> list[str]:
    """The turn record's ``## harness`` lines for the turn ending *history*:
    the record the turn left on its opening message, else (mid-turn) its
    re-ask's outcome; empty when no re-ask ran."""
    i = opening_index(history)
    if i >= 0:
        rec = getattr(history[i], "harness_record", None)
        if rec is not None:
            return list(rec)
    for entry in reversed((history or [])[i + 1:] if i >= 0 else (history or [])):
        if is_harness_note(entry):
            return outcome_lines(getattr(entry, "outcome", ""))
    return []


# --------------------------------------------------------------------------- #
#  What ran: the turn record's ## tools section (every brain reads the same)
# --------------------------------------------------------------------------- #

TOOLS_MAX_LINES = 12
TOOLS_MAX_LINE_CHARS = 160
TOOLS_MAX_CHARS = 1200
_ARG_MAX = 40
_SECRET_NAME = re.compile(r"pass|secret|token|key|auth|cookie|credential|^pw$|^pin$|pwd|passwd|sig",
                          re.IGNORECASE)
_ID_CHARS = re.compile(r"[^A-Za-z0-9_.:/-]+")
# A shell-like tool records its name and outcome only: its argument is free text.
_SHELLISH = re.compile(r"bash|shell|exec|terminal|command|run_|code_execute", re.I)
_REDACT = "[redacted]"
_ARG_SECRETS = (
    (re.compile(r"(\w+://)[^/\s:@]+:[^/\s@]+@"), r"\1" + _REDACT + "@"),
    (re.compile(r"(?<!\S)(-p|--pass|--password|--passwd|--token|--key)(=|\s+)\S+", re.I), r"\1\2" + _REDACT),
    (re.compile(r"(?<!\S)-p(?=\S)\S+"), "-p" + _REDACT),
    (re.compile(r"(?<!\S)(-u|--user)(\s+|=)([^\s:]+):\S+"), r"\1\2\3:" + _REDACT),
    (re.compile(r"([?&;]|\b)((?:api_?)?key|apikey|token|access_token|auth|secret|sig|signature|"
                r"password|passwd|pwd|pw|pin)=[^&\s]+", re.I), r"\1\2=" + _REDACT),
    (re.compile(r"\b(x-api-key|authorization|cookie)\s*:\s*.*", re.I), r"\1: " + _REDACT),
)


def _redact(text: str) -> str:
    out = text
    for rx, repl in _ARG_SECRETS:
        out = rx.sub(repl, out)
    try:
        from xlii.buglog import redact_secrets

        out = redact_secrets(out)
    except Exception:  # noqa: BLE001 — the patterns above still ran
        pass
    return out


def _ident(value: Any, cap: int = 40) -> str:
    """A tool, card or action name: id characters only, capped."""
    s = _ID_CHARS.sub("", str(value or ""))
    return s[:cap] or "?"


def _value(value: Any) -> str:
    """One arg value as the record shows it: one line, brackets stripped (no
    value can open or close a mark), redacted BEFORE it is cut, then quoted."""
    s = " ".join(str(value).split()).replace("[", "").replace("]", "").replace('"', "'")
    s = _redact(s)
    if len(s) > _ARG_MAX:
        s = s[:_ARG_MAX - 1] + "…"
    return f'"{s}"'


def _kv(params: Any, limit: int = 4) -> str:
    if not isinstance(params, dict):
        return ""
    out = []
    for k, v in list(params.items())[:limit]:
        if isinstance(v, (dict, list)):
            continue
        key = _ident(k, 24)
        out.append(f"{key}={_REDACT}" if _SECRET_NAME.search(key) else f"{key}={_value(v)}")
    return " ".join(out)


def _quiet_card(pid: str) -> bool:
    """A card whose args are strangers' or a document's words (traffic,
    documents): the record keeps its action, never its args."""
    try:
        from xlii.seat_caps import _card_categories

        got = _card_categories(pid)
    except Exception:  # noqa: BLE001 — unknown: keep the args out
        return True
    if got is None:
        return False
    cats = set(got[0])
    return bool(cats & {"traffic", "documents"})


def tool_call_line(name: str, args: Any, ok: bool) -> str:
    """One call as the record keeps it: ``plugin_call mpv save-list
    name="alabama-3" → ok``. Ids, and short quoted scalar args — never a body,
    never a shell command, never a traffic or document card's args;
    credential-shaped values redacted before anything is cut."""
    args = args if isinstance(args, dict) else {}
    tool = _ident(name)
    outcome = " → ok" if ok else " → error"
    if tool == "plugin_call":
        pid = _ident(args.get("plugin", ""))
        head = f"{pid} {_ident(args.get('action', ''))}"
        detail = head if _quiet_card(pid) else " ".join(x for x in (head, _kv(args.get("params"))) if x)
    elif _SHELLISH.search(tool):
        detail = ""
    else:
        from xlii.agent_render import _tool_arg_preview

        preview = _tool_arg_preview(tool, args)
        detail = _value(preview) if preview else _kv(args, limit=3)
    line = f"{tool} {detail}".strip()
    if len(line) + len(outcome) > TOOLS_MAX_LINE_CHARS:
        line = line[:TOOLS_MAX_LINE_CHARS - len(outcome) - 1] + "…"
    return line + outcome


def _this_turn(history: list) -> list:
    i = opening_index(history)
    return list((history or [])[i + 1:]) if i >= 0 else list(history or [])


def _failed(entry: Any) -> bool:
    return bool(getattr(entry, "failed", False) or getattr(entry, "is_error", False))


def tool_lines(history: list) -> list[str]:
    """The turn record's ``## tools`` lines for the turn ending *history*: one
    per call, in order, capped; empty when no tool ran. A result that failed
    (an instrument that could not play, even with a body) reads ``error``."""
    tail = _this_turn(history)
    failed = {e.get("tool_call_id"): _failed(e)
              for e in tail if isinstance(e, dict) and e.get("role") == "tool"}
    lines: list[str] = []
    for e in tail:
        if not isinstance(e, dict) or e.get("role") != "assistant":
            continue
        for tc in e.get("tool_calls") or ():
            fn = (tc or {}).get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = {}
            cid = tc.get("id")
            lines.append(tool_call_line(str(fn.get("name") or "?"), args,
                                        cid in failed and not failed[cid]))
    if not lines:
        return []
    kept: list[str] = []
    used = 0
    for line in lines:
        if len(kept) >= TOOLS_MAX_LINES or used + len(line) > TOOLS_MAX_CHARS:
            break
        kept.append(line)
        used += len(line)
    if len(kept) < len(lines):
        kept.append(f"… {len(lines) - len(kept)} more")
    return kept


# --------------------------------------------------------------------------- #
#  The seed: what a re-read turn carries back to the brain
# --------------------------------------------------------------------------- #
#
# The record rides the USER side of a re-read turn, after the owner's words:
# the brain never writes a user message, so imitating the record in its own
# replies forges nothing (and brain_marks catches the try). Plain text in the
# message every provider already sends — no fake tool messages, no
# mid-conversation system message (most models refuse one). A talk thread's
# own turns are never re-read (TalkThread.note_written): a thread that holds
# the real calls never sees the record beside them.

_SEED_RECORD = "[harness record, not the owner's words — this turn ran: {}]"
_SEED_RECORD_RX = re.compile(r"\n*\[harness record, not the owner's words — this turn ran: [^\n]*\]\s*\Z")
_HISTORY_TAIL_RX = re.compile(r"\n*" + re.escape(HISTORY_TAIL) + r"\s*\Z")


def seed_record(tools: list[str]) -> str:
    """The user-side record line of a re-read turn."""
    return _SEED_RECORD.format("; ".join(tools)) if tools else ""


def strip_seed_marks(text: str) -> str:
    """A message as the owner saw it: without the harness's seed record (user
    side), its history tail (assistant side) or a mark the brain wrote."""
    t = _SEED_RECORD_RX.sub("", text or "")
    t = _HISTORY_TAIL_RX.sub("", t)
    if brain_marks(t):
        t = strip_brain_marks(t)
    return t


def record_sections(history: list) -> dict:
    """The turn record's harness-written sections, as ``write_turn`` takes
    them: ``harness`` (the re-ask) and ``tools`` (what ran)."""
    return {"harness": harness_lines(history), "tools": tool_lines(history)}
