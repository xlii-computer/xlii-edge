// The QR gallery (xlii/qr_gallery.py; proposals/xlii-mojo.md §QR gallery
// brief, owner 2026-11-08: "a 'gallery' or popup view of available JID qr
// codes … simple too"). A card over the tape like the preview: the pairing
// code first and largest, with its expiry counting down, then one card per
// seat with its own address. It holds what it was given until it is closed —
// the Remote & phone panel's repaint used to drop the pairing QR and leave
// dj's contact QR, which read as "the QR shows dj". Opened by /qr or the
// panel's "Show pairing QR"; Escape or a click outside closes it.

let _wire = null;
let _restoreFocus = null;
let _timer = null;
let _deadline = 0;

function $(id) { return document.getElementById(id); }
function page() { return $("qr"); }
function glassUp() {
  const g = $("glass");
  return !!(g && !g.hidden);
}

/** Ask the server for a fresh gallery (a new pairing window). */
export function openQr() {
  if (!_wire || glassUp()) return;
  _wire.send({ type: "qr_gallery" });
}

export function closeQr() {
  const p = page();
  if (_timer) { clearInterval(_timer); _timer = null; }
  if (!p || p.hidden) return;
  p.hidden = true;
  const list = $("qr-list");
  if (list) list.replaceChildren();
  const back = _restoreFocus;
  _restoreFocus = null;
  if (back && typeof back.focus === "function" && document.contains(back)) back.focus();
}

function _img(b64, alt) {
  const img = document.createElement("img");
  img.className = "qr-code";
  img.src = `data:image/png;base64,${b64}`;
  img.alt = alt;
  return img;
}

function _line(cls, text) {
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  return el;
}

function _tick() {
  const left = Math.max(0, Math.round((_deadline - Date.now()) / 1000));
  const el = $("qr-expiry");
  if (!el) return;
  if (left > 0) {
    el.textContent = `expires in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  } else {
    el.textContent = "expired — press New code";
    if (_timer) { clearInterval(_timer); _timer = null; }
  }
}

function _pairingCard(pair) {
  const card = document.createElement("section");
  card.className = "qr-card qr-pairing";
  card.appendChild(_line("qr-title", "Pair this phone"));
  if (pair.error) {
    card.appendChild(_line("qr-note", pair.error));
    return card;
  }
  if (pair.qr_b64) card.appendChild(_img(pair.qr_b64, "pairing QR"));
  card.appendChild(_line("qr-note",
    `In the app: open a chat with ${pair.jid}, turn OMEMO on, then contact → fingerprints → Scan barcode.`));
  const code = _line("qr-code-text", pair.code || "");
  card.appendChild(code);
  card.appendChild(_line("qr-note", `Send this code as your first message to ${pair.jid}.`));
  const exp = _line("qr-note", "");
  exp.id = "qr-expiry";
  card.appendChild(exp);
  _deadline = Date.now() + (Number(pair.expires_s) || 0) * 1000;
  _tick();
  if (_timer) clearInterval(_timer);
  _timer = setInterval(_tick, 1000);
  return card;
}

function _seatCard(seat) {
  const card = document.createElement("section");
  card.className = "qr-card";
  card.appendChild(_line("qr-title", `Add ${seat.seat}`));
  if (seat.qr_b64) {
    card.appendChild(_img(seat.qr_b64, `${seat.seat} contact QR`));
    card.appendChild(_line("qr-note", seat.jid));
    card.appendChild(_line("qr-note", `Scanning adds ${seat.seat} to your contacts.`));
  } else {
    card.appendChild(_line("qr-note", seat.why || "no contact QR yet"));
  }
  return card;
}

export function applyQr(ev) {
  const p = page();
  if (!p || !ev || glassUp()) return;
  if (p.hidden) {
    _restoreFocus = document.activeElement;
    p.hidden = false;
  }
  const list = $("qr-list");
  if (list) {
    list.replaceChildren(_pairingCard(ev.pairing || { error: "no pairing window" }));
    (Array.isArray(ev.seats) ? ev.seats : []).forEach((s) => list.appendChild(_seatCard(s)));
  }
  const card = p.querySelector(".qr-sheet");
  if (card && typeof card.focus === "function") card.focus();
}

export function installQr(wire) {
  _wire = wire;
  const p = page();
  if (!p) return;
  const close = $("qr-close");
  if (close) close.addEventListener("click", (e) => { e.stopPropagation(); closeQr(); });
  const fresh = $("qr-new");
  if (fresh) fresh.addEventListener("click", (e) => { e.stopPropagation(); openQr(); });
  p.addEventListener("click", (e) => { if (e.target === p) closeQr(); });
  p.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeQr(); }
    else if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "PageUp", "PageDown"].includes(e.key)) e.stopPropagation();
  });
}

/** The glass rising closes the gallery: nothing of the desk shows under a lock. */
export function qrOnGlass(mode) {
  if (mode) closeQr();
}
