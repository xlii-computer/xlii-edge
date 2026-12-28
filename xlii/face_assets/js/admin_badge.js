// The admin badge (owner, 2026-10-28): desk admin's lock in the status bar's
// corner — "admin" and a shut lock while locked (always there: the reminder
// that gated commands and high-risk plugins still refuse), an open lock and
// the time left on the idle window while /admin unlock holds.
//
// The server sends `admin_state {elevated, left_s, idle_s, refused}` when it
// changes (xlii/serve_face/admin_mixin.py), and at most once a minute while
// the owner's input keeps restarting the window; the page counts the seconds
// down itself and restarts its count on the messages it sends that restart the
// window on the server — all but ping, hello and the door's echo (`door: true`;
// FaceAdminMixin._admin_hands). The phone dress hides the badge, so the glass
// cuts the server also leaves out need no twin here. `refused` counts
// refusals for lack of elevation: when it moves, the badge pulses. A click
// puts the verb in the input, never runs it — locked → "/admin unlock" (no
// secret after it: Enter opens the masked prompt), unlocked → "/admin lock".

const SVG = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const LOCKED_SVG = SVG('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>');
const UNLOCKED_SVG = SVG('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.5-2"/>');

export const PULSE_MS = 1600;

/** m:ss, h:mm:ss past an hour — the same clock as xlii/admin_lock.py. */
export function clockLabel(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
}

/** True for a message that restarts the window on the server: not the
 *  keepalive, not the dress facts, not the door's echo. */
export function ownersHands(obj) {
  return !!obj && obj.type !== "ping" && obj.type !== "hello" && !obj.door;
}

/** The line a click puts in the input. */
export function clickLine(elevated) {
  return elevated ? "/admin lock" : "/admin unlock";
}

export function installAdminBadge({
  wire = null,
  el = (typeof document !== "undefined" ? document.getElementById("admin-badge") : null),
  prefill = (text) => { if (typeof window !== "undefined" && window.__xliiPrefill) window.__xliiPrefill(text); },
  now = () => Date.now(),
  timers = true,
} = {}) {
  if (!el) return { apply() {}, paint() {} };
  let state = { elevated: false, left_s: null, idle_s: 0, refused: null };
  let deadline = 0;          // now() when the window runs out; 0 = no countdown
  let pulseUntil = 0;
  let seenRefused = null;
  let clock = null;

  function left() {
    if (!state.elevated || !deadline) return null;
    return Math.max(0, Math.ceil((deadline - now()) / 1000));
  }

  function paint() {
    const secs = left();
    const open = !!state.elevated && secs !== 0;   // run out here: show the lock before the server says so
    el.dataset.admin = open ? "unlocked" : "locked";
    const when = open && secs != null ? `<span class="adm-left">${clockLabel(secs)}</span>` : "";
    el.innerHTML = `<span class="adm-word">admin</span>${open ? UNLOCKED_SVG : LOCKED_SVG}${when}`;
    const mins = Math.round((Number(state.idle_s) || 0) / 60);
    const tip = open
      ? `admin is unlocked${mins ? ` — locks after ${mins} min idle` : ""} · click: /admin lock`
      : "admin is locked — gated commands and high-risk plugins refuse · click: /admin unlock";
    el.title = tip;
    el.setAttribute("aria-label", tip);
    if (now() < pulseUntil) el.classList.add("adm-pulse");
    else el.classList.remove("adm-pulse");
  }

  function runClock() {
    if (!timers) return;
    if (state.elevated && deadline) {
      if (!clock) clock = setInterval(paint, 1000);
    } else if (clock) {
      clearInterval(clock);
      clock = null;
    }
  }

  el.addEventListener("click", () => prefill(clickLine(el.dataset.admin === "unlocked")));
  // the owner's hands restart the window here as they do on the server
  if (wire && typeof wire.send === "function") {
    const send = wire.send.bind(wire);
    wire.send = (obj) => {
      const ok = send(obj);
      if (ok && ownersHands(obj) && state.elevated && state.idle_s > 0 && left() > 0) {
        deadline = now() + state.idle_s * 1000;
        paint();
      }
      return ok;
    };
  }
  paint();

  return {
    apply(ev) {
      const refused = Number(ev && ev.refused) || 0;
      if (seenRefused != null && refused > seenRefused) {
        pulseUntil = now() + PULSE_MS;
        if (timers) setTimeout(paint, PULSE_MS + 20);
      }
      seenRefused = refused;
      state = {
        elevated: !!(ev && ev.elevated),
        left_s: ev && ev.left_s != null ? Number(ev.left_s) : null,
        idle_s: Number(ev && ev.idle_s) || 0,
        refused,
      };
      deadline = state.elevated && state.left_s != null ? now() + state.left_s * 1000 : 0;
      paint();
      runClock();
    },
    paint,
  };
}
