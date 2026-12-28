// The report mark (proposals/buglog.md B1): a dim control at the end of the
// footer, beside #conn, present the whole sitting. One click opens a sheet —
// one line, this click's switches, send — and send files ONE draft in the
// local buglog. It never opens by itself, and never on an error.
//
// The hands: a ring of the owner's last actions (a command sent, a control
// pressed, a pane opened), each with its time. An action that no wire frame,
// pane change or tape row followed within two seconds is "no effect". The
// ring lives in this page only, holds actions and not keystrokes, and is read
// only when the mark is clicked.
//
// The keys layer is separate: the last seconds typed into #input, never a
// password field and never a line the face treats as secret (/admin unlock,
// /admin set-key, /admin <code> — isSecretLine, which the input bar's history
// and queue strip share). Nothing is recorded at all unless
// buglog.keys is on in Config (chrome_state.report_keys); it is sent only when
// this click's switch is on too.

export const RING_SIZE = 10;
export const NO_EFFECT_MS = 2000;
export const KEYS_KEEP_S = 300;          // the page keeps at most this; the server cuts to keys_seconds

// The REPL's own secret lines (xlii/repl_redact.py): never kept as keys.
// `/admin <code>` is a tail that starts with a digit — the phone's TOTP.
const SECRET_LINE = /^\s*\/admin\s+(?:(?:unlock|set-key|setkey)(?:\s|$)|\d)/i;

export function isSecretLine(text) {
  return SECRET_LINE.test(String(text || ""));
}

// The tape's form of a secret line (redact_repl_display): the verb stays, the
// tail is "[redacted]". The input bar keeps these lines out of ↑/↓ history
// and paints a queued one this way (input.js).
const SECRET_TAIL = /^(\/admin\s+(?:unlock|set-key|setkey)\s+)\S[\s\S]*$/i;
const SECRET_CODE = /^(\/admin\s+)\d[\s\S]*$/i;

export function redactSecretLine(text) {
  const line = String(text || "");
  const trimmed = line.trim();
  const m = trimmed.match(SECRET_TAIL) || trimmed.match(SECRET_CODE);
  return m ? `${m[1]}[redacted]` : line;
}

export class ActionRing {
  constructor({ size = RING_SIZE, windowMs = NO_EFFECT_MS, now = () => Date.now() } = {}) {
    this.size = size;
    this.windowMs = windowMs;
    this.now = now;
    this.items = [];
  }

  record(kind, label) {
    this.items.push({ t: this.now(), kind, label: String(label || "").slice(0, 200), answered: false });
    while (this.items.length > this.size) this.items.shift();
  }

  // A wire frame, a pane change, a tape row: every action still inside its
  // window got a reply.
  noteEffect() {
    const t = this.now();
    for (const it of this.items) {
      if (!it.answered && t >= it.t && t - it.t <= this.windowMs) it.answered = true;
    }
  }

  // Read once, at the click: newest last, each with its age and its mark.
  entries() {
    const t = this.now();
    return this.items.map((it) => ({
      ago_ms: Math.max(0, t - it.t),
      kind: it.kind,
      label: it.label,
      effect: it.answered ? "reply" : (t - it.t >= this.windowMs ? "no effect" : "waiting"),
    }));
  }
}

export class KeyTail {
  constructor({ now = () => Date.now(), max = 4000 } = {}) {
    this.now = now;
    this.max = max;
    this.items = [];
  }

  record(data) {
    if (!data) return;
    this.items.push({ t: this.now(), data: String(data) });
    while (this.items.length > this.max) this.items.shift();
  }

  // A line that turned out to be secret takes back what it typed.
  dropLine() {
    let i = this.items.length;
    while (i > 0 && this.items[i - 1].data !== "⏎") i -= 1;
    this.items.length = i;
  }

  entries(seconds = KEYS_KEEP_S) {
    const t = this.now();
    const floor = t - seconds * 1000;
    return this.items.filter((k) => k.t >= floor).map((k) => ({ ago_ms: t - k.t, data: k.data }));
  }
}

// One InputEvent as typed text: letters as typed, a paste as pasted, ⌫ for a
// deletion, ⏎ for a new line. Selection moves and the like are not text.
export function keyData(ev) {
  const type = String((ev && ev.inputType) || "");
  if (type === "insertText" || type === "insertFromPaste" || type === "insertReplacementText") {
    return String(ev.data || "");
  }
  if (type === "insertLineBreak" || type === "insertParagraph") return "⏎";
  if (type.startsWith("delete")) return "⌫";
  return "";
}

// What a wire send means to the ring: a command, a pane, or nothing.
export function actionOfSend(obj) {
  const type = String((obj && obj.type) || "");
  if (type === "input") {
    const text = String(obj.text || "");
    return { kind: "command", label: isSecretLine(text) ? "(a secret line)" : text };
  }
  if (type === "open_pane") return { kind: "pane", label: `open ${obj.pane || obj.id || ""}`.trim() };
  if (type === "set_slot") return { kind: "pane", label: `slot ${obj.slot || ""} ${obj.view || "(close)"}`.trim() };
  if (type === "hub_open") return { kind: "pane", label: `hub ${obj.address || ""}`.trim() };
  if (type === "focus_slot") return { kind: "pane", label: `focus ${obj.slot || ""}`.trim() };
  return null;
}

// Frames that answer the report itself never count as a reply to an action.
// the admin badge's and the lanes strip's resyncs come off a clock, never in
// answer to the owner's hands, so they are not a reply in the action ring
const QUIET_FRAMES = new Set(["pong", "report_sheet", "admin_state", "router_lanes"]);

export function countsAsEffect(ev) {
  return !!ev && !QUIET_FRAMES.has(String(ev.type || ""));
}

function controlLabel(el) {
  const raw = el.getAttribute("aria-label") || el.getAttribute("title") || el.textContent || el.id || el.tagName;
  return String(raw || "").replace(/\s+/g, " ").trim().slice(0, 80);
}

// The page half: the mark, the sheet, the ring's taps. `wire` is the face's
// Wire; `doc` the document.
export function installReport({ wire, doc = document, now = () => Date.now() } = {}) {
  const ring = new ActionRing({ now });
  const keys = new KeyTail({ now });
  const mark = doc.getElementById("report");
  const sheet = doc.getElementById("report-sheet");
  const line = doc.getElementById("report-line");
  const swWindow = doc.getElementById("report-window");
  const swBox = doc.getElementById("report-box");
  const swKeys = doc.getElementById("report-keys");
  const why = doc.getElementById("report-window-why");
  const keysLabel = doc.getElementById("report-keys-seconds");
  const keysWhy = doc.getElementById("report-keys-why");
  const wrong = doc.getElementById("report-wrong");
  const input = doc.getElementById("input");
  let snapshot = null;     // {actions, keys} taken at the click
  let keysOn = false;      // config buglog.keys: off records nothing

  // every command and pane the page sends is an action
  const send = wire.send.bind(wire);
  wire.send = (obj) => {
    const act = actionOfSend(obj);
    if (act) ring.record(act.kind, act.label);
    return send(obj);
  };

  // a control pressed: any button, link or row — not the mark or its sheet,
  // and not Send (the command it sends is the action)
  doc.addEventListener("click", (ev) => {
    const el = ev.target && ev.target.closest
      ? ev.target.closest("button, a, select, [role=button], [data-action], .pane-row")
      : null;
    if (!el || el.id === "send") return;
    if (el.closest("#report, #report-sheet")) return;
    ring.record("control", controlLabel(el));
  }, true);

  const transcript = doc.getElementById("transcript");
  if (transcript && typeof MutationObserver === "function") {
    new MutationObserver(() => ring.noteEffect()).observe(transcript, { childList: true });
  }

  if (input) {
    input.addEventListener("input", (ev) => {
      if (!keysOn) return;
      if (input.type === "password" || input.dataset.secret != null) return;
      if (isSecretLine(input.value)) return;
      keys.record(keyData(ev));
    });
    // capture phase: this runs before the input bar submits and clears the
    // line, so a secret line is still there to be seen and taken back
    input.addEventListener("keydown", (ev) => {
      if (!keysOn || ev.key !== "Enter" || ev.shiftKey) return;
      if (isSecretLine(input.value)) keys.dropLine();
      else keys.record("⏎");
    }, true);
  }

  function setKeysOn(on) {
    keysOn = !!on;
    if (!keysOn) keys.items.length = 0;     // off keeps nothing, not even what was there
  }

  function clientFacts() {
    const open = [];
    const shown = (id) => {
      const el = doc.getElementById(id);
      return el && !el.hidden ? el : null;
    };
    if (shown("confirmbar")) {
      const p = doc.getElementById("confirm-prompt");
      open.push(`approval: ${p ? p.textContent : ""}`.trim());
    }
    if (shown("promptbar")) {
      const p = doc.getElementById("prompt-label");
      open.push(`prompt: ${p ? p.textContent : ""}`.trim());
    }
    if (shown("preview")) open.push("preview card");
    if (shown("bgpage")) open.push("tape background page");
    if (shown("completions")) open.push("command popup");
    return { open };
  }

  function closeSheet() {
    if (sheet) sheet.hidden = true;
    snapshot = null;
  }

  function openSheet(ev) {
    if (!sheet || !snapshot) return;
    if (!ev.enabled) {
      closeSheet();
      return;
    }
    const sw = ev.switches || {};
    const win = ev.window || {};
    if (swWindow) {
      swWindow.disabled = !win.ok;
      swWindow.checked = !!sw.window && !!win.ok;
    }
    if (why) why.textContent = win.ok ? "" : String(win.reason || "not on this face yet");
    if (swBox) swBox.checked = !!sw.box;
    if (ev.keys_on != null) setKeysOn(ev.keys_on);
    if (swKeys) {
      swKeys.disabled = !keysOn;
      swKeys.checked = !!sw.keys && keysOn;
    }
    if (keysWhy) keysWhy.textContent = keysOn ? "" : "off in Config (buglog.keys): nothing was kept";
    if (keysLabel) keysLabel.textContent = String(ev.keys_seconds || 30);
    if (wrong) wrong.checked = false;
    if (line) line.value = "";
    sheet.hidden = false;
    if (line) line.focus();
  }

  function sendReport() {
    if (!snapshot) return;
    const taken = snapshot;
    const switches = {
      window: !!(swWindow && swWindow.checked && !swWindow.disabled),
      box: !!(swBox && swBox.checked),
      keys: !!(swKeys && swKeys.checked && !swKeys.disabled),
    };
    const msg = {
      type: "report",
      line: line ? line.value : "",
      switches,
      actions: taken.actions,
      client: taken.client,
      wrong: !!(wrong && wrong.checked),   // the last turn receipt rides only then
    };
    if (switches.keys) msg.keys = taken.keys;
    closeSheet();
    // let the sheet unpaint before the server takes a picture of the window
    setTimeout(() => send(msg), switches.window ? 120 : 0);
  }

  if (mark) {
    mark.addEventListener("click", () => {
      if (sheet && !sheet.hidden) {
        closeSheet();
        return;
      }
      // the moment is the click: the ring and the typed seconds are read now
      snapshot = { actions: ring.entries(), keys: keys.entries(KEYS_KEEP_S), client: clientFacts() };
      send({ type: "report_sheet" });
    });
  }
  const closeBtn = doc.getElementById("report-close");
  if (closeBtn) closeBtn.addEventListener("click", closeSheet);
  const sendBtn = doc.getElementById("report-send");
  if (sendBtn) sendBtn.addEventListener("click", sendReport);
  if (line) {
    line.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        sendReport();
      } else if (ev.key === "Escape") {
        closeSheet();
      }
    });
  }

  return {
    ring,
    keys,
    // every server frame: a reply to whatever is still inside its window
    onFrame(ev) {
      if (countsAsEffect(ev)) ring.noteEffect();
      if (ev && ev.type === "report_sheet") openSheet(ev);
    },
    setMark(on) {
      if (mark) mark.hidden = !on;
      if (!on) closeSheet();
    },
    setKeysOn,
  };
}
