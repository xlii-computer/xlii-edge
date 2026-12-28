// The preview (xlii/image_preview.py, 2026-10-07). Owner: stray third panels
// "around images/canvas/and or attachments/artifact stuff … popups to show
// images when those panels are opened — this way the popup acts as a preview,
// and a user can preview images in a folder before sending it to the tape as
// opened or focused on"; "lets do clicks". A card over the tape like the drop
// page: one picture large, the folder's pictures as thumbnails under it, ← →
// page, Escape or a click outside closes. Nothing moves and nothing is written;
// the verbs are the file card's own — Focus (next turn), On canvas (the pad,
// by your hand), Save into project…. It opens only on a click: a card's
// picture or its Preview button, Tools → Preview, /preview, Artifacts → View.
// A picture that arrives lands as a card; it never raises this by itself.

let _wire = null;
let _restoreFocus = null;
let _last = null;
let _seq = 0;        // every ask numbered; a reply to an ask the owner has since closed stays shut
let _want = 0;       // the ask whose reply may open the card (0 = none)
let _asking = "";    // the sibling address in flight — a held arrow key asks once

function $(id) { return document.getElementById(id); }
function page() { return $("preview"); }
function glassUp() {
  const g = $("glass");
  return !!(g && !g.hidden);
}

/** Ask the server for *address* ('' = the latest made picture). The card
 *  opens when the answer lands; a problem comes back as a meta line. */
export function openPreview(address) {
  if (!_wire || glassUp()) return;
  _want = ++_seq;
  _wire.send({ type: "preview", address: String(address || ""), seq: _want });
}

export function closePreview() {
  _want = 0;
  _asking = "";
  const p = page();
  if (!p || p.hidden) return;
  p.hidden = true;
  _last = null;
  const img = $("preview-img");
  if (img) img.removeAttribute("src");
  const back = _restoreFocus;
  _restoreFocus = null;
  if (back && typeof back.focus === "function" && document.contains(back)) back.focus();
}

export function applyPreview(ev) {
  const p = page();
  if (!p || !ev || !ev.item || glassUp()) return;
  if (ev.seq != null && ev.seq !== _want) return;   // the owner closed the card (or asked again) meanwhile
  _asking = "";
  if (p.hidden) {
    _restoreFocus = document.activeElement;
    p.hidden = false;
  }
  _last = ev;
  const it = ev.item;
  const siblings = Array.isArray(ev.siblings) ? ev.siblings : [];
  const img = $("preview-img");
  if (img) {
    if (it.b64) {
      img.src = `data:${it.mime || "image/png"};base64,${it.b64}`;
      img.alt = it.name || "";
      img.hidden = false;
    } else {
      img.removeAttribute("src");
      img.hidden = true;
    }
  }
  const title = $("preview-title");
  if (title) title.textContent = it.name || "preview";
  const pos = $("preview-pos");
  if (pos) pos.textContent = ev.count > 1 ? `${(ev.offset || 0) + ev.index + 1} / ${ev.count}` : "";
  const cap = $("preview-caption");
  if (cap) {
    cap.textContent = [it.saved ? `saved · ${it.saved}` : (it.path || ""), it.size || "", it.problem || ""]
      .filter(Boolean).join(" · ");
  }
  const folder = $("preview-folder");
  if (folder) folder.textContent = ev.folder || "";
  const strip = $("preview-strip");
  if (strip) {
    strip.replaceChildren();
    siblings.forEach((s, i) => {
      const t = document.createElement(s.thumb ? "img" : "span");
      t.className = "preview-thumb" + (i === ev.index ? " current" : "");
      if (s.thumb) t.src = `data:image/jpeg;base64,${s.thumb}`;
      else t.textContent = String(s.name || "").slice(0, 3);
      t.title = s.name || "";
      if (s.thumb) t.alt = s.name || "";
      t.addEventListener("click", (e) => { e.stopPropagation(); openPreview(s.address); });
      strip.appendChild(t);
    });
    const cur = strip.querySelector(".current");
    if (cur && typeof cur.scrollIntoView === "function") cur.scrollIntoView({ block: "nearest", inline: "center" });
  }
  const prev = $("preview-prev");
  const next = $("preview-next");
  if (prev) prev.disabled = !(ev.index > 0);
  if (next) next.disabled = !(ev.index < siblings.length - 1);
  const save = $("preview-save");
  if (save) save.hidden = !String(it.address || "").startsWith("artifacts://");
  const cv = $("preview-canvas");
  if (cv) cv.hidden = !it.canvas;                       // the pad holds the store and the tray, not a folder
  const card = p.querySelector(".preview-card");
  if (card && typeof card.focus === "function") card.focus();   // keys act on the card, not the input bar
}

function _step(d) {
  if (!_last || !Array.isArray(_last.siblings)) return;
  const s = _last.siblings[_last.index + d];
  if (!s || s.address === _asking) return;              // already asked for; the reply moves the card
  _asking = s.address;
  openPreview(s.address);
}

export function installPreview(wire) {
  _wire = wire;
  const p = page();
  if (!p) return;
  const on = (id, fn) => {
    const el = $(id);
    if (el) el.addEventListener("click", (e) => { e.stopPropagation(); fn(e); });
  };
  on("preview-close", closePreview);
  on("preview-prev", () => _step(-1));
  on("preview-next", () => _step(1));
  on("preview-focus", () => {
    const it = _last && _last.item;
    if (it && it.address && typeof window.__xliiFocus === "function") window.__xliiFocus(it.address);
  });
  on("preview-canvas", () => {
    const it = _last && _last.item;
    if (it && _wire) {
      _wire.send({ type: "open_pane", pane: "canvas", select: it.name || it.path || "" });
      closePreview();
    }
  });
  on("preview-save", () => {
    const it = _last && _last.item;
    const bar = window.__xliiBar;
    if (it && bar && typeof bar.seed === "function") {
      const n = it.name || "image.png";
      closePreview();                                   // first, so the seed's focus on the input bar is the last move
      bar.seed(`/imagine --from ${n} --save assets/${n}`);
    }
  });
  p.addEventListener("click", (e) => { if (e.target === p) closePreview(); });
  p.addEventListener("keydown", (e) => {
    // The card's keys never reach the open panel (panes.js turns a PDF's pages on ← →).
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePreview(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); if (!e.repeat || !_asking) _step(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); if (!e.repeat || !_asking) _step(1); }
    else if (["ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"].includes(e.key)) e.stopPropagation();
  });
  // A drop on the card is nothing: it previews, it never attaches.
  p.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
  p.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); });
}

/** The glass rising closes the card: nothing of the desk shows under a lock. */
export function previewOnGlass(mode) {
  if (mode) closePreview();
}
