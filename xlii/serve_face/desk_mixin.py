"""Desk switch, Home, browser door, skin, and session-end.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any


class FaceDeskMixin:
    """Desk switch, Home, browser door, skin, and session-end."""

    def _bind_desk_hook(self) -> None:
        """``/project switch`` (and the new-folder system task) land the face pack."""
        try:
            self.state.on_desk_switched = self._on_desk_switched
            # `/project home`: a typed command already owns the turn, so it
            # takes the landing without the busy check the Home door makes.
            self.state.go_home = self._go_home_now
            self.state.on_stream_reset = self._on_stream_reset
            self.state.on_persona_forget = self._on_persona_forget
            self.state.on_clear_screen = self._on_clear_screen
        except Exception:  # noqa: BLE001
            pass

    def _on_stream_reset(self) -> None:
        """``/reset`` forgot the tape — glass must drop it, not wait for reload."""
        from xlii.face_glass_clear import clear_mark

        clear_mark(getattr(self.state, "project", None))
        self._clear_talk_tape()
        self.sync_stream()
        self.emit_open_peeks()

    def _on_persona_forget(self) -> None:
        """``/forget`` wiped the talk persona — drop RAM tape so glass matches mouth."""
        from xlii.face_glass_clear import clear_mark

        clear_mark(getattr(self.state, "project", None))
        self._clear_talk_tape()
        self.sync_stream()

    def _on_clear_screen(self) -> None:
        """``/clear`` / ``/cls`` — wipe glass pixels; talk on disk stays.

        Persists a per-project clear mark so reconnect / relaunch does not
        replay wiped turns through ``stream_sync``.
        """
        from xlii.face_glass_clear import write_mark_from_turns

        self._ensure_talk_tape_seeded_from_disk()
        write_mark_from_turns(
            getattr(self.state, "project", None),
            self._stream_turns_unfiltered(),
        )
        self.send({"type": "clear_transcript"})

    def run_exit_housekeeping(self) -> list[str]:
        """Face Config → on exit (2026-09-29). Runs in the face's shutdown, on
        Exit and on a closed window alike. Forget first (it drops the tape's
        clear mark along with Mojo's turns), then clear, so the tape starts
        empty either way. Never raises; returns what it did."""
        done: list[str] = []
        if getattr(self, "_exit_housekeeping_done", False):
            return done           # once per sitting: the graceful end and serve's finally both call it
        self._exit_housekeeping_done = True
        cfg = getattr(self.state, "cfg", None)
        project = getattr(self.state, "project", None)
        if cfg is None:
            return done
        if bool(getattr(cfg, "face_forget_mojo_on_exit", False)):
            try:
                n = _forget_desk_mojo(project, cfg)
                done.append(f"forgot mojo ({n} turns)")
            except Exception:  # noqa: BLE001 — exit must finish
                pass
        if bool(getattr(cfg, "face_clear_tape_on_exit", False)):
            try:
                from xlii.face_glass_clear import write_mark_from_turns

                self._ensure_talk_tape_seeded_from_disk()
                write_mark_from_turns(project, self._stream_turns_unfiltered())
                done.append("cleared tape")
            except Exception:  # noqa: BLE001
                pass
        return done

    def _on_desk_switched(self, project: Any) -> None:
        from xlii.project_paths import is_home_desk_project

        if is_home_desk_project(project):
            self._landed_root = ""
            self._desk_announce = ""
            self._stream_live = ""
            return
        announce = getattr(self, "_desk_announce", "") or "switched"
        self._desk_announce = ""
        self._land_folder(project, announce=announce)

    def go_home(self) -> bool:
        """Leave the bound folder for the blank-slate desk (scratch = home).

        Does **not** flip talk/lab — Home is leaving a project, not a posture.
        """
        if self._turn_mutation_busy():
            self.send({"type": "meta_message", "level": "warn",
                       "text": self._turn_mutation_busy_message("go home")})
            return False
        return self._go_home_now()

    def _go_home_now(self) -> bool:
        """The landing itself: the Home door after its busy check, and
        ``/project home`` (handed to the session as ``state.go_home``)."""
        try:
            from xlii.cmds.project.scratch import _ensure_home_desk
            from xlii.config import ProjectConfig
            from xlii.project_paths import is_home_desk_project
            from xlii.repl_cmds.switch import settle_home_desk, switch_to_code_project
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "error",
                       "text": f"home unavailable: {type(e).__name__}: {e}"})
            return False

        try:
            root = _ensure_home_desk()
            project = ProjectConfig.load(root)
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "error",
                       "text": f"home failed: {type(e).__name__}: {e}"})
            return False
        if project is None:
            self.send({"type": "meta_message", "level": "error",
                       "text": "home desk missing after ensure"})
            return False

        current = getattr(self.state, "project", None)
        already = is_home_desk_project(current)
        if already:
            self.send({"type": "meta_message", "level": "info",
                       "text": "already home — blank slate"})
            return True

        try:
            from xlii.recent_desks import touch_desk

            touch_desk(current)
        except Exception:  # noqa: BLE001
            pass

        kept = self.posture
        # Leaving-stream id before the switch repoints state.project — the tape
        # we're leaving parks under it (splice, not erase).
        leaving_sid = getattr(self, "_stream_live", "") or ""
        ctx = self.state.as_context_dict()
        try:
            switch_to_code_project(ctx, project, reload_surface=True)
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "error",
                       "text": f"home failed: {type(e).__name__}: {e}"})
            return False

        try:
            settle_home_desk(self.state, project)
        except Exception:  # noqa: BLE001
            pass
        self._home_pack_settled = True
        self._wb_posture_applied = None
        if self._deck is not None:
            self._deck.sync_pack(force=True)
        # Posture stays — Home is not Talk.
        self._set_posture(kept if kept in ("chat", "code") else "chat")
        try:
            self.send(self.mode_state())
            self.send(self.chrome_state())
            self.deck.send_snapshot()
            self.send(self.pane_catalog())
            self.send(self.plugin_catalog())
            self.send(self.workbench_catalog())
        except Exception:  # noqa: BLE001
            pass
        self._landed_root = ""
        self._stream_live = ""
        # Splice, not erase: park the leaving project's tape under its stream id,
        # then re-hang the home tape if one was parked (its "switched to X" reply
        # STAYS). No parked home tape → fall back to the disk reseed below.
        self._park_talk_tape(leaving_sid)
        self._restore_talk_tape("")
        self._disk_resume_announced = False
        self.sync_stream()
        self.emit_open_peeks()
        self.send({"type": "meta_message", "level": "info",
                   "text": "home — blank slate"})
        return True

    def open_research_tool(self, tool: str) -> bool:
        """Research-pack doors: kg / canvas (v1 → real store panes + teach).

        three-faces.md: tools on the pack, never a fourth face. v1 opens an
        existing pane that can hold research product; graph/whiteboard later.
        """
        t = (tool or "").strip().lower()
        if t in ("kg", "knowledge", "graph"):
            ok = self.deck.open_panel("wiki")
            self.send({
                "type": "meta_message", "level": "info",
                "text": "kg door → wiki (store facts & pages). "
                        "Graph edges / query later — still research tools, not a mode.",
            })
            # Bookmarks ride alongside as “nodes you already marked”.
            if ok:
                try:
                    self.deck.ensure_pane("bookmarks")
                except Exception:  # noqa: BLE001
                    pass
            return bool(ok)
        if t in ("canvas", "board", "whiteboard"):
            return bool(self.deck.open_panel("canvas"))
        self.send({
            "type": "meta_message", "level": "warn",
            "text": f"unknown research tool {tool!r} — kg | canvas | browser",
        })
        return False

    def open_terminal(self, run: str = "") -> bool:
        """Open a real terminal at the configured dest. ``run='mc'`` is Midnight Commander.

        The face is not a TTY — file managers stay in an emulator, not in Tauri.
        Dest is Options → Config → new terminal (this project / home / root / custom).
        """
        from xlii.desk import resolve_terminal_cwd
        from xlii.interactive import launch_in_external_terminal

        state = self.state
        cfg = getattr(state, "cfg", None)
        cwd = resolve_terminal_cwd(state, cfg)
        pref = str(getattr(cfg, "tui_terminal", "") or "")
        ok, msg = launch_in_external_terminal(cwd, run=run, preferred=pref)
        self.send({"type": "meta_message", "text": msg,
                   "level": "success" if ok else "warn"})
        return ok

    def set_terminal_cwd_path(self, path: str) -> bool:
        """Persist Tools → New terminal custom folder (from the config claim)."""
        from xlii.desk import apply_terminal_cwd_path

        cfg = getattr(self.state, "cfg", None)
        ok, msg = apply_terminal_cwd_path(cfg, path)
        self.send({"type": "meta_message", "text": msg,
                   "level": "success" if ok else "warn"})
        try:
            self.send(self.chrome_state())
        except Exception:
            # Best-effort chrome refresh — the setting is already persisted.
            pass
        try:
            self.deck.send_snapshot()
        except Exception:
            # Best-effort snapshot — the setting is already persisted.
            pass
        return ok

    def set_face_skin(self, name: str) -> bool:
        """Persist the face web skin (survives Tauri relaunch; localStorage does not)."""
        skin = (name or "").strip().lower()
        from xlii.skin_packs import is_known_skin

        if not is_known_skin(skin):
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"unknown skin {name!r}"})
            return False
        cfg = getattr(self.state, "cfg", None)
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
            try:
                self.state.cfg = cfg
            except Exception:
                # Keep the local cfg even if state refuses the attribute.
                pass
        try:
            cfg.face_skin = skin
        except Exception:
            # Best-effort — save() below persists whatever landed.
            pass
        try:
            save = getattr(cfg, "save", None)
            if callable(save):
                save()
        except Exception as e:
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"skin not saved: {type(e).__name__}: {e}"})
            return False
        try:
            self.send(self.chrome_state())
        except Exception:
            # Best-effort chrome refresh — the skin is already saved.
            pass
        return True

    def _persist_face_pref(self, field: str, value: Any) -> bool:
        cfg = getattr(self.state, "cfg", None)
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
            try:
                self.state.cfg = cfg
            except Exception:
                # The preference is on disk either way; a state object that
                # refuses the attribute just keeps the old cfg in memory.
                pass
        try:
            setattr(cfg, field, value)
        except Exception:
            return False
        try:
            save = getattr(cfg, "save", None)
            if callable(save):
                save()
        except Exception as e:
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"{field} not saved: {type(e).__name__}: {e}"})
            return False
        try:
            self.send(self.chrome_state())
        except Exception:
            # The preference is already persisted; the client re-reads chrome
            # on reconnect.
            pass
        return True

    def set_face_fkeys(self, visible: bool) -> bool:
        return self._persist_face_pref("face_fkeys", bool(visible))

    def set_face_menubar(self, visible: bool) -> bool:
        """panel-hub H3: the top menu is optional chrome. The hub (F2 / edge
        swipe) never rides this flag."""
        return self._persist_face_pref("face_menubar", bool(visible))

    def set_face_bold(self, on: bool) -> bool:
        return self._persist_face_pref("face_bold", bool(on))

    def set_face_autosnap(self, on: bool) -> bool:
        return self._persist_face_pref("face_autosnap", bool(on))

    def set_face_background(self, on: bool) -> bool:
        return self._persist_face_pref("face_background", bool(on))

    # -- the tape-background drop page (backdrops.py, 2026-10-05) ----------- #

    def _backdrop_cfg(self) -> Any:
        cfg = getattr(self.state, "cfg", None)
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
            try:
                self.state.cfg = cfg
            except Exception:  # noqa: BLE001 — a state that refuses the attribute keeps the old cfg
                pass
        return cfg

    def _persist_backdrop(self, cfg: Any) -> bool:
        """Save, then hand the face both the chrome (it repaints the tape at
        once) and the page's own state."""
        ok = True
        try:
            save = getattr(cfg, "save", None)
            if callable(save):
                save()
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"tape background not saved: {type(e).__name__}: {e}"})
            ok = False
        try:
            self.send(self.chrome_state())
        except Exception:  # noqa: BLE001 — the client re-reads chrome on reconnect
            pass
        self.send_backdrop_page()
        return ok

    def _look_targets(self) -> list[dict]:
        """The seats the page may target, each with its icon url when it has one."""
        try:
            from xlii.roster import load_roster
            from xlii.seat_look import seat_looks

            names = list(load_roster().seats)
        except Exception:  # noqa: BLE001 — no roster: the tape is the only target
            return []
        looks = seat_looks(names)
        return [{"name": n, "icon": (looks.get(n) or {}).get("icon64") or (looks.get(n) or {}).get("icon") or ""}
                for n in names]

    def _look_seat(self, msg: dict[str, Any]) -> str:
        """The seat a page message targets ('' = the tape itself). A name the
        roster does not hold is refused by name (seat-look L1)."""
        seat = str(msg.get("seat") or "").strip()
        if not seat:
            return ""
        from xlii.seat_look import valid_seat_name

        if not valid_seat_name(seat) or seat not in {t["name"] for t in self._look_targets()}:
            raise ValueError(f"no seat named {seat!r} on the roster")
        return seat

    def send_backdrop_page(self, *, refused: str = "", seat: str = "") -> None:
        from xlii.serve_face.backdrops import page_state

        try:
            st = page_state(self._backdrop_cfg())
        except Exception as e:  # noqa: BLE001 — a broken config still gets a page, never a traceback
            st = {"type": "backdrop_page", "mode": "skin", "problems": [f"config unreadable ({type(e).__name__})"]}
        st["targets"] = self._look_targets()
        st["seat"] = seat
        # seat-look L3: the tape and the page always agree — while a seat's pair
        # paints, the page says whom the tape is following
        try:
            from xlii.serve_face.backdrops import backdrop_state

            st["following"] = str(backdrop_state(self._backdrop_cfg(), seat=self._backdrop_seat()).get("seat") or "")
        except Exception:  # noqa: BLE001
            st["following"] = ""
        if seat:
            try:
                from xlii.seat_look import look_state

                st["look"] = look_state(seat)
            except Exception as e:  # noqa: BLE001
                st["look"] = {"seat": seat, "problem": f"{type(e).__name__}"}
        if refused:
            st["problems"] = [refused, *(st.get("problems") or [])]
        self.send(st)

    def _backdrop_refuse(self, why: str, *, seat: str = "") -> None:
        self.send({"type": "meta_message", "level": "warn", "text": f"tape background: {why}"})
        try:
            self.send(self.chrome_state())          # the tape and the page always agree
        except Exception:  # noqa: BLE001
            pass
        self.send_backdrop_page(refused=why, seat=seat)

    def _backdrop_guarded(self, fn: Any, msg: dict[str, Any]) -> bool:
        """Every backdrop verb runs here: whatever the config or the message
        holds, the socket's reader survives and the page hears why."""
        def _seat_if_known() -> str:
            try:
                return self._look_seat(msg)
            except Exception:  # noqa: BLE001
                return ""

        try:
            return bool(fn(msg))
        except ValueError as e:                      # a refusal by name (an unknown seat, a bad shape)
            self._backdrop_refuse(str(e), seat=_seat_if_known())
            return False
        except Exception as e:  # noqa: BLE001
            self._backdrop_refuse(f"{type(e).__name__}: {e}", seat=_seat_if_known())
            return False

    def _backdrop_take(self, posture: str, data: bytes, *, seat: str = "") -> bool:
        from xlii.serve_face.backdrops import save_dropped_image, set_pairing_image

        if seat:
            # seat-look L1: the image belongs to the seat; the tape's pairing is untouched
            from xlii.seat_look import save_look_image

            rel, why = save_look_image(seat, posture, data)
            if not rel:
                self._backdrop_refuse(why, seat=seat)
                return False
            try:
                self.send(self.chrome_state())      # seat_looks rides the chrome: the strip repaints
            except Exception:  # noqa: BLE001
                pass
            self.send_backdrop_page(seat=seat)
            return True
        rel, why = save_dropped_image(posture, data)
        if not rel:
            self._backdrop_refuse(why)
            return False
        cfg = self._backdrop_cfg()
        set_pairing_image(cfg, posture, rel)
        return self._persist_backdrop(cfg)

    def handle_backdrop_drop(self, msg: dict[str, Any]) -> bool:
        """A file dropped on the page in a browser: its bytes ride base64."""
        import base64
        import binascii

        seat = self._look_seat(msg)
        posture = str(msg.get("posture") or "").strip().lower()
        raw = msg.get("b64")
        if raw is not None and not isinstance(raw, str):
            self._backdrop_refuse("invalid base64", seat=seat)
            return False
        try:
            data = base64.b64decode(raw or "", validate=True)
        except (binascii.Error, ValueError, TypeError):
            self._backdrop_refuse("invalid base64", seat=seat)
            return False
        return self._backdrop_take(posture, data, seat=seat)

    def handle_backdrop_paths(self, msg: dict[str, Any]) -> bool:
        """A file dropped on the DESKTOP window: Tauri hands the page the
        path (the sidecar is on this machine), the first one is the image.
        Only the desktop window may name a path — it said so in its hello —
        and a refusal never says whether the path exists, is readable or is
        something else: one answer for every miss."""
        from xlii.serve_face.backdrops import _MAX_BYTES, sniff_image

        if not bool(getattr(self, "client_tauri", False)):
            self._backdrop_refuse("a path drop is the desktop window's; in a browser drop the file itself")
            return False
        seat = self._look_seat(msg)
        posture = str(msg.get("posture") or "").strip().lower()
        paths = msg.get("paths")
        raw = paths[0] if isinstance(paths, list) and paths else None
        miss = "not an image file"
        if not isinstance(raw, str) or not raw:
            self._backdrop_refuse(miss, seat=seat)
            return False
        p = Path(raw).expanduser()
        try:
            if not p.is_absolute() or not p.is_file():
                self._backdrop_refuse(miss, seat=seat)
                return False
            if p.stat().st_size > _MAX_BYTES:
                self._backdrop_refuse(f"{p.name}: larger than {_MAX_BYTES // (1024 * 1024)} MB", seat=seat)
                return False
            data = p.read_bytes()
        except (OSError, ValueError):
            self._backdrop_refuse(miss, seat=seat)
            return False
        if not sniff_image(data):
            self._backdrop_refuse(miss, seat=seat)   # read or not, the answer is the same
            return False
        return self._backdrop_take(posture, data, seat=seat)

    def handle_backdrop_set(self, msg: dict[str, Any]) -> bool:
        """fit · opacity · texture on the page's pairing, or the choice
        itself: mode skin · off · mine."""
        from xlii.serve_face.backdrops import DROP_PAIRING, adjust_pairing, parse_backdrops

        seat = self._look_seat(msg)
        if seat:
            self._backdrop_refuse("fit, opacity and the choice are the tape's; a seat has only its images", seat=seat)
            return False
        cfg = self._backdrop_cfg()
        # Validate everything first; the config moves only when all of it holds.
        choice = None
        mode = msg.get("mode")
        if mode is not None:
            m = str(mode).strip().lower()
            if m == "off":
                choice = ("off", False, None)
            elif m == "skin":
                choice = ("skin", True, "skin")
            elif m == DROP_PAIRING and DROP_PAIRING in parse_backdrops(cfg)[0]:
                choice = (DROP_PAIRING, True, DROP_PAIRING)
            else:
                self._backdrop_refuse(f"no such choice: {m}")
                return False
        if any(k in msg for k in ("fit", "opacity", "texture")):
            before = getattr(cfg, "face_backdrops", None)
            ok, why = adjust_pairing(cfg, fit=msg.get("fit"), opacity=msg.get("opacity"), texture=msg.get("texture"))
            if not ok:
                cfg.face_backdrops = before
                self._backdrop_refuse(why)
                return False
        if choice is not None:
            _, on, pick = choice
            cfg.face_background = on
            if pick is not None:
                cfg.face_backdrop = pick
        return self._persist_backdrop(cfg)

    def handle_backdrop_clear(self, msg: dict[str, Any]) -> bool:
        from xlii.serve_face.backdrops import clear_pairing_image

        seat = self._look_seat(msg)
        role = str(msg.get("posture") or "").strip().lower()
        if seat:
            from xlii.seat_look import clear_look

            ok, why = clear_look(seat, role)
            if not ok:
                self._backdrop_refuse(why, seat=seat)
                return False
            try:
                self.send(self.chrome_state())
            except Exception:  # noqa: BLE001
                pass
            self.send_backdrop_page(seat=seat)
            return True
        cfg = self._backdrop_cfg()
        ok, why = clear_pairing_image(cfg, role)
        if not ok:
            self._backdrop_refuse(why)
            return False
        return self._persist_backdrop(cfg)

    def set_face_hub(self, *, open_: "bool | None" = None, width: "int | None" = None) -> bool:
        """The desk hub's open state and dragged width, kept in config so a
        restart (fresh origin, empty localStorage) comes back the same."""
        ok = True
        if open_ is not None:
            ok = self._persist_face_pref("face_hub_open", bool(open_)) and ok
        if width is not None:
            ok = self._persist_face_pref("face_hub_width", int(width)) and ok
        return ok

    def set_face_split(self, pct: int) -> bool:
        """The two-pane split you dragged (left column %), kept in config for
        the same fresh-origin reason as the hub."""
        return self._persist_face_pref("face_split_pct", int(pct))

    def open_browser(self, url: str = "", *, headless: bool = False) -> bool:
        """Quick-strip browser door: **visible** Chromium (CDP) when available.

        Face default is *headed* (``headless=False``) so the strip button opens
        a real window. Agent-tool callers can still pass ``headless=True``.
        Prefers the process-local research browser (:mod:`xlii.agent_browser`)
        so the agent can later ``browser extract`` the same session. Falls
        back to the OS default browser (new window) if Chromium is missing.

        Empty *url* → forge ``origin`` when present, else project ``file://``
        root; bare open with no URL still spawns a blank agent session.
        """
        import webbrowser
        from urllib.parse import urlparse

        target = (url or "").strip()
        if not target:
            target = self._default_browser_url()

        # --- agent Chromium (path 3) ---
        try:
            from xlii.agent_browser import find_chromium, open_session
        except Exception:  # noqa: BLE001
            find_chromium = None  # type: ignore[assignment]
            open_session = None  # type: ignore[assignment]

        if find_chromium is not None and open_session is not None and find_chromium():
            try:
                snap = open_session(url=target or "", headless=headless)
            except Exception as e:  # noqa: BLE001
                self.send({"type": "meta_message", "level": "error",
                           "text": f"agent browser: {type(e).__name__}: {e}"})
                return False
            if snap.ok:
                shown = (snap.url or target or "about:blank")
                if len(shown) > 100:
                    shown = shown[:97] + "…"
                title = (snap.title or "").strip()
                bit = f" — {title}" if title else ""
                mode = "headless" if snap.headless else "window"
                self.send({
                    "type": "meta_message", "level": "info",
                    "text": (
                        f"browser → {shown}{bit} "
                        f"({mode}, pid {snap.pid}) · "
                        "agent tool: browser extract | close"
                    ),
                })
                return True
            # Agent path failed — report clearly (do NOT claim "no Chromium"
            # when the binary exists but CDP/profile lock failed).
            self.send({
                "type": "meta_message", "level": "warn",
                "text": f"agent browser failed: {snap.error or 'unknown error'}",
            })
            if not target:
                self.send({
                    "type": "meta_message", "level": "info",
                    "text": "browser — no URL to open in OS fallback "
                            "(Home has no forge remote). "
                            "Ask the agent: browser open url=https://… "
                            "or switch into a project first.",
                })
                return False
            self.send({"type": "meta_message", "level": "info",
                       "text": "trying OS browser…"})

        if not target:
            self.send({"type": "meta_message", "level": "info",
                       "text": "browser — install chromium (or set $XLII_CHROMIUM) "
                               "and retry, or pass a URL / switch into a project"})
            return False
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https", "file"):
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"browser refused scheme {parsed.scheme!r}"})
            return False
        try:
            from xlii.desk import resolve_browser

            pref = resolve_browser(getattr(self.state, "cfg", None))
        except Exception:
            pref = None
        if pref:
            import shlex
            import subprocess

            try:
                subprocess.Popen(
                    [*shlex.split(pref), target],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                shown = target if len(target) < 120 else target[:117] + "…"
                self.send({"type": "meta_message", "level": "info",
                           "text": f"OS browser → {shown} ({pref})"})
                return True
            except Exception as e:  # noqa: BLE001
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"configured browser failed ({pref}): {e}"})
        try:
            # new=1 → prefer a new window (product: strip door = visible window).
            ok = webbrowser.open(target, new=1)
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "error",
                       "text": f"browser: {type(e).__name__}: {e}"})
            return False
        shown = target if len(target) < 120 else target[:117] + "…"
        self.send({"type": "meta_message",
                   "level": "info" if ok else "warn",
                   "text": f"OS browser → {shown}" if ok else
                           f"browser could not open {shown}"})
        return bool(ok)

    def _default_browser_url(self) -> str:
        """Best URL for the research browser door (forge → file://)."""
        import subprocess

        project = getattr(self.state, "project", None)
        root = getattr(project, "project_root", None) if project else None
        name = (getattr(project, "name", "") or "") if project else ""
        surface_scratch = (
            getattr(self.state, "scratch", False)
            or str(name).startswith("scratch/")
        )
        if not root:
            return ""
        root_p = Path(root).expanduser()
        if not surface_scratch:
            try:
                r = subprocess.run(
                    ["git", "-C", str(root_p), "remote", "get-url", "origin"],
                    capture_output=True, text=True, timeout=2,
                )
                remote = (r.stdout or "").strip()
                if remote.startswith("http://") or remote.startswith("https://"):
                    return remote.removesuffix(".git")
                if remote.startswith("git@"):
                    host_path = remote.split("@", 1)[-1]
                    host, _, path = host_path.partition(":")
                    path = path.removesuffix(".git")
                    if host and path:
                        return f"https://{host}/{path}"
            except Exception:
                # No git, no origin remote, or the 2s timeout expired — fall
                # through to the local file:// URI below.
                pass
            try:
                return root_p.resolve().as_uri()
            except Exception:
                return ""
        return ""

    def _request_session_end(self, reason: str = "exit") -> None:
        """Graceful teardown + tell the client to leave (close Tauri window).

        ``/exit`` / ``/quit`` used to only set ``_shutdown`` and print bye — the
        accept loop stopped, but the Tauri webview stayed open forever. Run the
        same exit sequence as the inline REPL (save / journal / habits / jobs),
        then emit ``session_end`` so the face host can ``window.close()``.
        """
        if getattr(self, "_session_end_sent", False):
            self._shutdown.set()
            return
        self._session_end_sent = True
        try:
            self.state.quit_requested = True
        except Exception:
            # A state stub without the flag still gets the cancel and teardown
            # below.
            pass
        # Halt an in-flight agent/tool gate so save/teardown is not blocked.
        try:
            self.cancel()
        except Exception:
            # Cancel is a courtesy to unblock teardown; failing it must not
            # stop the session from ending.
            pass

        def _print(msg: str) -> None:
            # Rich markup from exit_sequence → plain text for the wire.
            text = msg
            try:
                from rich.text import Text
                text = Text.from_markup(msg).plain
            except Exception:
                # rich missing or the markup is malformed — fall back to the
                # raw message set above.
                pass
            text = (text or "").strip()
            if text:
                self.send({"type": "meta_message", "text": text, "level": "info"})

        try:
            from xlii.exit_sequence import end_code_session, run_graceful_exit

            run_graceful_exit(
                self.state,
                printer=_print,
                on_exit=lambda: end_code_session(self.state, console=self.state.console),
            )
        except Exception as e:  # noqa: BLE001 — exit must still close the window
            self.send({"type": "meta_message",
                       "text": f"exit cleanup: {type(e).__name__}: {e}",
                       "level": "warn"})

        # Face Config → on exit (forget mojo / clear tape). HERE, in the one
        # graceful end both Exit and a closed window take — the stdin-close
        # path ends with os._exit(0), which never reaches serve's finally.
        try:
            self.run_exit_housekeeping()
        except Exception:  # noqa: BLE001 — exit must finish
            pass
        try:
            from xlii.face_receipt import note_project

            note_project(getattr(self.state, "project", None), reason=reason or "exit")
        except Exception:  # noqa: BLE001
            pass
        self.send({
            "type": "session_end",
            "reason": reason,
            "message": "session saved — bye",
        })
        self._shutdown.set()
        # Drop the live socket shortly after so a stuck client still tears down
        # the accept loop path; session_end is the normal close signal.
        def _drop() -> None:
            time.sleep(0.15)
            with self._client_lock:
                live, self._client = self._client, None
            if live is not None:
                try:
                    live.close()
                except OSError:
                    # Already closed, or half-open after the peer vanished.
                    pass

        threading.Thread(target=_drop, name="face-session-end", daemon=True).start()


def _forget_desk_mojo(project: Any, cfg: Any) -> int:
    """The /forget wipe for the desk's MOJO (the default journal persona) —
    not whichever seat happened to be chatting at exit. Returns turns removed."""
    from xlii.cmds.sessions.resolve import _lookup_persona, ensure_default_persona
    from xlii.face_glass_clear import clear_mark
    from xlii.persona import DEFAULT_PERSONA_ID, resolve_default_persona
    from xlii.transcript import clear_turns

    pid = resolve_default_persona(project=project, cfg=cfg)
    persona = _lookup_persona(pid)
    if persona is None and pid == DEFAULT_PERSONA_ID:
        persona = ensure_default_persona()
    if persona is None:
        return 0
    removed = clear_turns(persona.turns_dir)
    try:
        from xlii.bearings import sidecar_path

        side = sidecar_path(persona.turns_dir)
        if side is not None and side.is_file():
            side.unlink()
    except Exception:  # noqa: BLE001 — bookkeeping beside the turns
        pass
    if project is not None:
        try:
            clear_mark(project)
        except Exception:  # noqa: BLE001
            pass
    return removed
