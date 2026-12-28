// The stream (xlii/stream_feed.py). Owner 2026-11-08: "a tape that just showed
// 'the stream' .. the matrix of all the requests and streams as the log sees
// it, unfiltered. so at the desk one can look on long tasks what may really be
// happening behind the scenes". A drawer on the right, beside the tape — it
// never blocks the input. Every line: time · source · who · text, newest at
// the bottom. It follows the bottom unless paused or scrolled up. /stream or
// the menu opens it; close (or Escape inside it) stops the server's follow.

const MAX_LINES = 2000;
let _wire = null;
let _paused = false;
let _held = [];          // lines that arrived while paused

function $(id) { return document.getElementById(id); }
function drawer() { return $("stream"); }
function body() { return $("stream-body"); }

function _clock(ts) {
  const d = new Date(Number(ts) * 1000);
  return d.toTimeString().slice(0, 8);
}

function _row(ev) {
  const row = document.createElement("div");
  row.className = `stream-row src-${ev.src || "other"}`;
  const t = document.createElement("span");
  t.className = "stream-time";
  t.textContent = _clock(ev.ts);
  const s = document.createElement("span");
  s.className = "stream-src";
  s.textContent = ev.src || "";
  const w = document.createElement("span");
  w.className = "stream-who";
  w.textContent = ev.who || "";
  const x = document.createElement("span");
  x.className = "stream-text";
  x.textContent = ev.text || "";
  row.append(t, s, w, x);
  return row;
}

function _atBottom(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < 24;
}

function _append(lines) {
  const el = body();
  if (!el || !lines.length) return;
  const follow = _atBottom(el);
  const frag = document.createDocumentFragment();
  lines.forEach((ev) => frag.appendChild(_row(ev)));
  el.appendChild(frag);
  while (el.childElementCount > MAX_LINES) el.removeChild(el.firstChild);
  if (follow) el.scrollTop = el.scrollHeight;
  const n = $("stream-count");
  if (n) n.textContent = String(el.childElementCount);
}

export function applyStreamLines(ev) {
  const d = drawer();
  if (!d || d.hidden || !ev) return;
  const lines = Array.isArray(ev.lines) ? ev.lines : [];
  if (ev.reset) {
    const el = body();
    if (el) el.replaceChildren();
    _held = [];
  }
  if (_paused) { _held.push(...lines); return; }
  _append(lines);
}

export function openStream() {
  const d = drawer();
  if (!d || !_wire) return;
  if (!d.hidden) return;
  d.hidden = false;
  _paused = false;
  _setPause();
  _wire.send({ type: "stream", action: "open" });
}

export function closeStream() {
  const d = drawer();
  if (!d || d.hidden) return;
  d.hidden = true;
  _held = [];
  if (_wire) _wire.send({ type: "stream", action: "close" });
}

export function applyStreamView(ev) {
  if (ev && ev.open) openStream(); else closeStream();
}

function _setPause() {
  const b = $("stream-pause");
  if (b) {
    b.textContent = _paused ? "resume" : "pause";
    b.setAttribute("aria-pressed", _paused ? "true" : "false");
  }
}

export function installStream(wire) {
  _wire = wire;
  const d = drawer();
  if (!d) return;
  const close = $("stream-close");
  if (close) close.addEventListener("click", () => closeStream());
  const pause = $("stream-pause");
  if (pause) pause.addEventListener("click", () => {
    _paused = !_paused;
    _setPause();
    if (!_paused && _held.length) { const h = _held; _held = []; _append(h); }
  });
  const clear = $("stream-clear");
  if (clear) clear.addEventListener("click", () => {
    const el = body();
    if (el) el.replaceChildren();
    const n = $("stream-count");
    if (n) n.textContent = "0";
  });
  d.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeStream(); }
  });
}

/** The glass rising closes the stream: nothing of the desk shows under a lock. */
export function streamOnGlass(mode) {
  if (mode) closeStream();
}
