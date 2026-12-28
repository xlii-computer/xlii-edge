// Boot: resolve the endpoint (Tauri handshake → ?token= → same-origin /face/ws),
// open the wire, fan events out to the transcript and the input chrome.

import "./boot_dress.js?v=1"; // FIRST: the server's saved look → storage, before anyone reads it
import { Wire, resolveEndpoint } from "./wire.js";
import { Transcript } from "./transcript.js?v=save1";
import { InputBar } from "./input.js?v=marks1";
import { PaneDeckView } from "./panes.js?v=marks1";

import { MenuBar } from "./menubar.js?v=seat1";
import "./skins.js?v=pack1"; // face theme skins (html data-skin)
import { applyPaneChrome, installPaneResize, applyHubSide } from "./pane_resize.js?v=split2";
import { applyPluginFormStatus, onGridResult, onGridSaved, onKeyStored, onLintResult, onPluginsApplied } from "./maker_forms.js?v=hat1";
import { applyGlass, installGlass } from "./lock.js?v=glass2";
import { applyBackdropPage, backdropPageFollow, backdropPageOnGlass, installBackdropPage, openBackdropPage } from "./backdrop_page.js?v=look5";
import { applyPreview, installPreview, openPreview, previewOnGlass } from "./preview.js?v=prev1";
import { applyQr, installQr, openQr, qrOnGlass } from "./qr.js?v=qr1";
import { applyGlyphs, glyphsOnGlass, installGlyphs } from "./glyphs.js?v=gl1";
import { applyStreamLines, applyStreamView, installStream, openStream, streamOnGlass } from "./stream.js?v=st1";
import { installFaceHistoryGuard } from "./history_guard.js";
import { installReport } from "./report.js?v=report2";
import { installTransport } from "./transport.js?v=tp1";
import { installAdminBadge } from "./admin_badge.js?v=adm1";
import { installLanes } from "./lanes.js?v=lanes1";

const transcript = new Transcript(document.getElementById("transcript"));
const peekRoot = document.getElementById("transcript-peek");
const peekTranscript = peekRoot ? new Transcript(peekRoot, { quiet: true }) : null;

const els = {
  shell: document.getElementById("shell"),
  input: document.getElementById("input"),
  send: document.getElementById("send"),
  stop: document.getElementById("stop"),
  flip: document.getElementById("flip"),
  flipName: document.getElementById("flip-name"),
  flipMark: document.getElementById("flip-mark"),
  filepick: document.getElementById("filepick"),
  confirmbar: document.getElementById("confirmbar"),
  confirmPrompt: document.getElementById("confirm-prompt"),
  approve: document.getElementById("confirm-approve"),
  deny: document.getElementById("confirm-deny"),
  promptbar: document.getElementById("promptbar"),
  promptLabel: document.getElementById("prompt-label"),
  promptInput: document.getElementById("prompt-input"),
  promptSubmit: document.getElementById("prompt-submit"),
  promptCancel: document.getElementById("prompt-cancel"),
  modeChip: document.getElementById("mode-chip"),
  backHouse: document.getElementById("back-house"),
  hint: document.getElementById("hint"),
  exitHint: document.getElementById("exit-hint"),
  conn: document.getElementById("conn"),
  deck: document.getElementById("panedeck"),
  tabs: document.getElementById("panetabs"),
  panel: document.getElementById("panepanel"),
  title: document.getElementById("pane-title"),
  rows: document.getElementById("pane-rows"),
  actions: document.getElementById("pane-actions"),
  hud: document.getElementById("hud"),
  hudSurface: document.getElementById("hud-surface"),
  hudModel: document.getElementById("hud-model"),
  hudProject: document.getElementById("hud-project"),
  hudCwd: document.getElementById("hud-cwd"),
  hudPersona: document.getElementById("hud-persona"),
  hudJournal: document.getElementById("hud-journal"),
  hudTrust: document.getElementById("hud-trust"),
  hudTier: document.getElementById("hud-tier"),
  hudBrowser: document.getElementById("hud-browser"),
  hudUsage: document.getElementById("hud-usage"),
  hudMeter: document.getElementById("hud-meter"),
  hudSession: document.getElementById("hud-session"),
  heartbeat: document.getElementById("heartbeat"),
  hbSpin: document.getElementById("hb-spin"),
  hbLabel: document.getElementById("hb-label"),
  stuck: document.getElementById("hb-stuck"),
  completions: document.getElementById("completions"),
  queue: document.getElementById("msgqueue"),
  quickstrip: document.getElementById("quickstrip"),
  focuschip: document.getElementById("focuschip"),
  attachtray: document.getElementById("attachtray"),
  fkeybar: document.getElementById("fkeybar"),
};

// Persona name only — talk/lab lives on the flip, not a third door chip.
let lastPersona = "";
let lastPosture = "chat";
let lastHouse = "";   // Mojo's persona id (chrome_state.house)

const VIEW_PREF = "xlii.face.view";
const PHONE_VIEWPORT_W = 700;
let viewHelloSent = false;

function isTauriHost() {
  try {
    return !!(window.__TAURI__ && window.__TAURI__.core);
  } catch {
    return false;
  }
}

function queryView() {
  try {
    const v = new URLSearchParams(location.search).get("view");
    if (v === "desk" || v === "phone") return v;
  } catch { /* file: or private */ }
  return "";
}

function storedView() {
  try {
    const v = sessionStorage.getItem(VIEW_PREF);
    if (v === "desk" || v === "phone") return v;
  } catch { /* private mode */ }
  return "";
}

function hintPhone() {
  let coarse = false;
  try {
    coarse = !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches);
  } catch { /* jsdom */ }
  const narrow = Math.min(screen.width || 0, window.innerWidth || 0) < PHONE_VIEWPORT_W;
  return coarse || narrow;
}

function decideView() {
  if (isTauriHost()) return "desk";
  const q = queryView();
  if (q) return q;
  const stored = storedView();
  if (stored) return stored;
  return hintPhone() ? "phone" : "desk";
}

let localView = decideView();

function pointerFact() {
  try {
    return (window.matchMedia && window.matchMedia("(pointer: coarse)").matches)
      ? "coarse" : "fine";
  } catch {
    return "";
  }
}

function rememberView(v) {
  localView = v;
  try { sessionStorage.setItem(VIEW_PREF, v); } catch { /* private mode */ }
  try {
    const url = new URL(location.href);
    url.searchParams.set("view", v);
    history.replaceState(null, "", url);
  } catch { /* file: */ }
}

function paintLocalView(v) {
  const html = document.documentElement;
  if (v === "phone") html.dataset.view = "phone";
  else delete html.dataset.view;
  const thumbView = document.getElementById("thumb-view");
  if (thumbView) {
    thumbView.textContent = v === "phone" ? "desk" : "phone";
    thumbView.title = v === "phone" ? "desktop view" : "phone view";
  }
  const swap = document.getElementById("view-swap");
  if (swap) {
    swap.textContent = v === "phone" ? "desk" : "phone";
    swap.title = v === "phone" ? "desktop view" : "phone view";
  }
}

function placeViewSwap() {
  let btn = document.getElementById("view-swap");
  const phone = localView === "phone";
  if (phone) {
    if (btn) btn.hidden = true;
    return;
  }
  if (!btn) {
    btn = document.createElement("button");
    btn.id = "view-swap";
    btn.type = "button";
    btn.addEventListener("click", toggleView);
    const status = document.getElementById("statusbar");
    if (status) status.appendChild(btn);
  }
  btn.hidden = false;
  btn.textContent = "phone";
  btn.title = "phone view";
}

function sendViewHello() {
  if (!wire) return;
  wire.send({
    type: "hello",
    view: localView,
    viewport_w: window.innerWidth || 0,
    pointer: pointerFact(),
    tauri: isTauriHost(),
  });
  viewHelloSent = true;
}

function toggleView() {
  const next = localView === "phone" ? "desk" : "phone";
  rememberView(next);
  paintLocalView(next);
  placeViewSwap();
  if (next === "phone") armPhoneChrome();
  else disarmPhoneChrome();
  sendViewHello();
}

function resolveEndpointWithView() {
  return Promise.resolve(resolveEndpoint()).then((url) => {
    const sep = String(url).includes("?") ? "&" : "?";
    let out = `${url}${sep}view=${encodeURIComponent(localView)}`;
    if (isTauriHost()) out += "&tauri=1";
    return out;
  });
}

paintLocalView(localView);

function paintPersonaChip() {
  if (!els.hudPersona) return;
  if (!lastPersona) {
    els.hudPersona.textContent = "";
    els.hudPersona.hidden = true;
    return;
  }
  els.hudPersona.hidden = false;
  els.hudPersona.textContent = lastPersona;
  els.hudPersona.title = "persona — talk vs lab";
}

// The launch curtain (2026-10-01): the splash covers the window from the
// first paint until the server says the connect sequence is done
// ("boot_done": chrome, panels, hub rows and the tape's history all drawn),
// then fades once. Lifting on the first chrome_state was a half-second blip
// before the slow parts (owner). A backstop lifts it if the sidecar never
// answers, so the face's own "connecting" state is what you see then.
let curtainUp = true;
function liftCurtain() {
  if (!curtainUp) return;
  curtainUp = false;
  const c = document.getElementById("curtain");
  if (!c) return;
  // two frames: the applied look is painted underneath before it shows
  requestAnimationFrame(() => requestAnimationFrame(() => {
    c.classList.add("lifting");
    setTimeout(() => { c.hidden = true; }, 450);
  }));
}
setTimeout(liftCurtain, 20000);
window.__xliiLiftCurtain = liftCurtain;

function applyChrome(ev) {
  els.hud.hidden = false;
  // No Home/Chat/Project door. Flip is the only switch. Folder name only
  // when a real project is bound (not scratch roam).
  if (els.hudSurface) els.hudSurface.hidden = true;
  els.hudModel.textContent = ev.model || "";
  els.hudModel.hidden = !ev.model;
  const surface = ev.surface || "code";
  const isHome =
    surface === "scratch" ||
    !ev.project ||
    String(ev.project).startsWith("scratch/");
  if (els.hudProject) {
    if (isHome) {
      els.hudProject.textContent = "";
      els.hudProject.hidden = true;
      els.hudProject.title = "no folder yet — drop files in a directory to keep them";
    } else {
      els.hudProject.hidden = false;
      els.hudProject.textContent = ev.project || "";
      els.hudProject.title = ev.workbench
        ? `folder · pack: ${ev.workbench}`
        : "folder";
    }
  }
  if (els.hudCwd) {
    const cwd = ev.cwd || "";
    els.hudCwd.textContent = cwd;
    els.hudCwd.hidden = !cwd;
    els.hudCwd.title = cwd ? "live desk — cd/ls/! and /sh share this" : "";
  }
  if (els.hudJournal) {
    const on = ev.journal === "on";
    els.hudJournal.hidden = !on;
    els.hudJournal.textContent = on ? "jrnl" : "";
    els.hudJournal.title = on ? "project journal is recording" : "";
  }
  if (els.hudTrust) {
    const trust = ev.trust === "yolo" || ev.trust === "freeball" ? ev.trust : "safe";
    els.hudTrust.hidden = false;
    els.hudTrust.dataset.trust = trust;
    els.hudTrust.textContent = trust;
    els.hudTrust.title = trust === "safe"
      ? "bash gate · safe — config pane cycles"
      : `bash gate · ${trust} — config pane cycles`;
  }
  if (els.hudTier) {
    const tier = String(ev.chat_tier || "off");
    const on = tier && tier !== "off";
    els.hudTier.hidden = !on;
    els.hudTier.textContent = on ? tier : "";
    els.hudTier.title = on ? `chat tier · ${tier}` : "";
  }
  if (els.hudBrowser) {
    const mode = ev.browser || "";
    const live = mode === "window" || mode === "hidden";
    els.hudBrowser.hidden = !live;
    els.hudBrowser.dataset.mode = mode;
    els.hudBrowser.textContent = live ? "browse" : "";
    const where = ev.browser_url || "";
    els.hudBrowser.title = !live
      ? "agent browser"
      : (mode === "hidden"
        ? `agent browser · hidden${where ? " · " + where : ""} — click to show`
        : `agent browser · window${where ? " · " + where : ""}`);
  }
  if (ev.persona != null && ev.persona !== "") lastPersona = ev.persona;
  if (ev.house != null) {
    lastHouse = String(ev.house);
    if (els.backHouse && lastHouse) els.backHouse.textContent = `← ${lastHouse}`;
    if (bar) {
      const prev = bar.house;
      bar.house = lastHouse;
      if (prev !== lastHouse && typeof bar._paintFlip === "function") {
        bar._paintFlip(bar.posture, bar.overlay);
      }
    }
  }
  if (ev.persona != null && bar && typeof bar.setSeat === "function") bar.setSeat(ev.persona);
  if (ev.posture === "chat" || ev.posture === "code") lastPosture = ev.posture;
  paintPersonaChip();
  const meter = ev.meter || "";
  const sess = ev.session || "";
  if (els.hudMeter) {
    els.hudMeter.textContent = meter;
    els.hudMeter.hidden = !meter;
    els.hudMeter.title = meter ? "context window" : "";
  }
  if (els.hudSession) {
    els.hudSession.textContent = sess;
    els.hudSession.hidden = !sess;
    els.hudSession.title = sess ? "this session" : "";
  }
  applyPaneChrome({
    side: ev.pane_side,
    widthPct: ev.pane_width_pct,
    splitPct: ev.face_split_pct,
  });
  if (ev.hub_side != null) applyHubSide(ev.hub_side);
  if (els.hudUsage) els.hudUsage.hidden = !meter && !sess;
  if (ev.face_skin && typeof window.__xliiApplyFaceSkin === "function") {
    window.__xliiApplyFaceSkin(ev.face_skin);
  }
  if (ev.face_fkeys != null && typeof window.__xliiSetFkeysVisible === "function") {
    window.__xliiSetFkeysVisible(!!ev.face_fkeys, false);
  }
  if (ev.face_bold != null && typeof window.__xliiSetBoldType === "function") {
    window.__xliiSetBoldType(!!ev.face_bold, false);
  }
  // item 3: the config copy wins after a restart. Apply only on a CHANGE —
  // chrome_state arrives often, and turning autosnap on jumps to the latest
  // line, so re-applying every refresh would yank the reader's scroll.
  if (ev.face_autosnap != null && typeof window.__xliiAutosnap === "function"
      && !!ev.face_autosnap !== !!window.__xliiAutosnap()) {
    window.__xliiSetAutosnap(!!ev.face_autosnap, false);
  }
  if (ev.face_background != null && !!ev.face_background !== backgroundVisible()) {
    setBackgroundVisible(!!ev.face_background, false);
  }
  if (ev.face_backdrop) {
    applyBackdrop(ev.face_backdrop);
    backdropPageFollow(ev.face_backdrop.seat);      // seat-look L3: the open drop page follows chrome
  }
  // The desk hub's open state + width, from config (survives a restart).
  if (ev.face_hub_strip != null && window.__xliiDeck && typeof window.__xliiDeck.setHubOptions === "function") {
    window.__xliiDeck.setHubOptions({ strip: !!ev.face_hub_strip, closeOnSelect: !!ev.face_hub_close_on_select });
  }
  // seat-look L2: a seat's own image is the face to its reply — the strip, the
  // roster rows and the tape chip read it from here; the stroke mark, then the
  // initial, stand in when a seat has none.
  if (ev.seat_looks && typeof ev.seat_looks === "object") window.__xliiSeatLooks = ev.seat_looks;
  if (window.__xliiDeck && typeof window.__xliiDeck.setAgentStrip === "function") {
    window.__xliiDeck.setAgentStrip({
      on: ev.face_agent_strip != null ? !!ev.face_agent_strip : undefined,
      seats: Array.isArray(ev.seats) ? ev.seats : undefined,
      persona: ev.persona != null ? String(ev.persona) : undefined,
      house: ev.house != null ? String(ev.house) : undefined,
      looks: (ev.seat_looks && typeof ev.seat_looks === "object") ? ev.seat_looks : undefined,
    });
  }
  if (ev.face_hub_open != null && window.__xliiDeck && typeof window.__xliiDeck.applyHubPrefs === "function") {
    window.__xliiDeck.applyHubPrefs(!!ev.face_hub_open, Number(ev.face_hub_width) || 0);
  }
  if (ev.report_mark != null && report) report.setMark(!!ev.report_mark);
  if (ev.report_keys != null && report) report.setKeysOn(!!ev.report_keys);
  paintStatusRail(ev);
  if (Array.isArray(ev.seats) && bar && typeof bar.setSeats === "function") bar.setSeats(ev.seats);   // @seat popup
  window.__xliiBinds = Array.isArray(ev && ev.binds) ? ev.binds : [];
  paintFkeyBar();
  if (deck && typeof deck.applySlots === "function") {
    deck.applySlots({
      a: ev.slot_a,
      b: ev.slot_b,
      focus: ev.slot_focus,
      catalog: ev.slot_catalog,
      likely: ev.quick_launch,
      cwd: ev.cwd,
    });
  }
  if (menu && typeof menu.setChrome === "function") menu.setChrome(ev);
  applyViewPosture(ev);
  applyGlass(ev);
  backdropPageOnGlass(document.documentElement.dataset.glass || "");
  previewOnGlass(document.documentElement.dataset.glass || "");
  qrOnGlass(document.documentElement.dataset.glass || "");
  glyphsOnGlass(document.documentElement.dataset.glass || "");
  streamOnGlass(document.documentElement.dataset.glass || "");
}

let phoneDualBooted = false;
let phoneChromeArmed = false;
let _phoneOnKb = null;   // the focus/keyboard handler, for removeEventListener
let _phoneRO = null;     // the phone-bars ResizeObserver, for disconnect
function phoneVisualViewport() {
  try {
    if (window !== window.top && window.parent && window.parent.visualViewport) {
      return window.parent.visualViewport;
    }
  } catch {
    /* cross-origin frame — use our own */
  }
  return window.visualViewport;
}
function measurePhoneBottomChrome() {
  const thumb = document.getElementById("thumbbar");
  const bar = document.getElementById("inputbar");
  const status = document.getElementById("statusbar");
  let h = 0;
  for (const el of [thumb, bar, status]) {
    if (!el || el.hidden) continue;
    const r = el.getBoundingClientRect();
    if (r.height > 0) h += r.height;
  }
  return Math.max(0, Math.round(h));
}
function fitPhoneViewport() {
  const vv = phoneVisualViewport();
  const inFrame = window !== window.top;
  const root = document.documentElement;
  const composing = root.dataset.compose === "1";
  const h = vv ? vv.height : window.innerHeight;
  const t = inFrame ? 0 : (composing && vv ? Math.max(0, vv.offsetTop) : 0);
  root.style.setProperty("--vvh", `${Math.round(h)}px`);
  root.style.setProperty("--vvt", `${Math.round(t)}px`);
  if (root.dataset.view === "phone") {
    root.style.setProperty("--phone-bottom-chrome", `${measurePhoneBottomChrome()}px`);
  }
}
function setPhoneCompose(on) {
  const root = document.documentElement;
  if (on) root.dataset.compose = "1";
  else delete root.dataset.compose;
  fitPhoneViewport();
  if (window.__xliiBar && typeof window.__xliiBar._autosize === "function") {
    window.__xliiBar._autosize();
  }
}
function requestPhoneFullscreen() {
  const el = document.documentElement;
  if (document.fullscreenElement || document.webkitFullscreenElement) return;
  const req = el.requestFullscreen || el.webkitRequestFullscreen;
  if (!req) return;
  try {
    const p = req.call(el, { navigationUI: "hide" });
    if (p && p.catch) p.catch(() => {});
  } catch {
    /* gesture required — next pointerdown retries */
  }
}
// Chrome treats requestFullscreen as needing a user activation. focus is not
// one; pointerdown is. Skip the menu chrome so a tap on File/Edit still opens
// the dropdown instead of racing a fullscreen relayout. #inputbar is skipped
// because focus/mic already request fullscreen from a real gesture there.
const PHONE_FS_SKIP = "#menubar, .menu-drop, .menu-title, .menu-item, #inputbar";
function phoneFullscreenFromGesture(e) {
  const t = e && e.target;
  if (t && typeof t.closest === "function" && t.closest(PHONE_FS_SKIP)) return;
  requestPhoneFullscreen();
}
function armPhoneChrome() {
  fitPhoneViewport();
  if (phoneChromeArmed) return;
  phoneChromeArmed = true;
  // Public / phone Face: first Android Back stays on /face/ while the
  // sitting is live. Second Back (or menu Exit) is the escape. Does not
  // call requestFullscreen — #472 owns that gesture.
  installFaceHistoryGuard({
    isSittingLive: () => exitPhase === "open",
  });
  const vv = phoneVisualViewport();
  if (vv) {
    vv.addEventListener("resize", fitPhoneViewport);
    vv.addEventListener("scroll", fitPhoneViewport);
  }
  window.addEventListener("resize", fitPhoneViewport);
  // Bubble phase only — do not capture every tap (that stole menu titles).
  document.addEventListener("pointerdown", phoneFullscreenFromGesture);
  const input = document.getElementById("input");
  const bar = document.getElementById("inputbar");
  _phoneOnKb = () => {
    requestPhoneFullscreen();
    setPhoneCompose(true);
    [50, 250, 450].forEach((ms) => setTimeout(fitPhoneViewport, ms));
  };
  if (input) input.addEventListener("focus", _phoneOnKb);
  if (bar) bar.addEventListener("focusin", _phoneOnKb);
  if (input) {
    input.addEventListener("blur", () => {
      setTimeout(() => {
        const a = document.activeElement;
        if (a && bar && bar.contains(a)) return;
        setPhoneCompose(false);
      }, 80);
    });
  }
  if (window.ResizeObserver) {
    _phoneRO = new ResizeObserver(() => fitPhoneViewport());
    for (const id of ["thumbbar", "inputbar", "statusbar"]) {
      const el = document.getElementById(id);
      if (el) _phoneRO.observe(el);
    }
  }
  installPhoneVoice();
}

// Toggling back to desk must UNDO the phone gesture handlers — otherwise the
// fullscreen-on-pointerdown listener outlives phone view and every desk click
// forces fullscreen (the 2026-09-22 "stuck fullscreen after toggle" bug).
function disarmPhoneChrome() {
  if (!phoneChromeArmed) return;
  phoneChromeArmed = false;
  document.removeEventListener("pointerdown", phoneFullscreenFromGesture);
  window.removeEventListener("resize", fitPhoneViewport);
  const vv = phoneVisualViewport();
  if (vv) {
    vv.removeEventListener("resize", fitPhoneViewport);
    vv.removeEventListener("scroll", fitPhoneViewport);
  }
  const input = document.getElementById("input");
  const bar = document.getElementById("inputbar");
  if (input && _phoneOnKb) input.removeEventListener("focus", _phoneOnKb);
  if (bar && _phoneOnKb) bar.removeEventListener("focusin", _phoneOnKb);
  if (_phoneRO) {
    try { _phoneRO.disconnect(); } catch { /* observer already gone */ }
    _phoneRO = null;
  }
}
function installPhoneVoice() {
  const btn = document.getElementById("voice");
  const input = document.getElementById("input");
  if (!btn || !input) return;
  btn.hidden = false;
  const SpeechCtor = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let listening = false;
  let micWarmed = false;
  let warmPending = null;
  const stop = () => {
    listening = false;
    btn.dataset.listen = "0";
    btn.textContent = "mic";
    try { if (rec) rec.stop(); } catch { /* already stopped */ }
  };
  const note = (msg, level) => {
    if (window.__xliiBar && typeof window.__xliiBar._localMeta === "function") {
      window.__xliiBar._localMeta(msg, level || "warn");
    }
  };
  const noteMicBlocked = () => {
    note("mic blocked — allow microphone in browser settings, then tap mic again", "warn");
  };
  const noteVoiceError = (err) => {
    const e = String(err || "").toLowerCase();
    if (e === "not-allowed" || e === "service-not-allowed") {
      noteMicBlocked();
      return;
    }
    if (e === "aborted" || e === "no-speech") return;
    note(`voice: ${err}`, "warn");
  };
  const ensureRec = () => {
    if (!SpeechCtor) return null;
    if (!rec) {
      rec = new SpeechCtor();
      rec.lang = navigator.language || "en-US";
      rec.interimResults = true;
      rec.continuous = false;
      rec.onresult = (ev) => {
        let said = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          if (ev.results[i].isFinal) said += ev.results[i][0].transcript;
        }
        said = said.trim();
        if (!said) return;
        const cur = input.value;
        input.value = cur && !/\s$/.test(cur) ? `${cur} ${said}` : `${cur}${said}`;
        input.focus();
        if (window.__xliiBar) window.__xliiBar._autosize();
      };
      rec.onerror = (ev) => {
        listening = false;
        btn.dataset.listen = "0";
        btn.textContent = "mic";
        noteVoiceError((ev && ev.error) || "failed");
      };
      rec.onend = () => {
        listening = false;
        btn.dataset.listen = "0";
        btn.textContent = "mic";
      };
    }
    return rec;
  };
  const warmMicOnce = () => {
    if (micWarmed) return Promise.resolve();
    if (warmPending) return warmPending;
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function") {
      micWarmed = true;
      return Promise.resolve();
    }
    warmPending = navigator.mediaDevices.getUserMedia({ audio: true })
      .then((stream) => {
        stream.getTracks().forEach((track) => track.stop());
        micWarmed = true;
      })
      .catch((e) => {
        const name = String((e && e.name) || "");
        if (name === "NotAllowedError" || name === "PermissionDeniedError") noteMicBlocked();
        micWarmed = true;
      })
      .finally(() => { warmPending = null; });
    return warmPending;
  };
  const startListening = async () => {
    if (!window.isSecureContext) {
      note("voice needs https — open this glass over https (or tailscale serve)", "warn");
      return;
    }
    if (!SpeechCtor) {
      note("this browser has no speech recognition — type instead", "warn");
      return;
    }
    const r = ensureRec();
    if (!r) return;
    try {
      await warmMicOnce();
      r.start();
      listening = true;
      btn.dataset.listen = "1";
      btn.textContent = "stop";
    } catch (e) {
      listening = false;
      btn.dataset.listen = "0";
      btn.textContent = "mic";
      const name = String((e && e.name) || "");
      const msg = String((e && e.message) || e || "");
      if (name === "InvalidStateError") {
        try { r.stop(); } catch { /* mid-flight */ }
        try {
          await warmMicOnce();
          r.start();
          listening = true;
          btn.dataset.listen = "1";
          btn.textContent = "stop";
          return;
        } catch (e2) {
          const msg2 = String((e2 && e2.message) || e2 || "");
          if (/not-allowed|permission/i.test(msg2)) noteMicBlocked();
          else note(`voice could not start — ${msg2 || "tap mic again"}`, "warn");
          return;
        }
      }
      if (/not-allowed|permission/i.test(name) || /not-allowed|permission/i.test(msg)) {
        noteMicBlocked();
      } else {
        note(`voice could not start — ${msg || "tap mic again"}`, "warn");
      }
    }
  };
  btn.addEventListener("mousedown", (e) => e.preventDefault());
  btn.addEventListener("click", () => {
    requestPhoneFullscreen();
    if (listening) { stop(); return; }
    startListening();
  });
}
function applyViewPosture(ev) {
  // Dress is the client's fact. The server echoes view_posture after hello;
  // we paint from localView and only use the event for glass lock chrome.
  paintLocalView(localView);
  placeViewSwap();
  if (localView === "phone") {
    const barEl = document.getElementById("thumbbar");
    if (barEl) barEl.hidden = false;
    const lockEl = document.getElementById("thumb-lock");
    if (lockEl) {
      const tailnetGlass = !!(ev && ev.tailnet_glass);
      lockEl.hidden = !tailnetGlass;
      lockEl.disabled = !tailnetGlass;
    }
    armPhoneChrome();
    if (!phoneDualBooted) {
      phoneDualBooted = true;
      if (!(ev && ev.slot_b) && wire) {
        wire.send({ type: "open_pane", pane: "bookmarks" });
      }
    }
  } else {
    phoneDualBooted = false;
    const barEl = document.getElementById("thumbbar");
    if (barEl) barEl.hidden = true;
  }
}

function installThumbBar() {
  const mark = document.getElementById("thumb-mark");
  const panes = document.getElementById("thumb-panes");
  const lock = document.getElementById("thumb-lock");
  if (mark) {
    mark.addEventListener("click", () => wire.send({ type: "mark_last" }));
  }
  if (panes) {
    panes.addEventListener("click", () => {
      const b = deck && deck.slots && deck.slots.b;
      if (b && b !== "stream" && b !== "") {
        wire.send({ type: "set_slot", slot: "b", view: "" });
        return;
      }
      wire.send({ type: "open_pane", pane: "bookmarks" });
    });
  }
  if (lock) {
    lock.addEventListener("click", () => wire.send({ type: "remote_lock" }));
  }
  const viewBtn = document.getElementById("thumb-view");
  if (viewBtn) {
    viewBtn.addEventListener("click", toggleView);
  }
}

window.__xliiBinds = window.__xliiBinds || [];
const FKEY_PREF = "xlii.face.fkeys";

function fkeysVisible() {
  try {
    const v = localStorage.getItem(FKEY_PREF);
    if (v === "0") return false;
    if (v === "1") return true;
  } catch { /* private mode */ }
  return true;
}

function setFkeysVisible(on, persist) {
  try { localStorage.setItem(FKEY_PREF, on ? "1" : "0"); } catch { /* ignore */ }
  paintFkeyBar();
  if (persist !== false && window.__xliiWire && typeof window.__xliiWire.send === "function") {
    window.__xliiWire.send({ type: "set_face_fkeys", visible: !!on });
  }
}

// The top menu is a show-while-used menu (owner, 2026-09-30). At rest the
// bar carries the tape's chip row where the titles were (folder · model ·
// mode · jrnl · safe · tier); ≡ shows the titles for at least MENU_PEEK_MS,
// and for as long as you are in them (a menu open, the pointer on the bar,
// or a touch in the last MENU_IDLE_MS), then the chips come back. The trail
// (live/dark switch, agents, xmpp, version, window buttons) never hides.
// The face no longer reads `face_menubar` (the TUI still does).
const MENU_PEEK_MS = 10000;
const MENU_IDLE_MS = 2500;
let menuPeeking = false;
let menuPeekAt = 0;
let menuTouchAt = 0;
let menuPeekTimer = null;

function menubarVisible() {
  return menuPeeking;
}

function applyMenubar() {
  const bar = document.getElementById("menubar");
  if (!bar) return;
  bar.hidden = false;
  bar.dataset.menu = menuPeeking ? "peek" : "collapsed";
  if (!menuPeeking) {
    // `menu` is a module-level `let` assigned later at boot; reading it before
    // then throws (temporal dead zone), so an early apply just skips the close.
    try { if (menu && typeof menu._close === "function") menu._close(); } catch { /* not built yet */ }
  }
}

function menuNavigating() {
  const bar = document.getElementById("menubar");
  let open = false;
  try { open = !!(menu && menu._open); } catch { /* not built yet */ }
  return open || !!(bar && bar.matches(":hover"));
}

function menuPeekCheck() {
  clearTimeout(menuPeekTimer);
  menuPeekTimer = null;
  if (!menuPeeking) return;
  const now = Date.now();
  if (now - menuPeekAt < MENU_PEEK_MS || now - menuTouchAt < MENU_IDLE_MS || menuNavigating()) {
    menuPeekTimer = setTimeout(menuPeekCheck, 500);
    return;
  }
  setMenuPeek(false);
}

function setMenuPeek(on) {
  menuPeeking = !!on;
  if (menuPeeking) {
    menuPeekAt = Date.now();
    menuTouchAt = menuPeekAt;
    clearTimeout(menuPeekTimer);
    menuPeekTimer = setTimeout(menuPeekCheck, 500);
  } else {
    clearTimeout(menuPeekTimer);
    menuPeekTimer = null;
  }
  applyMenubar();
}

// Old callers (the hub's ≡) asked to show/hide the bar: that is a peek now.
function setMenubarVisible(on) {
  setMenuPeek(!!on);
}

(() => {
  const bar = document.getElementById("menubar");
  if (!bar) return;
  const touch = () => { menuTouchAt = Date.now(); };
  bar.addEventListener("pointermove", touch);
  bar.addEventListener("pointerdown", touch);
  bar.addEventListener("keydown", touch);
})();

const BOLD_PREF = "xlii.face.bold";
const BG_PREF = "xlii.face.background";

function backgroundVisible() {
  try {
    const v = localStorage.getItem(BG_PREF);
    if (v === "0") return false;
    if (v === "1") return true;
  } catch { /* private mode */ }
  return true;
}

function applyStreamBackground() {
  if (window.__xliiDeck && typeof window.__xliiDeck._syncRoot === "function") {
    window.__xliiDeck._syncRoot();
  }
}

// The tape background (backdrops.py): "skin" leaves the theme's stamps and
// texture alone; "custom" paints the owner's pairing — one image for talk,
// one for lab — over any skin; "off" (data-bg="0") strips stamp and texture.
function applyBackdrop(b) {
  const root = document.documentElement;
  const mode = (b && b.mode) || "skin";
  root.dataset.backdrop = mode;
  if (mode !== "custom") return;
  const q = (u) => `url("${String(u || "").replace(/["\\]/g, "")}")`;
  root.style.setProperty("--backdrop-talk", q(b.talk));
  root.style.setProperty("--backdrop-lab", q(b.lab || b.talk));
  root.style.setProperty("--backdrop-opacity", String(Number(b.opacity) || 0.12));
  root.dataset.backdropFit = ["stamp", "cover", "tile"].includes(b.fit) ? b.fit : "stamp";
  root.dataset.backdropTexture = b.texture === "keep" ? "keep" : "drop";
}

function setBackgroundVisible(on, persist) {
  try { localStorage.setItem(BG_PREF, on ? "1" : "0"); } catch { /* ignore */ }
  document.documentElement.dataset.bg = on ? "1" : "0";
  applyStreamBackground();
  // item 3: mirror to config — the desktop face's origin (and localStorage)
  // is new on every launch, so the browser alone forgets this on restart.
  if (persist !== false && window.__xliiWire && typeof window.__xliiWire.send === "function") {
    window.__xliiWire.send({ type: "set_face_background", on: !!on });
  }
}

function boldTypeOn() {
  try {
    const v = localStorage.getItem(BOLD_PREF);
    if (v === "1") return true;
    if (v === "0") return false;
  } catch { /* private mode */ }
  return false;
}

function applyBoldType() {
  document.documentElement.setAttribute("data-bold", boldTypeOn() ? "1" : "0");
}

function setBoldType(on, persist) {
  try { localStorage.setItem(BOLD_PREF, on ? "1" : "0"); } catch { /* ignore */ }
  applyBoldType();
  if (persist !== false && window.__xliiWire && typeof window.__xliiWire.send === "function") {
    window.__xliiWire.send({ type: "set_face_bold", on: !!on });
  }
}

applyBoldType();

// V2b commander verbs — same row as the TUI. Binds overlay labels / add F11–F12.
const COMMANDER_FKEYS = [
  { key: "F1", label: "help" },
  { key: "F2", label: "Home Hub" },
  { key: "F3", label: "view" },
  { key: "F4", label: "edit" },
  { key: "F5", label: "copy" },
  { key: "F6", label: "detach" },
  { key: "F7", label: "add" },
  { key: "F8", label: "rem" },
  { key: "F9", label: "jobs" },
  { key: "F10", label: "tasks" },
];

function fkeyRows() {
  const binds = Array.isArray(window.__xliiBinds) ? window.__xliiBinds : [];
  const byKey = {};
  for (const b of binds) {
    const fk = String(b.fkey || "").toLowerCase();
    if (fk) byKey[fk] = String(b.label || b.task || fk);
  }
  const rows = COMMANDER_FKEYS.map((row) => {
    const overlay = byKey[row.key.toLowerCase()];
    return overlay ? { key: row.key, label: overlay } : row;
  });
  for (const b of binds) {
    const fk = String(b.fkey || "").toLowerCase();
    const n = Number(fk.slice(1));
    if (n >= 11 && n <= 12) {
      rows.push({ key: fk.toUpperCase(), label: String(b.label || b.task || fk) });
    }
  }
  return rows;
}

function paintFkeyBar() {
  const bar = els.fkeybar;
  if (!bar) return;
  bar.textContent = "";
  if (!fkeysVisible()) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  fkeyRows().forEach((row, i) => {
    if (i) {
      const sep = document.createElement("span");
      sep.className = "fkey-sep";
      sep.textContent = "│";
      bar.appendChild(sep);
    }
    const b = document.createElement("button");
    b.type = "button";
    b.className = "fkey";
    b.dataset.key = row.key.toLowerCase();
    const kbd = document.createElement("kbd");
    kbd.textContent = row.key;
    b.appendChild(kbd);
    b.appendChild(document.createTextNode(` ${row.label}`));
    b.title = row.label;
    b.addEventListener("click", () => handleFkey(row.key.toLowerCase()));
    bar.appendChild(b);
  });
}

// Live job pills (a seat working in the background): the server sends the
// elapsed seconds + the tool it last started; the clock ticks here between
// repaints so "working" never looks frozen during a long think.
function _jobClock(sec) {
  const s = Math.max(0, Math.floor(sec));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}
function _liveJobLabel(b) {
  const base = Number(b.dataset.elapsed) || 0;
  const since = (Date.now() - (Number(b.dataset.at) || Date.now())) / 1000;
  return `${b.dataset.glyph} ${b.dataset.name} · ${_jobClock(base + since)} · `
    + `${b.dataset.activity || "thinking"} (${b.dataset.tools || 0})`;
}
setInterval(() => {
  document.querySelectorAll("button.job-live[data-live]").forEach((b) => {
    b.textContent = _liveJobLabel(b);
  });
}, 1000);

function paintStatusRail(ev) {
  const strip = els.quickstrip;
  if (!strip) return;
  strip.textContent = "";
  strip.setAttribute("aria-label", "session flags");
  const pills = Array.isArray(ev && ev.jobs) ? ev.jobs : [];
  const unseen = Number(ev && ev.jobs_unseen) || 0;
  const active = Number(ev && ev.jobs_active) || 0;
  // One pill per job (running + finished-unseen). Journal was the only
  // thing that lingered as a count chip; task jobs vanished when they
  // finished. Click opens the jobs board and marks that pill seen.
  if (!pills.length && unseen <= 0 && active <= 0) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  for (const it of pills) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ql-btn flag" + (it.unseen ? " job-done" : " job-live");
    b.textContent = it.label || it.id || "job";
    if (!it.unseen && it.live) {
      b.dataset.live = "1";
      b.dataset.elapsed = String(it.elapsed || 0);
      b.dataset.at = String(Date.now());
      b.dataset.glyph = it.glyph || "⠹";
      b.dataset.name = it.name || it.kind || "job";
      b.dataset.activity = it.activity || "";
      b.dataset.tools = String(it.tools || 0);
      b.textContent = _liveJobLabel(b);
    }
    b.title = it.unseen ? "open · mark seen" : "open jobs";
    b.addEventListener("click", () => {
      wire.send({ type: "jobs_open", id: String(it.id || "") });
    });
    strip.appendChild(b);
  }
  if (unseen > 0 || pills.some((p) => p.unseen)) {
    const clr = document.createElement("button");
    clr.type = "button";
    clr.className = "ql-btn flag job-clear";
    clr.textContent = "clear done";
    clr.title = "drop finished jobs and pills";
    clr.addEventListener("click", () => wire.send({ type: "jobs_clear" }));
    strip.appendChild(clr);
  }
}

function runBindLine(line) {
  const raw = String(line || "");
  if (!raw.trim()) return false;
  if (raw.endsWith(" ")) {
    if (bar && typeof bar.seed === "function") bar.seed(raw);
    return true;
  }
  if (bar && bar.posture !== "code") {
    wire.send({ type: "set_posture", posture: "code" });
  }
  wire.send({ type: "input", text: raw.trim() });
  return true;
}

function handleFkey(key) {
  const k = String(key || "").toLowerCase();
  const binds = Array.isArray(window.__xliiBinds) ? window.__xliiBinds : [];
  const hit = binds.find((b) => String(b.fkey || "").toLowerCase() === k);
  if (hit && runBindLine(hit.line || `/tasks run ${hit.task} `)) return;
  if (k === "f1") {
    runQuickAction("cmd:help");
    return;
  }
  if (k === "f2") {
    // panel-hub H2: F2 is the hub — the sidebar (desk) / drawer (phone).
    if (deck && typeof deck.toggleHub === "function") deck.toggleHub();
    else runQuickAction("pane:home");
    return;
  }
  if (k === "f3") {
    if (deck && deck.openPane) {
      wire.send({ type: "pane_action", pane: deck.openPane, op: "action", name: "view" });
    }
    return;
  }
  if (k === "f4") {
    seedEdit();
    return;
  }
  if (k === "f5") {
    const sel = transcript.getSelection && transcript.getSelection();
    const text = (sel && (sel.text || sel.address)) || "";
    if (text && navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(String(text)).catch(() => {});
    }
    return;
  }
  if (k === "f6") {
    clearFocus();
    return;
  }
  if (k === "f9") {
    runQuickAction("pane:jobs");
    return;
  }
  if (k === "f10") {
    runQuickAction("pane:tasks");
  }
}

function editArg(address) {
  const raw = String(address || "");
  const i = raw.indexOf("://");
  if (i < 0) return "";
  const scheme = raw.slice(0, i);
  const target = raw.slice(i + 3);
  if (scheme === "file") return `--file ${target}`;
  if (scheme === "docs") return `--doc ${target.split("/")[0]}`;
  if (scheme === "persona") return `--id ${target.split("/")[0]}`;
  if (scheme === "skills" && target) return "";
  return "";
}

function seedEdit() {
  const feed = transcript.getSelection && transcript.getSelection();
  const addr = (feed && feed.address) || (deck && deck.lastAddress) || "";
  const arg = editArg(addr);
  if (bar && typeof bar.seed === "function") {
    bar.seed(arg ? `/edit ${arg}` : "/edit ");
  }
}

function focusAddress(address) {
  if (!address) return;
  wire.send({ type: "focus", address });
}

function clearFocus() {
  wire.send({ type: "focus", clear: true });
}

function paintFocusChip(items) {
  const chip = els.focuschip;
  if (!chip) return;
  chip.textContent = "";
  const list = Array.isArray(items) ? items : [];
  transcript.markFocused(list.map((i) => i.address));
  if (!list.length) {
    chip.hidden = true;
    return;
  }
  chip.hidden = false;
  for (const it of list) {
    const pill = document.createElement("span");
    pill.className = "focus-pill";
    const addr = String(it.address || "");
    const label = addr.startsWith("canvas://") ? "canvas" : "focus";
    pill.textContent = `${label}: ${it.title || it.address || "item"}`;
    const x = document.createElement("button");
    x.type = "button";
    x.textContent = "✕";
    x.title = "clear focus";
    x.addEventListener("click", () => clearFocus());
    pill.appendChild(x);
    chip.appendChild(pill);
  }
}

// The attachment tray (owner, 2026-09-30: "a very clear visual clue when a
// file is attached"): one chip per file the next turn carries — a thumbnail
// for an image, the name, "next ask" (staged in talk) or "attached" (on the
// list), and ✕ to take it off.
const CLIP_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.6-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9"/></svg>';

function paintAttachTray(items) {
  const tray = els.attachtray;
  if (!tray) return;
  tray.textContent = "";
  const list = Array.isArray(items) ? items : [];
  tray.hidden = !list.length;
  for (const it of list) {
    const chip = document.createElement("span");
    chip.className = "attach-chip";
    chip.dataset.kind = it.kind || "file";
    chip.dataset.staged = it.staged ? "1" : "0";
    chip.title = it.path || it.name || "";
    if (it.thumb) {
      const img = document.createElement("img");
      img.className = "attach-thumb";
      img.src = it.thumb;
      img.alt = "";
      chip.appendChild(img);
    } else {
      const glyph = document.createElement("span");
      glyph.className = "attach-glyph";
      glyph.innerHTML = CLIP_SVG;
      chip.appendChild(glyph);
    }
    const name = document.createElement("span");
    name.className = "attach-name";
    name.textContent = it.name || "file";
    chip.appendChild(name);
    const state = document.createElement("span");
    state.className = "attach-state";
    state.textContent = it.staged ? "next ask" : (it.once ? "attached · once" : "attached");
    chip.appendChild(state);
    const x = document.createElement("button");
    x.type = "button";
    x.textContent = "✕";
    x.title = "take it off";
    x.setAttribute("aria-label", `detach ${it.name || "file"}`);
    x.addEventListener("click", () => wire.send({ type: "unattach", path: it.path }));
    chip.appendChild(x);
    tray.appendChild(chip);
  }
}

function runQuickAction(action) {
  if (!action) return;
  if (action.startsWith("pane:")) {
    deck.togglePane(action.slice(5));
    return;
  }
  if (action.startsWith("seed:")) {
    bar.seed(action.slice(5));
    return;
  }
  if (action === "attach:files") {
    els.filepick.click();
    return;
  }
  if (action === "browser:open") {
    // Research pack tool door — agent Chromium (CDP) via face server, not a mode.
    wire.send({ type: "open_browser" });
    return;
  }
  if (action === "research:kg" || action === "research:canvas") {
    // KG / canvas doors — open interim panes + teach (three-faces R1).
    wire.send({ type: "research_tool", tool: action.slice("research:".length) });
    return;
  }
  if (action === "menu:plugins" || action === "pane:plugins") {
    // Plugins live under Tools (plugins://), not a top-level menubar dropdown.
    if (menu && typeof menu.openPlugins === "function") {
      menu.openPlugins();
    } else {
      deck.togglePane("plugins");
    }
    return;
  }
  if (action === "cmd:help") {
    if (bar && bar.posture === "code") {
      bar.seed("/help");
    } else if (deck) {
      deck.togglePane("menu");
    }
  }
}

let bar; // assigned below; the wire handlers close over it
let deck; // the pane strip (B1)
let menu; // MenuBar — plugins catalog
let lastDetail = "";
/** open → exiting (sent /exit) → ended (session_end received). */
let exitPhase = "open";


/** Close the Tauri host after a clean session_end (typed /exit · menu Exit). */
function closeHostWindow() {
  try {
    const t = window.__TAURI__;
    const winApi = t && t.window;
    const core = t && t.core;
    const doClose = () => {
      if (winApi && typeof winApi.getCurrentWindow === "function") {
        winApi.getCurrentWindow().close();
        return true;
      }
      return false;
    };
    // Arm Rust `closing` first — otherwise CloseRequested re-enters
    // __xliiRequestExit and the window sticks on the bye line.
    if (core && typeof core.invoke === "function") {
      Promise.resolve(core.invoke("prepare_close"))
        .catch(() => {})
        .then(() => { doClose(); });
      return true;
    }
    return doClose();
  } catch { /* browser / no host */ }
  return false;
}

/** Ask the server to perform the same graceful exit as the menu's Exit item. */
function requestGracefulExit() {
  if (exitPhase === "ended") return closeHostWindow();
  if (exitPhase === "exiting") return true;
  exitPhase = "exiting";
  try {
    if (wire && wire.send({ type: "input", text: "/exit" })) return true;
  } catch { /* fall through to direct close below */ }
  return closeHostWindow();
}

// The Edit action on a proposal row loads the proposed line into the input
// (the old seeded-input behavior, now the secondary door).
window.__xliiPrefill = (text) => {
  els.input.value = String(text || "");
  els.input.focus();
};

// buglog B1: the report mark's ring hears every frame (installed below).
let report = null;
let transportBar = null;
let adminBadge = null;   // the admin badge: desk admin's lock (2026-10-28)
let lanesStrip = null;
// /xlii-debug (2026-10-25): the DEBUG chip on the status bar, and the menu's state
window.__xliiDebugMode = () => document.documentElement.dataset.xliiDebug === "1";
function applyDebugChip(ev) {
  const on = !!(ev && ev.xlii_debug);
  document.documentElement.dataset.xliiDebug = on ? "1" : "0";
  const chip = document.getElementById("debug-chip");
  if (chip) chip.hidden = !on;
}
document.getElementById("debug-chip")?.addEventListener("click", () => {
  if (window.__xliiWire && typeof window.__xliiWire.send === "function") {
    window.__xliiWire.send({ type: "input", text: "/xlii-debug off" });
  }
});

const wire = new Wire(resolveEndpointWithView, {
  onEvent(ev) {
    if (report) report.onFrame(ev);
    switch (ev.type) {
      case "hello":
        if (menu && ev.version) menu.setVersion(ev.version);
        applyViewPosture(ev);
        break;
      case "mode_state":
        bar.applyModeState(ev);
        // Flip button updates here — keep persona pill prefix in lockstep.
        if (ev.posture === "chat" || ev.posture === "code") {
          lastPosture = ev.posture;
          paintPersonaChip();
        }
        break;
      case "chrome_state":
        applyChrome(ev);
        applyDebugChip(ev);
        break;
      case "backdrop_page":
        applyBackdropPage(ev);
        break;
      case "qr_gallery":
        applyQr(ev);
        break;
      case "glyphs":
        applyGlyphs(ev);
        break;
      case "stream_lines":
        applyStreamLines(ev);
        break;
      case "stream_view":
        applyStreamView(ev);
        break;
      case "preview":
        applyPreview(ev);
        break;
      case "report_sheet":
        break;   // the report mark's own answer — report.onFrame opens the sheet
      case "boot_done":
        liftCurtain();
        break;
      case "door": {
        // Mojo-keeper K6: pane:* opens here; land:* is server-owned (queued
        // while _agent_running, flushed after the turn — do not echo
        // join_project/go_home or Face hits the busy gate mid-oneshot).
        const action = String(ev.action || "");
        if (action.startsWith("pane:")) {
          const pane = action.slice(5).trim();
          // door: the page's echo, not the owner's hands (desk admin's idle window)
          if (pane) wire.send({ type: "open_pane", pane, door: true });
        }
        break;
      }
      case "stream_sync":
        transcript.sync(ev.turns || []);
        break;
      case "seat_switch":
        // The owner switched seats while a seat works: drop the other seat's
        // stream; busy_state follows with the busy of the seat now on screen.
        if (bar && typeof bar.setSeat === "function") bar.setSeat(ev.seat);
        transcript.handle(ev);
        break;
      case "clear_transcript":
        transcript.clear();
        break;
      case "stream_peek":
        if (peekTranscript) peekTranscript.sync(ev.turns || []);
        if (deck && typeof deck._syncRoot === "function") deck._syncRoot();
        break;
      case "confirm_request":
        bar.showConfirm(ev);
        break;
      case "confirm_closed":
        // Answered, stopped or timed out server-side: the next open gate shows.
        bar.closeConfirm(ev.id);
        break;
      case "prompt_request":
        bar.showPrompt(ev);
        break;
      case "session_end":
        // Server finished save/sync — drop the native window. Browser face
        // just shows the bye line and sits (no host to close).
        exitPhase = "ended";
        if (ev.message) {
          transcript.handle({
            type: "meta_message",
            text: String(ev.message),
            level: "info",
          });
        }
        bar.setBusy(false);
        bar.agentBusy = false;
        bar._paintBusy();
        bar.setConn("closed");
        closeHostWindow();
        break;
      case "turn_done":
        bar.setBusy(false);
        // Agent may still be running — busy_state owns agentBusy.
        if (!bar.agentBusy) bar._paintBusy();
        if (typeof bar.setStreamReplies === "function") {
          bar.setStreamReplies(ev.stream_replies || 0);
        }
        if (typeof bar.drainQueue === "function") bar.drainQueue();
        transcript.handle(ev);
        break;
      case "stream_replies":
        if (typeof bar.setStreamReplies === "function") {
          bar.setStreamReplies(ev.stream_replies || 0);
        }
        break;
      case "busy_state":
        bar.applyBusyState(ev);
        break;
      case "handoff_offer":
        transcript.handle(ev);
        break;
      case "transport":
        // the transport bar: what plays, and its buttons (2026-10-25)
        if (transportBar) transportBar.apply(ev);
        break;
      case "admin_state":
        // the admin badge: locked, or unlocked with its idle clock (2026-10-28)
        if (adminBadge) adminBadge.apply(ev);
        break;
      case "router_lanes":
        // the coding router's lanes strip (coding-router R3)
        if (lanesStrip) lanesStrip.apply(ev);
        break;
      case "turn_stuck":
        // the turn on screen looks stuck: the buglog pill (2026-10-25)
        if (typeof bar.showStuck === "function") bar.showStuck(ev);
        break;
      case "error":
        // Failed submit (busy / agent gate) — don't leave the bar hard-busy.
        // Do NOT close the host here: /exit is handled immediately server-side
        // and never returns these busy errors; an unrelated in-flight refusal
        // while exitPhase==="exiting" would kill the window mid-save.
        if (ev.message && /busy|agent working/i.test(ev.message)) {
          bar.setBusy(false);
        }
        if (ev.message && /busy|agent working|switch_seat/i.test(ev.message)) {
          bar.noteSwitch("");   // a refused switch leaves the seat where it was
        }
        transcript.handle(ev);
        break;
      case "pong":
        break;
      case "prefill":
        els.input.value = ev.text;
        els.input.focus();
        break;
      case "open_hub":
        // panel-hub H6: /panel home, the Home row, the F-key — every road to
        // "home" opens the sidebar / drawer; the Home PANE no longer mounts.
        if (deck && typeof deck.openHub === "function") deck.openHub();
        break;
      case "proposal":
        // A seat proposed a command (stork's /seat add line): a tape row with
        // approve (runs it as the owner's input) and edit (loads the input).
        transcript.handle(ev);
        break;
      case "job_ask":
        // A durable job waits on the owner (durable-jobs J3): the ask verbatim
        // with approve / deny, each sending its /jobs line as the owner's input.
      case "job_answered":
        // ...and the server's answer settles that row (or gives the buttons back).
        transcript.handle(ev);
        break;
      case "claim_line": {
        const submit = String(ev.submit || "input");
        bar.claimLine({
          label: ev.prompt || "…",
          initial: ev.initial || "",
          onSubmit: (v) => {
            if (submit === "set_terminal_cwd_path") {
              wire.send({ type: "set_terminal_cwd_path", path: v });
              return;
            }
            wire.send({ type: "input", text: v });
          },
        });
        break;
      }
      case "pane_deck":
        deck.update(ev);
        break;
      case "pane_focus":
        // Always apply — empty string closes; missing pane waits for next deck.
        deck.focusPane(ev.pane != null ? String(ev.pane) : "");
        break;
      case "slot_state":
        deck.applySlots({
          a: ev.a, b: ev.b, focus: ev.focus,
          catalog: ev.catalog, likely: ev.likely,
          pin_a: ev.pin_a, pin_b: ev.pin_b,
          hub: ev.hub,   // panel-hub H2: the sidebar / drawer rows ride slot_state
        });
        if (bar && typeof bar.setStreamVisible === "function") {
          const a = ev.a != null ? String(ev.a || "") : deck.slots.a;
          const b = ev.b != null ? String(ev.b || "") : deck.slots.b;
          bar.setStreamVisible(a === "stream" || String(a).startsWith("stream:")
            || b === "stream" || String(b).startsWith("stream:"));
        }
        break;
      case "command_catalog":
        bar.setCommandCatalog(ev);
        break;
      case "plugin_catalog":
        menu.setPluginCatalog(ev);
        break;
      case "plugin_form_status":
        applyPluginFormStatus(ev);
        break;
      case "plugin_subscribe_applied":
        onPluginsApplied(ev);
        break;
      case "grid_result":
        onGridResult(ev);
        break;
      case "lint_result":
        onLintResult(ev);
        break;
      case "grid_saved":
        onGridSaved(ev);
        break;
      case "key_stored":
        onKeyStored(ev);
        break;
      case "workbench_catalog":
        menu.setWorkbenchCatalog(ev);
        break;
      case "console_catalog":
        if (menu && typeof menu.setConsoleCatalog === "function") {
          menu.setConsoleCatalog(ev);
        }
        break;
      case "pane_catalog":
        menu.setPaneCatalog(ev);
        break;
      case "feed_view":
        // File/task/skill/image "View" → main transcript (not only the side dock).
        transcript.handle(ev);
        break;
      case "attach_state":
        paintAttachTray(ev.items);
        break;
      case "focus_state":
        paintFocusChip(ev.items || []);
        break;
      case "clear_input_history":
        if (bar && typeof bar.clearTypedHistory === "function") {
          bar.clearTypedHistory();
        }
        break;
      default:
        transcript.handle(ev);
    }
  },
  onState(state, detail) {
    bar.setConn(state);
    if (state === "open") {
      els.input.placeholder = "…";
      els.input.focus();
      lastDetail = "";
      sendViewHello();
    }
    if (state === "session_ended") {
      bar.setConn("closed");
      const el = document.createElement("div");
      el.className = "meta";
      el.dataset.level = "warn";
      const msg = detail || "session expired — pair again";
      el.innerHTML = `${msg} — <a href="/">pair again</a>`;
      document.getElementById("transcript").appendChild(el);
      return;
    }
    // Dedupe: the reconnect loop re-reports the same reason every retry
    // (e.g. "sidecar starting" while the backend boots) — say it once.
    if (detail && detail !== lastDetail) {
      lastDetail = detail;
      const el = document.createElement("div");
      el.className = "meta";
      el.dataset.level = "warn";
      el.textContent = detail;
      document.getElementById("transcript").appendChild(el);
    }
  },
});

// The report mark: wraps wire.send (commands, panes) and listens for clicks
// before any other module sends, so the ring sees the owner's hands.
report = installReport({ wire });
transportBar = installTransport({ wire });
adminBadge = installAdminBadge({ wire });
lanesStrip = installLanes({ wire });

if (els.hudBrowser) {
  els.hudBrowser.addEventListener("click", () => {
    // Hidden session → show the window. Live window → same door (reuse).
    wire.send({ type: "open_browser" });
  });
}
function openConfigPane() {
  wire.send({ type: "open_pane", pane: "config" });
}
if (els.hudTrust) els.hudTrust.addEventListener("click", openConfigPane);
if (els.hudTier) els.hudTier.addEventListener("click", openConfigPane);

window.__xliiViewPosture = () => localView;
window.__xliiSetViewPosture = (v) => {
  if (v !== "desk" && v !== "phone") return;
  if (v === localView) return;
  rememberView(v);
  paintLocalView(v);
  placeViewSwap();
  if (v === "phone") armPhoneChrome();
  else disarmPhoneChrome();
  sendViewHello();
};
window.__xliiRequestExit = requestGracefulExit;
window.__xliiFocus = focusAddress;
window.__xliiClearFocus = clearFocus;
window.__xliiFkeysVisible = fkeysVisible;
window.__xliiMenubarVisible = menubarVisible;
window.__xliiSetMenubarVisible = setMenubarVisible;
window.__xliiToggleMenuPeek = () => setMenuPeek(!menuPeeking);
window.__xliiSetFkeysVisible = setFkeysVisible;
window.__xliiBoldType = boldTypeOn;
window.__xliiSetBoldType = setBoldType;
window.__xliiBackgroundVisible = backgroundVisible;
window.__xliiSetBackgroundVisible = setBackgroundVisible;
window.__xliiAutosnap = () => transcript.autosnap();
window.__xliiJumpLatest = () => transcript.jumpToLatest();   // the tape came back: autosnap lands here
window.__xliiSetAutosnap = (on, persist) => {
  transcript.setAutosnap(on);
  // item 3: mirror to config so a restart (fresh origin) keeps it.
  if (persist !== false && window.__xliiWire && typeof window.__xliiWire.send === "function") {
    window.__xliiWire.send({ type: "set_face_autosnap", on: !!on });
  }
};

bar = new InputBar(wire, els);
// The agent strip and the recent-agents menu switch seats through here: the
// bar learns the target before the server answers, so a line typed right
// after the click is queued for the seat clicked (2026-10-10).
window.__xliiSwitchSeat = (seat) => {
  bar.noteSwitch(seat);
  return wire.send({ type: "switch_seat", seat });
};
// Back to Mojo (owner 2026-10-18): the strip's pinned entry and the "← mojo"
// beside the mode chip. The server runs the bare /chat — the house's talk
// persona — by the same switch_seat path as any seat; nothing to do while
// the talk is already his.
window.__xliiBackToHouse = () => {
  // Remember the named seat on the way out. Never clear returnSeat here.
  const seat = String(lastPersona || "").trim();
  if (seat && seat !== String(lastHouse || "").trim()) bar.returnSeat = seat;
  if (lastHouse && lastPersona === lastHouse && lastPosture === "chat") return false;
  if (lastHouse) bar.noteSwitch(lastHouse);
  return wire.send({ type: "switch_seat", house: true });
};
if (els.backHouse) els.backHouse.addEventListener("click", () => window.__xliiBackToHouse());
deck = new PaneDeckView(wire, els);
// So /panel off can close the dock from InputBar without a circular import.
window.__xliiDeck = deck;
window.__xliiBar = bar;
window.__xliiWire = wire;
// hand_to (2026-10-25): the tape's `→ ask <seat>` pill switches and prefills
window.__xliiHandoff = (ev) => bar.handoff(ev);
installPaneResize(document.getElementById("workspace"), document.getElementById("pane-resize"));
menu = new MenuBar({
  el: document.getElementById("menubar"),
  wire,
  bar,
  deck,
  transcript,
  filepick: els.filepick,
});
installGlass(wire);
installBackdropPage(wire);
window.__xliiOpenBackdropPage = openBackdropPage;
installPreview(wire);
window.__xliiOpenPreview = openPreview;
installQr(wire);
window.__xliiOpenQr = openQr;
installGlyphs(wire);
installStream(wire);
window.__xliiOpenStream = openStream;
installThumbBar();
placeViewSwap();
if (document.documentElement.dataset.view === "phone") armPhoneChrome();
wire.start();
paintFkeyBar();
applyMenubar();
applyBoldType();

document.addEventListener("keydown", (e) => {
  const m = /^F(\d{1,2})$/.exec(e.key);
  if (!m) return;
  const n = Number(m[1]);
  if (n < 1 || n > 12) return;
  e.preventDefault();
  handleFkey(`f${n}`);
});

// Keepalive: a quiet loopback socket has nothing to time out, but the public
// proxy path rides real infrastructure — a light ping keeps it warm.
setInterval(() => wire.send({ type: "ping" }), 30000);
