// The tape-background drop page (serve_face/backdrops.py, 2026-10-05).
// Owner: "we need to create a drag and drop page for new bg image changes.
// the other way of finding the config folder is too cumbersome for a gui
// this fancy". Two squares, talk and lab: drop an image (browser drop or the
// desktop window's OS drop), or click to choose. The server writes the file
// under <config>/backdrops/mine/, points the pairing at it and the tape
// repaints through chrome_state; this page only shows what the server says.

const MAX_BYTES = 8 * 1024 * 1024;   // backdrops.py _MAX_BYTES
let _wire = null;
let _hover = "";                     // the square an OS drag is over (Tauri gives positions, not targets)
let _restoreFocus = null;            // where focus was before the page opened
let _seat = "";                      // the page's target: "" = this tape, else a roster seat (seat-look L1)
let _last = null;                    // the last backdrop_page event, re-rendered when chrome changes the mouth (L3)

function _withSeat(msg) { return _seat ? { ...msg, seat: _seat } : msg; }

function glassUp() {
  const g = document.getElementById("glass");
  return !!(g && !g.hidden);
}

function $(id) { return document.getElementById(id); }
function page() { return $("bgpage"); }

export function openBackdropPage() {
  const p = page();
  if (!p || !_wire || glassUp()) return;
  _restoreFocus = document.activeElement;
  p.hidden = false;
  _status("");
  const first = p.querySelector(_seat ? ".bgpage-zone" : '.bgpage-zone[data-posture="talk"]');
  if (first && typeof first.focus === "function") first.focus();   // keys act on the page, not the input bar
  _wire.send(_withSeat({ type: "backdrop_page" }));
}

export function closeBackdropPage() {
  const p = page();
  if (!p || p.hidden) return;
  p.hidden = true;
  _markHover("");
  const back = _restoreFocus;
  _restoreFocus = null;
  if (back && typeof back.focus === "function" && document.contains(back)) back.focus();
}

function _status(text, level) {
  const s = $("bgpage-status");
  if (!s) return;
  s.textContent = text || "";
  s.dataset.level = level || "";
}

function _sendFile(posture, file) {
  if (!file) return;
  if (file.size > MAX_BYTES) {
    _status(`${file.name}: larger than ${MAX_BYTES / (1024 * 1024)} MB`, "warn");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const b64 = String(reader.result).split(",", 2)[1] || "";
    _status(`saving ${file.name} for ${posture}…`);
    _wire.send(_withSeat({ type: "backdrop_drop", posture, name: file.name, b64 }));
  };
  reader.readAsDataURL(file);
}

function _zoneAt(x, y) {
  const el = document.elementFromPoint(x, y);
  const zone = el && el.closest ? el.closest(".bgpage-zone") : null;
  return zone ? zone.dataset.posture : "";
}

function _markHover(posture) {
  _hover = posture || "";
  for (const z of document.querySelectorAll(".bgpage-zone")) {
    z.classList.toggle("dragging", !!posture && z.dataset.posture === posture);
  }
}

function _armTauri() {
  const ev = window.__TAURI__ && window.__TAURI__.event;
  if (!ev || typeof ev.listen !== "function") return;
  const scale = () => window.devicePixelRatio || 1;
  const pos = (e) => {
    const p = e && e.payload && e.payload.position;
    return p && Number.isFinite(p.x) && Number.isFinite(p.y) ? { x: p.x / scale(), y: p.y / scale() } : null;
  };
  try {
    const over = (e) => {
      if (page().hidden) return;
      const p = pos(e);
      _markHover(p ? _zoneAt(p.x, p.y) : _hover);
    };
    ev.listen("tauri://drag-enter", over);
    ev.listen("tauri://drag-over", over);
    ev.listen("tauri://drag-leave", () => _markHover(""));
    ev.listen("tauri://drag-drop", (e) => {
      if (page().hidden || glassUp()) return;
      const p = pos(e);
      // With a position, the drop must land on a square: anywhere else is
      // swallowed, the way the browser road swallows it. Only a payload with
      // no position falls back to the square last dragged over.
      const posture = p ? _zoneAt(p.x, p.y) : (_hover || "");
      _markHover("");
      if (!posture) { _status(_seat ? "drop it on icon, talk or lab" : "drop it on talk or lab", "warn"); return; }
      const paths = (e && e.payload && Array.isArray(e.payload.paths)) ? e.payload.paths : [];
      if (!paths.length) return;
      _status(`saving for ${posture}…`);
      _wire.send(_withSeat({ type: "backdrop_paths", posture, paths: paths.slice(0, 1) }));
    });
  } catch (_e) { /* no event permission on this host: the HTML drop is the road */ }
}

export function installBackdropPage(wire) {
  _wire = wire;
  const p = page();
  if (!p) return;
  const filepick = $("bgpage-file");
  for (const zone of p.querySelectorAll(".bgpage-zone")) {
    const posture = zone.dataset.posture;
    zone.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); _markHover(posture); });
    zone.addEventListener("dragleave", () => _markHover(""));
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      _markHover("");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      _sendFile(posture, f);
    });
    const pick = () => {
      if (!filepick) return;
      filepick.dataset.posture = posture;
      filepick.click();
    };
    zone.addEventListener("click", (e) => {
      if (e.target && e.target.classList && e.target.classList.contains("bgpage-clear")) return;
      pick();
    });
    zone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); }
    });
    const clear = zone.querySelector(".bgpage-clear");
    if (clear) clear.addEventListener("click", (e) => {
      e.stopPropagation();
      _wire.send(_withSeat({ type: "backdrop_clear", posture }));
    });
  }
  if (filepick) {
    filepick.addEventListener("change", () => {
      _sendFile(filepick.dataset.posture || "talk", filepick.files && filepick.files[0]);
      filepick.value = "";
    });
  }
  // A drop anywhere else on the page is swallowed, never attached as an upload.
  p.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
  p.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); _markHover(""); });
  for (const r of p.querySelectorAll('input[name="bgpage-fit"]')) {
    r.addEventListener("change", () => { if (r.checked) _wire.send({ type: "backdrop_set", fit: r.value }); });
  }
  const op = $("bgpage-opacity");
  const opv = $("bgpage-opacity-val");
  if (op) {
    op.addEventListener("input", () => { if (opv) opv.textContent = `${op.value}%`; });
    op.addEventListener("change", () => _wire.send({ type: "backdrop_set", opacity: Number(op.value) / 100 }));
  }
  const tex = $("bgpage-texture");
  if (tex) tex.addEventListener("change", () => _wire.send({ type: "backdrop_set", texture: tex.checked ? "keep" : "drop" }));
  const target = $("bgpage-target");
  if (target) {
    target.addEventListener("change", () => {
      _seat = String(target.value || "");
      p.querySelector(".bgpage-card").dataset.target = _seat ? "seat" : "tape";
      _status("");
      _wire.send(_withSeat({ type: "backdrop_page" }));
    });
  }
  const on = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
  on("bgpage-mine", () => _wire.send({ type: "backdrop_set", mode: "mine" }));
  on("bgpage-skin", () => _wire.send({ type: "backdrop_set", mode: "skin" }));
  on("bgpage-off", () => _wire.send({ type: "backdrop_set", mode: "off" }));
  on("bgpage-close", closeBackdropPage);
  p.addEventListener("click", (e) => { if (e.target === p) closeBackdropPage(); });
  p.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeBackdropPage(); }
  });
  _armTauri();
}

/** The glass rising closes the page: a drop under a lock goes nowhere. */
export function backdropPageOnGlass(mode) {
  if (mode) closeBackdropPage();
}

function _fillTargets(ev) {
  const sel = $("bgpage-target");
  if (!sel) return;
  const targets = Array.isArray(ev.targets) ? ev.targets : [];
  const want = String(ev.seat || _seat || "");
  sel.textContent = "";
  const tape = document.createElement("option");
  tape.value = "";
  tape.textContent = "this tape";
  sel.appendChild(tape);
  for (const t of targets) {
    const o = document.createElement("option");
    o.value = String(t.name || "");
    o.textContent = t.icon ? `${t.name} ·` : String(t.name || "");
    sel.appendChild(o);
  }
  if (want && !targets.some((t) => String(t.name) === want)) { _seat = ""; }
  sel.value = _seat;
  const card = page().querySelector(".bgpage-card");
  if (card) card.dataset.target = _seat ? "seat" : "tape";
}

/** seat-look L3: chrome says whom the tape follows (face_backdrop.seat); an
 *  open page re-renders its status line from it, so the two always agree. */
export function backdropPageFollow(seat) {
  const p = page();
  if (!p || p.hidden || !_last) return;
  const following = String(seat || "");
  if (following === String(_last.following || "")) return;
  _last = { ..._last, following };
  applyBackdropPage(_last);
}

export function applyBackdropPage(ev) {
  _last = ev;
  const p = page();
  if (!p || !ev) return;
  if (typeof ev.seat === "string") _seat = ev.seat;
  _fillTargets(ev);
  const look = (_seat && ev.look && typeof ev.look === "object") ? ev.look : null;
  for (const posture of ["icon", "talk", "lab"]) {
    const zone = p.querySelector(`.bgpage-zone[data-posture="${posture}"]`);
    if (!zone) continue;
    const side = look ? (look[posture] || {}) : (posture === "icon" ? {} : (ev[posture] || {}));
    const thumb = zone.querySelector(".bgpage-thumb");
    const file = zone.querySelector(".bgpage-file");
    const clear = zone.querySelector(".bgpage-clear");
    const url = String(side.url || "").replace(/["\\]/g, "");
    if (thumb) {
      thumb.style.backgroundImage = url ? `url("${url}")` : "";
      thumb.classList.toggle("empty", !url);
    }
    // a seat with a talk image and no icon of its own wears one cut from the talk
    // image (seat_look.seat_icon): the square shows it, says so, and has nothing to clear
    if (file) file.textContent = side.problem ? `${side.file} — ${side.problem}`
      : (side.file || (side.derived ? "cut from the talk image · drop one of its own" : "drop an image here"));
    if (clear) clear.hidden = !side.file;
  }
  for (const r of p.querySelectorAll('input[name="bgpage-fit"]')) r.checked = r.value === ev.fit;
  const op = $("bgpage-opacity");
  const opv = $("bgpage-opacity-val");
  const pct = Math.round((Number(ev.opacity) || 0.25) * 100);
  if (op) op.value = String(pct);
  if (opv) opv.textContent = `${pct}%`;
  const tex = $("bgpage-texture");
  if (tex) tex.checked = ev.texture === "keep";
  const mine = $("bgpage-mine");
  if (mine) {
    mine.disabled = !ev.has_pairing;
    mine.textContent = ev.active ? "✓ my images" : "use my images";
  }
  const skin = $("bgpage-skin");
  if (skin) skin.textContent = ev.mode === "skin" ? "✓ the skin's own" : "use the skin's own";
  const off = $("bgpage-off");
  if (off) off.textContent = ev.mode === "off" ? "✓ off" : "off";
  const dir = $("bgpage-dir");
  if (dir) dir.textContent = ev.dir ? `files: ${ev.dir}` : "";
  const problems = Array.isArray(ev.problems) ? ev.problems : [];
  if (problems.length) _status(problems.join(" · "), "warn");
  else if (look) {
    const have = ["icon", "talk", "lab"].filter((r) => look[r] && look[r].file);
    _status(have.length ? `${_seat} · ${have.join(" · ")}` : `${_seat} has no images yet`);
    if (dir) dir.textContent = look.dir ? `files: ${look.dir}` : "";
  }
  else if (ev.following) _status(`showing ${ev.following}'s images while ${ev.following} talks · yours return on hand-back`);
  else if (ev.active) _status(`showing my images · ${ev.fit} · ${pct}%`);
  else _status(ev.mode === "off" ? "background off" : "showing the skin's own");
}
