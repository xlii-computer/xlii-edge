// Dual-slot split: one gutter in the center of #workspace.
// Drag follows the mouse (divider = cursor). Visual-left width is stored
// as a percent of #workspace so swapping sides or switching panels
// does not jump. Config "panel width · N%" still applies when the knob
// changes; a remembered drag wins on boot.

const STORE_SPLIT = "xlii-face-split-left";
const STORE_W = "xlii-face-pane-w";
const STORE_UNIT = "xlii-face-pane-w-unit";
const STORE_SIDE = "xlii-face-pane-side";
const MIN = 160;

function workspace() {
  return document.getElementById("workspace");
}

/** The width the two SLOTS share: #workspace itself. Item 12 moved the hub
 *  out of the workspace row into its own full-height rail beside the main
 *  column, so the workspace already excludes it — subtracting the hub again
 *  (the H6 math, when the hub was a third flex child here) left a gap of
 *  exactly the hub's width. */
function hostWidth() {
  const el = workspace();
  const full = (el && el.clientWidth) || window.innerWidth || 800;
  return Math.max(MIN * 2, full);
}

function paneSide() {
  const raw = (document.documentElement.dataset.paneSide
    || (workspace() && workspace().dataset.paneSide)
    || "right");
  return raw === "left" ? "left" : "right";
}

function clampLeft(px) {
  const host = hostWidth();
  const max = Math.max(MIN, host - MIN);
  return Math.max(MIN, Math.min(max, Math.round(px)));
}

function applySplitPx(px) {
  const w = `${clampLeft(px)}px`;
  const ws = workspace();
  if (ws) ws.style.setProperty("--split-left", w);
}

function persistLeftPx(px) {
  const host = hostWidth();
  if (host <= 0) return;
  const pct = Math.round((clampLeft(px) / host) * 100);
  try {
    localStorage.setItem(STORE_SPLIT, String(Math.max(1, Math.min(99, pct))));
  } catch { /* private */ }
}

function hasStoredSplit() {
  try {
    const n = parseInt(localStorage.getItem(STORE_SPLIT) || "", 10);
    return Number.isFinite(n) && n > 0;
  } catch {
    return false;
  }
}

function storedLeftPx() {
  try {
    const split = parseInt(localStorage.getItem(STORE_SPLIT) || "", 10);
    if (Number.isFinite(split) && split > 0) {
      return clampLeft((hostWidth() * split) / 100);
    }
    // Older builds stored the *panel* width (px or % of workspace).
    const raw = parseInt(localStorage.getItem(STORE_W) || "", 10);
    const unit = localStorage.getItem(STORE_UNIT) || "px";
    if (Number.isFinite(raw) && raw > 0) {
      const panel = unit === "pct" ? (hostWidth() * raw) / 100 : raw;
      const left = paneSide() === "left" ? panel : hostWidth() - panel;
      return clampLeft(left);
    }
  } catch { /* private */ }
  return 0;
}

function applySide(side) {
  const s = side === "left" ? "left" : "right";
  const root = document.documentElement;
  const ws = workspace();
  // Don't tear the attribute off on every chrome tick — that restyles the
  // whole desk and the maker iframe flashes.
  if (root.getAttribute("data-pane-side") === s
      && (!ws || ws.getAttribute("data-pane-side") === s)) {
    return s;
  }
  root.setAttribute("data-pane-side", s);
  if (ws) {
    ws.setAttribute("data-pane-side", s);
    // never row-reverse: that also flips the hub (it lives in this row).
    // CSS orders the slots by data-pane-side instead.
    ws.style.flexDirection = "row";
  }
  return s;
}

function applyPanelPct(panelPct) {
  const panel = clampLeft((hostWidth() * Number(panelPct)) / 100);
  const left = paneSide() === "left" ? panel : hostWidth() - panel;
  applySplitPx(left);
  persistLeftPx(left);
}

let seenChromePct = null;
let splitLocalAt = 0;

/** The dragged split lives in config too (chrome_state.face_split_pct): the
 *  desktop face loads from a fresh origin every launch, so localStorage alone
 *  forgot it on restart. */
function sendSplit(pct) {
  splitLocalAt = Date.now();
  const wire = typeof window !== "undefined" ? window.__xliiWire : null;
  if (wire && typeof wire.send === "function") wire.send({ type: "set_face_split", pct });
}

function storedSplitPct() {
  try {
    const n = parseInt(localStorage.getItem(STORE_SPLIT) || "", 10);
    return Number.isFinite(n) ? n : 0;
  } catch {
    return 0;
  }
}

/** Take config's split when it differs from this browser's copy — but not
 *  within 2 s of a local drag (a chrome_state in flight carries the old one). */
function applyConfigSplit(pct) {
  const p = Math.round(Number(pct));
  if (!(p >= 1 && p <= 99)) return;
  if (splitLocalAt && Date.now() - splitLocalAt < 2000) return;
  if (p === storedSplitPct()) return;
  try { localStorage.setItem(STORE_SPLIT, String(p)); } catch { /* private */ }
  const left = storedLeftPx();
  if (left > 0) applySplitPx(left);
}

/**
 * Apply chrome from the server (config knobs). Percent 0 = leave current /
 * localStorage / auto. A remembered drag wins on the first chrome tick;
 * a later knob change still applies.
 */
/** panel-hub H6: which edge the hub sidebar sits on. Config is the truth
 *  (chrome_state.hub_side); the phone drawer follows the same edge. */
export function applyHubSide(side) {
  const s = String(side || "").toLowerCase() === "right" ? "right" : "left";
  const root = document.documentElement;
  if (root.getAttribute("data-hub-side") !== s) root.setAttribute("data-hub-side", s);
}

export function applyPaneChrome({ side, widthPct, splitPct } = {}) {
  if (side === "left" || side === "right") {
    applySide(side);
    try { localStorage.setItem(STORE_SIDE, side); } catch { /* private */ }
  }
  // the remembered drag first: it then wins over the knob on the first tick
  if (splitPct != null) applyConfigSplit(splitPct);
  const pct = Number(widthPct);
  if (!(pct > 0)) return;
  if (pct === seenChromePct) return;
  const first = seenChromePct == null;
  seenChromePct = pct;
  // keep the last drag
  if (first && hasStoredSplit()) return;
  applyPanelPct(pct);
}

function loadInitial() {
  try {
    const side = localStorage.getItem(STORE_SIDE);
    if (side === "left" || side === "right") applySide(side);
  } catch { /* private */ }
  const left = storedLeftPx();
  applySplitPx(left > 0 ? left : Math.max(MIN, hostWidth() - 280));
}

/** Re-apply stored split after a slot remount hides/shows the dock. */
export function restorePaneWidth() {
  const left = storedLeftPx();
  if (left > 0) applySplitPx(left);
}

/** Re-clamp the split to the width the slots have now — called when the hub
 *  opens, closes or is dragged (H6), and on window resize. */
export function reflowSplit() {
  const ws = workspace();
  const raw = ws && getComputedStyle(ws).getPropertyValue("--split-left");
  const cur = parseInt(raw, 10);
  const left = storedLeftPx() || (Number.isFinite(cur) ? cur : 0);
  applySplitPx(left > 0 ? left : Math.max(MIN, hostWidth() - 280));
}

if (typeof window !== "undefined") {
  window.__xliiRestorePaneWidth = restorePaneWidth;
  window.__xliiReflowSplit = reflowSplit;
}

/**
 * @param {HTMLElement|null} _workspace  #workspace (unused; queried live)
 * @param {HTMLElement|null} handle  #pane-resize (gutter between slots)
 */
export function installPaneResize(_workspace, handle) {
  if (!handle) return;

  loadInitial();

  let dragging = false;

  const onMove = (e) => {
    if (!dragging) return;
    const ws = workspace();
    if (!ws) return;
    const rect = ws.getBoundingClientRect();
    // Divider follows the cursor. Visual-left column = mouse X in the workspace.
    applySplitPx(e.clientX - rect.left);
  };
  const onUp = () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove("dragging");
    document.body.classList.remove("pane-resizing");
    const ws = workspace();
    const raw = ws && getComputedStyle(ws).getPropertyValue("--split-left");
    const n = parseInt(raw, 10);
    if (Number.isFinite(n)) {
      persistLeftPx(n);
      const pct = storedSplitPct();
      if (pct > 0) sendSplit(pct);
    }
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };

  handle.addEventListener("pointerdown", (e) => {
    if (e.button != null && e.button !== 0) return;
    e.preventDefault();
    dragging = true;
    handle.classList.add("dragging");
    document.body.classList.add("pane-resizing");
    handle.setPointerCapture?.(e.pointerId);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    onMove(e);
  });

  window.addEventListener("resize", () => reflowSplit());
}
