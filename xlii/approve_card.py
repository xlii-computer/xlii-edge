"""The face's half of the approval card (proposals/mojo-operator-hand.md O0).

The face starts ``approve_card_app.py`` as its own child and keeps it warm and
hidden, so a waiting gate is on screen at once. The two pipes of that child
are the whole channel: the face writes ``show`` / ``close`` lines, the card
writes back ``answer`` and ``open``. The yes is therefore a click in a window
the face owns, read from a pipe only the face holds — it never crosses
``face.sock``, where any program running as the owner could send it.

An answer counts only for a gate this object put on the card and has not
closed since; anything else the child says is ignored.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Optional

READY_WAIT_S = 20.0


def app_file() -> Path:
    return Path(__file__).resolve().with_name("approve_card_app.py")


def has_display(env: Optional[dict] = None) -> bool:
    env = os.environ if env is None else env
    return bool((env.get("DISPLAY") or "").strip() or (env.get("WAYLAND_DISPLAY") or "").strip())


def _spawn() -> "subprocess.Popen[str]":
    from xlii.mojo_box import gtk_python

    return subprocess.Popen(
        [gtk_python(), str(app_file())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, bufsize=1, close_fds=True)


class ApprovalCard:
    """One warm card window for one face."""

    def __init__(self, on_answer: Callable[[str, bool], None],
                 on_open: Optional[Callable[[], None]] = None, *,
                 spawn: Optional[Callable[[], Any]] = None) -> None:
        self._on_answer = on_answer
        self._on_open = on_open
        self._spawn = spawn or _spawn
        self._proc: Any = None
        self._lock = threading.Lock()
        self._shown: set[str] = set()
        self._ready = threading.Event()
        self._gave_up = False           # the child could not be started once: not tried per gate
        self.note = ""                  # why there is no card, when there is none

    # -- life ------------------------------------------------------------
    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def start(self) -> bool:
        """Start the child (hidden). False, with ``note`` saying why, when
        this face cannot raise a window."""
        if self.running:
            return True
        if self._gave_up:
            return False
        if not has_display():
            self.note = "this xlii has no display to raise a window on"
            return False
        try:
            proc = self._spawn()
        except Exception as e:  # noqa: BLE001 — no GTK, no python, no exec: said, not raised
            self.note = str(e) or type(e).__name__
            self._gave_up = True        # looking for a GTK Python again on every gate helps no one
            return False
        self._ready.clear()
        with self._lock:
            self._proc = proc
            self._shown.clear()
        self.note = ""
        threading.Thread(target=self._read, args=(proc,), name="approve-card", daemon=True).start()
        return True

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            self._shown.clear()
        if proc is None:
            return
        try:
            proc.stdin.close()              # the card ends when its pipe closes
        except Exception:
            pass  # already gone
        try:
            proc.terminate()
        except Exception:
            pass  # already gone

    # -- the face's two lines -----------------------------------------------
    def show(self, info: dict) -> bool:
        """Put one waiting gate on the card. False when no card took it."""
        cid = str(info.get("id") or "")
        if not cid or not self.start():
            return False
        if not self._ready.wait(READY_WAIT_S):
            self.note = "the approval card did not come up"
            return False
        with self._lock:
            self._shown.add(cid)
        if self._write({"show": {k: str(info.get(k) or "") for k in
                                 ("id", "intent", "command", "reason", "prompt")}}):
            return True
        with self._lock:
            self._shown.discard(cid)
        return False

    def close(self, cid: str) -> None:
        """That gate is settled (answered elsewhere, denied, timed out)."""
        with self._lock:
            had = cid in self._shown
            self._shown.discard(cid)
        if had:
            self._write({"close": cid})

    def _write(self, obj: dict) -> bool:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        try:
            with self._lock:
                proc.stdin.write(json.dumps(obj) + "\n")
                proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    # -- the card's lines ------------------------------------------------------
    def _read(self, proc: Any) -> None:
        try:
            for line in proc.stdout:
                self.handle_line(line)
        except (OSError, ValueError):
            pass  # the card died; a pending gate stays in the full Face and times out closed
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                    self._shown.clear()

    def handle_line(self, line: str) -> None:
        try:
            obj = json.loads(line)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        if obj.get("ready"):
            self._ready.set()
            return
        if obj.get("open"):
            if self._on_open is not None:
                try:
                    self._on_open()
                except Exception:
                    pass  # no window to show: the gate is still on the card
            return
        ans = obj.get("answer")
        if not isinstance(ans, dict):
            return
        cid = str(ans.get("id") or "")
        with self._lock:
            known = cid in self._shown
            self._shown.discard(cid)
        if known:
            self._on_answer(cid, ans.get("approve") is True)
