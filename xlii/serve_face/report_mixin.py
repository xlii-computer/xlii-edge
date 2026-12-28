"""The report mark's server half (proposals/buglog.md B1).

``report_sheet`` (client → server) asks for this sitting's switches; the
answer carries the config defaults and whether this face can take a picture
of its own window. ``report`` files the click: the look is built HERE as text
from what the server holds (the version, the mode, the seat on screen, the
open pane and its address, the last 20 tape rows, the pending approvals, the
seats running off screen, the last turn receipt), the page adds what only it
knows (its own sheets and bars, the action ring, the typed seconds), and
:func:`xlii.buglog_report.file_report` writes one owner draft. Nothing is
sent off the machine and no job starts.

Mixin extracted beside :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import time
from typing import Any

_CLIENT_OPEN_MAX = 8
_CLIENT_TEXT = 300


def _short(text: Any, cap: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= cap else s[:cap - 1] + "…"


class FaceReportMixin:
    """The quiet report: the sheet's defaults and one filed draft per click."""

    def _report_settings(self) -> dict[str, Any]:
        from xlii.buglog_report import settings

        return settings(getattr(self.state, "cfg", None))

    def _report_window_check(self, *, glass: bool) -> tuple[bool, str]:
        """Can this face take a picture of its own window? Only the desktop
        face on this machine, found by its window class."""
        from xlii.window_shot import WINDOW_NOT_HERE, pick_face_window

        if glass:
            return False, WINDOW_NOT_HERE
        try:
            wid, why = pick_face_window()
        except Exception:  # noqa: BLE001 — a probe miss is the reason
            return False, WINDOW_NOT_HERE
        return (True, "") if wid else (False, why or WINDOW_NOT_HERE)

    def send_report_sheet(self, *, glass: bool = False) -> None:
        conf = self._report_settings()
        ok, reason = self._report_window_check(glass=glass)
        self.send({
            "type": "report_sheet",
            "enabled": bool(conf["report"]),
            "switches": {"window": bool(conf["screenshot"]) and ok, "box": bool(conf["box"]),
                         "keys": bool(conf["keys"])},
            "keys_seconds": int(conf["keys_seconds"]),
            # the page keeps typed seconds only while this is on (config buglog.keys)
            "keys_on": bool(conf["keys"]),
            "box_argv": bool(conf["box_argv"]),
            "window": {"ok": ok, "reason": reason},
        })

    # ------------------------------------------------------------ the look

    def report_look(self, client: Any = None) -> dict[str, Any]:
        """The look as text, built from the server's own state. Best-effort per
        field: a field that cannot be read is absent, never an error."""
        from xlii.alt_version import alt_version_str

        look: dict[str, Any] = {"time": time.strftime("%Y-%m-%d %H:%M:%S %z")}
        try:
            look["version"] = alt_version_str()
        except Exception:  # noqa: BLE001
            pass
        try:
            ms = self.mode_state()
            look["mode"] = str(ms.get("mode") or "")
            look["posture"] = str(ms.get("posture") or self.posture)
        except Exception:  # noqa: BLE001
            look["posture"] = str(getattr(self, "posture", "") or "")
        seat = ""
        try:
            seat = self._named_chat_persona()
            if not seat:
                from xlii.persona import talk_persona_id

                seat = talk_persona_id(state=self.state, project=getattr(self.state, "project", None),
                                       cfg=getattr(self.state, "cfg", None)) or ""
        except Exception:  # noqa: BLE001
            pass
        look["seat"] = seat
        look["project"] = str(getattr(getattr(self.state, "project", None), "name", "") or "")
        look.update(self._report_pane())
        try:
            look["tape"] = [f"{t.get('role')}: {_short(t.get('text'), 600)}"
                            for t in self.stream_turns()[-20:]]
        except Exception:  # noqa: BLE001
            look["tape"] = []
        gates: list[str] = []
        try:
            gates = list(self.confirm.pending_seats())
        except Exception:  # noqa: BLE001
            pass
        opened = []
        if isinstance(client, dict) and isinstance(client.get("open"), list):
            opened = [_short(x, _CLIENT_TEXT) for x in client["open"][:_CLIENT_OPEN_MAX] if str(x or "").strip()]
        for gate_seat in gates:
            opened.append(f"approval pending · {gate_seat}" if gate_seat else "approval pending")
        look["open"] = opened
        look.update(self._report_seat_turns(gates))
        look["jobs_running"] = self._report_running(seat)
        if self._agent_running.is_set():
            look["turn_running"] = True
        return look

    def _report_seat_turns(self, gates: list[str]) -> dict[str, Any]:
        """The per-seat talk turns (seat_turns.py): the one on screen, and every
        other seat's running off screen — its ask, how long, and whether it
        holds a pending approval. Read only; no turn is touched."""
        out: dict[str, Any] = {"seat_turn_on_screen": None, "seats_off_screen": []}
        try:
            lock = getattr(self, "_seat_turns_lock", None)
            if lock is not None:
                with lock:
                    turns = sorted(dict(self._seat_turns_map()).items())
            else:
                turns = sorted(dict(self._seat_turns_map()).items())
        except Exception:  # noqa: BLE001
            return out
        for name, turn in turns:
            entry = {"seat": name, "ask": _short(getattr(turn, "ask", ""), 160),
                     "running_s": int(turn.elapsed()), "approval_pending": name in gates}
            try:
                here = self._seat_turn_on_screen(turn)
            except Exception:  # noqa: BLE001
                here = False
            if here:
                out["seat_turn_on_screen"] = entry
            else:
                out["seats_off_screen"].append(entry)
        return out

    def _report_pane(self) -> dict[str, Any]:
        out: dict[str, Any] = {"pane": "", "address": ""}
        deck = getattr(self, "_deck", None)
        if deck is None:
            return out
        try:
            a, b, focus = deck.slot_tuple()
            out["slots"] = {"a": a, "b": b, "focus": focus}
            pid = deck._focused_panel_view()
            out["pane"] = pid
            if pid:
                address = ""
                dock = getattr(deck, "_dock", None)
                pane = (getattr(dock, "slots", None) or {}).get(pid) if dock is not None else None
                if pane is not None and getattr(pane, "address", None) is not None:
                    address = str(pane.address)
                out["address"] = address or deck._panel_address(pid)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _report_running(self, seat: str) -> list[str]:
        """House jobs with work in flight that the screen is not showing."""
        try:
            from xlii.jobs import _peek_registry

            reg = _peek_registry(self.state)
            jobs = reg.active_jobs() if reg is not None else []
        except Exception:  # noqa: BLE001
            return []
        out = []
        for j in jobs:
            name = str(getattr(j, "name", "") or "")
            if seat and name == seat:
                continue
            out.append(f"{name or j.kind} · {j.kind} · {int(j.elapsed())}s")
        return out

    def _report_receipt(self) -> dict | None:
        try:
            rec = getattr(getattr(self.state.agent, "session", None), "last_turn_receipt", None)
            return rec.to_dict() if rec is not None else None
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------ the click

    def report_off_reader(self, kind: str, msg: dict[str, Any], *, glass: bool = False) -> Any:
        """Run a report frame on a short-lived thread, never on the ws
        reader: a window grab takes seconds, and confirm / cancel frames for
        working seats must keep flowing meanwhile. The answer (the sheet, or
        the filed note) is sent when it is done. At most one sheet is built
        at a time (its window probe runs subprocesses): a second
        ``report_sheet`` while one is in flight is dropped — the first answer
        opens the sheet. Returns the thread, or None when dropped."""
        import threading

        if kind == "report_sheet":
            gate = self.__dict__.setdefault("_report_sheet_gate", threading.Lock())
            if not gate.acquire(blocking=False):
                return None
        else:
            gate = None

        def run() -> None:
            try:
                if kind == "report_sheet":
                    self.send_report_sheet(glass=glass)
                else:
                    self.handle_report(msg, glass=glass)
            except Exception:  # noqa: BLE001 — a report never takes the face down
                pass
            finally:
                if gate is not None:
                    gate.release()

        t = threading.Thread(target=run, name=f"face-{kind}", daemon=True)
        self._report_thread = t
        t.start()
        return t

    def handle_report(self, msg: dict[str, Any], *, glass: bool = False) -> dict | None:
        """File one report. Returns the row, or None when the report is off."""
        from xlii.buglog_report import ReportRefused, clean_actions, clean_keys, file_report

        conf = self._report_settings()
        if not conf["report"]:
            self.send({"type": "meta_message", "level": "warn",
                       "text": "report is off on this box (config buglog.report)"})
            return None
        raw = msg.get("switches") if isinstance(msg.get("switches"), dict) else {}
        switches = {k: raw.get(k) is True for k in ("window", "box", "keys")}
        # typed seconds exist only while Config keeps them (buglog.keys)
        switches["keys"] = switches["keys"] and bool(conf["keys"])
        window = None
        if switches["window"]:
            ok, reason = self._report_window_check(glass=glass)
            if ok:
                from xlii.window_shot import grab_face_window_only

                window = grab_face_window_only
            else:
                def window(_dest, _why=reason):
                    return False, _why
        keys = clean_keys(msg.get("keys"), int(conf["keys_seconds"])) if switches["keys"] else ""
        try:
            row = file_report(
                str(msg.get("line") or ""),
                look=self.report_look(msg.get("client")),
                actions=clean_actions(msg.get("actions")),
                switches=switches, cfg=getattr(self.state, "cfg", None),
                project=str(getattr(getattr(self.state, "project", None), "name", "") or ""),
                # the receipt only when the owner says the answer was wrong (decision 4)
                receipt=self._report_receipt() if msg.get("wrong") is True else None,
                keys=keys, window=window,
            )
        except ReportRefused as e:
            self.send({"type": "meta_message", "level": "warn", "text": f"report not filed: {e}"})
            return None
        except Exception as e:  # noqa: BLE001 — a failed report is said, never raised
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"report not filed: {type(e).__name__}: {e}"})
            return None
        note = f"report filed · {row['id']} · draft · " + ", ".join(row.get("layers") or ["always"])
        for layer, why in sorted((row.get("refused") or {}).items()):
            note += f" · {layer}: {why}"
        self.send({"type": "meta_message", "level": "info", "text": note})
        return row
