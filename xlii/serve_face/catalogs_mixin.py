"""Chrome, command/plugin/workbench/pane catalogs.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from xlii.serve_face.wire import _UNAVAILABLE_SLASH
from xlii.turn_events import CommandCatalog, CommandEntry, ModeState
from xlii.ws_protocol import serialize_event


def persona_display_model(persona: str, cfg: Any, fallback: str) -> str:
    """The model to SHOW for the active persona (punch-list item 1).

    When the active persona is a roster seat running on a gig brain
    (e.g. scribe on ``gig:meta-muse``), the badge must name THAT seat's model
    (``muse-spark-1.3``), not the home/orchestrator model the chrome resolved.
    A persona's roster seat is the seat of the same name; its brain resolves to
    a model:
      * ``gig:<name>`` → the provider's ``model`` (read straight from config —
        never resolve_gig_backend, which needs the vault key and would prompt).
      * a loadout ``model`` override on the persona file → that.
      * ``pool`` → the system agents' standard brain (``cfg.system_brain``),
        resolved the way the seat's turn resolves it (``seat_brain_spec``) —
        2026-10-25: dj, Howie and the other pool seats ran on grok-4.7 while
        the badge said the home's Claude;
      * ``model:<id>`` → that model; ``home`` / no seat → the fallback.
    Best-effort: any failure returns the fallback unchanged."""
    pid = (persona or "").strip()
    if not pid:
        return fallback
    try:
        from xlii.roster import gig_brain_name, seat_brain_spec

        spec = seat_brain_spec(pid, cfg)
        if spec is not None:
            gig = gig_brain_name(spec)
            if gig:
                from xlii.chat_backend import gig_providers

                provider = gig_providers(cfg).get(gig)
                if provider is not None and getattr(provider, "model", ""):
                    return str(provider.model)
            else:
                from xlii.brains import brain_model

                model = brain_model(spec)
                if model:
                    return model
    except Exception:  # noqa: BLE001 — the badge degrades to the fallback, never errors
        pass
    try:
        from xlii.persona import Persona

        lo = Persona(pid).loadout or {}
        m = lo.get("model")
        if isinstance(m, str) and m.strip():
            return m.strip()
    except Exception:  # noqa: BLE001
        pass
    return fallback


class FaceCatalogsMixin:
    """Chrome, command/plugin/workbench/pane catalogs."""

    # ------------------------------------------------------------ chrome

    def _chrome_binds(self) -> list:
        try:
            from xlii.binds import chrome_rows

            project = getattr(self.state, "project", None)
            xli = getattr(project, "xli_dir", None) if project is not None else None
            return chrome_rows(xli)
        except Exception:
            return []

    def _fabric_node_names(self) -> list[str]:
        try:
            cfg = getattr(self.state, "cfg", None)
            nodes = getattr(cfg, "fabric_nodes", None) or {}
            return sorted(str(k) for k in nodes if str(k).strip())
        except Exception:
            return []

    def chrome_state(self) -> dict[str, Any]:
        """The F1 HUD rail: project · workbench · persona · model · posture ·
        provider readiness. Best-effort per field — the rail degrades to
        blanks, never to an error frame."""
        from pathlib import Path

        from xlii.turn_events import ChromeState

        self._prefer_home_pack()
        state = self.state
        project = getattr(state, "project", None)
        wb = getattr(state, "workbench", None)
        persona = model = ""
        try:
            from xlii.persona import talk_persona_id

            persona = talk_persona_id(state=state, project=project,
                                      cfg=getattr(state, "cfg", None))
        except Exception:
            persona = ""  # HUD degrades to blank — persona resolution is optional
        try:
            from xlii.agent import resolve_orchestrator_model_for_session

            model, _ = resolve_orchestrator_model_for_session(
                cfg=state.cfg, agent=state.agent, state=state
            )
        except Exception:
            model = getattr(getattr(state, "cfg", None), "orchestrator_model", "") or ""
        try:
            from xlii.chat_backend import home_model

            # A foreign home (home.provider = claude) answers on its own row's
            # model; the xAI role model above would name a brain the turn never calls.
            model = home_model(state.cfg, model)
        except Exception:
            pass  # the resolved model stands; the badge is a hint, not a gate
        # punch-list item 1: the badge follows the ACTIVE persona's brain — a
        # gig seat (scribe → gig:meta-muse) shows its own model, not home's.
        # 2026-10-25: and the seat that has the mouth (a /howto or front-door
        # answer: Howie spoke on Mojo's tape) — the same seat the backdrop follows.
        speaking = ""
        try:
            speaking = self._backdrop_seat()
        except Exception:  # noqa: BLE001 — no mouth known: the persona's brain
            speaking = ""
        model = persona_display_model(speaking or persona, getattr(state, "cfg", None), model)
        ready = total = 0
        try:
            import os

            from xlii.providers import load_manifests

            manifests = load_manifests(getattr(project, "xli_dir", None))
            total = len(manifests)
            ready = sum(
                1 for m in manifests.values()
                if m.auth.kind and os.environ.get(m.auth.key_env, "").strip()
            )
        except Exception:
            ready = total = 0  # provider manifests are optional — degrade to zeros
        quick: list = []
        try:
            from xlii.workbench import quick_launch_buttons

            quick = list(quick_launch_buttons(wb))
        except Exception:
            quick = []
        surface = "code"
        try:
            from xlii.status import surface_axis

            surface = surface_axis(state) or "code"
        except Exception:
            if getattr(state, "scratch", False):
                surface = "scratch"
            elif self.posture == "chat":
                surface = "chat"
        # three-faces: Home/scratch is not a "project" identity — omit name so
        # the face does not show a project pill until they switch into a real tree.
        proj_name = getattr(project, "name", "") or ""
        # Home roam has no folder identity. A named collection (even
        # scratch/<pile>) keeps its name — it's a real directory.
        # Persona islands (chat/<name>) are the persona chip, not a second label.
        if surface == "scratch" or proj_name == "scratch/home":
            proj_name = ""
        else:
            try:
                from xlii.persona import persona_id_from_project_name as _pid_from_proj

                if _pid_from_proj(proj_name):
                    proj_name = ""
            except Exception:
                # Persona mapping is optional here; on any failure keep the
                # current project label unchanged.
                pass
        # Home always offers switch first (even if pack predates the home type).
        if surface == "scratch":
            ids = {str(b.get("id") or "") for b in quick}
            switch_ids = ("switch", "join")  # join = legacy id
            has_switch = bool(ids & set(switch_ids))
            if not has_switch and "projects" not in ids:
                quick = [{"id": "switch", "label": "switch",
                          "action": "pane:projects"}] + quick
            elif not has_switch and "projects" in ids:
                # Prefer the product label "switch" at the front.
                rest = [b for b in quick if b.get("id") != "projects"]
                quick = [{"id": "switch", "label": "switch",
                          "action": "pane:projects"}] + rest
            elif "join" in ids and "switch" not in ids:
                # Normalize legacy join id → product label without reordering.
                quick = [
                    ({"id": "switch", "label": "switch", "action": "pane:projects"}
                     if b.get("id") == "join" else b)
                    for b in quick
                ]
        chat_tier = "off"
        try:
            sess = getattr(getattr(state, "agent", None), "session", None)
            raw_t = getattr(sess, "chat_tier", None) if sess is not None else None
            chat_tier = str(raw_t) if raw_t else "off"
        except Exception:
            chat_tier = "off"
        trust = "safe"
        try:
            from xlii.status import trust_axis

            trust = trust_axis(state) or "safe"
        except Exception:
            if getattr(state, "freeball", False):
                trust = "freeball"
            elif getattr(state, "yolo", False):
                trust = "yolo"
        meter = session = ""
        try:
            from xlii.session_meter import context_meter_text, session_usage_text

            meter = context_meter_text(state, model=model or "")
            session = session_usage_text(state)
        except Exception:
            meter = session = ""
        pane_side = "right"
        pane_width_pct = 0
        try:
            cfg = getattr(state, "cfg", None)
            # the face has ONE side: a side-by-side pane sits on the hub's edge
            # (hub_side). tui_panel_side stays the TUI's own knob.
            raw_side = str(getattr(cfg, "hub_side", "") or "left").lower()
            pane_side = "right" if raw_side == "right" else "left"
            pane_width_pct = int(getattr(cfg, "panel_width_pct", 0) or 0)
        except Exception:
            pane_side, pane_width_pct = "left", 0
        hub_side = "left"
        try:
            hub_side = "right" if str(getattr(getattr(state, "cfg", None), "hub_side", "") or "").lower() == "right" else "left"
        except Exception:
            hub_side = "left"
        cwd_label = ""
        try:
            from xlii.desk_files import files_address

            pointed = files_address(project)
            if pointed:
                cwd_label = pointed
        except Exception:
            cwd_label = ""
        if not cwd_label:
            try:
                from xlii.repl import format_shell_cwd

                cwd_label = format_shell_cwd(state) or ""
            except Exception:
                cwd_label = ""
        jobs_active = jobs_unseen = 0
        jobs_pills: list = []
        try:
            from xlii.jobs import _peek_registry, chrome_pills

            reg = _peek_registry(state)
            if reg is not None:
                jobs_active = len(reg.active_jobs())
                jobs_unseen = len(reg.unseen_done())
            jobs_pills = chrome_pills(state)
        except Exception:
            jobs_active = jobs_unseen = 0
            jobs_pills = []
        slot_a, slot_b, slot_focus = "stream", "", "a"
        slot_catalog: list = []
        try:
            slot_a, slot_b, slot_focus = self.deck.slot_tuple()
            slot_catalog = self.deck.slot_catalog()
        except Exception:
            slot_a, slot_b, slot_focus = "stream", "", "a"
            slot_catalog = []
        journal = ""
        try:
            from xlii.status import journal as journal_badge

            if str(journal_badge(state) or "").endswith("●"):
                journal = "on"
        except Exception:
            journal = ""
        browser = browser_url = ""
        try:
            from xlii.agent_browser import session_peek

            peek = session_peek()
            if peek.ok:
                browser = "hidden" if peek.headless else "window"
                browser_url = (peek.url or peek.title or "").strip()
        except Exception:
            browser = browser_url = ""
        recent: list = []
        try:
            from xlii.recent_desks import list_recent

            recent = list_recent()
            here = ""
            if surface != "scratch":
                root = getattr(getattr(state, "project", None), "project_root", None)
                if root is not None:
                    here = str(Path(root).resolve())
            if here:
                for row in recent:
                    if str(row.get("path") or "") == here:
                        row["current"] = True
        except Exception:
            recent = []
        recent_agents: list = []
        try:
            from xlii.recent_desks import list_recent_agents

            recent_agents = list_recent_agents()
            for row in recent_agents:
                if persona and row.get("name") == persona:
                    row["current"] = True
        except Exception:
            recent_agents = []
        term_cwd = "this project"
        try:
            from xlii.desk import term_cwd_label

            term_cwd = term_cwd_label(getattr(state, "cfg", None))
        except Exception:
            term_cwd = "this project"
        face_skin = ""
        face_fkeys = True
        face_menubar = True
        face_bold = False
        face_autosnap = False
        face_background = True
        face_hub_open = False
        face_hub_width = 0
        face_split_pct = 0
        face_hub_strip = True
        face_hub_close_on_select = False
        face_agent_strip = True
        report_mark = True
        report_keys = False
        try:
            cfg = getattr(state, "cfg", None)
            raw_skin = str(getattr(cfg, "face_skin", "") or "").strip().lower()
            from xlii.skin_packs import is_known_skin

            if is_known_skin(raw_skin):
                face_skin = raw_skin
            if cfg is not None:
                face_fkeys = bool(getattr(cfg, "face_fkeys", True))
                face_menubar = bool(getattr(cfg, "face_menubar", True))
                face_bold = bool(getattr(cfg, "face_bold", False))
                face_autosnap = bool(getattr(cfg, "face_autosnap", False))
                face_background = bool(getattr(cfg, "face_background", True))
                face_hub_open = bool(getattr(cfg, "face_hub_open", False))
                face_hub_strip = bool(getattr(cfg, "face_hub_strip", True))
                face_hub_close_on_select = bool(getattr(cfg, "face_hub_close_on_select", False))
                face_agent_strip = bool(getattr(cfg, "face_agent_strip", True))
                from xlii.buglog_report import settings as report_settings

                report_conf = report_settings(cfg)
                report_mark = bool(report_conf["report"])
                report_keys = bool(report_conf["keys"])
                try:
                    face_hub_width = max(0, int(getattr(cfg, "face_hub_width", 0) or 0))
                except (TypeError, ValueError):
                    face_hub_width = 0
                try:
                    face_split_pct = int(getattr(cfg, "face_split_pct", 0) or 0)
                except (TypeError, ValueError):
                    face_split_pct = 0
                face_split_pct = face_split_pct if 1 <= face_split_pct <= 99 else 0
        except Exception:
            face_skin = ""
            face_fkeys = True
            face_menubar = True
            face_bold = False
        howto: list = []
        about_line = about_credit = ""
        about_taglines: list = []
        about_version = about_signs = ""
        about_facts: list = []
        try:
            from xlii.about import about_payload, howto_menu_rows

            howto = howto_menu_rows()
            about = about_payload()
            about_line = str(about.get("line") or "")
            about_credit = str(about.get("credit") or "")
            about_taglines = list(about.get("taglines") or [])
            about_version = str(about.get("version") or "")
            raw_facts = about.get("facts") or []
            about_facts = [str(x) for x in raw_facts if x] if isinstance(raw_facts, list) else []
            about_signs = str(about.get("signs") or "")
        except Exception:
            howto = []
            about_line = about_credit = ""
            about_taglines = []
            about_version = about_signs = ""
            about_facts = []
        glass = mouth = mouth_via = ""
        try:
            from xlii.glass import live_chrome

            glass, mouth, mouth_via = live_chrome()
        except Exception:
            glass, mouth, mouth_via = "", "desk", ""
        house_meter_state = "live"
        try:
            from xlii.power import house_meter

            house_meter_state = house_meter()
        except Exception:
            house_meter_state = "live"
        bp_fields = {
            "brain_posture": "multi",
            "brain_posture_one": "",
            "brain_posture_paranoid": "",
            "brain_posture_label": "",
        }
        try:
            from xlii.brain_posture import chrome_fields

            bp_fields = chrome_fields(cfg, include_providers=not self._phone_glass())
        except Exception:
            pass
        daemon_running = False
        daemon_xmpp = ""
        try:
            from xlii.daemon_lifecycle import daemon_xmpp_status, is_running

            daemon_running = is_running()
            status = daemon_xmpp_status()
            if daemon_running:
                daemon_xmpp = status
            elif status == "auth_failed":
                # Process is down; the log still names a failed attempt.
                # Connecting-while-dead vs never-started both collapse to
                # stopped (⊘) — the wire cannot tell those apart.
                daemon_xmpp = "auth_failed"
            else:
                daemon_xmpp = "stopped"
        except Exception:
            daemon_running = False
            daemon_xmpp = ""
        roster_count = 0
        seats: list = []
        try:
            from xlii.roster import load_roster

            _roster = load_roster()
            roster_count = len(_roster.seats)
            for _name, _seat in sorted(_roster.seats.items()):
                role = str(getattr(_seat, "role", "") or "").strip()
                first = role.split(". ", 1)[0].removeprefix("You are ").strip().rstrip(".")
                seats.append({"name": _name,
                              "hint": (first[:58] + "…") if len(first) > 60 else first})
        except Exception:
            roster_count = 0
        return serialize_event(ChromeState(
            project=proj_name,
            workbench=getattr(wb, "name", "") or "",
            persona=persona, model=model or "", posture=self.posture,
            surface=surface,
            providers_ready=ready, providers_total=total,
            quick_launch=quick,
            chat_tier=chat_tier,
            trust=trust,
            house_meter=house_meter_state,
            brain_posture=bp_fields["brain_posture"],
            brain_posture_one=bp_fields["brain_posture_one"],
            brain_posture_paranoid=bp_fields["brain_posture_paranoid"],
            brain_posture_label=bp_fields["brain_posture_label"],
            xlii_debug=__import__("xlii.xlii_debug", fromlist=["on"]).on(),
            roster_count=roster_count,
            daemon_running=daemon_running,
            daemon_xmpp=daemon_xmpp,
            meter=meter,
            session=session,
            pane_side=pane_side,
            hub_side=hub_side,
            pane_width_pct=pane_width_pct,
            cwd=cwd_label,
            jobs_active=jobs_active,
            jobs_unseen=jobs_unseen,
            jobs=jobs_pills,
            slot_a=slot_a,
            slot_b=slot_b,
            slot_focus=slot_focus,
            slot_catalog=slot_catalog,
            journal=journal,
            browser=browser,
            browser_url=browser_url,
            recent=recent,
            recent_agents=recent_agents,
            seats=seats,
            house=self._house_persona(),
            binds=self._chrome_binds(),
            term_cwd=term_cwd,
            face_skin=face_skin,
            face_fkeys=face_fkeys,
            face_menubar=face_menubar,
            face_bold=face_bold,
            face_autosnap=face_autosnap,
            face_background=face_background,
            face_backdrop=self._backdrop_state(),
            seat_looks=self._seat_looks(),
            face_hub_open=face_hub_open,
            face_hub_width=face_hub_width,
            face_split_pct=face_split_pct,
            face_hub_strip=face_hub_strip,
            face_hub_close_on_select=face_hub_close_on_select,
            face_agent_strip=face_agent_strip,
            report_mark=report_mark,
            report_keys=report_keys,
            howto=howto,
            about_line=about_line,
            about_credit=about_credit,
            about_taglines=about_taglines,
            about_version=about_version,
            about_facts=about_facts,
            about_signs=about_signs,
            fabric_nodes=self._fabric_node_names(),
            glass=glass,
            mouth=mouth,
            mouth_via=mouth_via,
            view_posture=getattr(self, "view_posture", "desk") or "desk",
        ))

    def face_dress(self) -> dict[str, Any]:
        """The owner's saved look for the page's ``<html>`` tag (the launch
        curtain, 2026-10-01): the same config values ``chrome_state`` carries,
        read once when the page is served so the first paint is already theirs."""
        cfg = getattr(self.state, "cfg", None)
        if cfg is None:
            return {}
        out: dict[str, Any] = {}
        try:
            from xlii.skin_packs import is_known_skin

            skin = str(getattr(cfg, "face_skin", "") or "").strip().lower()
            if skin and is_known_skin(skin):
                out["skin"] = skin
        except Exception:  # noqa: BLE001
            pass
        side = str(getattr(cfg, "hub_side", "") or "").strip().lower()
        if side in ("left", "right"):
            out["hub_side"] = side
        out["bold"] = "1" if getattr(cfg, "face_bold", False) else "0"
        out["bg"] = "1" if getattr(cfg, "face_background", True) else "0"
        try:
            from xlii.serve_face.backdrops import backdrop_state

            out["backdrop"] = backdrop_state(cfg, seat=self._backdrop_seat()).get("mode", "skin")
        except Exception:  # noqa: BLE001 — the skin's own look is the safe default
            pass
        out["hub_open"] = "1" if getattr(cfg, "face_hub_open", False) else "0"
        try:
            w = int(getattr(cfg, "face_hub_width", 0) or 0)
            if w > 0:
                out["hub_w"] = w
            sp = int(getattr(cfg, "face_split_pct", 0) or 0)
            if 1 <= sp <= 99:
                out["split"] = sp
        except (TypeError, ValueError):
            pass  # ignore malformed hub width / split in config
        return out

    def _seat_looks(self) -> dict:
        try:
            from xlii.roster import load_roster
            from xlii.seat_look import seat_looks

            return seat_looks(list(load_roster().seats))
        except Exception:  # noqa: BLE001 — no roster, no looks
            return {}

    def _backdrop_seat(self) -> str:
        """seat-look L3: the seat whose pair the tape follows — the named chat
        persona when it is a roster seat (a room, ``/chat <seat>``), else the
        seat that answered the last front-door turn (``_mouth_seat``: set when
        its answer lands, cleared by every other talk turn and by ``/chat``);
        '' for Mojo. An ``@seat`` run is a background ticket and never takes
        the mouth. The reflex thread mark (``_reflex_last``) is not reused:
        its error path is sticky on purpose, for the mid-thread guard."""
        try:
            named = self._named_chat_persona()
            if named:
                from xlii.seat_look import roster_seat

                if roster_seat(named):
                    return named
            return str(getattr(self, "_mouth_seat", "") or "")
        except Exception:  # noqa: BLE001 — no mouth known: the owner's choice
            return ""

    def _backdrop_state(self) -> dict:
        try:
            from xlii.serve_face.backdrops import backdrop_state

            # seat-look L3: the tape follows the seat that has the mouth and snaps back
            return backdrop_state(getattr(self.state, "cfg", None), seat=self._backdrop_seat())
        except Exception:  # noqa: BLE001 — the skin's own look is the safe default
            return {"mode": "skin"}

    def _house_persona(self) -> str:
        """Mojo's persona id (the journal, ``factory_persona_id``) — the
        agent strip pins him above the seats. He is the house, not a seat:
        never added to the roster (owner 2026-10-18)."""
        try:
            from xlii.persona import factory_persona_id

            return factory_persona_id(getattr(self.state, "cfg", None))
        except Exception:  # noqa: BLE001
            return ""

    def _named_chat_persona(self) -> str:
        """The active chat persona when it is a NAMED seat — empty for the
        default journal (Mojo). Feeds the footer + background +cast
        (punch-list items 11/2). Best-effort; blank on any failure."""
        try:
            from xlii.persona import (
                DEFAULT_PERSONA_ID,
                FACTORY_PERSONA_ALIASES,
                factory_persona_id,
                talk_persona_id,
            )

            state = self.state
            pid = (talk_persona_id(state=state, project=getattr(state, "project", None),
                                   cfg=getattr(state, "cfg", None)) or "").strip()
            journal = factory_persona_id(getattr(state, "cfg", None)).lower()
            default = {DEFAULT_PERSONA_ID, journal} | set(FACTORY_PERSONA_ALIASES)
            return "" if pid.lower() in default else pid
        except Exception:  # noqa: BLE001
            return ""

    def mode_state(self) -> dict[str, Any]:
        state = self.state
        from xlii.status import overlay_word
        overlay = overlay_word(state)
        named_persona = self._named_chat_persona()
        if self.posture == "chat":
            # Surface word is "chat" — posture of the input. Persona name
            # (mojo/…) already lives on the HUD persona chip; repeating
            # "mojo" under the bar confused the desk with identity.
            return serialize_event(ModeState(
                mode="chat", color="magenta",
                # the footer's own "Ctrl+M · talk ⇄ lab" says it now (2026-09-30)
                exit_hint="",
                placeholder="chat", hint="", ask_primary=True, posture="chat",
                overlay=overlay, persona=named_persona))
        # Best-effort chrome: a hint/status hiccup must never kill the worker
        # (the face just shows a bare mode word until the next refresh).
        try:
            from xlii.hints import resolve_hint
            from xlii.repl import _is_shell_primary
            from xlii.status import exit_hint, frame_mode, placeholder_key
            word, color = frame_mode(state)
            return serialize_event(ModeState(
                mode=word, color=color, exit_hint=exit_hint(state),
                placeholder=placeholder_key(state),
                hint=resolve_hint(state, shell_primary=_is_shell_primary(state)),
                ask_primary=bool(getattr(state, "ask_primary", False)),
                posture="code", overlay=overlay))
        except Exception:
            return serialize_event(ModeState(
                mode="code", color="", exit_hint="", placeholder="code",
                hint="", ask_primary=bool(getattr(state, "ask_primary", False)),
                posture="code", overlay=overlay))

    def command_catalog(self) -> dict[str, Any]:
        """Slash names for the face live-narrowing popup.

        Scoped to the live posture: [M] = chat-safe verbs, [$] = code.
        Surface-bound commands the face cannot run are filtered out."""
        from xlii.commands import _REPL_COMMANDS
        from xlii.repl_cmds import register_all

        register_all()  # idempotent; tests inject boot without session_boot
        scope = "chat" if self.posture == "chat" else "code"
        policy = None
        if scope == "chat":
            try:
                from xlii.mode_contract import get_mode

                policy = get_mode("chat").capabilities.slash_commands
            except Exception:
                policy = None
        seen: set[str] = set()
        entries: list[CommandEntry] = []
        for cmd in _REPL_COMMANDS:
            if scope not in (cmd.repls or ()):
                continue
            name = cmd.name
            if not name or name in seen:
                continue
            if f"/{name}" in _UNAVAILABLE_SLASH:
                continue
            if policy is not None and not policy.permits(name):
                continue
            seen.add(name)
            entries.append(CommandEntry(
                name=name, description=(cmd.description or "").strip()))
            for alias in cmd.aliases or ():
                a = str(alias).strip()
                if not a or a in seen:
                    continue
                if f"/{a}" in _UNAVAILABLE_SLASH:
                    continue
                if policy is not None and not policy.permits(a):
                    continue
                seen.add(a)
                entries.append(CommandEntry(
                    name=a, description=(cmd.description or "").strip()))
        entries.sort(key=lambda e: e.name)
        return serialize_event(CommandCatalog(commands=entries))

    def workbench_catalog(self) -> dict[str, Any]:
        """Named quick-launch packs for the face Workbench menu."""
        from xlii.workbench import list_workbenches, load_active_type, quick_launch_buttons

        project = getattr(self.state, "project", None)
        xli = getattr(project, "xli_dir", None) if project is not None else None
        active = ""
        try:
            active = load_active_type(xli) if xli is not None else (
                getattr(getattr(self.state, "workbench", None), "name", "") or ""
            )
        except Exception:
            active = getattr(getattr(self.state, "workbench", None), "name", "") or ""
        rows = []
        try:
            for t in list_workbenches(xli):
                ql = " · ".join(b["label"] for b in quick_launch_buttons(t)[:5]) or "—"
                rows.append({
                    "name": t.name,
                    "active": t.name == active,
                    "ambient": (t.ambient or "")[:80],
                    "quick": ql,
                })
        except Exception:  # noqa: BLE001
            rows = []
        return {"type": "workbench_catalog", "active": active, "workbenches": rows}

    def pane_catalog(self) -> dict[str, Any]:
        """Panels + slot-dropdown rows for the active workbench pack."""
        try:
            panes = self.deck.pane_catalog()
        except Exception:  # noqa: BLE001
            panes = []
        return {"type": "pane_catalog", "panes": panes}

    def set_workbench(self, name: str) -> bool:
        """Switch the pack — slot views + leftover quick-launch (not a mode)."""
        name = (name or "").strip().lower()
        if not name:
            self.send({"type": "meta_message", "level": "warn",
                       "text": "workbench needs a name"})
            return False
        try:
            from xlii.workbench import get_workbench, save_active_type

            project = getattr(self.state, "project", None)
            xli = getattr(project, "xli_dir", None) if project is not None else None
            wb = get_workbench(name, xli)
            if wb is None:
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"unknown workbench {name!r}"})
                return False
            if xli is not None:
                save_active_type(Path(xli), wb.name)
            self.state.workbench = wb
            self._home_pack_settled = True  # do not re-force home pack
            self._wb_posture_applied = None  # force chrome re-apply
            # Deck remounts the new pack; drop sticky / off-pack slot views.
            if self._deck is not None:
                self._deck.sync_pack(force=True)
            self.send(self.chrome_state())
            self.deck.send_snapshot()
            self.send(self.pane_catalog())
            self.send(self.workbench_catalog())
            self.send({"type": "meta_message", "level": "info",
                       "text": f"workbench → {wb.name} (views + pack, not a mode)"})
            return True
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "error",
                       "text": f"workbench: {type(e).__name__}: {e}"})
            return False

    def console_catalog(self) -> dict[str, Any]:
        """Commands menu OS shortcuts (flavor-aware Packages)."""
        from xlii.console_catalog import CATEGORY_ORDER, console_categories, package_manager_label

        cats = console_categories()
        rows = [
            {"name": name, "commands": list(cats.get(name, ()))}
            for name in CATEGORY_ORDER
            if name in cats
        ]
        return {
            "type": "console_catalog",
            "package_manager": package_manager_label() or "",
            "categories": rows,
        }
