// Transcript: typed events → DOM. One function per event kind; state is one
// streaming buffer + the newest unfinished tool chip. Dry strings only.

import { renderMarkdown } from "./markdown.js";

function _looksMarkdown(text) {
  return /\*\*|^\s*#{1,3}\s|^\s*[-*]\s/m.test(text || "");
}

// Persisted like the other face prefs (localStorage, xlii.face.*). OFF = sticky
// (docked follows, dragging up undocks); ON = re-dock on every new output.
const AUTOSNAP_PREF = "xlii.face.autosnap";

function _readAutosnap() {
  try {
    const v = localStorage.getItem(AUTOSNAP_PREF);
    if (v === "1") return true;
    if (v === "0") return false;
  } catch { /* private mode */ }
  return false;
}

/** The small icon a seat dropped on itself (chrome's seat_looks), or "". */
function seatFace(name) {
  const table = (window.__xliiSeatLooks && typeof window.__xliiSeatLooks === "object") ? window.__xliiSeatLooks : {};
  const look = table[name] || table[String(name).toLowerCase()];
  const url = look && (look.icon32 || look.icon64 || look.icon);
  return url ? String(url).replace(/["\\]/g, "") : "";
}

export class Transcript {
  constructor(root, opts) {
    this.root = root;
    this._stream = null;        // live assistant_chunk buffer element
    this._openTools = new Map(); // name → <details> awaiting tool_finished
    this._selection = null;     // {kind, address, title}
    this._onSelect = null;
    this._focused = new Set();  // addresses currently pinned for next turn
    this._unseen = 0;
    this._autosnap = _readAutosnap();
    this._quiet = !!(opts && opts.quiet);
    this._jump = this._quiet ? null : document.getElementById("jump-latest");
    if (this._jump) {
      this._jump.addEventListener("click", () => this.jumpToLatest());
    }
    this.root.addEventListener("scroll", () => this._syncJump(), { passive: true });
    if (!this._quiet) {
      document.addEventListener("keydown", (e) => {
        if (e.key !== "End") return;
        const t = e.target;
        if (t && (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.isContentEditable)) return;
        if (t && t.closest && t.closest(".pane-rows, #pane-rows, #panepanel")) return;
        e.preventDefault();
        this.jumpToLatest();
      });
    }
  }

  clear() {
    this.root.textContent = "";
    this._stream = null;
    this._openTools.clear();
    this._unseen = 0;
    this._syncJump();
    this._selection = null;
    if (this._onSelect) this._onSelect(null);
  }

  /** Replace the feed with this project's tape (stream === project history). */
  sync(turns) {
    this.clear();
    const rows = Array.isArray(turns) ? turns : [];
    for (const t of rows) {
      const role = t && t.role;
      const text = (t && t.text) || "";
      if (role === "user") this.handle({ type: "user_turn", text });
      else if (role === "panel") {
        // panel-hub H1: a fold-back row replays as the same ↩ button.
        this.handle({ type: "panel_return", address: t.address || "", label: t.label || "", pane: t.pane || "" });
      } else if (role === "note") {
        // action_claims: the harness's dry line under a reply ("no card ran
        // this turn — nothing was done") replays as the row it landed as.
        this.handle({ type: "meta_message", text, level: "warn", kind: "turn_note" });
      } else if (role === "sources") {
        // antigravity A3: a grounded reply's source chips replay under it.
        this.handle({ type: "sources", items: (t && t.items) || [] });
      } else if (role === "assistant") {
        // A talk row carries its speaker (`who`) — replay the chip so a reload
        // still shows which persona/seat answered on the shared tape.
        const who = (t && t.who) || "";
        this.handle(who
          ? { type: "assistant_answer", markdown: text, mode: "chat", role: who }
          : { type: "assistant_answer", markdown: text });
      }
    }
    this.jumpToLatest();
  }

  getSelection() {
    return this._selection;
  }

  setOnSelect(fn) {
    this._onSelect = fn;
  }

  markFocused(addresses) {
    this._focused = new Set((addresses || []).filter(Boolean));
    this.root.querySelectorAll(".feed-view, .fileout").forEach((art) => {
      art.classList.toggle("focused", this._focused.has(art.dataset.address || ""));
    });
  }

  _atBottom() {
    return this.root.scrollTop + this.root.clientHeight >= this.root.scrollHeight - 40;
  }

  autosnap() {
    return this._autosnap;
  }

  setAutosnap(on) {
    this._autosnap = !!on;
    try { localStorage.setItem(AUTOSNAP_PREF, this._autosnap ? "1" : "0"); } catch { /* ignore */ }
    if (this._autosnap) this.jumpToLatest();
  }

  // One rule for both append and streaming growth: pin to bottom when the
  // reader was docked, or when autosnap re-docks on every output. `wasDocked`
  // is measured BEFORE the content grew — checking after would misread the
  // fresh output as a scroll-up and stall mid-stream.
  _follow(wasDocked) {
    if (wasDocked || this._autosnap) {
      this.root.scrollTop = this.root.scrollHeight;
      this._unseen = 0;
    } else {
      this._unseen += 1;
    }
    this._syncJump();
  }

  jumpToLatest() {
    this.root.scrollTop = this.root.scrollHeight;
    this._unseen = 0;
    this._syncJump();
  }

  _syncJump() {
    const btn = this._jump;
    if (!btn) return;
    const host = this.root.parentElement;
    if (host && btn.parentElement !== host && host.id !== "stream-park") {
      host.appendChild(btn);
    }
    if (this._atBottom()) this._unseen = 0;
    const away = !this._atBottom() && !this.root.hidden;
    btn.hidden = !away;
    btn.textContent = this._unseen > 0 ? "↓ catch up" : "↓ latest";
  }

  _append(el) {
    const wasDocked = this._atBottom();
    this.root.appendChild(el);
    this._follow(wasDocked);
  }

  handle(ev) {
    const fn = this[`_on_${ev.type}`];
    if (fn) fn.call(this, ev);
  }

  // ------------------------------------------------------------ streaming

  _ensureStream() {
    if (!this._stream) {
      this._stream = document.createElement("div");
      this._stream.className = "stream";
      this._append(this._stream);
    }
    return this._stream;
  }

  _settleStream(asInterim) {
    if (!this._stream) return;
    if (asInterim && this._stream.textContent.trim()) {
      this._stream.className = "meta interim";
    } else {
      this._stream.remove();
    }
    this._stream = null;
  }

  _on_assistant_chunk(ev) {
    const wasDocked = this._atBottom();
    this._ensureStream().textContent += ev.text;
    this._follow(wasDocked);
  }

  // --------------------------------------------------------------- turns

  _on_user_turn(ev) {
    this._settleStream(false);
    const el = document.createElement("div");
    el.className = "turn-user";
    const kind = ev.kind || "";
    if (kind) el.dataset.kind = kind;
    el.textContent = ev.text;
    this._append(el);
  }

  _on_assistant_answer(ev) {
    // A seat that finished off screen (ev.landed) lands above the stream of
    // the seat on screen and leaves that stream running.
    const live = ev.landed ? this._stream : null;
    if (!live) this._settleStream(false);
    const el = document.createElement("div");
    el.className = "answer";
    el.dataset.mode = ev.mode || "";
    const chip = document.createElement("div");
    chip.className = "chip";
    chip.textContent = [ev.mode, ev.role, ev.model].filter(Boolean).join(" · ");
    // seat-look L2: the image is the face to the reply — the seat's own icon
    // in front of its name, when it has one (chrome's seat_looks).
    const face = ev.role ? seatFace(String(ev.role)) : "";
    if (face) {
      const img = document.createElement("img");
      img.className = "chip-face";
      img.alt = "";
      img.src = face;
      chip.prepend(img);
      el.dataset.who = String(ev.role);
    }
    if (chip.textContent || face) el.appendChild(chip);
    el.appendChild(renderMarkdown(ev.markdown));
    if (live && live.parentNode === this.root) {
      const wasDocked = this._atBottom();
      this.root.insertBefore(el, live);
      this._follow(wasDocked);
      return;
    }
    this._append(el);
  }

  /** The owner switched seats: the stream on the glass was the other seat's
   *  — drop it; that seat's reply lands on the tape when it comes. */
  _on_seat_switch(_ev) {
    this._settleStream(false);
  }

  /** action_claims: the harness asks the seat again — the claim streamed so
   *  far is not the reply that stands, so it leaves the glass. */
  _on_stream_break(_ev) {
    this._settleStream(false);
  }

  _on_turn_done(_ev) {
    this._settleStream(false);
    this._openTools.clear();
  }

  // --------------------------------------------------------------- tools

  _on_tool_started(ev) {
    // Narration streamed before a tool call is interim thinking, not the
    // final answer — settle it dim so the buffer restarts clean after.
    this._settleStream(true);
    const d = document.createElement("details");
    d.className = "tool";
    const s = document.createElement("summary");
    s.textContent = `→ ${ev.name} ${ev.args_preview || ""}`.trimEnd();
    d.appendChild(s);
    this._append(d);
    this._openTools.set(ev.name, d);
  }

  _on_tool_finished(ev) {
    let d = this._openTools.get(ev.name);
    this._openTools.delete(ev.name);
    if (!d) {
      d = document.createElement("details");
      d.className = "tool";
      const s = document.createElement("summary");
      d.appendChild(s);
      this._append(d);
    }
    const s = d.querySelector("summary");
    const secs = ev.duration_s != null ? ` · ${ev.duration_s.toFixed(1)}s` : "";
    s.textContent = `${ev.is_error ? "✗" : "✓"} ${ev.name} ${ev.args_preview || ""}${secs}`;
    if (ev.is_error) d.dataset.error = "1";
    if (ev.content) {
      const pre = document.createElement("pre");
      pre.textContent = ev.content;
      d.appendChild(pre);
    }
  }

  _on_shell_ran(ev) {
    this._settleStream(true);
    const d = document.createElement("details");
    d.className = "shell";
    const s = document.createElement("summary");
    const rcBad = ev.returncode !== 0;
    s.innerHTML = "";
    s.textContent = `$ ${ev.command}`;
    if (rcBad) {
      const rc = document.createElement("span");
      rc.className = "rc-bad";
      rc.textContent = ` · rc ${ev.returncode}`;
      s.appendChild(rc);
    }
    d.appendChild(s);
    const body = [ev.stdout, ev.stderr].filter(Boolean).join("\n");
    if (body) {
      const pre = document.createElement("pre");
      pre.textContent = body;
      d.appendChild(pre);
    }
    // YOUR commands arrive open — you asked for that output; only the
    // agent's own bash rides folded (expand on demand, like tool chips).
    d.open = ev.source !== "agent_bash" && Boolean(body);
    this._append(d);
  }

  // ---------------------------------------------------------------- misc

  _on_meta_message(ev) {
    const el = document.createElement("div");
    el.className = "meta";
    el.dataset.level = ev.level || "info";
    if (ev.kind) el.dataset.kind = ev.kind;
    const text = ev.text || "";
    if (_looksMarkdown(text)) {
      el.classList.add("prose");
      el.appendChild(renderMarkdown(text));
    } else {
      el.textContent = text;
    }
    this._append(el);
  }

  /** antigravity A3: the Google Search sources a seat's grounded lookup
   *  named (gemini-sandbox ground), one row of link chips under its reply.
   *  Every title is text (never markup); a link is drawn only when it parses
   *  as http(s), and opens in a new window with no opener and no referrer. */
  _on_sources(ev) {
    const items = Array.isArray(ev.items) ? ev.items : [];
    const row = document.createElement("div");
    row.className = "sources";
    const label = document.createElement("span");
    label.className = "sources-label";
    label.textContent = "sources";
    row.appendChild(label);
    let shown = 0;
    for (const it of items.slice(0, 20)) {
      let url = null;
      try {
        url = new URL(String((it && it.uri) || ""));
      } catch (_e) {
        url = null;
      }
      if (!url || (url.protocol !== "https:" && url.protocol !== "http:")) continue;
      const a = document.createElement("a");
      a.className = "source-chip";
      a.href = url.href;
      a.target = "_blank";
      a.rel = "noopener noreferrer nofollow";
      a.referrerPolicy = "no-referrer";
      a.title = url.href;
      a.textContent = String((it && it.title) || "").slice(0, 120) || url.hostname;
      row.appendChild(a);
      shown += 1;
    }
    if (shown) this._append(row);
  }

  _on_error(ev) {
    this._on_meta_message({ text: ev.message, level: "error" });
  }

  /** panel-hub H1: `↩ <panel>` — the one trace a panel leaves when it folds
   *  back (asked-while-open, or collapsed). A POINTER: clicking reopens the
   *  panel where it was most recently left (H0 restores the view). */
  _on_panel_return(ev) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "panel-return";
    const address = ev.address || "";
    const label = ev.label || (address.split("://")[0] || "panel");
    btn.dataset.address = address;
    btn.dataset.pane = ev.pane || "";
    btn.textContent = `↩ ${label}`;
    btn.title = address ? `reopen ${address}` : "reopen panel";
    btn.addEventListener("click", () => {
      const wire = window.__xliiWire;
      if (!(wire && typeof wire.send === "function")) return;
      if (btn.dataset.pane) wire.send({ type: "open_pane", pane: btn.dataset.pane });
      else if (address) wire.send({ type: "navigate", address });
    });
    this._append(btn);
  }

  /** hand_to (owner, 2026-10-25): a seat pointed at another seat's hands —
   *  `→ ask <seat>` under its reply. A click switches to that seat with the
   *  owner's question and the reply quoted in the input, ready to send. */
  _on_handoff_offer(ev) {
    const to = String(ev.to || "").trim();
    if (!to) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "panel-return handoff-pill";
    btn.textContent = `→ ask ${to}`;
    btn.title = ev.why ? `${ev.from || "the seat"}: ${ev.why}` : `take this to ${to}`;
    btn.addEventListener("click", () => {
      if (typeof window.__xliiHandoff === "function") window.__xliiHandoff(ev);
    });
    this._append(btn);
  }

  /** A seat PROPOSED a command — stork's `/seat add` line. Visible where a
   *  seeded input was easy to miss: the exact line, then approve (sends it as
   *  the owner's input — review-before-run holds, the owner is the one who
   *  runs it) or edit (loads it into the input). Once decided, the row stays
   *  as a record with its buttons disabled. */
  _on_proposal(ev) {
    const line = String(ev.line || "").trim();
    if (!line) return;
    const el = document.createElement("div");
    el.className = "proposal";
    const head = document.createElement("div");
    head.className = "proposal-head";
    head.textContent = `${ev.by || "seat"} proposes`;
    const code = document.createElement("code");
    code.className = "proposal-line";
    code.textContent = line;
    const actions = document.createElement("div");
    actions.className = "proposal-actions";
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "panel-return proposal-approve";
    approve.textContent = "approve";
    approve.title = "run this line as your own input";
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "panel-return proposal-edit";
    edit.textContent = "edit";
    edit.title = "load this line into the input";
    const settle = (verdict) => {
      approve.disabled = true;
      edit.disabled = true;
      el.dataset.verdict = verdict;
      head.textContent = `${ev.by || "seat"} proposed · ${verdict}`;
    };
    approve.addEventListener("click", () => {
      const wire = window.__xliiWire;
      if (!(wire && typeof wire.send === "function")) return;
      wire.send({ type: "input", text: line });
      settle("approved");
    });
    edit.addEventListener("click", () => {
      if (typeof window.__xliiPrefill === "function") window.__xliiPrefill(line);
      settle("editing");
    });
    actions.appendChild(approve);
    actions.appendChild(edit);
    // a hint's "not now" (the /onboard hint): its own line, sent as the
    // owner's input, so the hint is not offered again
    if (ev.dismiss) {
      const later = document.createElement("button");
      later.type = "button";
      later.className = "panel-return proposal-edit";
      later.textContent = "not now";
      later.title = String(ev.dismiss);
      later.addEventListener("click", () => {
        const wire = window.__xliiWire;
        if (!(wire && typeof wire.send === "function")) return;
        wire.send({ type: "input", text: String(ev.dismiss) });
        later.disabled = true;
        settle("not now");
      });
      actions.appendChild(later);
    }
    el.appendChild(head);
    el.appendChild(code);
    // what the line brings in, rendered by code on the server (a traffic card's
    // preview: name, size, files, the inbox, tracker hosts) — plain text
    if (ev.preview) {
      const preview = document.createElement("div");
      preview.className = "proposal-preview";
      preview.textContent = String(ev.preview);
      el.appendChild(preview);
    }
    el.appendChild(actions);
    this._append(el);
  }

  /** A durable job waits on the owner (durable-jobs J3): the gate's ask
   *  verbatim — "waiting on you: <job> wants to run: <command>" — with Approve
   *  and Deny. Each button sends the same /jobs line the owner could type, as
   *  the owner's own input, and only greys the buttons: the row settles when
   *  the server's job_answered says so; a refusal is shown and the buttons
   *  come back. A sitting that may only look (glass, phone) gets no buttons. */
  _on_job_ask(ev) {
    const command = String(ev.command || "");
    const question = ev.question === true;   // an owner step asks yes or no (durable jobs J5)
    const el = document.createElement("div");
    el.className = "proposal job-ask";
    el.dataset.job = ev.id || "";
    el.dataset.request = ev.request || "";
    const head = document.createElement("div");
    head.className = "proposal-head";
    const where = ev.split ? `branch ${ev.step} of ${ev.split}` : `step ${ev.step}`;
    const label = `${ev.id || "job"} ${ev.name || ""}`;
    head.textContent = question ? `waiting on you: ${label} asks:` : `waiting on you: ${label} wants to run:`;
    const code = document.createElement("code");
    code.className = "proposal-line";
    code.textContent = command;
    const why = document.createElement("div");
    why.className = "proposal-preview";
    why.textContent = `${where} · ${ev.reason || "the shell gate asks"} · ${ev.request || ""}`;
    const note = document.createElement("div");
    note.className = "proposal-preview job-ask-note";
    el.appendChild(head);
    el.appendChild(code);
    if (ev.preview) {
      // a paid /play line (grok-film G3): what it spends, rendered by the card's code
      const spends = document.createElement("div");
      spends.className = "proposal-preview job-ask-preview";
      spends.textContent = String(ev.preview);
      el.appendChild(spends);
    }
    if (ev.replay) {
      // the runner stopped after this paid step started: it may already be sent — look first
      const replay = document.createElement("pre");
      replay.className = "proposal-preview job-ask-show";
      replay.textContent = "it may already have been sent — look before you approve:\n" + String(ev.replay);
      el.appendChild(replay);
    }
    if (question && ev.show) {
      // the text the question is about, verbatim (escaped by the server; textContent, never HTML)
      const shown = document.createElement("pre");
      shown.className = "proposal-preview job-ask-show";
      shown.textContent = String(ev.show);
      el.appendChild(shown);
    }
    el.appendChild(why);
    if (ev.answerable === false) {
      note.textContent = "answer it at the desk: xlii job approve|deny";
      el.appendChild(note);
      this._append(el);
      return;
    }
    const actions = document.createElement("div");
    actions.className = "proposal-actions";
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "panel-return proposal-approve";
    approve.textContent = question ? "yes" : "approve";
    approve.title = ev.approve || "approve";
    const deny = document.createElement("button");
    deny.type = "button";
    deny.className = "panel-return proposal-edit job-ask-deny";
    deny.textContent = question ? "no" : "deny";
    deny.title = ev.deny || "deny";
    const answer = (line) => {
      const wire = window.__xliiWire;
      if (!line || !(wire && typeof wire.send === "function")) return;
      approve.disabled = true;
      deny.disabled = true;
      note.textContent = "sent — waiting for the answer";
      wire.send({ type: "input", text: line });
    };
    approve.addEventListener("click", () => answer(ev.approve));
    deny.addEventListener("click", () => answer(ev.deny));
    // the server's answer (job_answered) settles the row, or gives the buttons back
    el._settle = (ans) => {
      if (ans.ok) {
        el.dataset.verdict = ans.verdict || "answered";
        head.textContent = question ? `${label} asked · ${ans.verdict || "answered"}:`
                                    : `${label} asked to run · ${ans.verdict || "answered"}:`;
        note.textContent = ans.text || "";
      } else {
        approve.disabled = false;
        deny.disabled = false;
        note.textContent = `refused: ${ans.text || ""}`;
      }
    };
    actions.appendChild(approve);
    actions.appendChild(deny);
    el.appendChild(note);
    el.appendChild(actions);
    this._append(el);
  }

  _on_job_answered(ev) {
    const rows = document.querySelectorAll(".job-ask");
    for (const row of rows) {
      if (row.dataset.job !== String(ev.id || "")) continue;
      if (ev.request && row.dataset.request && row.dataset.request !== String(ev.request)) continue;
      if (typeof row._settle === "function") row._settle(ev);
    }
  }

  _on_file_out(ev) {
    const el = document.createElement("article");
    el.className = "fileout";
    const address = ev.address || (ev.path ? `file://${ev.path}` : "");
    el.dataset.address = address;
    el.dataset.kind = ev.kind || "file";
    if (ev.save_id) el.dataset.saveId = ev.save_id;
    el.tabIndex = 0;
    if (this._focused.has(address)) el.classList.add("focused");
    const titleText = ev.name || address || "file";

    const preview = (e) => {
      // image-preview K1: the picture, large, over the tape — a click, never by itself.
      e.stopPropagation();
      this._selectCard(el, titleText);
      if (typeof window.__xliiOpenPreview === "function") window.__xliiOpenPreview(address || ev.path || "");
    };
    if (ev.kind === "image" && ev.b64) {
      const img = document.createElement("img");
      const ext = (ev.name.split(".").pop() || "png").toLowerCase();
      const mime = ext === "jpg" ? "jpeg" : ext;
      img.src = `data:image/${mime};base64,${ev.b64}`;
      img.alt = ev.name;
      img.title = "preview";
      img.addEventListener("click", preview);
      el.appendChild(img);
    } else if (ev.kind === "audio" && ev.b64) {
      // a clip the house made plays where it lands (2026-10-11: the DJ's cuts)
      const ext = (ev.name.split(".").pop() || "mp3").toLowerCase();
      const mime = { mp3: "mpeg", m4a: "mp4", opus: "ogg" }[ext] || ext;
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "metadata";
      audio.src = `data:audio/${mime};base64,${ev.b64}`;
      audio.addEventListener("click", (e) => e.stopPropagation());
      el.appendChild(audio);
    } else if (ev.kind === "video" && ev.media) {
      // productions P2: a take is watched where it lands, before keep or reroll —
      // played from the server's held copy (the /media/ route seeks), never as bytes
      const video = document.createElement("video");
      video.controls = true;
      video.preload = "metadata";
      video.playsInline = true;
      video.src = ev.media;
      video.addEventListener("click", (e) => e.stopPropagation());
      el.appendChild(video);
    }

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = ev.name || "file";
    el.appendChild(name);

    const loc = this._storeLabel(ev.path || "");
    if (ev.label) {
      // where the file lasts (a seat's clip, a store picture), named the way
      // the Artifacts gallery names it — not the outbox copy that goes with the face
      const pathEl = document.createElement("div");
      pathEl.className = "fileout-path";
      pathEl.textContent = ev.label;
      pathEl.title = ev.source || ev.path || ev.label;
      el.appendChild(pathEl);
    } else if (loc || ev.path) {
      const pathEl = document.createElement("div");
      pathEl.className = "fileout-path";
      pathEl.textContent = loc ? `saved · ${loc}` : (ev.path || "");
      pathEl.title = ev.path || loc;
      el.appendChild(pathEl);
    }

    const tools = document.createElement("div");
    tools.className = "fileout-tools";

    if ((ev.kind || "") === "image") {
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.textContent = "Preview";
      previewBtn.title = "See it large, with the folder's pictures — nothing moves";
      previewBtn.addEventListener("click", preview);
      tools.appendChild(previewBtn);
    }

    const focusBtn = document.createElement("button");
    focusBtn.type = "button";
    focusBtn.textContent = "Focus";
    focusBtn.title = "Pin this for the next turn (edit / talk about this one)";
    focusBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      this._selectCard(el, titleText);
      if (address && typeof window.__xliiFocus === "function") {
        window.__xliiFocus(address);
      }
    });
    tools.appendChild(focusBtn);

    if ((ev.kind || "") === "image") {
      const canvasBtn = document.createElement("button");
      canvasBtn.type = "button";
      canvasBtn.textContent = "On canvas";
      canvasBtn.title = "Put this one on the pad";
      canvasBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._selectCard(el, titleText);
        const wire = window.__xliiWire;
        if (wire && typeof wire.send === "function") {
          wire.send({ type: "open_pane", pane: "canvas", select: ev.name || ev.path || "" });
        }
      });
      tools.appendChild(canvasBtn);

    }
    this._saveTool(ev, el, tools, titleText);
    el.appendChild(tools);

    el.addEventListener("click", () => this._selectCard(el, titleText));
    this._append(el);
  }

  /**
   * Save on every file card (owner, 2026-10-12): a copy somewhere normal. On
   * this desk a menu of the user's places, This project, and Folder… (seeds
   * a /save line to edit); the kernel copies (save_file → file_saved). On a
   * remote face the browser downloads the file instead (ev.fetch).
   */
  _saveTool(ev, el, tools, titleText) {
    if (!ev.save_id && !ev.fetch) return;
    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.textContent = "Save";
    if (ev.fetch) {
      saveBtn.title = "Download a copy to this device";
      saveBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._selectCard(el, titleText);
        const a = document.createElement("a");
        a.href = ev.fetch;
        a.download = ev.name || "";
        document.body.appendChild(a);
        a.click();
        a.remove();
      });
      tools.appendChild(saveBtn);
      return;
    }
    saveBtn.title = "Save a copy in one of your folders";
    const menu = document.createElement("div");
    menu.className = "fileout-savemenu";
    menu.hidden = true;
    const pick = (place) => {
      menu.hidden = true;
      const wire = window.__xliiWire;
      if (wire && typeof wire.send === "function") {
        wire.send({ type: "save_file", id: ev.save_id, place });
      }
    };
    for (const p of ev.save_to || []) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = p.label || p.key;
      b.addEventListener("click", (e) => { e.stopPropagation(); pick(p.key); });
      menu.appendChild(b);
    }
    const other = document.createElement("button");
    other.type = "button";
    other.textContent = "Folder…";
    other.title = "Load a /save line to name the folder";
    other.addEventListener("click", (e) => {
      e.stopPropagation();
      menu.hidden = true;
      const src = String(ev.source || ev.path || ev.name || "");
      const quoted = /^[\w@%+=:,./~-]+$/.test(src) ? src : `'${src.replace(/'/g, "'\\''")}'`;
      const bar = window.__xliiBar;
      if (bar && typeof bar.seed === "function") bar.seed(`/save ${quoted} `);
    });
    menu.appendChild(other);
    saveBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      this._selectCard(el, titleText);
      menu.hidden = !menu.hidden;
    });
    tools.appendChild(saveBtn);
    tools.appendChild(menu);
  }

  _on_file_saved(ev) {
    const id = String(ev.id || "");
    if (!id) return;
    const card = [...this.root.querySelectorAll(".fileout")].find((c) => c.dataset.saveId === id);
    if (!card) return;
    let line = card.querySelector(".fileout-saved");
    if (!line) {
      line = document.createElement("div");
      line.className = "fileout-saved";
      const name = card.querySelector(".name");
      if (name) name.after(line); else card.prepend(line);
    }
    line.textContent = ev.text || "";
    line.classList.toggle("bad", !ev.ok);
  }

  _storeLabel(path) {
    const text = String(path || "");
    const marker = ".xlii/artifacts/";
    const i = text.indexOf(marker);
    return i >= 0 ? text.slice(i) : "";
  }

  /**
   * Pane "View" (file / task plan / skill / doc / image) → main feed card.
   * Click selects; Focus / F4 pins it as next-turn context (not a rewind).
   */
  _on_feed_view(ev) {
    const art = document.createElement("article");
    art.className = "feed-view open";
    art.dataset.kind = ev.kind || "file";
    art.dataset.address = ev.address || "";
    art.dataset.feedView = "1";
    art.tabIndex = 0;
    if (this._focused.has(art.dataset.address)) art.classList.add("focused");

    const titleText = ev.title || ev.address || "view";
    const copyText = (ev.text || ev.address || titleText || "").trim();
    art.dataset.copyText = copyText;

    const makeBar = (where) => {
      const row = document.createElement("div");
      row.className = `feed-view-bar ${where}`;

      const collapse = document.createElement("button");
      collapse.type = "button";
      collapse.className = "feed-view-collapse";
      collapse.textContent = "▾ collapse";
      collapse.title = "Collapse / expand this view";
      collapse.addEventListener("click", (e) => {
        e.stopPropagation();
        const open = art.classList.toggle("open");
        art.classList.toggle("collapsed", !open);
        const label = open ? "▾ collapse" : "▸ expand";
        art.querySelectorAll(".feed-view-collapse").forEach((btn) => {
          btn.textContent = label;
        });
      });

      const tools = document.createElement("span");
      tools.className = "feed-view-tools";

      const focusBtn = document.createElement("button");
      focusBtn.type = "button";
      focusBtn.className = "feed-view-focus";
      focusBtn.textContent = "Focus";
      focusBtn.title = "Pin this for the next turn (F4) — not a rewind";
      focusBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._selectCard(art, titleText);
        if (typeof window.__xliiFocus === "function") {
          window.__xliiFocus(art.dataset.address);
        }
      });

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "feed-view-copy";
      copyBtn.textContent = "Copy";
      copyBtn.title = "Copy this view to the clipboard";
      copyBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._copyView(art, copyBtn);
      });

      tools.appendChild(focusBtn);
      tools.appendChild(copyBtn);
      row.appendChild(collapse);
      row.appendChild(tools);
      return row;
    };

    art.appendChild(makeBar("top"));

    const head = document.createElement("header");
    head.className = "feed-view-head";
    const kind = document.createElement("span");
    kind.className = "feed-view-kind";
    kind.textContent = ev.kind || "file";
    const title = document.createElement("span");
    title.className = "feed-view-title";
    title.textContent = titleText;
    head.appendChild(kind);
    head.appendChild(title);
    if (ev.address) {
      const addr = document.createElement("span");
      addr.className = "feed-view-addr";
      addr.textContent = ev.address;
      head.appendChild(addr);
    }
    art.appendChild(head);

    const isImage = (ev.kind || "") === "image" && ev.b64;
    if (isImage) {
      const img = document.createElement("img");
      img.className = "feed-view-img";
      const ext = (String(ev.title || "").split(".").pop() || "png").toLowerCase();
      const mime = ext === "jpg" ? "jpeg" : ext;
      img.src = `data:image/${mime};base64,${ev.b64}`;
      img.alt = ev.title || "image";
      art.appendChild(img);
    } else if (_looksMarkdown(ev.text || "") || ev.kind === "plugin") {
      const box = document.createElement("div");
      box.className = "feed-view-body prose";
      box.appendChild(renderMarkdown(ev.text || ""));
      art.appendChild(box);
    } else {
      const pre = document.createElement("pre");
      pre.className = "feed-view-body";
      pre.textContent = ev.text || "";
      art.appendChild(pre);
    }

    if (ev.truncated) {
      const note = document.createElement("div");
      note.className = "feed-view-note";
      note.textContent = "truncated for the wire — full file is still on disk";
      art.appendChild(note);
    }

    art.appendChild(makeBar("bottom"));

    const select = () => this._selectCard(art, titleText);
    art.addEventListener("click", select);
    art.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        select();
      }
    });

    this._append(art);
    if (typeof art.scrollIntoView === "function") {
      art.scrollIntoView({ block: "nearest" });
    }
  }

  _selectCard(art, titleText) {
    this.root.querySelectorAll(".feed-view.selected, .fileout.selected").forEach((n) => {
      n.classList.remove("selected");
    });
    art.classList.add("selected");
    this._selection = {
      kind: art.dataset.kind,
      address: art.dataset.address,
      title: titleText,
    };
    window.__xliiFeedSelection = this._selection;
    if (this._onSelect) this._onSelect(this._selection);
  }

  _copyView(art, btn) {
    const text = art.dataset.copyText || art.dataset.address || "";
    const done = () => {
      const prev = btn.textContent;
      btn.textContent = "Copied";
      setTimeout(() => { btn.textContent = prev; }, 1200);
    };
    const clip = navigator.clipboard;
    if (clip && typeof clip.writeText === "function") {
      clip.writeText(text).then(done).catch(() => this._copyFallback(text, done));
      return;
    }
    this._copyFallback(text, done);
  }

  _copyFallback(text, done) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      done();
    } catch {
      /* clipboard blocked */
    }
  }
}
