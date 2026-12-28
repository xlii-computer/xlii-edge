// The input bar: submit, the talk/lab flip (M-brain), mode chrome, the
// confirm bar, cancel, uploads (drag-drop + picker), busy heartbeat, and
// slash completions. Catalog is chat-safe in [M], full lab in [$].

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const HISTORY_KEY = "xlii-face-history";
const HISTORY_MAX = 200;
const QUEUE_MAX = 16;
const SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏";
import { overlayMark } from "./overlay_marks.js?v=flip1";
import { bindStreamMark } from "./stream_mark.js?v=mark2";
// the same module (and query) app.js loads: one instance of the secret-line rule
import { isSecretLine, redactSecretLine } from "./report.js?v=report2";
import { seatFlipSrc } from "./seat_marks.js?v=marks1";

// Talk = hollow TL+BR steel 42; lab = mirrored diagonal (hollow↔solid).
const FLIP_MARK = {
  chat: {
    src: "img/stamp-steel.png?v=mark2",
    srcset: "img/stamp-steel.png?v=mark2 1x, img/stamp-steel@2x.png?v=mark2 2x",
    alt: "talk",
  },
  code: {
    src: "img/stamp-steel-mirror.png?v=mark2",
    srcset: "img/stamp-steel-mirror.png?v=mark2 1x, img/stamp-steel-mirror@2x.png?v=mark2 2x",
    alt: "lab",
  },
};

// Quiet surfaces — exclusive modes (plan/rail/…) get the loud chip.
const QUIET_MODES = new Set(["mojo", "code", "chat", "scratch", ""]);

export class InputBar {
  constructor(wire, els) {
    this.wire = wire;
    this.els = els; // {input, send, stop, flip, flipName, flipMark, filepick, shell,
                    //  confirmbar, confirmPrompt, approve, deny,
                    //  modeChip, hint, exitHint, conn, heartbeat, hbSpin,
                    //  hbLabel, completions}
    this.busy = false;       // hard busy — submit blocked
    this.agentBusy = false;  // bg agent (M2.2) — submit free for allow-list
    this.seat = "";          // the seat on screen (chrome persona / seat_switch)
    this._seatAsked = "";    // the seat a switch was just asked for (until the server answers)
    this.posture = "chat";
    this.overlay = "";
    this.persona = "";       // mode_state.persona ("" = Mojo's own talk)
    this.house = "";         // chrome house id, set from app.js lastHouse
    this.returnSeat = "";    // named seat left for Mojo; #flip returns there. Never cleared.
    this._streamMark = bindStreamMark();
    this._confirmId = null;  // the gate on the bar
    this._confirmSeat = "";  // the seat whose turn raised it ("" = unowned)
    this._confirms = new Map();  // id → confirm_request, every gate still open, oldest first
    this._promptId = null;
    this._history = this._loadHistory();
    this._histIdx = null;   // null = editing the live draft
    this._histDraft = "";
    this._catalog = [];     // [{name, description}, …] from command_catalog
    this._compMatches = [];
    this._compIndex = 0;
    this._hbTimer = null;
    this._hbStarted = 0;
    this._spinI = 0;
    this._slashNudgeShown = false; // unused; chat now has slash like the Commands panel
    this._claim = null; // { onSubmit(value), label } — Project create / new name
    this._idlePlaceholder = "talk — $ for the lab"; // restored after claimLine
    this._queue = [];   // [{id, text, seat}] stacked while a turn is in flight
    this._qid = 0;
    this.streamReplies = 0;
    this.streamVisible = true;
    this._replyPulse = false;
    this._bind();
  }

  setStreamReplies(n) {
    const next = Number(n) || 0;
    if (next > this.streamReplies) this._replyPulse = true;
    this.streamReplies = next;
    this._paintStreamStrip();
  }

  setStreamVisible(on) {
    this.streamVisible = !!on;
    if (on) this.streamReplies = 0;
    this._paintStreamStrip();
  }

  // ------------------------------------------------------------- wiring

  _bind() {
    const { input, send, stop, flip, filepick, approve, deny, shell } = this.els;

    if (this.els.hbLabel) {
      this.els.hbLabel.addEventListener("click", () => {
        if (this.streamReplies > 0 && !this.streamVisible) {
          this.wire.send({ type: "restore_stream" });
        }
      });
    }
    input.addEventListener("keydown", (e) => {
      if (this._claim && e.key === "Escape") {
        e.preventDefault();
        this._releaseClaim();
        input.value = "";
        this._autosize();
        this._localMeta("cancelled", "info");
        return;
      }
      if (this._compOpen()) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          this._compMove(1);
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          this._compMove(-1);
          return;
        }
        if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
          e.preventDefault();
          this._compAccept();
          return;
        }
        if (e.key === "Escape") {
          e.preventDefault();
          this._compHide();
          return;
        }
      }
      if (e.key === ";" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        this._queueNow(0);
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        this.submit();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "ArrowUp") {
        e.preventDefault();
        this._historyStep(1);
      } else if ((e.ctrlKey || e.metaKey) && e.key === "ArrowDown") {
        e.preventDefault();
        this._historyStep(-1);
      } else if (e.key === "ArrowUp" && (this._histIdx !== null || this._atHistoryBoundary(input, "start"))) {
        e.preventDefault();
        this._historyStep(1);
      } else if (e.key === "ArrowDown" && (this._histIdx !== null || this._atHistoryBoundary(input, "end"))) {
        e.preventDefault();
        this._historyStep(-1);
      } else if (e.key !== "ArrowUp" && e.key !== "ArrowDown") {
        this._histIdx = null; // any real typing breaks the history walk
      }
    });
    input.addEventListener("input", () => {
      this._autosize();
      this._onInputValue();
    });
    send.addEventListener("click", () => this.submit());
    // Stop cancels the turn AND denies any pending gate (matches heartbeat copy).
    stop.addEventListener("click", () => {
      // Stop answers only the gate of the seat on screen — never another
      // seat's, which keeps working off screen (2026-10-10).
      if (this._confirmId != null && this._confirmHere()) this._answerConfirm(false);
      if (this._promptId != null) this._cancelPrompt();
      this.wire.send({ type: "cancel" });
    });
    if (flip) flip.addEventListener("click", () => this._flipClick());
    // Ctrl+M flips talk ⇄ lab from anywhere on the face (owner, 2026-09-29) —
    // the same path as the flip chip (an overlay exits first; busy refuses).
    // Face only: in a terminal Ctrl+M IS Enter (carriage return), so the TUI
    // and REPL can't take it.
    // One and done (owner, 2026-10-02): holding the chord a split second too
    // long sent auto-repeat keydowns and bounced back to the wrong mode. A
    // repeat never flips, the next flip needs the M key released first, and
    // a short cooldown covers a chord that lands twice.
    let flipArmed = true;
    let lastFlip = 0;
    document.addEventListener("keydown", (e) => {
      if (!e.ctrlKey || e.altKey || e.shiftKey || e.metaKey) return;
      if (String(e.key || "").toLowerCase() !== "m" && e.code !== "KeyM") return;
      e.preventDefault();
      if (e.repeat || !flipArmed || Date.now() - lastFlip < 400) return;
      flipArmed = false;
      lastFlip = Date.now();
      this._flip();
    });
    document.addEventListener("keyup", (e) => {
      if (String(e.key || "").toLowerCase() === "m" || e.code === "KeyM" || e.key === "Control") flipArmed = true;
    });
    window.addEventListener("blur", () => { flipArmed = true; });
    approve.addEventListener("click", () => this._answerConfirm(true));
    deny.addEventListener("click", () => this._answerConfirm(false));
    if (this.els.promptSubmit) {
      this.els.promptSubmit.addEventListener("click", () => {
        if (this._promptId == null) return;
        this._answerPrompt(this.els.promptInput?.value || "");
      });
    }
    if (this.els.promptCancel) {
      this.els.promptCancel.addEventListener("click", () => this._cancelPrompt());
    }
    if (this.els.promptInput) {
      this.els.promptInput.addEventListener("keydown", (e) => {
        if (this._promptId == null) return;
        if (e.key === "Enter") {
          e.preventDefault();
          this._answerPrompt(this.els.promptInput.value || "");
        } else if (e.key === "Escape") {
          e.preventDefault();
          this._cancelPrompt();
        }
      });
    }

    // Modal-style y/n/Escape while a gate is open — Textual ConfirmModal parity.
    // The prompt text still says [y/N]; without this, typing y only dirties the
    // input bar and never resolves the wire confirm.
    document.addEventListener("keydown", (e) => {
      if (this._confirmId == null) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target;
      if (target === this.els.input || (target && target.isContentEditable)) return;
      const k = e.key;
      if (k === "y" || k === "Y") {
        e.preventDefault();
        this._answerConfirm(true);
      } else if (k === "n" || k === "N" || k === "Escape") {
        e.preventDefault();
        this._answerConfirm(false);
      }
    });

    filepick.addEventListener("change", () => {
      for (const f of filepick.files) this._upload(f);
      filepick.value = "";
    });
    shell.addEventListener("dragover", (e) => {
      e.preventDefault();
      shell.classList.add("dragging");
    });
    shell.addEventListener("dragleave", () => shell.classList.remove("dragging"));
    shell.addEventListener("drop", (e) => {
      e.preventDefault();
      shell.classList.remove("dragging");
      for (const f of e.dataTransfer.files) this._upload(f);
    });
    // The desktop window: Tauri catches an OS file drop itself, so the page
    // never sees the HTML drop above. Its own events carry the dropped files'
    // paths; the sidecar is on this machine and stages them like an upload.
    this._armTauriDrop(shell);
    // A pasted file or screenshot attaches the same way as a dropped one;
    // pasted text stays ordinary typing.
    input.addEventListener("paste", (e) => {
      const files = e.clipboardData && e.clipboardData.files;
      if (!files || !files.length) return;
      e.preventDefault();
      for (const f of files) this._upload(f.name ? f : new File([f], `pasted-${Date.now()}.png`, { type: f.type || "image/png" }));
    });
  }

  // ------------------------------------------------------------- history

  _loadHistory() {
    try {
      const raw = localStorage.getItem(HISTORY_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      // a secret line an older build kept is dropped on the way in
      return Array.isArray(arr)
        ? arr.filter((s) => typeof s === "string" && !isSecretLine(s)).slice(-HISTORY_MAX)
        : [];
    } catch { return []; }
  }

  _saveHistory() {
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(this._history.slice(-HISTORY_MAX))); }
    catch { /* storage full/blocked — history is a nicety */ }
  }

  _atHistoryBoundary(input, which) {
    // History only from the top-left or bottom-right corner of the buffer.
    // Mid-line ↑/↓ are left to the textarea (line navigation on multi-line).
    const val = input.value;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    if (start !== end) return false;
    if (which === "start") {
      const before = val.slice(0, start);
      return !before.includes("\n") && start === 0;
    }
    const after = val.slice(end);
    return !after.includes("\n") && after.length === 0;
  }

  _historyStep(dir) {
    const input = this.els.input;
    if (this._histIdx === null) {
      if (dir !== 1 || !this._history.length) return;
      this._histDraft = input.value;
      this._histIdx = this._history.length;
    }
    const next = this._histIdx - dir; // dir=1 → older, dir=-1 → newer
    if (next >= this._history.length) {
      this._histIdx = null;
      input.value = this._histDraft;
    } else if (next < 0) {
      this._histIdx = 0;
      input.value = this._history[0];
    } else {
      this._histIdx = next;
      input.value = this._history[next];
    }
    input.selectionStart = input.selectionEnd = input.value.length;
    this._autosize();
    this._compHide();
  }

  _pushHistory(text) {
    // a secret line (/admin unlock|set-key <s>, /admin <code>) is never kept:
    // not for ↑/↓, not in localStorage
    if (!isSecretLine(text) && this._history[this._history.length - 1] !== text) {
      this._history.push(text);
      this._saveHistory();
    }
    this._histIdx = null;
    this._histDraft = "";
  }

  /** History pane “Clear typed lines” — ↑/↓ only, not working talk. */
  clearTypedHistory() {
    this._history = [];
    this._histIdx = null;
    this._histDraft = "";
    try { localStorage.removeItem(HISTORY_KEY); }
    catch { /* nicety */ }
  }

  _autosize() {
    const el = this.els.input;
    const compose = document.documentElement.dataset.compose === "1";
    el.style.height = "auto";
    const cap = compose ? 120 : 180;
    const min = compose ? 72 : 0;
    el.style.height = `${Math.max(min, Math.min(el.scrollHeight, cap))}px`;
  }

  // ------------------------------------------------------------- catalog

  setCommandCatalog(ev) {
    const cmds = ev && ev.commands;
    this._catalog = Array.isArray(cmds) ? cmds : [];
  }

  // @seat direct asks (2026-09-29): the roster, from chrome_state
  setSeats(seats) {
    this._seats = Array.isArray(seats)
      ? seats.map((s) => ({ name: String(s.name || ""), description: String(s.hint || ""), sigil: "@" }))
          .filter((s) => s.name)
      : [];
  }

  // ------------------------------------------------------------- submit

  // Menu-bar seams (menubar.js): history() feeds Commands → Input history…;
  // seed() is the face's review-before-run rule — a menu row stages the line
  // in the box, Enter (the user's) is what fires it.
  history() {
    return [...this._history];
  }

  seed(text) {
    this._releaseClaim(); // a normal seed cancels any claimed line
    const input = this.els.input;
    input.value = text;
    input.selectionStart = input.selectionEnd = text.length;
    input.focus();
    this._autosize();
    this._onInputValue();
  }

  /**
   * Claim the input for a short form (TUI minibuffer parity).
   * Enter → onSubmit(value); Esc clears the claim.
   * Used for Project → Adopt folder / New file / New folder names.
   */
  claimLine({ label, initial = "", onSubmit }) {
    this._claim = typeof onSubmit === "function" ? { onSubmit, label: label || "" } : null;
    const input = this.els.input;
    const text = initial == null ? "" : String(initial);
    input.value = text;
    input.placeholder = label || "…";
    input.selectionStart = 0;
    input.selectionEnd = text.length;
    input.focus();
    this._autosize();
    this._compHide();
    if (label) this._localMeta(label, "info");
  }

  clearClaim() {
    this._releaseClaim();
  }

  _releaseClaim() {
    if (!this._claim) return;
    this._claim = null;
    this.els.input.placeholder = this._idlePlaceholder;
  }

  submit() {
    const text = this.els.input.value.trim();

    // Claimed line (create project / new file name) — Enter runs the callback.
    if (this._claim) {
      const claim = this._claim;
      this._releaseClaim();
      this.els.input.value = "";
      this._autosize();
      this._compHide();
      if (text) claim.onSubmit(text);
      else this._localMeta("cancelled — empty name", "info");
      return;
    }

    if (!text) return;

    // /panel and /home are chrome — never block on hard/agent busy.
    // `/home brain` and `/home <provider>` switch the brain: a command, not chrome.
    if (/^\/panel(?:\s|$)/i.test(text) || (/^\/home(?:\s|$)/i.test(text) && !this._homeBrainRequest(text))) {
      this._compHide();
      this._submitPanel(text);
      return;
    }

    // /exit·/quit must reach the server even mid-turn (OS close / typed quit).
    if (/^\/(?:exit|quit)(?:\s|$)/i.test(text)) {
      this._compHide();
      if (this.wire.send({ type: "input", text })) {
        this._pushHistory(text);
        this.els.input.value = "";
        this._autosize();
      }
      return;
    }

    // Pending approve/deny gate: y/n in the box answers it (not a new shell line).
    if (this._confirmId != null) {
      const ans = text.toLowerCase();
      if (ans === "y" || ans === "yes") {
        this.els.input.value = "";
        this._autosize();
        this._answerConfirm(true);
        return;
      }
      if (ans === "n" || ans === "no") {
        this.els.input.value = "";
        this._autosize();
        this._answerConfirm(false);
        return;
      }
      if (this._confirmHere()) {
        this._localMeta(
          "approve or deny the pending gate first (y / n, or the buttons)",
          "warn",
        );
        return;
      }
      // another seat's gate: this line is for the seat on screen
    }
    if (this.busy) {
      this._enqueue(text);
      return;
    }
    if (this.agentBusy && !this._allowedWhileAgent(text)) {
      this._enqueue(text);
      return;
    }
    this._compHide();
    if (this.wire.send({ type: "input", text })) {
      this._pushHistory(text);
      this.els.input.value = "";
      this._autosize();
      // Hard-busy until busy_state frees us (bg agent) or turn_done.
      this.setBusy(true);
    }
  }

  /** `/home <word>` where the word is not a panel word (off, --left, …) is a
   *  brain request — same rule as xlii/home_brain.py is_brain_request. */
  _homeBrainRequest(line) {
    const word = (line.trim().split(/\s+/)[1] || "").toLowerCase();
    if (!word) return false;
    const panelWords = ["off", "close", "hide", "?", "help", "list", "--help", "-h",
      "--left", "--right", "--set", "--side", "--dock", "left", "right"];
    return !panelWords.includes(word);
  }

  /** Side panels: control-plane wire (open_pane), not the turn input queue. */
  _submitPanel(line) {
    const parts = line.trim().split(/\s+/);
    const verb = (parts[0] || "").toLowerCase();
    // /home → /panel home (extra words, including off, still apply).
    if (verb === "/home") {
      parts[0] = "/panel";
      if (!parts[1]) parts.push("home");
    }
    const arg = (parts[1] || "").toLowerCase();
    this._pushHistory(line);
    this.els.input.value = "";
    this._autosize();

    if (!arg || arg === "?" || arg === "help" || arg === "list") {
      this._localMeta(
        "panel: home|projects|files|git|tasks|jobs|plan|bookmarks|wiki|docs|"
        + "locker|skills|sources|results|artifacts|menu|gigwork · /panel off",
        "info",
      );
      if (arg === "?" || arg === "help" || arg === "list") return;
    }
    if (arg === "off" || arg === "close" || arg === "hide") {
      this.wire.send({ type: "open_pane", pane: "" }); // server closes
      // local close immediately
      if (window.__xliiDeck) window.__xliiDeck.close();
      return;
    }
    // Map common /panel words → deck slot ids (server also maps).
    const map = {
      files: "explorer", file: "explorer", explorer: "explorer", vfs: "explorer",
      images: "locker", image: "locker", gallery: "locker",
      bookmarks: "bookmarks", bookmark: "bookmarks", marks: "bookmarks", mark: "bookmarks",
      join: "projects", switch: "projects",
      project: "projects", projects: "projects",
      history: "history", hist: "history",
      assets: "artifacts",
      commands: "menu", cmds: "menu",
      // panel + scheme are skills (plural); slash attach verb is /skill
      skill: "skills", skills: "skills",
    };
    const pane = map[arg] || arg || "home";
    this.wire.send({ type: "open_pane", pane });
    this._localMeta(`opening panel · ${pane}…`, "info");
  }

  _allowedWhileAgent(text) {
    const t = text.trim();
    if (t.startsWith("!") || t.startsWith("?>")) return true;
    if (/^\/panel(?:\s|$)/i.test(t)) return true;
    if (t.startsWith("?")) return false;
    if (t.startsWith("/")) {
      const token = t.slice(1).split(/\s+/, 1)[0].toLowerCase();
      // /chat: switching seats never waits on a seat's turn (owner,
      // 2026-10-10); the server still refuses it under a lab turn.
      return token === "btw" || token === "jobs" || token === "panel"
        || token === "home" || token === "chat"
        || token === "exit" || token === "quit"
        || token === "clear" || token === "cls" || token === "clear-screen"
        || token === "buglog"    // filing while a seat works is the moment (buglog)
        || token === "xlii-debug";   // debug mode: slipping in while a seat works is the point
    }
    // Bare shell only in code posture (server re-checks shell-primary).
    return this.posture === "code";
  }

  _flipClick() {
    if (this.overlay) {
      this._flip();
      return;
    }
    if (this._onSeatTape()) {
      if (typeof window.__xliiBackToHouse === "function") window.__xliiBackToHouse();
      return;
    }
    // Remembered seat: Mojo's talk click is that seat, not the lab. No busy
    // gate. Code posture falls through to _flip (Ctrl+M always calls _flip).
    const seat = String(this.returnSeat || "").trim();
    if (this.posture === "chat" && !this.overlay && seat && seat !== String(this.house || "").trim()) {
      if (typeof window.__xliiSwitchSeat === "function") window.__xliiSwitchSeat(seat);
      return;
    }
    this._flip();
  }

  /** Chat on a named non-house persona: the flip click is the way back. */
  _onSeatTape() {
    if (this.posture !== "chat" || this.overlay) return false;
    const persona = String(this.persona || "").trim();
    if (!persona) return false;
    const house = String(this.house || "").trim();
    return persona !== house;
  }

  _flip() {
    if (this.overlay) {
      this._exitOverlay();
      return;
    }
    this._flipTo(this.posture === "chat" ? "code" : "chat");
  }

  _exitOverlay() {
    if (this.busy || this.agentBusy) return;
    this.wire.send({ type: "exit_overlay" });
  }

  _flipTo(posture) {
    if (this.busy || this.agentBusy) return;
    if (document.documentElement.dataset.view === "phone") return;
    if (posture !== "chat" && posture !== "code") return;
    if (posture === this.posture) return;
    // Paint the flip on the click, not on the round trip. The server's
    // mode_state is authoritative (it re-sends one on every refusal).
    if (this._streamMark) this._streamMark.apply(posture);
    this._paintFlip(posture, "");
    this.wire.send({ type: "set_posture", posture });
  }

  /** The flip chip: overlay mark when a mode is on, seat face on a seat tape, else the talk/lab stamp (a remembered seat keeps the stamp and names the way back). */
  _paintFlip(posture, overlay) {
    const flip = this.els.flip;
    if (!flip) return;
    if (flip.dataset.posture !== posture) flip.dataset.posture = posture;
    if (overlay) {
      if (flip.dataset.seat != null) delete flip.dataset.seat;
      if (flip.dataset.overlay !== overlay) {
        flip.dataset.overlay = overlay;
        if (this.els.flipName) this.els.flipName.innerHTML = overlayMark(overlay);
      }
      if (this.els.flipName) this.els.flipName.hidden = false;
      flip.title = `${overlay} on — click or Ctrl+M to leave`;
      flip.setAttribute("aria-label", `${overlay} on, click off`);
      return;
    }
    if (flip.dataset.overlay != null) {
      delete flip.dataset.overlay;
      if (this.els.flipName) {
        this.els.flipName.hidden = true;
        this.els.flipName.textContent = "";
      }
    }
    const mark = this.els.flipMark;
    if (this._onSeatTape()) {
      const persona = String(this.persona || "").trim();
      flip.dataset.seat = persona;
      if (mark) {
        const src = seatFlipSrc(persona);
        if (mark.getAttribute("src") !== src) {
          mark.src = src;
          mark.srcset = "";
          mark.alt = persona;
        }
      }
      const house = String(this.house || "").trim();
      const back = house ? `back to ${house}` : "back to the house";
      flip.title = back;
      flip.setAttribute("aria-label", back);
      return;
    }
    if (flip.dataset.seat != null) delete flip.dataset.seat;
    if (mark) {
      const want = posture === "chat" ? FLIP_MARK.chat : FLIP_MARK.code;
      // Same src → no attribute churn, no image re-decode.
      if (mark.getAttribute("src") !== want.src) {
        mark.src = want.src;
        mark.srcset = want.srcset;
        mark.alt = want.alt;
      }
    }
    // Stamp src stays the talk/lab mark. Do not set data-seat on this path.
    const backSeat = String(this.returnSeat || "").trim();
    if (posture === "chat" && backSeat && backSeat !== String(this.house || "").trim()) {
      const back = `back to ${backSeat}`;
      flip.title = back;
      flip.setAttribute("aria-label", back);
      return;
    }
    flip.title = posture === "chat" ? "talk — click or Ctrl+M for lab" : "lab — click or Ctrl+M for talk";
    flip.setAttribute("aria-label", "talk or lab");
  }

  setBusy(b) {
    this.busy = b;
    this._paintBusy();
  }

  /** Wire busy_state (M2.2): free the prompt while an agent turn continues. */
  applyBusyState(ev) {
    if (typeof ev.hard === "boolean") this.busy = ev.hard;
    if (typeof ev.agent === "boolean") this.agentBusy = ev.agent;
    this._paintBusy();
    this.drainQueue();
  }

  /** The seat on screen. A queued line waits for the seat it was typed
   *  to — switching seats never hands it to another one. */
  setSeat(seat) {
    const next = String(seat || "");
    this._seatAsked = "";   // the server has said who is on screen
    if (next === this.seat) { this._handoffLand(); return; }
    this.seat = next;
    this._handoffLand();
    this._paintQueue();
    if (this._confirms.size) this._showNextConfirm();   // this seat's gate first
  }

  /** hand_to (2026-10-25): switch to the seat a reply pointed at and put the
   *  owner's question and that reply in the input — ready, never sent. */
  handoff(ev) {
    const to = String((ev && ev.to) || "");
    if (!to) return;
    this._handoffPrefill = { seat: to, text: String(ev.text || "") };
    if (this.seat === to) { this._handoffLand(); return; }
    this.noteSwitch(to);
    this.wire.send({ type: "switch_seat", seat: to });
  }

  _handoffLand() {
    const h = this._handoffPrefill;
    if (!h || h.seat !== this.seat) return;
    this._handoffPrefill = null;
    this.els.input.value = h.text;
    try { this.els.input.focus(); } catch { /* headless */ }
  }

  /** A switch was asked (strip / menu): a line typed from now on is for that
   *  seat, even before the server answers; "" forgets a refused switch. */
  noteSwitch(seat) {
    this._seatAsked = String(seat || "");
  }

  /** The seat a line typed now is for. */
  _typingSeat() {
    return this._seatAsked || this.seat;
  }

  /** The open gate belongs to the seat on screen (or to no seat). */
  _confirmHere() {
    return !this._confirmSeat || !this.seat || this._confirmSeat === this.seat;
  }

  /** An open gate holds back only the lines queued for its own seat. */
  _gateHolds(item) {
    for (const g of this._confirms.values()) {
      const seat = String(g.seat || "");
      if (!seat || !item.seat || item.seat === seat) return true;
    }
    return false;
  }

  _queuedHere(item) {
    return !item.seat || !this.seat || item.seat === this.seat;
  }

  drainQueue() {
    if (this.busy) return;
    if (!this._queue.length) return;
    const i = this._queue.findIndex((q) => this._queuedHere(q));
    if (i < 0) return;
    const item = this._queue[i];
    if (this.agentBusy && !this._allowedWhileAgent(item.text)) return;
    if (this._gateHolds(item)) return;
    if (!this.wire.send({ type: "input", text: item.text })) return;
    this._queue.splice(i, 1);
    this.setBusy(true);
    this._paintQueue();
  }

  _enqueue(text) {
    const line = (text || "").trim();
    if (!line) return;
    if (this._queue.length >= QUEUE_MAX) {
      this._localMeta(`queue full (${QUEUE_MAX}) — send now, edit, or drop one`, "warn");
      return;
    }
    this._queue.push({ id: ++this._qid, text: line, seat: this._typingSeat() });
    this._pushHistory(line);   // a secret line waits here to be sent, never in history
    this.els.input.value = "";
    this._autosize();
    this._compHide();
    this._paintQueue();
  }

  _queueNow(index) {
    if (!this._queue.length) return;
    const i = Math.max(0, Math.min(index | 0, this._queue.length - 1));
    if (i > 0) {
      const [item] = this._queue.splice(i, 1);
      this._queue.unshift(item);
      this._paintQueue();
    }
    if (this.busy) return; // next after the current turn
    this.drainQueue();
  }

  _queueEdit(index) {
    if (index < 0 || index >= this._queue.length) return;
    const [item] = this._queue.splice(index, 1);
    this._paintQueue();
    this.seed(item.text);
  }

  _queueDrop(index) {
    if (index < 0 || index >= this._queue.length) return;
    this._queue.splice(index, 1);
    this._paintQueue();
  }

  _paintQueue() {
    const host = this.els.queue;
    if (!host) return;
    host.textContent = "";
    if (!this._queue.length) {
      host.hidden = true;
      return;
    }
    host.hidden = false;
    this._queue.forEach((item, i) => {
      const row = document.createElement("div");
      row.className = "q-row";
      const n = document.createElement("span");
      n.className = "q-n";
      n.textContent = `#${i + 1}`;
      const body = document.createElement("span");
      body.className = "q-text";
      const away = item.seat && this.seat && item.seat !== this.seat;
      const shown = redactSecretLine(item.text);   // a queued secret is painted as the tape shows it
      body.textContent = (away ? `${item.seat} · ` : "") + shown.replace(/\s+/g, " ");
      body.title = shown;
      const now = document.createElement("button");
      now.type = "button";
      now.className = "q-btn";
      now.textContent = "now";
      now.title = "send this next";
      now.addEventListener("click", () => this._queueNow(i));
      const ed = document.createElement("button");
      ed.type = "button";
      ed.className = "q-btn";
      ed.textContent = "edit";
      ed.addEventListener("click", () => this._queueEdit(i));
      const del = document.createElement("button");
      del.type = "button";
      del.className = "q-btn";
      del.textContent = "×";
      del.title = "drop";
      del.addEventListener("click", () => this._queueDrop(i));
      row.append(n, body, now, ed, del);
      host.appendChild(row);
    });
  }

  _paintBusy() {
    const hard = this.busy;
    const agent = this.agentBusy;
    const active = hard || agent;
    // Send stays up so Enter/click can queue while a turn runs.
    this.els.send.hidden = false;
    if (this.els.send) this.els.send.title = hard ? "queue" : "send";
    this.els.stop.hidden = !active;
    this.els.input.disabled = false;
    if (active) this._hbStart();
    else this._paintStreamStrip();
    if (!active) this._hbStop();
  }

  // ---------------------------------------------------------- heartbeat

  _hbStart() {
    if (!this._hbStarted || !(this.busy || this.agentBusy)) {
      this._hbStarted = performance.now();
      this._spinI = 0;
    }
    const hb = this.els.heartbeat;
    if (hb) hb.hidden = false;
    if (this.els.hbLabel) {
      this.els.hbLabel.classList.remove("reply-pill", "reply-pulse-once");
    }
    this._hbTick();
    if (this._hbTimer) clearInterval(this._hbTimer);
    this._hbTimer = setInterval(() => this._hbTick(), 100);
  }

  // ------------------------------------------------------------ stuck pill

  /** The turn on screen looks stuck (owner, 2026-10-25): a pill offers to
   *  file it. A click asks once — stop and file, file and keep going, not
   *  now. It goes when the turn ends or is answered; a new sign of trouble
   *  brings it back counted (buglog #2). */
  showStuck(ev) {
    if (!this.els.stuck || !ev) return;
    this._stuck = ev;
    this._paintStuck(false);
  }

  _paintStuck(asking) {
    const el = this.els.stuck;
    const ev = this._stuck;
    if (!el || !ev) return;
    el.textContent = "";
    el.hidden = false;
    const reasons = Array.isArray(ev.reasons) ? ev.reasons : [];
    const btn = (text, title, fn) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "stuck-btn";
      b.textContent = text;
      if (title) b.title = title;
      b.addEventListener("click", fn);
      el.appendChild(b);
      return b;
    };
    if (!asking) {
      const n = Number(ev.n) || 1;
      btn(`looks stuck · ${reasons[0] || "this turn"} · file it${n > 1 ? ` (buglog #${n})` : ""}`,
          reasons.join("\n"), () => this._paintStuck(true));
      return;
    }
    const q = document.createElement("span");
    q.className = "stuck-q";
    q.textContent = "stop it too?";
    el.appendChild(q);
    btn("stop and file", "file it and stop the turn", () => this._answerStuck("stop"));
    btn("file, keep going", "file it and let the turn run on", () => this._answerStuck("file"));
    btn("not now", "", () => this._answerStuck("cancel"));
  }

  _answerStuck(choice) {
    const ev = this._stuck;
    if (ev && choice !== "cancel") {
      this.wire.send({ type: "stuck_answer", choice, seat: ev.seat || "", n: ev.n || 1,
                       reasons: ev.reasons || [] });
    }
    this._clearStuck();
  }

  _clearStuck() {
    this._stuck = null;
    if (this.els.stuck) {
      this.els.stuck.textContent = "";
      this.els.stuck.hidden = true;
    }
  }

  _hbStop() {
    this._clearStuck();
    if (this._hbTimer) {
      clearInterval(this._hbTimer);
      this._hbTimer = null;
    }
    if (!this._streamStripWanted() && this.els.heartbeat) {
      this.els.heartbeat.hidden = true;
    }
    this._hbStarted = 0;
  }

  _streamStripWanted() {
    return !this.streamVisible
      && (this.busy || this.agentBusy || this.streamReplies > 0);
  }

  _paintStreamStrip() {
    const hb = this.els.heartbeat;
    if (!hb) return;
    const pill = this.streamReplies > 0 && !this.busy && !this.agentBusy && !this.streamVisible;
    if (this.els.hbLabel) this.els.hbLabel.classList.toggle("reply-pill", pill);
    if (!this._streamStripWanted()) {
      if (!this.busy && !this.agentBusy) hb.hidden = true;
      return;
    }
    hb.hidden = false;
    if (pill) {
      const n = this.streamReplies;
      const word = n === 1 ? "reply" : "replies";
      if (this.els.hbLabel) {
        this.els.hbLabel.textContent = `${n} ${word}`;
        if (this._replyPulse) {
          this.els.hbLabel.classList.add("reply-pulse-once");
          this._replyPulse = false;
          setTimeout(() => {
            if (this.els.hbLabel) this.els.hbLabel.classList.remove("reply-pulse-once");
          }, 600);
        }
      }
      if (this.els.hbSpin) this.els.hbSpin.textContent = "";
      if (this.els.stop) this.els.stop.hidden = true;
    }
  }

  _hbTick() {
    if (!this.busy && !this.agentBusy) return;
    const elapsed = Math.floor((performance.now() - this._hbStarted) / 1000);
    const frame = SPINNER[this._spinI % SPINNER.length];
    this._spinI += 1;
    if (this.els.hbSpin) this.els.hbSpin.textContent = frame;
    const waiting = this.els.confirmbar && !this.els.confirmbar.hidden;
    let label;
    if (waiting) {
      label = `waiting for your answer — stop = deny  ${elapsed}s`;
    } else if (this.agentBusy && !this.busy) {
      label = `agent working — input free · /btw to steer  ${elapsed}s`;
    } else {
      label = `working ${elapsed}s`;
    }
    if (this.els.hbLabel) this.els.hbLabel.textContent = label;
  }

  // ------------------------------------------------------------ confirm

  /** A gate opened (or asked again — the same id replaces itself). Two
   *  seats can wait on the owner at once (2026-10-10): every open gate is
   *  held, and the bar shows one at a time. */
  showConfirm(ev) {
    if (!ev || ev.id == null) return;
    this._confirms.set(String(ev.id), ev);
    this._showNextConfirm();
  }

  /** The server closed a gate (answered, stopped, timed out): drop it and
   *  show the next, so a stale one never wedges the bar. */
  closeConfirm(id) {
    if (!this._confirms.delete(String(id))) return;
    this._showNextConfirm();
  }

  /** The gate on the bar: the seat on screen's own first (or an unowned
   *  one), else the oldest, labelled with its seat. */
  _showNextConfirm() {
    const open = [...this._confirms.values()];
    const here = open.find((g) => !g.seat || !this.seat || g.seat === this.seat);
    const ev = here || open[0];
    if (!ev) {
      const was = this._confirmId != null;
      this._confirmId = null;
      this._confirmSeat = "";
      this.els.confirmbar.hidden = true;
      if (was) { try { this.els.input.focus(); } catch { /* ignore */ } }
      if (this.busy || this.agentBusy) this._hbTick();
      return;
    }
    const was = this._confirmId;
    this._confirmId = String(ev.id);
    this._confirmSeat = String(ev.seat || "");
    // Gate prompts are often "approve network command?\n  curl…\n[y/N] " —
    // keep the body readable; face actions are buttons + y/n keys. Another
    // seat's gate says whose it is (that seat works off screen).
    const away = this._confirmSeat && this._confirmSeat !== this.seat;
    const more = open.length > 1 ? `  (+${open.length - 1} more)` : "";
    this.els.confirmPrompt.textContent = (away ? `${this._confirmSeat} · ` : "") + (ev.prompt || "") + more;
    this.els.confirmbar.hidden = false;
    // Prefer the approve button so Enter (native) isn't required; y/n still work.
    if (was !== this._confirmId) { try { this.els.approve.focus(); } catch { /* headless / no focus */ } }
    if (this.busy || this.agentBusy) this._hbTick();
  }

  _answerConfirm(approve) {
    if (this._confirmId == null) return;
    const id = this._confirmId;
    this.wire.send({ type: "confirm", id, approve });
    // Gone here at once; an id the server no longer holds is ignored there.
    this._confirms.delete(id);
    this._showNextConfirm();
  }

  showPrompt(ev) {
    if (!this.els.promptbar) return;
    this._promptId = ev.id;
    if (this.els.promptLabel) this.els.promptLabel.textContent = ev.prompt || "";
    const secret = ev.secret !== false;
    if (this.els.promptInput) {
      this.els.promptInput.type = secret ? "password" : "text";
      this.els.promptInput.value = "";
    }
    this.els.promptbar.hidden = false;
    try { this.els.promptInput?.focus(); } catch { /* ignore */ }
    if (this.busy || this.agentBusy) this._hbTick();
  }

  /** Cancel the open prompt — not an empty answer: an asker reads "" as an
   *  answer (the interview took it as "later", or asked again forever). */
  _cancelPrompt() {
    if (this._promptId == null) return;
    this.wire.send({ type: "prompt", id: this._promptId, cancel: true });
    this._promptId = null;
    if (this.els.promptbar) this.els.promptbar.hidden = true;
  }

  _answerPrompt(text) {
    if (this._promptId == null) return;
    this.wire.send({ type: "prompt", id: this._promptId, text: String(text || "") });
    this._promptId = null;
    if (this.els.promptbar) this.els.promptbar.hidden = true;
    if (this.els.promptInput) this.els.promptInput.value = "";
    try { this.els.input.focus(); } catch { /* ignore */ }
    if (this.busy || this.agentBusy) this._hbTick();
  }

  // ----------------------------------------------------------- mode/chrome

  applyModeState(ev) {
    this.posture = ev.posture;
    if (this._streamMark) this._streamMark.apply(ev.posture);
    const overlay = String(ev.overlay || "").trim().toLowerCase();
    this.overlay = overlay;
    this.persona = String(ev.persona || "").trim();
    this._paintFlip(ev.posture, overlay);
    const mode = (ev.mode || "").trim();
    // punch-list item 11: show the active NAMED seat next to the mode word —
    // "chat · scribe" — where the eye already is (the input). Blank persona =
    // the default journal (mojo), so the footer stays just the mode word.
    const persona = this.persona;
    this.els.modeChip.textContent = persona ? `${mode} · ${persona}` : mode;
    this.els.modeChip.dataset.persona = persona;
    // "← mojo" beside "chat · <seat>" (owner 2026-10-18): one click back to
    // the house talk, the strip's pinned entry by another door.
    if (this.els.backHouse) this.els.backHouse.hidden = !persona;
    this.els.modeChip.dataset.color = ev.color || "";
    // item 2: the background +cast tag — the named seat on Mojo's mark.
    const cast = document.getElementById("stream-cast");
    if (cast) {
      cast.textContent = persona ? `+ ${persona}` : "";
      cast.hidden = !persona;
    }
    const exclusive = !QUIET_MODES.has(mode.toLowerCase().split("·")[0].trim());
    this.els.modeChip.classList.toggle("mode-exclusive", exclusive);
    this.els.hint.textContent = ev.hint || "";
    this.els.exitHint.textContent = ev.exit_hint || "";
    const placeholder = ev.posture === "chat"
      ? "talk — $ for the lab"
      : (ev.placeholder || "lab");
    this._idlePlaceholder = placeholder;
    if (!this._claim) this.els.input.placeholder = placeholder;
    this._onInputValue();
  }

  setConn(state) {
    this.els.conn.textContent = state;
    this.els.conn.dataset.state = state;
    if (state !== "open") {
      this.busy = false;
      this.agentBusy = false;
      this._paintBusy();
    }
  }

  // ---------------------------------------------------- slash completions

  _compOpen() {
    return this.els.completions && !this.els.completions.hidden;
  }

  _onInputValue() {
    const value = this.els.input.value;
    // A bare @prefix → the seats (a direct ask: "@dj play pink floyd").
    const at = value.match(/^@([^\s]*)$/);
    if (at && (this._seats || []).length) {
      const p = at[1].toLowerCase();
      const hits = this._seats.filter((c) => !p || c.name.toLowerCase().startsWith(p)).slice(0, 40);
      if (!hits.length) { this._compHide(); return; }
      this._compMatches = hits;
      this._compIndex = 0;
      this._compRender();
      return;
    }
    // Bare /prefix (no whitespace) → live narrow. Catalog is posture-scoped.
    const m = value.match(/^\/([^\s]*)$/);
    if (!m || !this._catalog.length) {
      this._compHide();
      return;
    }
    const prefix = m[1].toLowerCase();
    const matches = this._catalog.filter((c) => {
      const name = String(c.name || "").toLowerCase();
      return !prefix || name.startsWith(prefix);
    }).slice(0, 40);
    if (!matches.length) {
      this._compHide();
      return;
    }
    this._compMatches = matches;
    this._compIndex = 0;
    this._compRender();
  }

  _compRender() {
    const box = this.els.completions;
    if (!box) return;
    box.textContent = "";
    this._compMatches.forEach((c, i) => {
      const row = document.createElement("div");
      row.className = "comp-item" + (i === this._compIndex ? " hi" : "");
      row.setAttribute("role", "option");
      const name = document.createElement("span");
      name.className = "comp-name";
      name.textContent = `${c.sigil || "/"}${c.name}`;
      const desc = document.createElement("span");
      desc.className = "comp-desc";
      desc.textContent = c.description || "";
      row.appendChild(name);
      row.appendChild(desc);
      row.addEventListener("mousedown", (e) => {
        e.preventDefault(); // keep focus in input
        this._compIndex = i;
        this._compAccept();
      });
      box.appendChild(row);
    });
    box.hidden = false;
  }

  _compMove(delta) {
    const n = this._compMatches.length;
    if (!n) return;
    this._compIndex = (this._compIndex + delta + n) % n;
    this._compRender();
    const hi = this.els.completions.querySelector(".comp-item.hi");
    if (hi) hi.scrollIntoView({ block: "nearest" });
  }

  _compAccept() {
    const item = this._compMatches[this._compIndex];
    if (!item) { this._compHide(); return; }
    const text = `${item.sigil || "/"}${item.name} `;
    this.els.input.value = text;
    this.els.input.selectionStart = this.els.input.selectionEnd = text.length;
    this._autosize();
    this._compHide();
    this.els.input.focus();
  }

  _compHide() {
    this._compMatches = [];
    this._compIndex = 0;
    if (this.els.completions) {
      this.els.completions.hidden = true;
      this.els.completions.textContent = "";
    }
  }

  // ------------------------------------------------------------- upload

  _armTauriDrop(shell) {
    const ev = window.__TAURI__ && window.__TAURI__.event;
    if (!ev || typeof ev.listen !== "function") return;
    const on = () => shell.classList.add("dragging");
    const off = () => shell.classList.remove("dragging");
    try {
      ev.listen("tauri://drag-enter", on);
      ev.listen("tauri://drag-over", on);
      ev.listen("tauri://drag-leave", off);
      ev.listen("tauri://drag-drop", (e) => {
        off();
        // The tape-background page owns a drop while it is open (backdrop_page.js);
        // the preview card takes none (preview.js): it previews, it never attaches.
        const page = document.getElementById("bgpage");
        if (page && !page.hidden) return;
        const pv = document.getElementById("preview");
        if (pv && !pv.hidden) return;
        const paths = (e && e.payload && Array.isArray(e.payload.paths)) ? e.payload.paths : [];
        if (!paths.length) return;
        if (this.busy || this.agentBusy) {
          this._localMeta("drop after the turn finishes", "warn");
          return;
        }
        this.wire.send({ type: "attach_paths", paths });
      });
    } catch (_e) { /* no event permission on this host: the HTML drop is the road */ }
  }

  _upload(file) {
    if (this.busy || this.agentBusy) {
      this._localMeta(`${file.name}: upload after the turn finishes`, "warn");
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      this._localMeta(`${file.name}: over ${MAX_UPLOAD_BYTES / (1024 * 1024)} MiB`, "error");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const b64 = String(reader.result).split(",", 2)[1] || "";
      this.wire.send({ type: "upload", name: file.name, b64 });
    };
    reader.readAsDataURL(file);
  }

  _localMeta(text, level) {
    const el = document.createElement("div");
    el.className = "meta";
    el.dataset.level = level;
    el.textContent = text;
    document.getElementById("transcript").appendChild(el);
  }
}
