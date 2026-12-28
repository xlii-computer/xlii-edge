"""Outbox drain, uploads, and feed-view focus.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import base64
import binascii
import sys as _sys
import time
from pathlib import Path
from typing import Any, Optional

from xlii.serve_face.wire import MAX_INLINE_IMAGE_BYTES, VIDEO_MIME, _IMAGE_SUFFIXES
from xlii.turn_events import FileOut
from xlii.ws_protocol import serialize_event

_sf = _sys.modules["xlii.serve_face"]


class FaceFocusMixin:
    """Outbox drain, uploads, and feed-view focus."""

    # ------------------------------------------------------------ outbox

    def drain_outbox_to_wire(self) -> int:
        """The face's outbox drain: same move-to-``delivered/``-FIRST
        discipline as ``outbox.drain_outbox``, delivery as ``file_out`` events
        instead of terminal previews. Locally-granted outboxes only. Then the
        pictures written this turn (image-preview K0) — one card per file
        within this drain, however it was made or sent; a later turn that
        sends the same picture on purpose gets its card again."""
        seen: set[str] = set()
        return self._drain_outbox_files(seen) + self._send_made_cards(seen)

    def _drain_outbox_files(self, seen: set[str]) -> int:
        from xlii.outbox import move_delivered

        sess = self.state.agent.session
        if not getattr(sess, "_local_outbox", False):
            return 0
        outbox = getattr(sess, "outbox_dir", None)
        if outbox is None:
            return 0
        outbox = Path(outbox)
        try:
            files = sorted(p for p in outbox.iterdir() if p.is_file())
        except OSError:
            return 0
        n = 0
        for src in files:
            try:
                dest = move_delivered(outbox, src)
                event, key = self._file_card(dest)
                if key in seen:
                    continue                          # the hook's card already stands for this file
                self.send(event)
                seen.add(key)
                n += 1
            except Exception:  # noqa: BLE001 — best-effort delivery, per file
                continue
        return n

    # --------------------------------------------------------- made files

    def note_made_file(self, path: Any) -> None:
        """image-preview K0: a picture (video, PDF) written by a tool, a
        command or a house job lands on the tape as a file card — never as a
        panel. Mid-turn the card waits for the turn's end, where the outbox
        drain sends it (one card per file, however it was made or sent);
        off-turn (a job's thread, a command on the worker) it goes out now.
        With no client on the wire the card waits for the next one."""
        p = Path(str(path))
        with self._made_lock:
            self._made_files.append(p)
        if not self._agent_running.is_set():
            self._send_made_cards()

    def _wire_open(self) -> bool:
        with self._client_lock:
            return self._client is not None and not getattr(self, "_hello_pending", False)

    def _send_made_cards(self, seen: Optional[set[str]] = None) -> int:
        with self._made_lock:
            if not self._made_files:
                return 0
            if not self._wire_open():
                return 0                              # kept: the next client's hello flushes them
            batch, self._made_files = list(self._made_files), []
        keys = seen if seen is not None else set()
        n = 0
        for p in batch:
            try:
                event, key = self._file_card(p)
                if key in keys:
                    continue
                self.send(event)
                keys.add(key)
                n += 1
            except Exception:  # noqa: BLE001 — best-effort, per file
                continue
        return n

    def _file_card(self, path: Path) -> tuple[dict[str, Any], str]:
        """The ``file_out`` event for *path* and the key the dedupe runs on.
        The durable artifact-store copy is named only when it IS this file
        (the same bytes): a project file that merely shares a store name —
        ``Save into project…`` makes one, an edit then changes it — is
        shown as itself, from its own bytes."""
        import filecmp

        from xlii.artifacts import locate_made_file

        from xlii.multimodal import MAX_INLINE_AUDIO_BYTES, audio_mime

        kind = ("image" if path.suffix.lower() in _IMAGE_SUFFIXES
                else "audio" if audio_mime(path)
                else "video" if path.suffix.lower() in VIDEO_MIME
                else path.suffix.lstrip(".").lower() or "file")
        root = getattr(getattr(self.state, "project", None), "project_root", None)
        durable, address = locate_made_file(path, root)
        if durable != path and path.is_file():
            try:
                same = durable.is_file() and filecmp.cmp(durable, path, shallow=False)
            except OSError:
                same = False
            if not same:
                durable, address = path, f"file://{path}"
        source = path if path.is_file() else durable
        size = source.stat().st_size
        b64 = ""
        if (kind == "image" and size <= MAX_INLINE_IMAGE_BYTES) or (kind == "audio" and size <= MAX_INLINE_AUDIO_BYTES):
            # a picture shows and a clip plays on its card (an audio card the size cap
            # leaves without bytes still names the file and keeps Focus)
            b64 = base64.b64encode(source.read_bytes()).decode()
        try:
            key = str(durable.resolve())
        except OSError:
            key = str(durable)
        # where the file lasts, for the LABEL only: a record send_file wrote in
        # this session's own local outbox, never one read beside an arbitrary path
        from xlii.outbox import read_record, record_source

        sess = getattr(getattr(self.state, "agent", None), "session", None)
        outbox = getattr(sess, "outbox_dir", None) if getattr(sess, "_local_outbox", False) else None
        record = read_record(outbox, path)
        lasting = record_source(record)
        label = ""
        if lasting is not None:
            from xlii.addressing.builtins.artifacts import made_label

            label = made_label(lasting, root)
        save = getattr(self, "_save_fields", None)          # a bare host (a test's) has none
        fields = save(durable, record) if callable(save) else {}
        # a video plays from the server's held copy (productions P2), never as bytes
        media = f"/media/{fields['save_id']}" if kind == "video" and fields.get("save_id") else ""
        return serialize_event(FileOut(name=durable.name, kind=kind, b64=b64,
                                       path=str(durable), address=address,
                                       source=str(lasting) if lasting is not None else "",
                                       label=label, media=media, **fields)), key

    # ------------------------------------------------------------ save

    _SAVE_HELD_MAX = 256

    def _save_fields(self, path: Path, record: Optional[dict] = None) -> dict[str, Any]:
        """The Save half of a file card (owner, 2026-10-12): an id this server
        holds for the card's file (and its outbox record, if any), then the
        user's places for the menu — or, on a remote (glass) face, the
        download route instead, since a copy made here would land on this
        box, not that device. A preview grant (pictures only) gets no Save; a
        host with no hold (a bare test host) gets none either."""
        held = getattr(self, "_save_held", None)
        if held is None:
            return {}
        glass = bool(getattr(self, "_client_glass", False))
        if glass and str(getattr(self, "glass_grant_mode", "full")) == "preview":
            return {}
        import secrets

        sid = secrets.token_urlsafe(12)
        with self._save_lock:
            held[sid] = (Path(path), record if isinstance(record, dict) else None)
            while len(held) > self._SAVE_HELD_MAX:
                held.pop(next(iter(held)))
        if glass:
            return {"save_id": sid, "fetch": f"/delivered/{sid}"}
        from xlii.save_copy import SaveRefused, resolve_save_folder, save_places

        try:
            places = save_places()
        except Exception:  # noqa: BLE001 — a probe that fails leaves "This project"
            places = []
        root = getattr(getattr(self.state, "project", None), "project_root", None)
        if root:
            try:
                resolve_save_folder(str(root), project_root=root)
                places.append({"key": "project", "label": "This project"})
            except SaveRefused:
                pass                                  # a desk inside .xlii/ (the Home desk) is not offered
        return {"save_id": sid, "save_to": places}

    def held_save(self, sid: str) -> "Optional[tuple[Path, Optional[tuple[int, str]]]]":
        """``(file, expect)`` for a card's ``save_id``: the card's own bytes
        (the delivered copy) while they are a regular file, with no
        expectation; once they are gone, the recorded source only when it is
        a regular file under the desk or a seat's area with the size and
        sha256 recorded at send time — ``expect`` carries those so the copy
        is checked again as it is read. None for an id this server never put
        on a card, or a file that cannot stand in."""
        held = getattr(self, "_save_held", None)
        if held is None or not sid:
            return None
        with self._save_lock:
            got = held.get(sid)
        if got is None:
            return None
        path, record = got
        import os
        import stat

        try:
            if stat.S_ISREG(os.lstat(path).st_mode):
                return path, None
        except OSError:
            pass
        from xlii.outbox import verified_source
        from xlii.project_paths import xlii_user_root

        root = getattr(getattr(self.state, "project", None), "project_root", None)
        roots = [Path(str(root))] if root else []
        roots.append(xlii_user_root() / "agents")
        src = verified_source(record, roots)
        if src is None:
            return None
        return src, (record["size"], record["sha256"])

    def held_save_file(self, sid: str) -> Optional[Path]:
        """The file :meth:`held_save` names, without its expectation."""
        got = self.held_save(sid)
        return got[0] if got is not None else None

    def handle_save_file(self, msg: dict[str, Any], *, glass: bool = False) -> None:
        """``{type: save_file, id, place}`` — the card's Save menu: a copy of
        the card's file in one of the user's places, or in this project's
        folder, by ``save_copy`` (a new file, never a replaced one). Answers
        ``file_saved`` with the one line the card shows. A remote face gets
        the download instead; an unknown id or place is refused."""
        sid = str(msg.get("id") or "")
        place = str(msg.get("place") or "").strip().lower()

        def answer(ok: bool, text: str) -> None:
            self.send({"type": "file_saved", "id": sid, "ok": ok, "text": text})

        if glass:
            answer(False, "save: on this device, Save downloads the file")
            return
        got = self.held_save(sid)
        if got is None:
            answer(False, "save: this card's file is no longer here — /save <name> finds it")
            return
        src, expect = got
        from xlii.save_copy import SaveRefused, save_copy
        from xlii.user_places import PLACES, short_path

        root = getattr(getattr(self.state, "project", None), "project_root", None)
        if place == "project":
            if not root:
                answer(False, "save: no project folder on this desk")
                return
            where = str(root)
        elif place in {k for k, _l, _x in PLACES}:
            where = place
        else:
            answer(False, f"save: {place or 'no place'} is not one of your places")
            return
        try:
            dest = save_copy(src, where, project_root=root, expect=expect)
        except SaveRefused as e:
            answer(False, f"save: {e}")
            return
        except Exception as e:  # noqa: BLE001 — never the socket's reader
            answer(False, f"save: {type(e).__name__}")
            return
        answer(True, f"saved · {short_path(str(dest))}")

    # ------------------------------------------------------------ the stream

    STREAM_POLL_S = 1.0

    def handle_stream(self, msg: dict[str, Any] | None = None, *, glass: bool = False) -> None:
        """``{type: stream, action: open|close}`` — the unfiltered log stream
        (xlii/stream_feed.py). Open sends the last lines, then a thread pushes
        what each log gains while the view stays open. Raw lines: desk only."""
        import threading

        from xlii.stream_feed import Follower

        if glass:
            self.send({"type": "meta_message", "level": "warn",
                       "text": "stream: the raw stream stays at the desk"})
            return
        action = str((msg or {}).get("action") or "open").strip().lower()
        self._stream_gen = getattr(self, "_stream_gen", 0) + 1
        if action != "open":
            return                                  # a bumped generation ends the running thread
        gen = self._stream_gen
        follower = Follower()
        try:
            first = follower.tail(200)
        except Exception as e:  # noqa: BLE001 — a problem is a meta line
            self.send({"type": "meta_message", "level": "warn", "text": f"stream: {type(e).__name__}: {e}"})
            return
        self.send({"type": "stream_lines", "reset": True, "lines": first})

        def _run() -> None:
            import time as _time

            while getattr(self, "_stream_gen", 0) == gen:
                _time.sleep(self.STREAM_POLL_S)
                if getattr(self, "_stream_gen", 0) != gen or getattr(self, "_client", None) is None:
                    return                          # closed, reopened, or no page on the wire
                try:
                    new = follower.poll()
                except Exception:  # noqa: BLE001 — a bad read waits for the next tick
                    continue
                if new:
                    try:
                        self.send({"type": "stream_lines", "lines": new})
                    except Exception:  # noqa: BLE001 — the socket went away; stop
                        return

        t = threading.Thread(target=_run, name="face-stream", daemon=True)
        self._stream_thread = t
        t.start()

    # ------------------------------------------------------------ glyph picker

    def handle_glyphs(self, msg: dict[str, Any] | None = None) -> None:
        """The input bar's glyph picker asks once for the table (xlii/glyphs.py):
        emoji and symbols by group. Read-only, so the glass may ask too."""
        from xlii.glyphs import picker_groups

        self.send({"type": "glyphs", "groups": picker_groups()})

    # ------------------------------------------------------------ QR gallery

    def handle_qr_gallery(self, msg: dict[str, Any] | None = None, *, glass: bool = False) -> None:
        """``/qr``, the panel's "Show pairing QR", or the card's own "new code":
        every code the phone may scan, as one card over the tape
        (xlii/qr_gallery.py; proposals/xlii-mojo.md §QR gallery brief). Opening
        it mints a pairing window, so a glass connection (the phone, or a
        preview grant) is refused: pairing is opened at the desk only."""
        if glass:
            self.send({"type": "meta_message", "level": "warn",
                       "text": "qr: pairing codes open at the desk, not on the glass"})
            return
        from xlii.qr_gallery import gallery_state

        try:
            st = gallery_state()
        except Exception as e:  # noqa: BLE001 — a problem is a meta line, never a dead socket
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"qr: gallery failed ({type(e).__name__})"})
            return
        self.send(st)

    # ------------------------------------------------------------ preview

    _GLASS_PREVIEW_PREFIXES = ("artifacts://", "canvas://", "attachments://", "locker://")

    def handle_preview(self, msg: dict[str, Any], *, glass: bool = False) -> None:
        """image-preview K1/K2: answer ``{type: preview, address, seq?}`` with
        the picture and its company (xlii.image_preview), built off the
        socket's reader (thumbnails decode; cancel and confirm must not wait
        behind them); only the latest ask answers, and the client's ``seq``
        rides back so a card closed meanwhile stays shut. A problem is a meta
        line. A glass connection (the phone, a preview grant) sees made
        pictures and attachments only — never a folder of the desk."""
        import threading

        from xlii.image_preview import preview_state

        address = str(msg.get("address") or "").strip()
        if glass and address and address != "tray" and not address.startswith(self._GLASS_PREVIEW_PREFIXES):
            self.send({"type": "meta_message", "level": "warn",
                       "text": "preview: the glass shows made pictures and attachments only"})
            return
        seq = msg.get("seq")
        self._preview_seq = getattr(self, "_preview_seq", 0) + 1
        mine = self._preview_seq
        root = getattr(getattr(self.state, "project", None), "project_root", None)
        base = getattr(self.state, "shell_cwd", None) or root

        def _run() -> None:
            try:
                st = preview_state(root, self.state, address=address, base=Path(base) if base else None)
            except Exception as e:  # noqa: BLE001 — never the socket's reader, never a silent thread death
                st = {"type": "preview", "item": None, "problem": f"preview failed ({type(e).__name__})"}
            if mine != self._preview_seq:
                return                                # a later ask won; this answer is stale
            if st.get("item") is None:
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"preview: {st.get('problem') or 'nothing to show'}"})
                return
            if seq is not None:
                st["seq"] = seq
            self.send(st)

        t = threading.Thread(target=_run, name="face-preview", daemon=True)
        self._preview_thread = t
        t.start()

    # ------------------------------------------------------------ uploads

    def handle_upload(self, msg: dict[str, Any]) -> None:
        name = Path(str(msg.get("name") or "")).name
        if not name:
            self.send({"type": "error", "message": "upload requires name"})
            return
        try:
            data = base64.b64decode(msg.get("b64") or "", validate=True)
        except (binascii.Error, ValueError):
            self.send({"type": "error", "message": "upload: invalid base64"})
            return
        if not data or len(data) > _sf.MAX_UPLOAD_BYTES:
            self.send({"type": "error",
                       "message": f"upload: empty or over {_sf.MAX_UPLOAD_BYTES // (1024*1024)} MiB"})
            return
        self._stage_upload(name, data)

    def handle_attach_paths(self, msg: dict[str, Any]) -> None:
        """Files dropped on the DESKTOP window. Tauri catches an OS file drop
        itself (the page never sees an HTML drop), and hands the page the
        dropped files' paths; the sidecar runs on the same machine, so it reads
        them and stages each exactly like an upload (owner, 2026-09-30:
        "drag n drop still doesn't seem to be working"). Not a glass verb."""
        paths = msg.get("paths")
        if not isinstance(paths, list):
            self.send({"type": "error", "message": "attach_paths requires paths"})
            return
        for raw in paths[:20]:
            p = Path(str(raw or "")).expanduser()
            if not p.is_absolute() or not p.is_file():
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"not a file, not attached: {p.name or raw}"})
                continue
            try:
                size = p.stat().st_size
                if not size or size > _sf.MAX_UPLOAD_BYTES:
                    self.send({"type": "meta_message", "level": "error",
                               "text": f"{p.name}: empty or over {_sf.MAX_UPLOAD_BYTES // (1024*1024)} MiB"})
                    continue
                data = p.read_bytes()
            except OSError as e:
                self.send({"type": "meta_message", "level": "error",
                           "text": f"{p.name}: {type(e).__name__}"})
                continue
            self._stage_upload(p.name, data)

    def _stage_upload(self, name: str, data: bytes) -> None:
        from xlii.atomicio import write_bytes_atomic

        uploads = Path(self.state.project.xli_dir) / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        dest = uploads / f"{stamp}-{name}"
        i = 1
        while dest.exists():
            dest = uploads / f"{stamp}-{i}-{name}"
            i += 1
        write_bytes_atomic(dest, data)
        if self.posture == "code":
            self.state.attach_file(str(dest))
            self.send({"type": "meta_message", "text": f"attached: {dest.name}",
                       "level": "success"})
        else:
            self.pending_uploads.append(str(dest))
            self.send({"type": "meta_message",
                       "text": f"staged for the next ask: {dest.name}",
                       "level": "success"})
        self._emit_attach_state()

    # ------------------------------------------------------ attachment tray

    # a thumbnail rides the tray event only for a small image
    _THUMB_MAX = 300 * 1024

    def _attach_items(self) -> list[dict[str, Any]]:
        """What the next turn will carry, for the tray above the input
        (owner, 2026-09-30: "a very clear visual clue when a file is
        attached"): uploads staged for the next ask (talk), then the enabled
        attachment-list entries (lab, /locker, the canvas pin)."""
        import mimetypes

        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(path: str, *, staged: bool, once: bool = False, name: str = "", kind: str = "") -> None:
            if not path or path in seen:
                return
            seen.add(path)
            p = Path(path)
            label = name or p.name
            # an upload is stamped "20260930T012345Z-shot.png": show the name
            if staged or p.parent.name == "uploads":
                parts = label.split("-", 1)
                if len(parts) == 2 and parts[0].endswith("Z") and parts[0][:8].isdigit():
                    label = parts[1]
            is_image = (kind == "image") or p.suffix.lower() in _IMAGE_SUFFIXES
            thumb = ""
            if is_image:
                try:
                    if p.stat().st_size <= self._THUMB_MAX:
                        mime = mimetypes.guess_type(p.name)[0] or "image/png"
                        thumb = f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()
                except OSError:
                    thumb = ""
            out.append({"path": path, "name": label, "kind": "image" if is_image else (kind or "file"),
                        "staged": staged, "once": bool(once), "thumb": thumb})

        for path in list(getattr(self, "pending_uploads", []) or []):
            add(str(path), staged=True)
        for e in list(getattr(self.state, "attached_files", None) or []):
            if isinstance(e, dict) and e.get("enabled"):
                add(str(e.get("path") or ""), staged=False, once=bool(e.get("once")),
                    name=str(e.get("name") or ""), kind=str(e.get("kind") or ""))
        return out

    def _emit_attach_state(self) -> None:
        try:
            self.send({"type": "attach_state", "items": self._attach_items()})
        except Exception:  # noqa: BLE001 — the tray is a view; the files are staged either way
            pass

    def handle_unattach(self, msg: dict[str, Any]) -> None:
        """✕ on a tray chip: an upload staged for the next ask is unstaged
        (the file stays in .xlii/uploads/), an attachment-list entry is
        removed from the list."""
        path = str(msg.get("path") or "").strip()
        if not path:
            return
        name = Path(path).name
        if path in (self.pending_uploads or []):
            self.pending_uploads = [p for p in self.pending_uploads if p != path]
        else:
            remove = getattr(self.state, "remove_file", None)
            if not (callable(remove) and remove(path)):
                self._emit_attach_state()
                return
        self.send({"type": "meta_message", "level": "info", "text": f"detached: {name}"})
        self._emit_attach_state()

    # -------------------------------------------------------------- focus

    def _chat_attachments(self) -> Optional[list[str]]:
        """Uploads + locker paths (incl. F4 once-focus) for the next [M] turn."""
        paths = list(self.pending_uploads)
        self.pending_uploads = []
        if paths:
            self._emit_attach_state()   # the staged chips ride this ask and leave the tray
        live = getattr(self.state, "live_attachment_paths", None)
        if callable(live):
            try:
                for p in live() or []:
                    if p and p not in paths:
                        paths.append(p)
            except Exception:  # noqa: BLE001
                pass
        return paths or None

    def handle_focus(self, msg: dict[str, Any]) -> None:
        """Pin a feed-view / pane address as next-turn context (not a rewind)."""
        from xlii.attach import focus_address, unfocus_address

        if msg.get("clear"):
            for item in list(self._focus):
                try:
                    unfocus_address(self.state, item)
                except Exception:  # noqa: BLE001
                    pass
            self._focus = []
            self._emit_focus_state()
            self.send({"type": "meta_message", "level": "info",
                       "text": "focus cleared"})
            return
        address = str(msg.get("address") or "").strip()
        if not address:
            self.send({"type": "error", "message": "focus requires address"})
            return
        if self._turn_mutation_busy():
            self.send({"type": "error",
                       "message": self._turn_mutation_busy_message("focus")})
            return
        once = True if msg.get("once") is None else bool(msg.get("once"))
        item = focus_address(self.state, address, once=once)
        if item is None:
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"cannot focus {address}"})
            return
        # Replace an existing pin of the same address; otherwise append.
        self._focus = [i for i in self._focus if i.get("address") != item["address"]]
        self._focus.append(item)
        self._emit_focus_state()
        if msg.get("quiet"):
            return
        title = item.get("title") or address
        self.send({"type": "meta_message", "level": "success",
                   "text": f"focus · {title} — next turn (not a rewind)"})

    def pin_canvas_work(self, address: str) -> None:
        """Hold the canvas make as a durable attachment until the work changes."""
        from xlii.attach import focus_address, unfocus_address

        address = (address or "").strip()
        if not address:
            return
        if not address.startswith("canvas://"):
            address = f"canvas://{address}"
        kept: list[dict[str, Any]] = []
        for item in list(self._focus):
            prev = str(item.get("address") or "")
            if not prev.startswith("canvas://"):
                kept.append(item)
                continue
            try:
                unfocus_address(self.state, item)
            except Exception:
                # Unfocusing is tidy-up; the pin below is what has to land.
                pass
            path = str(item.get("path") or "")
            rm = getattr(self.state, "remove_file", None)
            files = getattr(self.state, "attached_files", None) or []
            if callable(rm) and path:
                for e in files:
                    if e.get("path") == path and e.get("role") == "canvas":
                        try:
                            rm(path)
                        except Exception:
                            # The entry is being replaced anyway; a failed
                            # remove leaves a stale duplicate at worst.
                            pass
                        break
        self._focus = kept
        item = focus_address(self.state, address, once=False)
        if item is None:
            self._emit_focus_state()
            return
        self._focus = [i for i in self._focus if i.get("address") != item["address"]]
        self._focus.append(item)
        self._emit_focus_state()

    def _emit_focus_state(self, *, even_empty: bool = True) -> None:
        """Drop consumed once-files, then tell the face what is still pinned."""
        self._emit_attach_state()   # the tray follows the same moments (turn end, connect)
        files = getattr(self.state, "attached_files", None) or []
        live_paths = {
            e.get("path") for e in files
            if isinstance(e, dict) and e.get("enabled")
        }
        had = bool(self._focus)
        kept: list[dict[str, Any]] = []
        for item in self._focus:
            path = item.get("path") or ""
            if path and path not in live_paths:
                continue
            kept.append(item)
        self._focus = kept
        if not kept and not even_empty and not had:
            return
        self.send({
            "type": "focus_state",
            "items": [
                {
                    "address": i.get("address") or "",
                    "title": i.get("title") or "",
                    "kind": i.get("kind") or "file",
                    "once": bool(i.get("once", True)),
                }
                for i in kept
            ],
        })

    def _exit_overlay(self) -> None:
        """Leave howto / ops / plan / harness — same work as ``/off``."""
        try:
            from xlii.repl_cmds.off import _off_handler
            ctx = self.state.as_context_dict() if hasattr(self.state, "as_context_dict") else {
                "console": getattr(self.state, "console", None),
                "agent": getattr(self.state, "agent", None),
                "state": self.state,
            }
            # /off's howto detach walks attached_docs — fakes/partial states
            # may not have the list. Don't let that block leaving the mode.
            st = ctx.get("state")
            if st is not None and not hasattr(st, "attached_docs"):
                try:
                    st.attached_docs = []
                except Exception as e:
                    self.send({
                        "type": "meta_message",
                        "level": "warn",
                        "text": f"could not prepare attached_docs ({type(e).__name__}); continuing /off",
                    })
            _off_handler("/off", ctx)
        except Exception as e:  # noqa: BLE001
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"could not leave mode ({type(e).__name__})"})
