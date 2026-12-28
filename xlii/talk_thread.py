"""A talk seat's running thread for one sitting — the cache-shaped view of
its conversation (face talk turns, 2026-10-10).

Why: a face talk turn is a persona one-shot (``run_persona_oneshot``), a
fresh agent per message seeded from the seat's recent persisted turns, with
the ambient — bearings, recall, the desk note — fused into one user message
that changes every turn. On an Anthropic home nothing past the rail and tools
cached between turns: the owner's ledger (2026-10-10, ``claude-opus-4-8``)
read ``cached 6,205`` on every talk turn and wrote 8–10k tokens a turn at
1.25× that nothing read.

On a backend that takes the rail (``takes_system_rail``), the face keeps one
:class:`TalkThread` per talk seat for the sitting:

* **Seeded once**, at the seat's first talk turn in the sitting, from the
  window of persisted turns the one-shot already loads (``CHAT_RECENT_TURNS``).
  The window is never rebuilt per turn: a sliding front caches nothing.
* **Append-only.** Each turn appends its human message (only what the owner
  typed), the tool rounds and the reply; the per-turn ambient rides as named
  tail sections (anthropic-parity P2b-1), recorded on the human message.
* **Turns written elsewhere fold in at the end** (a CC report Mojo reads, a
  watch update, a turn on the phone or pulled from another body), still
  append-only, so the next turn knows them as the seeded history did.
* **One rewrite when needed.** A turn the thread holds that left the store
  (``/forget``, ``/reset``) or changed on disk (a redacted line must never
  ride again), a brain change, or a thread grown past its ceiling re-seeds
  from the store — one rewrite, then append-only again. The persisted turns
  ARE the summary: every talk turn is in them.
* **Bounded per turn.** Each turn's tail stays in the thread, so the
  ``recall`` section is capped (:data:`RECALL_SECTION_TOKENS`).
* **The history mark follows the provider row's ``cache_ttl``**: ``"1h"``
  keeps an owner who replies 5–60 minutes apart reading the history.
* **The thinking replay store is the thread's** (``chat_backend.
  ThinkingReplay``, anthropic-parity P2b-2), handed to each turn's agent, so
  every kept tool round's thinking goes back unchanged across turns (on a
  model with the mid-conversation channel; the open round's on any) — and a
  per-turn tier row on the same brain keeps it too. A re-seed or a brain
  change drops it. The backend instance also stays while the brain is the
  same.

Memory is unchanged: the one-shot still persists every turn to the persona's
turn files exactly as before; the thread is a view, never a second memory.
On any other backend (an xAI home, a compat gig) the one-shot ignores the
thread and sends today's bytes.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Optional

# A thread re-seeds from the store once its estimated size passes this many
# tokens AND 1.5x its size when it was seeded (so a store whose window alone
# is large never re-seeds every turn). A cold rewrite stays this size.
THREAD_BUDGET_TOKENS = 30_000
THREAD_SEED_FACTOR = 1.5

# The per-turn ``recall`` tail section's cap, estimated tokens (chars / 4).
# Every turn's tail stays in the thread, so an uncapped recall grows it by
# its whole size each turn. The operator's number; change it here.
RECALL_SECTION_TOKENS = 1_500

# Attributes that make two backends the same brain for a thread. A key
# rotation is a new brain too: the old instance would keep the old key.
_BRAIN_ATTRS = ("label", "model", "base_url", "cache_ttl", "mid_system",
                "cache_marks", "_api_key")
# Request knobs (anthropic-parity P2b-2): copied onto the kept instance each
# turn, never a reason to re-seed. ``context_cache`` is a gemini_native row's
# explicit-cache setting (antigravity A1): an edit takes effect the same way.
_KNOB_ATTRS = ("thinking", "effort", "thinking_display", "max_tokens", "temperature",
               "context_cache")


def takes_thread(backend: Any) -> bool:
    """True for a backend whose talk turns run on an append-only thread: one
    that takes the frozen rail (Anthropic-native, Gemini-native, or
    OpenAI-native)."""
    return bool(getattr(backend, "takes_system_rail", False))


def cap_sections(sections: list, *, recall_tokens: Optional[int] = None) -> list:
    """``sections`` with the ``recall`` section cut to ``recall_tokens``
    (default :data:`RECALL_SECTION_TOKENS`), ending on one marker line."""
    cap = (RECALL_SECTION_TOKENS if recall_tokens is None else recall_tokens) * 4
    out = []
    for name, text in sections:
        if name == "recall" and len(text) > cap:
            cut = text[:cap].rsplit("\n", 1)[0] if "\n" in text[:cap] else text[:cap]
            text = f"{cut}\n[recall cut: {len(cut)} of {len(text)} chars]"
        out.append((name, text))
    return out


def same_brain(a: Any, b: Any) -> bool:
    if a is b:
        return True
    if type(a) is not type(b):
        return False
    return all(getattr(a, k, None) == getattr(b, k, None) for k in _BRAIN_ATTRS)


def turn_names(turns_dir: Optional[Path]) -> Optional[dict[str, tuple[int, int]]]:
    """``{file name: (mtime_ns, size)}`` for the turn files in ``turns_dir``;
    None when it cannot be read (no store: nothing folds in and nothing
    forces a re-seed). The signature catches a file edited in place."""
    if turns_dir is None:
        return None
    try:
        p = Path(turns_dir)
        if not p.exists():
            return {}
        out: dict[str, tuple[int, int]] = {}
        for f in p.glob("*.md"):
            try:
                st = f.stat()
            except OSError:
                continue          # removed between the listing and the stat
            out[f.name] = (st.st_mtime_ns, st.st_size)
        return out
    except (OSError, TypeError):
        return None


def estimate_tokens(messages: list) -> int:
    """Rough size of a thread (chars / 4): message text, tool-call arguments
    and the tail updates sent after each turn's human message."""
    chars = 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if isinstance(content, str):
            chars += len(content)
        elif isinstance(content, list):
            chars += sum(len(str(p.get("text", ""))) for p in content if isinstance(p, dict))
        for tc in m.get("tool_calls") or []:
            if isinstance(tc, dict):
                chars += len(str((tc.get("function") or {}).get("arguments", "")))
        rec = getattr(m, "tail_record", None)
        if rec and rec.get("sent"):
            chars += len(str(rec["sent"]))
    return chars // 4


class TalkThread:
    """One talk seat's thread for the sitting. Not thread-safe by itself: the
    face runs at most one turn per seat (seat_turns.py)."""

    def __init__(self, seat: str) -> None:
        self.seat = seat
        self.messages: list[dict] = []   # the history after the system message
        self.backend: Any = None
        self.seeded = False
        self.seen: dict[str, tuple[int, int]] = {}   # turn files held or seen → signature
        self.base_tokens = 0
        self.seeds = 0                   # how many times it was (re-)seeded
        from xlii.chat_backend import ThinkingReplay

        self.replay = ThinkingReplay()   # the thread's kept tool rounds (P2b-2)

    # ------------------------------------------------------------------ state

    def reset(self) -> None:
        """Drop the thread; the next turn seeds it again from the store."""
        self.messages = []
        self.seeded = False
        self.seen = {}
        self.base_tokens = 0
        self.replay.clear()

    def adopt_backend(self, backend: Any) -> Any:
        """The backend this turn runs on: the thread's own instance while the
        brain is the same (its replay store holds the open round's thinking),
        else ``backend`` on a fresh thread."""
        if self.backend is not None and same_brain(self.backend, backend):
            # The request knobs are not the brain: an owner's edit to
            # thinking / effort / display / max_tokens / temperature takes
            # effect on the kept instance at once, with no re-seed (the
            # adapter checks the combination before sending).
            for knob in _KNOB_ATTRS:
                if hasattr(backend, knob):
                    setattr(self.backend, knob, getattr(backend, knob))
            # Sync posture_forced with the fresh pick so a kept instance never
            # carries a stale forced mark after multi-brain returns (review #32).
            forced_info = getattr(backend, "posture_forced", None)
            if forced_info is not None:
                setattr(self.backend, "posture_forced", forced_info)
            elif hasattr(self.backend, "posture_forced"):
                try:
                    delattr(self.backend, "posture_forced")
                except AttributeError:
                    setattr(self.backend, "posture_forced", None)
            return self.backend
        if self.backend is not None:
            self.reset()
        self.backend = backend
        return backend

    def prepare(self, seed: list[dict], turns_dir: Optional[Path]) -> list[dict]:
        """The history after the system message for this turn.

        Seeds from ``seed`` (the one-shot's window of persisted turns) when
        the thread is new, lost or saw edited a turn it holds, or outgrew
        its ceiling; else appends the turns the store gained elsewhere."""
        names = turn_names(turns_dir)
        if self.seeded and names is not None and any(
                names.get(n) != sig for n, sig in self.seen.items()):
            self.reset()                 # /forget, /reset, an edit: the store moved under it
        if self.seeded and estimate_tokens(self.messages) > max(
                THREAD_BUDGET_TOKENS, int(THREAD_SEED_FACTOR * self.base_tokens)):
            self.reset()                 # the one rewrite; append-only again after
        if not self.seeded:
            self.messages = list(seed)
            self.seen = dict(names or {})
            self.seeded = True
            self.seeds += 1
            self.base_tokens = estimate_tokens(self.messages)
        elif names:
            new = sorted(set(names) - set(self.seen))
            if new:
                self.messages.extend(_load_turns(turns_dir, new))
                self.seen.update((n, names[n]) for n in new)
        return self.messages

    def keep(self, history: list[dict]) -> None:
        """Take the agent's history after its turn (the system message off).
        A turn that raised was rolled back by the agent, so this is the
        thread as it was; a stop at a tool boundary leaves it whole and
        API-valid, as in the REPL."""
        self.messages = list(history[1:])

    def note_written(self, turns_dir: Optional[Path],
                     before: Optional[dict[str, tuple[int, int]]]) -> None:
        """The turn files the one-shot just persisted are this thread's own:
        never folded in again."""
        after = turn_names(turns_dir)
        if after is not None and before is not None:
            self.seen.update((n, sig) for n, sig in after.items() if n not in before)


def _load_turns(turns_dir: Optional[Path], names: list[str]) -> list[dict]:
    from xlii.transcript import load_named_turns, turns_to_history

    if turns_dir is None:
        return []
    return turns_to_history(load_named_turns(Path(turns_dir), names))


class TalkThreads:
    """The face's threads, one per talk seat, for the sitting."""

    def __init__(self) -> None:
        self._threads: dict[str, TalkThread] = {}
        self._lock = threading.Lock()

    def get(self, seat: str) -> TalkThread:
        with self._lock:
            thread = self._threads.get(seat)
            if thread is None:
                thread = self._threads[seat] = TalkThread(seat)
            return thread

    def peek(self, seat: str) -> Optional[TalkThread]:
        with self._lock:
            return self._threads.get(seat)
